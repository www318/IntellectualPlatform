"""交付物台账：发布、版本、下载与审计。

内容放在对象存储，元数据放在 ``artifacts``；下载一律走预签名 URL，并且每次
下载都会写一条 ``artifact_events``。版本按 ``artifact_key`` 递增，同名的交付物
（例如"季度经营分析"）自然形成一条版本线，而不是散落成一堆互不相关的文件。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid

from services.api import object_storage
from services.artifacts import magic

DOWNLOAD_TTL_SECONDS = 900


class ArtifactError(RuntimeError):
    """交付物操作失败（调用方输入问题）。"""


class ArtifactNotFound(ArtifactError):
    """交付物不存在，或不属于当前租户。"""


class ArtifactForbidden(ArtifactError):
    """当前用户无权读取该交付物。"""


class ArtifactStorageError(ArtifactError):
    """对象存储不可用。"""


def max_bytes() -> int:
    raw = os.getenv("IPX_ARTIFACT_MAX_BYTES", "").strip()
    try:
        return max(1024, int(raw)) if raw else 20 * 1024 * 1024
    except ValueError:
        return 20 * 1024 * 1024


def safe_filename(filename: str) -> str:
    name = (filename or "").replace("\\", "/").split("/")[-1].strip()
    name = re.sub(r"[^\w.\-]", "_", name)
    name = re.sub(r"_+", "_", name).strip("._")
    return (name or "artifact")[:255]


def artifact_key_for(name: str) -> str:
    """稳定、可读的分组键；纯中文名退化为内容哈希，仍然可分组。"""
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:120]
    if slug:
        return slug
    return f"art-{hashlib.sha1((name or '').encode()).hexdigest()[:12]}"


def view(row) -> dict:
    metadata = row["metadata_json"]
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except json.JSONDecodeError:
            metadata = {}
    return {
        "id": str(row["id"]),
        "artifact_key": row["artifact_key"],
        "name": row["name"],
        "filename": row["filename"],
        "media_type": row["media_type"],
        "size_bytes": int(row["size_bytes"]),
        "sha256": row["sha256"],
        "version": int(row["version"]),
        "parent_id": str(row["parent_id"]) if row["parent_id"] else None,
        "status": row["status"],
        "workspace_id": str(row["workspace_id"]) if row["workspace_id"] else None,
        "agent_id": str(row["agent_id"]) if row["agent_id"] else None,
        "run_id": str(row["run_id"]) if row["run_id"] else None,
        "created_by": str(row["created_by"]) if row["created_by"] else None,
        "created_at": row["created_at"],
        "metadata": metadata or {},
    }


def _load(db, tenant_id: str, artifact_id: str, user_id: str | None, can_read_all: bool):
    row = db.execute(
        "SELECT * FROM artifacts WHERE id=? AND tenant_id=? AND status='ready'",
        (artifact_id, tenant_id),
    ).fetchone()
    if row is None:
        raise ArtifactNotFound("artifact not found")
    if not can_read_all and str(row["created_by"] or "") != str(user_id or ""):
        raise ArtifactForbidden("artifact belongs to another user")
    return row


def _event(db, tenant_id: str, artifact_id: str, actor: str | None, event: str, detail: dict) -> None:
    db.execute(
        "INSERT INTO artifact_events(id,tenant_id,artifact_id,actor_user_id,event,detail_json) VALUES(?,?,?,?,?,?)",
        (str(uuid.uuid4()), tenant_id, artifact_id, actor, event, detail),
    )


def _next_version(db, tenant_id: str, artifact_key: str) -> int:
    row = db.execute(
        "SELECT COALESCE(MAX(version),0) AS version FROM artifacts WHERE tenant_id=? AND artifact_key=?",
        (tenant_id, artifact_key),
    ).fetchone()
    return int(row["version"] or 0) + 1


def publish(db, tenant_id: str, user_id: str | None, *, name: str, filename: str = "",
            media_type: str = "", payload: bytes, artifact_key: str = "",
            agent_id: str | None = None, workspace_id: str | None = None,
            run_id: str | None = None, parent_id: str | None = None,
            metadata: dict | None = None, can_read_all: bool = False) -> dict:
    """发布一份交付物；``parent_id`` 表示这是该交付物的新版本。"""
    title = (name or "").strip() or os.path.splitext(safe_filename(filename))[0]
    if len(title) < 1:
        raise ArtifactError("an artifact name is required")
    if len(payload) > max_bytes():
        raise ArtifactError(f"artifact exceeds the {max_bytes()} byte limit")
    parent = None
    if parent_id:
        parent = _load(db, tenant_id, parent_id, user_id, can_read_all)
    declared = magic.normalize_media_type(media_type) or magic.media_type_for_filename(filename)
    if parent is not None and not magic.normalize_media_type(media_type):
        declared = parent["media_type"]
    magic.validate(declared, payload)
    digest = hashlib.sha256(payload).hexdigest()
    artifact_key = artifact_key or (parent["artifact_key"] if parent is not None else artifact_key_for(title))
    version = _next_version(db, tenant_id, artifact_key)
    stored_name = safe_filename(filename or f"{artifact_key}-v{version}")
    object_key = f"artifacts/{tenant_id}/{artifact_key}/v{version}/{digest[:12]}-{stored_name}"
    try:
        object_storage.ensure_bucket()
        object_storage.internal_client().put_object(
            Bucket=object_storage.bucket_name(), Key=object_key, Body=payload, ContentType=declared,
        )
    except Exception as error:
        raise ArtifactStorageError(f"object storage is unavailable: {error}") from error
    artifact_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO artifacts(id,tenant_id,workspace_id,agent_id,run_id,created_by,artifact_key,name,filename,"
        "media_type,size_bytes,sha256,object_key,version,parent_id,metadata_json) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (artifact_id, tenant_id, workspace_id, agent_id, run_id, user_id, artifact_key, title[:200],
         stored_name, declared, len(payload), digest, object_key, version,
         str(parent["id"]) if parent is not None else None, metadata or {}),
    )
    _event(db, tenant_id, artifact_id, user_id, "created" if version == 1 else "version_created",
           {"version": version, "sha256": digest, "filename": stored_name})
    db.commit()
    row = db.execute("SELECT * FROM artifacts WHERE id=? AND tenant_id=?", (artifact_id, tenant_id)).fetchone()
    return view(row)


def add_version(db, tenant_id: str, user_id: str | None, artifact_id: str, *, payload: bytes,
                filename: str = "", media_type: str = "", name: str = "",
                can_read_all: bool = False, metadata: dict | None = None,
                run_id: str | None = None) -> dict:
    parent = _load(db, tenant_id, artifact_id, user_id, can_read_all)
    return publish(
        db, tenant_id, user_id,
        name=name or parent["name"],
        filename=filename or parent["filename"],
        media_type=media_type or parent["media_type"],
        payload=payload,
        artifact_key=parent["artifact_key"],
        agent_id=str(parent["agent_id"]) if parent["agent_id"] else None,
        workspace_id=str(parent["workspace_id"]) if parent["workspace_id"] else None,
        run_id=run_id or (str(parent["run_id"]) if parent["run_id"] else None),
        parent_id=str(parent["id"]),
        metadata=metadata,
        can_read_all=can_read_all,
    )


def list_artifacts(db, tenant_id: str, user_id: str | None, *, can_read_all: bool = False,
                   artifact_key: str = "", run_id: str = "", limit: int = 100) -> list[dict]:
    clauses = ["tenant_id=?", "status='ready'"]
    parameters: list = [tenant_id]
    if not can_read_all:
        clauses.append("created_by=?")
        parameters.append(user_id)
    if artifact_key:
        clauses.append("artifact_key=?")
        parameters.append(artifact_key)
    if run_id:
        clauses.append("run_id=?")
        parameters.append(run_id)
    parameters.append(max(1, min(int(limit), 500)))
    rows = db.execute(
        f"SELECT * FROM artifacts WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?",
        tuple(parameters),
    ).fetchall()
    return [view(row) for row in rows]


def detail(db, tenant_id: str, user_id: str | None, artifact_id: str, *, can_read_all: bool = False) -> dict:
    row = _load(db, tenant_id, artifact_id, user_id, can_read_all)
    events = db.execute(
        "SELECT event,actor_user_id,detail_json,created_at FROM artifact_events "
        "WHERE artifact_id=? AND tenant_id=? ORDER BY created_at DESC LIMIT 50",
        (artifact_id, tenant_id),
    ).fetchall()
    body = view(row)
    body["events"] = [
        {"event": item["event"],
         "actor_user_id": str(item["actor_user_id"]) if item["actor_user_id"] else None,
         "detail": _json_object(item["detail_json"]),
         "created_at": item["created_at"]}
        for item in events
    ]
    versions = db.execute(
        "SELECT id,version,created_at,sha256 FROM artifacts WHERE tenant_id=? AND artifact_key=? AND status='ready' "
        "ORDER BY version DESC",
        (tenant_id, row["artifact_key"]),
    ).fetchall()
    body["versions"] = [{"id": str(item["id"]), "version": int(item["version"]),
                         "sha256": item["sha256"], "created_at": item["created_at"]} for item in versions]
    return body


def _json_object(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return {}
    return value or {}


def download(db, tenant_id: str, user_id: str | None, artifact_id: str, *,
             inline: bool = False, can_read_all: bool = False) -> dict:
    row = _load(db, tenant_id, artifact_id, user_id, can_read_all)
    try:
        url = object_storage.presign_get(row["object_key"], row["filename"], expires=DOWNLOAD_TTL_SECONDS, inline=inline)
    except Exception as error:
        raise ArtifactStorageError(f"object storage is unavailable: {error}") from error
    _event(db, tenant_id, artifact_id, user_id, "downloaded",
           {"version": int(row["version"]), "inline": bool(inline)})
    db.commit()
    return {
        "artifact_id": str(row["id"]),
        "version": int(row["version"]),
        "filename": row["filename"],
        "media_type": row["media_type"],
        "sha256": row["sha256"],
        "download_url": url,
        "expires_in": DOWNLOAD_TTL_SECONDS,
    }
