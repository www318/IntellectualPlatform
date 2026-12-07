"""交付物：版本递增、内容校验（magic bytes）、下载审计与租户隔离。"""
from __future__ import annotations

import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from conftest import register_account
from services.api.main import app

PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n"


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _fake_storage(monkeypatch) -> dict:
    """把对象存储替换成内存字典：测试关心的是校验与台账，不是 S3 本身。"""
    from services.api import object_storage

    stored: dict[str, tuple[bytes, str]] = {}

    class Storage:
        def put_object(self, Bucket, Key, Body, ContentType):  # noqa: N803 - boto3 参数名
            stored[Key] = (Body, ContentType)

        def get_object(self, Bucket, Key):  # noqa: N803 - BRT-12 artifact_read 需要读回
            body, _ = stored[Key]
            return {"Body": io.BytesIO(body)}

    monkeypatch.setattr(object_storage, "ensure_bucket", lambda: None)
    monkeypatch.setattr(object_storage, "bucket_name", lambda: "test-bucket")
    monkeypatch.setattr(object_storage, "internal_client", lambda: Storage())
    monkeypatch.setattr(
        object_storage, "presign_get",
        lambda key, filename, expires=900, inline=False: f"https://storage.test/{key}?inline={inline}",
    )
    return stored


def _docx_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        package.writestr("[Content_Types].xml", "<Types/>")
        package.writestr("word/document.xml", "<w:document/>")
    return buffer.getvalue()


def _publish(client: TestClient, account: dict, payload: bytes, filename: str = "report.pdf",
             media_type: str = "application/pdf", name: str = "季度经营分析"):
    return client.post("/api/artifacts", files={"file": (filename, payload, media_type)},
                       data={"name": name}, headers=_headers(account))


def test_publish_list_and_download(monkeypatch):
    stored = _fake_storage(monkeypatch)
    account = register_account("Artifact Tenant")
    with TestClient(app) as client:
        created = _publish(client, account, PDF)
        assert created.status_code == 201, created.text
        artifact = created.json()
        assert artifact["version"] == 1
        assert artifact["media_type"] == "application/pdf"
        assert artifact["size_bytes"] == len(PDF)
        assert len(artifact["sha256"]) == 64
        assert len(stored) == 1

        listed = client.get("/api/artifacts", headers=_headers(account))
        assert [item["id"] for item in listed.json()] == [artifact["id"]]

        download = client.get(f"/api/artifacts/{artifact['id']}/download", headers=_headers(account))
        assert download.status_code == 200
        assert download.json()["download_url"].startswith("https://storage.test/")

        detail = client.get(f"/api/artifacts/{artifact['id']}", headers=_headers(account)).json()
        assert detail["events"][0]["event"] == "downloaded"
        assert detail["versions"][0]["version"] == 1


def test_new_version_keeps_the_version_line(monkeypatch):
    _fake_storage(monkeypatch)
    account = register_account("Artifact Tenant")
    with TestClient(app) as client:
        first = _publish(client, account, PDF).json()
        second = client.post(f"/api/artifacts/{first['id']}/versions",
                             files={"file": ("report.pdf", PDF + b"% update\n", "application/pdf")},
                             headers=_headers(account))
        assert second.status_code == 201, second.text
        body = second.json()
        assert body["version"] == 2
        assert body["parent_id"] == first["id"]
        assert body["artifact_key"] == first["artifact_key"]

        detail = client.get(f"/api/artifacts/{first['id']}", headers=_headers(account)).json()
        assert [item["version"] for item in detail["versions"]] == [2, 1]


@pytest.mark.parametrize("payload,media_type,filename", [
    (b"not really a pdf", "application/pdf", "fake.pdf"),
    (b"<html>hello</html>", "application/pdf", "page.pdf"),
    # BRT-08 起 image/png 受支持，拒绝语义改为「伪装」：可执行文件冒充 PNG。
    (b"MZ\x90\x00 executable", "image/png", "shot.png"),
    (b"plain text", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "doc.docx"),
])
def test_magic_bytes_reject_mismatched_content(monkeypatch, payload, media_type, filename):
    _fake_storage(monkeypatch)
    account = register_account("Artifact Tenant")
    with TestClient(app) as client:
        response = _publish(client, account, payload, filename=filename, media_type=media_type)
        assert response.status_code == 415
        assert client.get("/api/artifacts", headers=_headers(account)).json() == []


def test_ooxml_packages_are_accepted(monkeypatch):
    stored = _fake_storage(monkeypatch)
    account = register_account("Artifact Tenant")
    with TestClient(app) as client:
        response = _publish(
            client, account, _docx_bytes(), filename="方案.docx",
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            name="实施方案",
        )
        assert response.status_code == 201, response.text
        assert len(stored) == 1


def test_cross_tenant_artifacts_are_invisible(monkeypatch):
    _fake_storage(monkeypatch)
    owner = register_account("Owner Tenant")
    intruder = register_account("Intruder Tenant")
    with TestClient(app) as client:
        artifact = _publish(client, owner, PDF).json()
        assert client.get(f"/api/artifacts/{artifact['id']}", headers=_headers(intruder)).status_code == 404
        assert client.get(f"/api/artifacts/{artifact['id']}/download", headers=_headers(intruder)).status_code == 404
        assert client.get("/api/artifacts", headers=_headers(intruder)).json() == []


def test_storage_failure_is_reported_not_swallowed(monkeypatch):
    _fake_storage(monkeypatch)
    from services.api import object_storage

    def unavailable():
        raise RuntimeError("connection refused")

    monkeypatch.setattr(object_storage, "internal_client", unavailable)
    account = register_account("Artifact Tenant")
    with TestClient(app) as client:
        response = _publish(client, account, PDF)
        assert response.status_code == 503
        assert client.get("/api/artifacts", headers=_headers(account)).json() == []


def test_magic_accepts_well_formed_images():
    # BRT-08：浏览器证据截图（PNG/JPEG）必须通过文件头校验。
    from services.artifacts import magic

    magic.validate(magic.PNG, b"\x89PNG\r\n\x1a\n" + b"ihdr-payload")
    magic.validate(magic.JPEG, b"\xff\xd8\xff" + b"jpeg-body" + b"\xff\xd9")


def test_magic_rejects_spoofed_or_truncated_images():
    from services.artifacts import magic

    with pytest.raises(magic.ArtifactRejected):
        magic.validate(magic.PNG, b"MZ\x90\x00 executable disguised")
    with pytest.raises(magic.ArtifactRejected):
        magic.validate(magic.JPEG, b"\xff\xd8\xff truncated without marker")
    with pytest.raises(magic.ArtifactRejected):
        magic.validate(magic.PNG, b"")


def test_agent_artifact_tools_list_read_and_image_metadata(monkeypatch):
    # BRT-12：Browser QA 的证据读取面。列表、JSON 正文与图片元数据三种行为。
    _fake_storage(monkeypatch)
    account = register_account("Artifact Tenant")
    tenant = account["user"]["tenant_id"]
    user = account["user"]["id"]
    evidence = b'{"kind":"browser-task-evidence","network":[{"method":"GET","url":"https://a.test/x","status":200}]}'
    with TestClient(app) as client:
        created = _publish(client, account, evidence, filename="report.json",
                           media_type="application/json", name="browser evidence")
        assert created.status_code == 201, created.text
        report_id = created.json()["id"]
        shot = _publish(client, account, b"\x89PNG\r\n\x1a\n" + b"ihdr-bytes",
                        filename="screenshot.png", media_type="image/png", name="browser shot")
        assert shot.status_code == 201, shot.text
        shot_id = shot.json()["id"]

    from services.api import database
    from services.artifacts import tools as artifact_tools

    db = database.connect(tenant)
    try:
        listing = artifact_tools.run_tool(
            "artifact_list", {"limit": 10}, db=db, tenant_id=tenant, user_id=user,
        )
        ids = {item["id"] for item in listing["artifacts"]}
        assert {report_id, shot_id} <= ids

        doc = artifact_tools.run_tool(
            "artifact_read", {"artifact_id": report_id}, db=db, tenant_id=tenant, user_id=user,
        )
        assert doc["media_type"] == "application/json"
        assert "browser-task-evidence" in doc["content"]
        assert doc["truncated"] is False

        image = artifact_tools.run_tool(
            "artifact_read", {"artifact_id": shot_id}, db=db, tenant_id=tenant, user_id=user,
        )
        assert image["content"] is None
        assert image["media_type"] == "image/png"
    finally:
        db.close()
