"""文档版本链与版本对比：差异内核、HTTP 契约、Agent 工具定位。"""
from __future__ import annotations

import uuid

import pytest

from services.agent_runtime.planner import deterministic_plan
from services.api import database, document_diff, document_versions

KNOWLEDGE_SEARCH = {
    "name": "knowledge_search",
    "description": "Search documents accessible in the authenticated tenant knowledge base",
    "input_schema": {
        "type": "object",
        "properties": {
            "knowledge_base_id": {"type": "string"},
            "query": {"type": "string", "minLength": 2},
            "limit": {"type": "integer"},
        },
        "required": ["knowledge_base_id", "query"],
    },
}
COMPARE_VERSIONS = {
    "name": "compare_versions",
    "description": "Compare two versions of the same document and summarise what changed "
                   "(added, removed, modified sections). 版本对比：主要变化、修订差异",
    "input_schema": {
        "type": "object",
        "properties": {
            "document_id": {"type": "string"},
            "filename": {"type": "string"},
            "from_version": {"type": "integer"},
            "to_version": {"type": "integer"},
        },
    },
}


def _chunk(index: int, text: str, page: int) -> dict:
    return {"chunk_index": index, "text": text, "page_start": page, "page_end": page}


def test_diff_reports_added_removed_and_modified_sections():
    before = [_chunk(0, "第一条 适用范围", 1), _chunk(1, "第二条 贴息 2.4%", 2)]
    after = [_chunk(0, "第一条 适用范围", 1), _chunk(1, "第二条 贴息 2.0%", 2),
             _chunk(2, "第三条 新增违约条款", 3)]

    result = document_diff.diff_chunks(before, after)

    assert result["counts"] == {"added": 1, "removed": 0, "changed": 1, "unchanged": 1}
    assert result["changes"]["changed"][0]["before"].startswith("第二条 贴息 2.4%")
    assert result["changes"]["added"][-1]["text"].startswith("第三条")
    assert result["changes"]["added"][-1]["page_start"] == 3


def test_identical_versions_report_no_change():
    chunks = [_chunk(0, "同一段内容", 1), _chunk(1, "另一段内容", 2)]

    result = document_diff.diff_chunks(chunks, list(chunks))

    assert result["counts"] == {"added": 0, "removed": 0, "changed": 0, "unchanged": 2}
    assert result["similarity"] == 1.0
    assert "没有检测到实质内容变化" in document_diff.render_summary(
        result, filename="policy.pdf", from_version=1, to_version=2)


def test_repeated_watermark_lines_are_ignored_not_reported_as_changes():
    watermark = "张三 8991 2026-07-01 13:39:44"
    before = [_chunk(i, f"{watermark}\n正文第 {i} 段", i + 1) for i in range(4)]
    after = [_chunk(i, f"{watermark}\n正文第 {i} 段", i + 1) for i in range(4)]
    after[2] = _chunk(2, f"{watermark}\n正文第 2 段（修订）", 3)

    result = document_diff.diff_chunks(before, after)

    assert result["ignored_noise"] == [watermark]
    assert result["counts"]["changed"] == 1
    assert result["counts"]["added"] == 0 and result["counts"]["removed"] == 0


def test_planner_prefers_the_question_tool_but_honours_version_wording():
    ordinary = deterministic_plan("差旅报销标准是什么", [COMPARE_VERSIONS, KNOWLEDGE_SEARCH])
    assert [step["tool"] for step in ordinary] == ["knowledge_search"]

    changed = deterministic_plan("这份文档的主要变化是什么", [COMPARE_VERSIONS, KNOWLEDGE_SEARCH])
    assert changed[0]["tool"] == "compare_versions"


@pytest.fixture(name="seeded_kb")
def fixture_seeded_kb():
    """一个租户、一个知识库，外加两版同名的政策文档。"""
    from conftest import register_account

    account = register_account("Version Tenant")
    tenant = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    db = database.connect(tenant)
    kb_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,description,created_by) "
        "VALUES(?,?,'Policies','',?)",
        (kb_id, tenant, user_id),
    )

    def add_document(filename: str, version: int, chunks: list[tuple[int, str, int]]) -> str:
        document_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,object_key,"
            "current_version,status,created_by,version,checksum,byte_size,chunk_count) "
            "VALUES(?,?,?,?,'application/pdf',?,?,'indexed',?,?,?,?,?)",
            (document_id, tenant, kb_id, filename, f"docs/{document_id}.pdf", version,
             user_id, version, f"{version:064d}", 1024, len(chunks)),
        )
        for index, text, page in chunks:
            db.execute(
                "INSERT INTO document_chunks(id,tenant_id,knowledge_base_id,document_id,version,"
                "chunk_index,text,page_start,page_end) VALUES(?,?,?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), tenant, kb_id, document_id, version, index, text, page, page),
            )
        return document_id

    first = add_document("supplier-policy.pdf", 1, [
        (0, "第一条 二方银票免息 4 个月", 1),
        (1, "第二条 第 5 个月按月利率 2‰", 2),
    ])
    second = add_document("supplier-policy.pdf", 2, [
        (0, "第一条 二方银票免息 4 个月", 1),
        (1, "第二条 第 5 个月按月利率 1.8‰", 2),
        (2, "第三条 中原银行不享受贴息", 3),
    ])
    db.commit()
    try:
        yield {"tenant": tenant, "db": db, "kb_id": kb_id, "first": first, "second": second,
               "account": account}
    finally:
        db.close()


def test_api_lists_the_version_chain(seeded_kb):
    from fastapi.testclient import TestClient

    from services.api.main import app

    headers = {"Authorization": f"Bearer {seeded_kb['account']['access_token']}"}
    with TestClient(app) as client:
        response = client.get(f"/api/documents/{seeded_kb['first']}/versions", headers=headers)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert [item["version"] for item in payload["versions"]] == [1, 2]
    assert payload["latest_version"] == 2
    assert [item["is_current"] for item in payload["versions"]] == [False, True]
    assert payload["versions"][1]["document_id"] == seeded_kb["second"]


def test_api_diffs_two_versions(seeded_kb):
    from fastapi.testclient import TestClient

    from services.api.main import app

    headers = {"Authorization": f"Bearer {seeded_kb['account']['access_token']}"}
    with TestClient(app) as client:
        response = client.get(
            f"/api/documents/{seeded_kb['first']}/versions/1/diff/2", headers=headers)
        same = client.get(
            f"/api/documents/{seeded_kb['first']}/versions/2/diff/2", headers=headers)
        missing = client.get(
            f"/api/documents/{seeded_kb['first']}/versions/1/diff/9", headers=headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["from"]["version"] == 1 and body["to"]["version"] == 2
    assert body["counts"] == {"added": 1, "removed": 0, "changed": 1, "unchanged": 1}
    assert "第三条" in body["changes"]["added"][0]["text"]
    assert body["answer"].startswith("《supplier-policy.pdf》v1 → v2")
    assert same.status_code == 400
    assert missing.status_code == 404


def test_api_hides_documents_of_other_tenants(seeded_kb):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    outsider = register_account("Version Outsider")
    headers = {"Authorization": f"Bearer {outsider['access_token']}"}
    with TestClient(app) as client:
        response = client.get(f"/api/documents/{seeded_kb['first']}/versions", headers=headers)

    assert response.status_code == 404


def test_tool_locates_the_document_without_an_id(seeded_kb):
    db, tenant, kb_id = seeded_kb["db"], seeded_kb["tenant"], seeded_kb["kb_id"]

    by_name = document_versions.resolve_target(db, tenant, kb_id, filename="supplier-policy.pdf")
    assert str(by_name["id"]) == seeded_kb["second"]

    # 知识库内只有这一份文件有多个版本，因此可以零参数定位。
    implicit = document_versions.resolve_target(db, tenant, kb_id)
    assert str(implicit["id"]) == seeded_kb["second"]

    payload = document_versions.tool_payload(db, tenant, str(implicit["id"]))
    assert payload["from"]["version"] == 1 and payload["to"]["version"] == 2
    assert payload["citations"] and payload["citations"][0]["version"] == 2
    assert "v1 → v2" in payload["answer"]


def _add_title_document(db, tenant: str, kb_id: str, user_id: str, filename: str, title: str) -> str:
    document_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,object_key,"
        "current_version,status,created_by,version,checksum,byte_size,chunk_count) "
        "VALUES(?,?,?,?,'text/plain',?,1,'indexed',?,1,?,128,1)",
        (document_id, tenant, kb_id, filename, f"docs/{document_id}.txt", user_id, "a" * 64),
    )
    db.execute(
        "INSERT INTO document_chunks(id,tenant_id,knowledge_base_id,document_id,version,"
        "chunk_index,text) VALUES(?,?,?,?,1,0,?)",
        (str(uuid.uuid4()), tenant, kb_id, document_id, f"{title}（2026 版）：采购金额变更。"),
    )
    db.commit()
    return document_id


def test_tool_resolves_a_unique_title_inside_the_document(seeded_kb):
    db, tenant, kb_id = seeded_kb["db"], seeded_kb["tenant"], seeded_kb["kb_id"]
    user_id = seeded_kb["account"]["user"]["id"]
    expected = _add_title_document(
        db, tenant, kb_id, user_id, "procurement-policy.txt", "采购制度",
    )

    by_title = document_versions.resolve_target(db, tenant, kb_id, filename="采购制度")
    mistaken_id = document_versions.resolve_target(db, tenant, kb_id, document_id="采购制度")

    assert str(by_title["id"]) == expected
    assert str(mistaken_id["id"]) == expected
    assert by_title["filename"] == "procurement-policy.txt"


def test_tool_rejects_ambiguous_document_titles(seeded_kb):
    db, tenant, kb_id = seeded_kb["db"], seeded_kb["tenant"], seeded_kb["kb_id"]
    user_id = seeded_kb["account"]["user"]["id"]
    _add_title_document(db, tenant, kb_id, user_id, "procurement-policy.txt", "采购制度")
    _add_title_document(db, tenant, kb_id, user_id, "purchase-guide.txt", "采购制度")

    with pytest.raises(document_versions.VersionNotFound, match="multiple files"):
        document_versions.resolve_target(db, tenant, kb_id, filename="采购制度")


def test_tool_reports_when_a_document_has_a_single_version(seeded_kb):
    db, tenant, kb_id, user_id = (seeded_kb["db"], seeded_kb["tenant"], seeded_kb["kb_id"],
                                  seeded_kb["account"]["user"]["id"])
    document_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,object_key,"
        "current_version,status,created_by,version,checksum,byte_size,chunk_count) "
        "VALUES(?,?,?,'single.pdf','application/pdf',?,1,'indexed',?,1,?,10,1)",
        (document_id, tenant, kb_id, f"docs/{document_id}.pdf", user_id, "0" * 64),
    )
    db.execute(
        "INSERT INTO document_chunks(id,tenant_id,knowledge_base_id,document_id,version,"
        "chunk_index,text) VALUES(?,?,?,?,1,0,'唯一一段')",
        (str(uuid.uuid4()), tenant, kb_id, document_id),
    )
    db.commit()

    with pytest.raises(document_versions.VersionNotFound, match="only one indexed version"):
        document_versions.tool_payload(db, tenant, document_id)
