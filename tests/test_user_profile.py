"""Profile changes stay in the unified user record and private object storage."""
from __future__ import annotations

import io
import uuid

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image
from starlette.datastructures import Headers

from services.api import database
from services.api.routers import auth as auth_routes
from services.api.routers.models import ProfileUpdateRequest


def _users():
    tenant_id, other_tenant = str(uuid.uuid4()), str(uuid.uuid4())
    user_id, other_user = str(uuid.uuid4()), str(uuid.uuid4())
    root = database.connect()
    for tenant in (tenant_id, other_tenant):
        root.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant, tenant, tenant))
    root.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,'First','x')",
        (user_id, tenant_id, f"{user_id}@example.test"),
    )
    root.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,'Other','x')",
        (other_user, other_tenant, f"{other_user}@example.test"),
    )
    root.commit()
    root.close()
    return database.connect(tenant_id), {"tenant": tenant_id, "sub": user_id}, other_user


def test_profile_updates_only_current_tenant_user():
    db, actor, other_user = _users()
    try:
        updated = auth_routes.update_profile(ProfileUpdateRequest(display_name="  New Name  ", bio="RAG engineer"), actor, db)
        assert updated["display_name"] == "New Name"
        assert updated["bio"] == "RAG engineer"
        assert updated["avatar_url"] is None
        assert "avatar_key" not in updated
        assert db.execute("SELECT display_name FROM users WHERE id=?", (other_user,)).fetchone()["display_name"] == "Other"
        with pytest.raises(ValueError):
            ProfileUpdateRequest(display_name="  ")
    finally:
        db.close()


@pytest.mark.asyncio
async def test_avatar_upload_rejects_invalid_data_and_replaces_object(monkeypatch):
    db, actor, _ = _users()
    stored: list[tuple[str, bytes, str]] = []
    deleted: list[str] = []

    class Storage:
        def put_object(self, *, Bucket, Key, Body, ContentType):
            stored.append((Key, Body, ContentType))

    monkeypatch.setattr(auth_routes.object_storage, "ensure_bucket", lambda: None)
    monkeypatch.setattr(auth_routes.object_storage, "internal_client", lambda: Storage())
    monkeypatch.setattr(auth_routes.object_storage, "delete_object", deleted.append)
    monkeypatch.setattr(auth_routes.object_storage, "presign_get", lambda *args, **kwargs: "https://example.test/avatar")

    async def upload(data: bytes, media_type: str):
        file = UploadFile(file=io.BytesIO(data), filename="avatar", headers=Headers({"content-type": media_type}))
        return await auth_routes.upload_avatar(file, actor, db)

    def png(color: str) -> bytes:
        output = io.BytesIO()
        Image.new("RGB", (24, 24), color).save(output, format="PNG")
        return output.getvalue()

    try:
        with pytest.raises(HTTPException) as invalid:
            await upload(b"<svg onload=alert(1)>", "image/png")
        assert invalid.value.status_code == 415
        with pytest.raises(HTTPException) as oversized:
            await upload(b"\x89PNG\r\n\x1a\n" + b"x" * (2 * 1024 * 1024), "image/png")
        assert oversized.value.status_code == 413

        first = await upload(png("red"), "image/png")
        assert first["avatar_url"] == "https://example.test/avatar"
        assert stored[0][0].startswith(f"{actor['tenant']}/avatars/{actor['sub']}/")
        assert stored[0][2] == "image/webp"
        assert stored[0][1].startswith(b"RIFF")
        await upload(png("blue"), "image/png")
        assert deleted == [stored[0][0]]
        removed = auth_routes.delete_avatar(actor, db)
        assert removed["avatar_url"] is None
        assert deleted[-1] == stored[-1][0]
    finally:
        db.close()
