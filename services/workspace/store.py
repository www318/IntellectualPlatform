"""Agent 工作区：按租户 + 工作区隔离的本地目录。

工作区不是知识库。它是 Agent 执行任务时的文件区：草稿、中间结果、待发布的
成果都放这里，因此写入必须受三个约束——路径不能越界、用量有配额、目录会过期。
文件内容不进 PostgreSQL，元数据进 ``agent_workspaces``，这样 RLS 依然生效。
"""
from __future__ import annotations

import os
import shutil
import tarfile
import uuid as uuid_module
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath

DEFAULT_ROOT = "/tmp/ipx-workspaces"
SNAPSHOT_DIRNAME = "_snapshots"


class WorkspaceError(RuntimeError):
    """工作区操作被拒绝：路径越界、配额超出或工作区不可用。"""


class WorkspaceNotFound(WorkspaceError):
    """工作区不存在，或不属于当前租户。"""


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def workspace_root() -> Path:
    return Path(os.getenv("IPX_WORKSPACE_ROOT", "") or DEFAULT_ROOT).expanduser().resolve()


def max_files() -> int:
    return _env_int("IPX_WORKSPACE_MAX_FILES", 200)


def max_bytes() -> int:
    return _env_int("IPX_WORKSPACE_MAX_BYTES", 64 * 1024 * 1024)


def max_file_bytes() -> int:
    return _env_int("IPX_WORKSPACE_MAX_FILE_BYTES", 8 * 1024 * 1024)


def ttl_hours() -> int:
    """0 表示永不过期；默认一周，避免临时文件无限增长。"""
    return _env_int("IPX_WORKSPACE_TTL_HOURS", 168, minimum=0)


def safe_relative(relative: str | None) -> str:
    """把用户给的路径规范成工作区内的相对路径。

    绝对路径、``..``、反斜杠与控制字符一律拒绝——不做"尽力清洗"，因为静默
    改写路径会让调用方以为写到了另一个位置。
    """
    raw = (relative or "").strip()
    if "\x00" in raw:
        raise WorkspaceError("path contains a NUL byte")
    raw = raw.replace("\\", "/")
    if raw.startswith("/"):
        raise WorkspaceError("path must be relative to the workspace root")
    parts = []
    for part in PurePosixPath(raw).parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise WorkspaceError("path must not traverse outside the workspace")
        parts.append(part)
    normalized = "/".join(parts)
    if len(normalized) > 240:
        raise WorkspaceError("path is longer than 240 characters")
    return normalized


def workspace_dir(tenant_id: str, workspace_id: str) -> Path:
    return workspace_root() / str(tenant_id) / str(workspace_id)


def _resolve(root: Path, relative: str) -> Path:
    """在 root 内解析相对路径；符号链接指向外部同样视为越界。"""
    base = root.resolve()
    candidate = (base / relative).resolve() if relative else base
    if candidate != base and base not in candidate.parents:
        raise WorkspaceError("path escapes the workspace root")
    return candidate


def _usage(root: Path) -> dict[str, int]:
    files = 0
    total = 0
    if not root.exists():
        return {"files": 0, "bytes": 0}
    for dirpath, _, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            path = Path(dirpath) / name
            try:
                if path.is_symlink():
                    continue
                files += 1
                total += path.stat().st_size
            except OSError:
                continue
    return {"files": files, "bytes": total}


def view(row) -> dict:
    return {
        "id": str(row["id"]),
        "tenant_id": str(row["tenant_id"]),
        "agent_id": str(row["agent_id"]) if row["agent_id"] else None,
        "owner_user_id": str(row["owner_user_id"]) if row["owner_user_id"] else None,
        "name": row["name"],
        "status": row["status"],
        "file_count": int(row["file_count"] or 0),
        "byte_count": int(row["byte_count"] or 0),
        "quota_files": int(row["quota_files"] or 0),
        "quota_bytes": int(row["quota_bytes"] or 0),
        "run_id": str(row["run_id"]) if row["run_id"] else None,
        "expires_at": row["expires_at"],
        "last_activity_at": row["last_activity_at"],
        "created_at": row["created_at"],
    }


def ensure_workspace(db, tenant_id: str, user_id: str | None, agent_id: str | None,
                     *, name: str = "workspace", run_id: str | None = None):
    """取出（或创建）该 Agent 在该用户下的工作区，并确保目录存在。

    ``agent_id`` / ``user_id`` 可为空，用于管理端或不带 Agent 的调用；此时
    唯一约束不生效，可能出现多条记录，所以查询时按创建时间取最新的一条。
    """
    row = db.execute(
        "SELECT * FROM agent_workspaces WHERE tenant_id=? AND agent_id IS NOT DISTINCT FROM ?::uuid "
        "AND owner_user_id IS NOT DISTINCT FROM ?::uuid AND status='active' "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_id, agent_id, user_id),
    ).fetchone()
    if row is None:
        workspace_id = str(uuid_module.uuid4())
        expires = (
            datetime.now(UTC) + timedelta(hours=ttl_hours()) if ttl_hours() > 0 else None
        )
        db.execute(
            "INSERT INTO agent_workspaces(id,tenant_id,owner_user_id,agent_id,name,run_id,expires_at,quota_files,quota_bytes) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (workspace_id, tenant_id, user_id, agent_id, name[:120], run_id, expires,
             max_files(), max_bytes()),
        )
        db.commit()
        row = db.execute("SELECT * FROM agent_workspaces WHERE id=? AND tenant_id=?", (workspace_id, tenant_id)).fetchone()
    elif run_id and str(row["run_id"] or "") != str(run_id):
        db.execute("UPDATE agent_workspaces SET run_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=? AND tenant_id=?",
                   (run_id, row["id"], tenant_id))
        db.commit()
        row = db.execute("SELECT * FROM agent_workspaces WHERE id=? AND tenant_id=?", (row["id"], tenant_id)).fetchone()
    root = workspace_dir(tenant_id, row["id"])
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise WorkspaceError(f"workspace directory is not writable: {error}") from error
    return row


def touch(db, row) -> None:
    expires = datetime.now(UTC) + timedelta(hours=ttl_hours()) if ttl_hours() > 0 else None
    db.execute(
        "UPDATE agent_workspaces SET last_activity_at=now(), expires_at=?, updated_at=now() WHERE id=? AND tenant_id=?",
        (expires, row["id"], row["tenant_id"]),
    )


def refresh(db, row) -> dict[str, int]:
    usage = _usage(workspace_dir(row["tenant_id"], row["id"]))
    db.execute(
        "UPDATE agent_workspaces SET file_count=?, byte_count=?, last_activity_at=now(), updated_at=now() "
        "WHERE id=? AND tenant_id=?",
        (usage["files"], usage["bytes"], row["id"], row["tenant_id"]),
    )
    db.commit()
    return usage


def write_file(db, row, relative: str, content: bytes, *, append: bool = False) -> dict:
    if row["status"] != "active":
        raise WorkspaceError("workspace is not active")
    path = safe_relative(relative)
    if not path:
        raise WorkspaceError("a file path is required")
    root = workspace_dir(row["tenant_id"], row["id"])
    target = _resolve(root, path)
    if target == root.resolve():
        raise WorkspaceError("a file path is required")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise WorkspaceError(f"cannot create directory: {error}") from error
    # mkdir 之后重新校验：目录本身可能是刚被替换掉的符号链接。
    _resolve(root, str(target.parent.relative_to(root.resolve())))
    existing = target.stat().st_size if target.is_file() else 0
    payload = content
    if append and target.is_file():
        payload = target.read_bytes() + content
    if len(payload) > max_file_bytes():
        raise WorkspaceError(f"file exceeds the {max_file_bytes()} byte limit")
    usage = _usage(root)
    files_after = usage["files"] + (0 if target.is_file() else 1)
    bytes_after = usage["bytes"] - existing + len(payload)
    if files_after > min(int(row["quota_files"] or max_files()), max_files()):
        raise WorkspaceError("workspace file quota is exhausted")
    if bytes_after > min(int(row["quota_bytes"] or max_bytes()), max_bytes()):
        raise WorkspaceError("workspace byte quota is exhausted")
    try:
        target.write_bytes(payload)
    except OSError as error:
        raise WorkspaceError(f"cannot write file: {error}") from error
    touch(db, row)
    usage = refresh(db, row)
    return {"path": path, "bytes": len(payload), "files": usage["files"], "workspace_bytes": usage["bytes"]}


def read_file(db, row, relative: str, *, max_bytes: int | None = None) -> dict:
    path = safe_relative(relative)
    if not path:
        raise WorkspaceError("a file path is required")
    target = _resolve(workspace_dir(row["tenant_id"], row["id"]), path)
    if not target.is_file():
        raise WorkspaceNotFound(f"file {path} does not exist in this workspace")
    limit = max(1, min(int(max_bytes or 65536), max_file_bytes()))
    payload = target.read_bytes()
    truncated = len(payload) > limit
    payload = payload[:limit]
    try:
        text = payload.decode("utf-8")
        result = {"path": path, "encoding": "utf8", "content": text, "truncated": truncated}
    except UnicodeDecodeError:
        import base64

        result = {"path": path, "encoding": "base64", "content": base64.b64encode(payload).decode("ascii"),
                  "truncated": truncated}
    result["bytes"] = target.stat().st_size
    touch(db, row)
    db.commit()
    return result


def list_files(db, row, relative: str = "") -> dict:
    path = safe_relative(relative)
    root = workspace_dir(row["tenant_id"], row["id"])
    base = _resolve(root, path)
    if not base.is_dir():
        raise WorkspaceNotFound(f"directory {path or '/'} does not exist in this workspace")
    entries = []
    for child in sorted(base.iterdir(), key=lambda item: (item.is_file(), item.name)):
        try:
            resolved = child.resolve()
            if resolved != root.resolve() and root.resolve() not in resolved.parents:
                continue
            stat = child.stat()
        except OSError:
            continue
        entries.append({
            "path": str(child.relative_to(root)),
            "type": "file" if child.is_file() else "dir",
            "bytes": stat.st_size if child.is_file() else 0,
            "modified_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
        })
    usage = refresh(db, row)
    return {"path": path, "entries": entries, "files": usage["files"], "bytes": usage["bytes"],
            "quota_files": int(row["quota_files"] or max_files()),
            "quota_bytes": int(row["quota_bytes"] or max_bytes())}


def archive(db, row) -> dict:
    """把工作区标记为删除并清掉目录；元数据保留一段时间用于审计。"""
    root = workspace_dir(row["tenant_id"], row["id"])
    shutil.rmtree(root, ignore_errors=True)
    db.execute(
        "UPDATE agent_workspaces SET status='deleted', file_count=0, byte_count=0, updated_at=now() "
        "WHERE id=? AND tenant_id=?",
        (row["id"], row["tenant_id"]),
    )
    db.commit()
    return {"workspace_id": str(row["id"]), "status": "deleted"}


def gc_expired(db, *, now: datetime | None = None, limit: int = 200) -> dict:
    """回收过期工作区。返回实际删除的目录，便于运维核对。"""
    current = now or datetime.now(UTC)
    rows = db.execute(
        "SELECT * FROM agent_workspaces WHERE status='active' AND expires_at IS NOT NULL AND expires_at<? "
        "ORDER BY expires_at LIMIT ?",
        (current, max(1, limit)),
    ).fetchall()
    removed = []
    for row in rows:
        archive(db, row)
        removed.append({"workspace_id": str(row["id"]), "tenant_id": str(row["tenant_id"]),
                        "expired_at": row["expires_at"]})
    return {"deleted": len(removed), "workspaces": removed}


def snapshot(db, row, *, upload: bool = False) -> dict:
    """把工作区打包成 tar.gz；``upload`` 为真时再写到对象存储。"""
    root = workspace_dir(row["tenant_id"], row["id"])
    if not root.is_dir():
        raise WorkspaceNotFound("workspace directory is missing")
    target_dir = workspace_root() / SNAPSHOT_DIRNAME / str(row["tenant_id"])
    target_dir.mkdir(parents=True, exist_ok=True)
    archive_path = target_dir / f"{row['id']}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        for entry in sorted(root.rglob("*")):
            if entry.is_file() and not entry.is_symlink():
                tar.add(entry, arcname=str(entry.relative_to(root)))
    object_key = None
    if upload:
        from services.api import object_storage

        object_key = f"workspaces/{row['tenant_id']}/{row['id']}/snapshot.tar.gz"
        try:
            object_storage.ensure_bucket()
            object_storage.internal_client().put_object(
                Bucket=object_storage.bucket_name(), Key=object_key,
                Body=archive_path.read_bytes(), ContentType="application/gzip",
            )
        except Exception as error:
            raise WorkspaceError(f"object storage is unavailable: {error}") from error
    db.execute(
        "UPDATE agent_workspaces SET snapshot_key=?, updated_at=now() WHERE id=? AND tenant_id=?",
        (object_key, row["id"], row["tenant_id"]),
    )
    db.commit()
    return {"workspace_id": str(row["id"]), "snapshot": archive_path.name,
            "bytes": archive_path.stat().st_size, "object_key": object_key}


def restore(db, row) -> dict:
    """从快照恢复工作区；解包后校验每个成员都没有越界。"""
    archive_path = workspace_root() / SNAPSHOT_DIRNAME / str(row["tenant_id"]) / f"{row['id']}.tar.gz"
    if not archive_path.is_file():
        raise WorkspaceNotFound("no snapshot exists for this workspace")
    root = workspace_dir(row["tenant_id"], row["id"])
    staging = root.with_name(f"{root.name}.restoring")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(archive_path, "r:gz") as tar:
            members = tar.getmembers()
            for member in members:
                relative = PurePosixPath(member.name)
                if relative.is_absolute() or ".." in relative.parts:
                    raise WorkspaceError("snapshot contains an unsafe path")
            tar.extractall(staging, filter="data")
        shutil.rmtree(root, ignore_errors=True)
        staging.rename(root)
    except WorkspaceError:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    except (OSError, tarfile.TarError) as error:
        shutil.rmtree(staging, ignore_errors=True)
        raise WorkspaceError(f"snapshot restore failed: {error}") from error
    usage = refresh(db, row)
    return {"workspace_id": str(row["id"]), "restored": True, "files": usage["files"], "bytes": usage["bytes"]}
