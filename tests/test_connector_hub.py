"""Connector Hub SDK：增量同步、删除检测、检查点与权限。"""
from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest

from packages.connector_hub import SyncEngine, SyncState

from packages.connector_hub import (
    AclEntry,
    ChangeType,
    FileStateStore,
    InMemoryStateStore,
    SyncEngine,
    builtin_registry,
)
from packages.connector_hub.connectors.filesystem import FilesystemConnector
from packages.connector_hub.models import ConnectorError, SourceResource


class RecordingSink:
    def __init__(self) -> None:
        self.applied: list = []
        self.deleted: list = []

    def apply(self, change) -> None:
        self.applied.append(change)

    def delete(self, change) -> None:
        self.deleted.append(change)


def _connector(root: Path, **overrides) -> FilesystemConnector:
    config = {"root": str(root), "default_groups": ["engineering"], **overrides}
    connector = FilesystemConnector(config)
    connector.validate()
    return connector


def _engine(root: Path, store=None) -> tuple[SyncEngine, RecordingSink]:
    sink = RecordingSink()
    store = store or InMemoryStateStore()
    return SyncEngine(_connector(root), store, sink), sink


def test_first_sync_adds_every_resource_and_records_acl(tmp_path):
    (tmp_path / "a.md").write_text("年假十五天", encoding="utf-8")
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "b.txt").write_text("报销制度", encoding="utf-8")
    engine, sink = _engine(tmp_path)

    report = engine.run("ds-1")

    assert (report.discovered, report.added, report.failed) == (2, 2, 0)
    assert {change.resource.external_id for change in sink.applied} == {"a.md", "nested/b.txt"}
    assert all(change.type is ChangeType.ADDED for change in sink.applied)
    assert sink.applied[0].acl == [AclEntry("group", "engineering")]
    assert report.state.resources["a.md"].checksum


def test_second_sync_skips_unchanged_and_updates_only_modified(tmp_path):
    path = tmp_path / "a.md"
    path.write_text("第一版", encoding="utf-8")
    store = InMemoryStateStore()
    engine, sink = _engine(tmp_path, store)
    engine.run()

    second, _ = _engine(tmp_path, store)
    report = second.run()
    assert report.added == 0 and report.modified == 0 and report.skipped == 1

    path.write_text("第二版内容更长", encoding="utf-8")
    third, sink = _engine(tmp_path, store)
    report = third.run()
    assert report.modified == 1 and report.added == 0
    assert sink.applied[0].type is ChangeType.MODIFIED
    assert sink.applied[0].content.decode() == "第二版内容更长"


def test_mtime_only_change_is_not_reindexed(tmp_path):
    path = tmp_path / "a.md"
    path.write_text("同样内容", encoding="utf-8")
    stat = path.stat()
    store = InMemoryStateStore()
    _engine(tmp_path, store)[0].run()

    os.utime(path, (stat.st_atime, stat.st_mtime))
    report = _engine(tmp_path, store)[0].run()
    assert report.modified == 0 and report.skipped == 1


def test_deleted_file_removes_state_and_calls_sink(tmp_path):
    first = tmp_path / "a.md"
    first.write_text("甲", encoding="utf-8")
    second_file = tmp_path / "b.md"
    second_file.write_text("乙", encoding="utf-8")
    store = InMemoryStateStore()
    _engine(tmp_path, store)[0].run()

    second_file.unlink()
    engine, sink = _engine(tmp_path, store)
    report = engine.run()

    assert report.deleted == 1
    assert sink.deleted[0].resource.external_id == "b.md"
    assert set(report.state.resources) == {"a.md"}


def test_failed_resource_does_not_advance_state(tmp_path, monkeypatch):
    path = tmp_path / "a.md"
    path.write_text("内容", encoding="utf-8")
    store = InMemoryStateStore()
    engine, sink = _engine(tmp_path, store)

    def boom(change):
        raise RuntimeError("index down")

    monkeypatch.setattr(sink, "apply", boom)
    report = engine.run()

    assert report.failed == 1 and report.added == 0
    assert report.state.resources == {}
    # 下一次仍然会重新尝试，而不是永久跳过。
    assert _engine(tmp_path, store)[0].run().added == 1


def test_filesystem_connector_rejects_path_escape(tmp_path):
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    connector = _connector(tmp_path)
    with pytest.raises(ConnectorError, match="escapes"):
        connector.read(SourceResource(external_id="../outside.md", name="outside.md"))


def test_connector_registry_only_allows_known_kinds(tmp_path):
    registry = builtin_registry()
    assert registry.kinds() == [
        "feishu_wiki", "filesystem", "github", "postgres", "s3", "web", "webdav",
    ]
    with pytest.raises(ConnectorError, match="unsupported"):
        registry.create("notion", {"root": str(tmp_path)})
    with pytest.raises(ConnectorError, match="root"):
        registry.create("filesystem", {})


def test_file_state_store_roundtrip(tmp_path):
    store = FileStateStore(tmp_path / "state.json")
    engine, _ = _engine(tmp_path, store)
    (tmp_path / "a.md").write_text("内容", encoding="utf-8")
    engine.run()
    restored = FileStateStore(tmp_path / "state.json").load()
    assert "a.md" in restored.resources


class _FakeBody:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def read(self, limit: int) -> bytes:
        return self.payload[:limit]


class _FakePaginator:
    def __init__(self, objects) -> None:
        self.objects = objects

    def paginate(self, **kwargs):
        yield {"Contents": list(self.objects.values())}


class _FakeS3:
    def __init__(self, objects: dict[str, tuple[bytes, object]]) -> None:
        self.objects = objects

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return _FakePaginator({
            key: {"Key": key, "Size": len(payload), "LastModified": modified}
            for key, (payload, modified) in self.objects.items()
        })

    def get_object(self, Bucket, Key):
        return {"Body": _FakeBody(self.objects[Key][0])}


def test_s3_connector_discovers_reads_and_detects_deletions():
    from datetime import UTC, datetime

    from packages.connector_hub import SyncEngine, SyncState
    from packages.connector_hub.connectors.s3 import S3Connector

    now = datetime(2026, 11, 29, tzinfo=UTC)
    objects = {
        "docs/a.md": (b"# A\n", now),
        "docs/b.pdf": (b"%PDF-1.4\n", now),
        "docs/skip.tmp": (b"tmp", now),
    }
    client = _FakeS3(objects)
    connector = S3Connector(
        {"bucket": "kb", "prefix": "docs", "exclude": ["*.tmp"], "default_groups": ["all"]}, client=client,
    )
    connector.validate()
    sink = RecordingSink()
    state = SyncState()
    report = SyncEngine(connector, InMemoryStateStore(state), sink).run()

    assert report.added == 2
    assert {change.resource.external_id for change in sink.applied} == {"docs/a.md", "docs/b.pdf"}
    resource = next(change.resource for change in sink.applied if change.resource.external_id == "docs/a.md")
    assert connector.read(resource) == b"# A\n"
    assert connector.acl(resource)[0].subject_id == "all"

    del objects["docs/b.pdf"]
    second = SyncEngine(connector, InMemoryStateStore(report.state), sink).run()
    assert second.deleted == 1
    assert sink.deleted[0].resource.external_id == "docs/b.pdf"


def test_github_connector_uses_tree_api_and_raw_content(monkeypatch):

    from packages.connector_hub import SyncEngine, SyncState
    from packages.connector_hub.connectors.github import GithubConnector

    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/git/ref/heads/main"):
            return httpx.Response(200, json={"ref": "refs/heads/main", "object": {"sha": "abc"}})
        if request.url.path.endswith("/git/trees/main"):
            return httpx.Response(200, json={"truncated": False, "tree": [
                {"type": "blob", "path": "docs/a.md", "size": 5, "sha": "sha-a"},
                {"type": "blob", "path": "docs/b.txt", "size": 3, "sha": "sha-b"},
                {"type": "blob", "path": "src/code.py", "size": 9, "sha": "sha-c"},
                {"type": "tree", "path": "docs", "sha": "tree"},
            ]})
        if "/contents/docs/a.md" in request.url.path:
            return httpx.Response(200, content=b"hello")
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    connector = GithubConnector(
        {"owner": "acme", "repo": "handbook", "ref": "main", "path": "docs", "include": ["*.md"]},
        client=client,
    )
    connector.validate()
    resources = connector.discover(SyncState()).resources
    assert [item.external_id for item in resources] == ["docs/a.md"]
    assert connector.read(resources[0]) == b"hello"
    assert any(request.headers.get("authorization") == "Bearer test-token" for request in seen)

    sink = RecordingSink()
    report = SyncEngine(connector, InMemoryStateStore(), sink).run()
    assert report.added == 1 and sink.applied[0].content == b"hello"


def test_feishu_wiki_connector_paginates_and_reads_docx(monkeypatch):
    from packages.connector_hub import SyncEngine, SyncState
    from packages.connector_hub.connectors.feishu_wiki import FeishuWikiConnector

    monkeypatch.setenv("FEISHU_APP_ID", "app-id")
    monkeypatch.setenv("FEISHU_APP_SECRET", "app-secret")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "t-1", "expire": 7200})
        if request.url.path.endswith("/wiki/v2/spaces/space-1/nodes"):
            if request.url.params.get("page_token") == "p2":
                return httpx.Response(200, json={"code": 0, "data": {
                    "has_more": False,
                    "items": [
                        {"node_token": "n3", "obj_token": "doc-c", "obj_type": "docx", "title": "C", "obj_edit_time": "1700000200"},
                    ],
                }})
            return httpx.Response(200, json={"code": 0, "data": {
                "has_more": True,
                "page_token": "p2",
                "items": [
                    {"node_token": "n1", "obj_token": "doc-a", "obj_type": "docx", "title": "A", "obj_edit_time": "1700000000"},
                    {"node_token": "n2", "obj_token": "sheet-b", "obj_type": "sheet", "title": "B"},
                ],
            }})
        if "/documents/doc-a/raw_content" in request.url.path:
            return httpx.Response(200, json={"code": 0, "data": {"content": "# A\n年假十五天"}})
        if "/documents/doc-c/raw_content" in request.url.path:
            return httpx.Response(200, json={"code": 0, "data": {"content": "# C"}})
        return httpx.Response(404, json={"code": 404, "msg": "not found"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    connector = FeishuWikiConnector(
        {"space_id": "space-1", "default_groups": ["all-staff"]}, client=client,
    )
    connector.validate()
    resources = connector.discover(SyncState()).resources
    assert sorted(item.external_id for item in resources) == ["doc-a", "doc-c"]
    assert resources[0].media_type == "text/markdown"
    assert connector.read(resources[0]) == "# A\n年假十五天".encode()
    assert connector.acl(resources[0])[0].subject_id == "all-staff"
    assert any(request.headers.get("authorization") == "Bearer t-1" for request in seen)

    sink = RecordingSink()
    report = SyncEngine(connector, InMemoryStateStore(), sink).run()
    assert report.added == 2


def test_webdav_connector_walks_directories_and_reads_files():
    from packages.connector_hub.connectors.webdav import WebdavConnector

    def multistatus(items: str) -> str:
        return (
            '<d:multistatus xmlns:d="DAV:">'
            '<d:response><d:href>/dav/kb/</d:href><d:propstat><d:prop>'
            '<d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>'
            f"{items}</d:multistatus>"
        )

    def file_response(href: str, size: int, etag: str) -> str:
        return (
            f'<d:response><d:href>{href}</d:href><d:propstat><d:prop><d:resourcetype/>'
            f"<d:getcontentlength>{size}</d:getcontentlength>"
            "<d:getlastmodified>Sat, 29 Nov 2026 10:00:00 GMT</d:getlastmodified>"
            f"<d:getetag>\"{etag}\"</d:getetag></d:prop></d:propstat></d:response>"
        )

    collection = (
        '<d:response><d:href>/dav/kb/sub/</d:href><d:propstat><d:prop>'
        '<d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>'
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, content=b"hello")
        if request.url.path == "/dav/kb/":
            return httpx.Response(207, text=multistatus(file_response("/dav/kb/a.md", 5, "etag-a") + collection))
        if request.url.path == "/dav/kb/sub/":
            return httpx.Response(207, text=multistatus(file_response("/dav/kb/sub/b.txt", 3, "etag-b")))
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    connector = WebdavConnector(
        {"url": "https://dav.example.test/dav/kb/", "default_users": ["u1"]}, client=client,
    )
    connector.validate()
    resources = connector.discover(SyncState()).resources
    assert [item.external_id for item in resources] == ["a.md", "sub/b.txt"]
    assert resources[0].media_type == "text/markdown"
    assert connector.read(resources[0]) == b"hello"
    assert connector.acl(resources[0])[0].subject_id == "u1"
    assert any(request.method == "PROPFIND" and request.headers.get("depth") == "1" for request in seen)

    sink = RecordingSink()
    report = SyncEngine(connector, InMemoryStateStore(), sink).run()
    assert report.added == 2


class _FakeCursor:
    def __init__(self, rows) -> None:
        self.rows = rows

    def fetchall(self):
        return self.rows


class _FakeConnection:
    def __init__(self, rows) -> None:
        self.rows = rows
        self.queries: list[str] = []

    def execute(self, query):
        self.queries.append(query)
        return _FakeCursor(self.rows)


def test_database_connector_maps_rows_content_and_acl():
    from datetime import UTC, datetime

    from packages.connector_hub.connectors.database import DatabaseConnector

    rows = [
        {
            "id": "1", "title": "年假制度", "content": "年假十五天",
            "updated_at": datetime(2026, 11, 29, tzinfo=UTC),
            "acl": [{"subject_type": "group", "subject_id": "hr", "permission": "read"}],
        },
        {"id": "2", "title": "空文档", "content": "", "updated_at": None, "acl": None},
    ]
    connection = _FakeConnection(rows)
    connector = DatabaseConnector(
        {
            "dsn_env": "SOURCE_DATABASE_URL",
            "query": "SELECT id,title,content,updated_at,acl FROM docs",
            "updated_at_column": "updated_at",
            "acl_column": "acl",
        },
        connection=connection,
    )
    connector.validate()
    resources = connector.discover(SyncState()).resources
    assert [item.external_id for item in resources] == ["1"]
    assert resources[0].name == "年假制度.md"
    assert resources[0].modified_at.startswith("2026-11-29")
    assert connector.read(resources[0]) == "年假十五天".encode()
    assert connector.acl(resources[0])[0].subject_id == "hr"

    sink = RecordingSink()
    report = SyncEngine(connector, InMemoryStateStore(), sink).run()
    assert report.added == 1
    assert connection.queries == [
        "SELECT id,title,content,updated_at,acl FROM docs",
        "SELECT id,title,content,updated_at,acl FROM docs",
    ]


def test_database_connector_rejects_write_statements():
    from packages.connector_hub.connectors.database import DatabaseConnector

    connector = DatabaseConnector(
        {"dsn_env": "X", "query": "DELETE FROM docs"}, connection=_FakeConnection([]),
    )
    with pytest.raises(ConnectorError, match="SELECT"):
        connector.discover(SyncState())


def test_feishu_permission_mapping_and_fail_closed(monkeypatch):
    from packages.connector_hub.connectors.feishu_wiki import FeishuWikiConnector

    monkeypatch.setenv("FEISHU_APP_ID", "app")
    monkeypatch.setenv("FEISHU_APP_SECRET", "secret")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "t", "expire": 7200})
        if request.url.path.endswith("/wiki/v2/spaces/space/nodes"):
            return httpx.Response(200, json={"code": 0, "data": {
                "has_more": False,
                "items": [{"node_token": "n1", "obj_token": "doc-a", "obj_type": "docx", "title": "A"}],
            }})
        if "/drive/v1/permissions/doc-a/members" in request.url.path:
            return httpx.Response(200, json={"code": 0, "data": {
                "has_more": False,
                "items": [
                    {"member_type": "user", "member_id": "ou-1"},
                    {"member_type": "group", "member_id": "og-1"},
                    {"member_type": "user", "member_id": "ou-unmapped"},
                ],
            }})
        return httpx.Response(404, json={"code": 404})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    connector = FeishuWikiConnector(
        {
            "space_id": "space",
            "sync_permissions": True,
            "user_map": {"ou-1": "ipx-user-1"},
            "group_map": {"og-1": "engineering"},
        },
        client=client,
    )
    resource = connector.discover(SyncState()).resources[0]
    entries = connector.acl(resource)
    assert {(entry.subject_type, entry.subject_id) for entry in entries} == {
        ("user", "ipx-user-1"), ("group", "engineering"),
    }

    def failing(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "t", "expire": 7200})
        if request.url.path.endswith("/wiki/v2/spaces/space/nodes"):
            return httpx.Response(200, json={"code": 0, "data": {
                "has_more": False,
                "items": [{"node_token": "n1", "obj_token": "doc-a", "obj_type": "docx", "title": "A"}],
            }})
        return httpx.Response(403, json={"code": 403})

    failing_client = httpx.Client(transport=httpx.MockTransport(failing))
    strict = FeishuWikiConnector({"space_id": "space", "sync_permissions": True}, client=failing_client)
    entries = strict.acl(strict.discover(SyncState()).resources[0])
    assert [(entry.subject_type, entry.subject_id) for entry in entries] == [("group", "__unmapped__")]
