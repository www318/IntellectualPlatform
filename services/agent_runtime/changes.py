"""Run-scoped change sets for human review of Agent file writes.

A run that writes files through ``local_write_file`` gets one change set. Each
path becomes one row with its created/modified state, byte count, the backup
token returned by the device runtime, and the human decision. The set is only a
review record: reverting content stays on the device that owns the file.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime


def _iso(value) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def record_local_write(db, tenant_id: str, run_id: str | None, user_id: str | None, result: dict) -> None:
    """Record one successful device write; idempotent per (run, path)."""
    if not run_id:
        return
    path = str(result.get("path") or "").strip()
    if not path:
        return
    set_id = _change_set_id(db, tenant_id, run_id, user_id)
    db.execute(
        "INSERT INTO change_set_files(id,tenant_id,change_set_id,path,created,bytes,backup) "
        "VALUES(?,?,?,?,?,?,?) ON CONFLICT (change_set_id,path) DO UPDATE SET "
        "created=EXCLUDED.created, bytes=EXCLUDED.bytes, backup=EXCLUDED.backup, "
        "decision='pending', note='', decided_at=NULL, decided_by=NULL, updated_at=CURRENT_TIMESTAMP",
        (
            str(uuid.uuid4()), tenant_id, set_id, path,
            bool(result.get("created")), int(result.get("bytes") or 0),
            str(result.get("backup") or ""),
        ),
    )
    # A new write makes the review pending again: the previously accepted
    # content is no longer what is on disk.
    db.execute(
        "UPDATE change_sets SET status='pending', decided_at=NULL, decided_by=NULL WHERE id=? AND tenant_id=?",
        (set_id, tenant_id),
    )
    db.commit()


def _change_set_id(db, tenant_id: str, run_id: str, user_id: str | None) -> str:
    row = db.execute(
        "SELECT id FROM change_sets WHERE tenant_id=? AND run_id=?", (tenant_id, run_id),
    ).fetchone()
    if row:
        return str(row["id"])
    set_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_sets(id,tenant_id,run_id,created_by) VALUES(?,?,?,?) "
        "ON CONFLICT (tenant_id,run_id) DO NOTHING",
        (set_id, tenant_id, run_id, user_id or None),
    )
    row = db.execute(
        "SELECT id FROM change_sets WHERE tenant_id=? AND run_id=?", (tenant_id, run_id),
    ).fetchone()
    return str(row["id"])


def change_set_file_run(db, tenant_id: str, file_id: str) -> str | None:
    row = db.execute(
        "SELECT s.run_id FROM change_set_files f "
        "JOIN change_sets s ON s.id=f.change_set_id AND s.tenant_id=f.tenant_id "
        "WHERE f.id=? AND f.tenant_id=?",
        (file_id, tenant_id),
    ).fetchone()
    return str(row["run_id"]) if row else None


def decide_file(db, tenant_id: str, file_id: str, user_id: str | None,
                decision: str, note: str = "") -> None:
    row = db.execute(
        "SELECT change_set_id FROM change_set_files WHERE id=? AND tenant_id=?",
        (file_id, tenant_id),
    ).fetchone()
    if not row:
        return
    set_id = str(row["change_set_id"])
    db.execute(
        "UPDATE change_set_files SET decision=?, note=?, decided_at=CURRENT_TIMESTAMP, "
        "decided_by=?, updated_at=CURRENT_TIMESTAMP WHERE id=? AND tenant_id=?",
        (decision, note.strip()[:500], user_id or None, file_id, tenant_id),
    )
    _refresh_set_status(db, tenant_id, set_id, user_id)
    db.commit()


def decide_all(db, tenant_id: str, run_id: str, user_id: str | None,
               decision: str, note: str = "") -> bool:
    """一次给出本轮全部文件的审阅结论。

    ``accepted`` 是“全部保留”，``rejected`` 是“全部撤销”。这是对整轮的覆盖式
    结论：已经单独处理过的文件也会被改写，否则“全部撤销”会漏掉之前接受的文件。
    内容还原仍由持有文件的设备端完成，这里只记录结论。
    """
    row = db.execute(
        "SELECT id FROM change_sets WHERE tenant_id=? AND run_id=?",
        (tenant_id, run_id),
    ).fetchone()
    if not row:
        return False
    set_id = str(row["id"])
    db.execute(
        "UPDATE change_set_files SET decision=?, note=?, decided_at=CURRENT_TIMESTAMP, "
        "decided_by=?, updated_at=CURRENT_TIMESTAMP WHERE change_set_id=? AND tenant_id=?",
        (decision, note.strip()[:500], user_id or None, set_id, tenant_id),
    )
    _refresh_set_status(db, tenant_id, set_id, user_id)
    db.commit()
    return True


def record_git_changes(db, tenant_id: str, run_id: str | None, user_id: str | None,
                       items) -> None:
    """Record files a device command changed.

    Commands go through the user's shell, so there is no pre-write backup. The
    row is still part of the same run-scoped change set: review can accept it,
    and rejecting it falls back to the workspace Git state on the desktop.
    Existing ``local_write_file`` rows win because they carry a real backup.
    """
    if not run_id or not isinstance(items, list) or not items:
        return
    set_id = _change_set_id(db, tenant_id, run_id, user_id)
    recorded = 0
    for item in items[:50]:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        if not path:
            continue
        created = bool(item.get("created"))
        # 同一路径之前可能由 local_write_file 记录过：保留那份备份（它代表
        # 本轮修改前的内容），但命令又动了文件，审阅结论必须回到待决。
        changed = db.execute(
            "INSERT INTO change_set_files(id,tenant_id,change_set_id,path,created,bytes,backup) "
            "VALUES(?,?,?,?,?,0,'') ON CONFLICT (change_set_id,path) DO UPDATE SET "
            "created=EXCLUDED.created, decision='pending', note='', decided_at=NULL, "
            "decided_by=NULL, updated_at=CURRENT_TIMESTAMP",
            (str(uuid.uuid4()), tenant_id, set_id, path, created),
        ).rowcount
        recorded += int(changed or 0)
    if recorded:
        db.execute(
            "UPDATE change_sets SET status='pending', decided_at=NULL, decided_by=NULL "
            "WHERE id=? AND tenant_id=?",
            (set_id, tenant_id),
        )
    db.commit()


def record_device_result(db, tenant_id: str, run_id: str | None, user_id: str | None,
                         tool_name: str, result) -> list:
    """Record one device tool result in the run-scoped change set.

    Used by both the direct execution path and the approval workflow: a tool
    that required approval still belongs to the same run and must show up in
    review. ``git_changes`` / ``workspace_changes`` are internal bookkeeping and
    are removed from the result so they never reach the model as an observation;
    the returned list is what the caller writes into ``changed_files``.
    """
    if not run_id or not isinstance(result, dict):
        return []
    if tool_name in {"local_write_file", "local_apply_patch"}:
        record_local_write(db, tenant_id, run_id, user_id, result)
        return []
    if tool_name == "local_run_command":
        changes = result.pop("git_changes", None) or result.pop("workspace_changes", None)
        if changes:
            record_git_changes(db, tenant_id, run_id, user_id, changes)
            return changes if isinstance(changes, list) else []
    return []


def _refresh_set_status(db, tenant_id: str, set_id: str, user_id: str | None) -> None:
    rows = db.execute(
        "SELECT decision FROM change_set_files WHERE change_set_id=? AND tenant_id=?",
        (set_id, tenant_id),
    ).fetchall()
    decisions = [str(row["decision"]) for row in rows]
    if not decisions or any(item == "pending" for item in decisions):
        status = "pending"
    elif all(item == "accepted" for item in decisions):
        status = "accepted"
    elif all(item == "rejected" for item in decisions):
        status = "rejected"
    else:
        status = "partial"
    db.execute(
        "UPDATE change_sets SET status=?, "
        "decided_at=CASE WHEN ?='pending' THEN NULL ELSE CURRENT_TIMESTAMP END, "
        "decided_by=CASE WHEN ?='pending' THEN NULL ELSE ?::uuid END WHERE id=? AND tenant_id=?",
        (status, status, status, user_id or None, set_id, tenant_id),
    )


def load_change_set(db, tenant_id: str, run_id: str) -> dict:
    row = db.execute(
        "SELECT id,run_id,status,created_at,decided_at FROM change_sets WHERE tenant_id=? AND run_id=?",
        (tenant_id, run_id),
    ).fetchone()
    if not row:
        return {"run_id": run_id, "status": "none", "files": []}
    files = db.execute(
        "SELECT id,path,created,bytes,backup,decision,note,decided_at,created_at "
        "FROM change_set_files WHERE tenant_id=? AND change_set_id=? ORDER BY created_at, path",
        (tenant_id, str(row["id"])),
    ).fetchall()
    # undo_basis 只随步骤生命周期存在，按路径从 agent_run_steps.changed_files
    # 合并给前端；不单独建表，避免为展示字段增加一张生命周期表。
    undo_bases: dict[str, str] = {}
    step_rows = db.execute(
        "SELECT changed_files FROM agent_run_steps WHERE tenant_id=? AND run_id=? "
        "AND changed_files IS NOT NULL",
        (tenant_id, run_id),
    ).fetchall()
    for step_row in step_rows:
        raw = step_row["changed_files"]
        items = raw if isinstance(raw, list) else json.loads(raw or "[]")
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and item.get("path"):
                undo_bases[str(item["path"])] = str(item.get("undo_basis") or "none")
    return {
        "id": str(row["id"]),
        "run_id": run_id,
        "status": row["status"],
        "created_at": _iso(row["created_at"]),
        "decided_at": _iso(row["decided_at"]),
        "files": [
            {
                "id": str(item["id"]),
                "path": item["path"],
                "created": bool(item["created"]),
                "bytes": int(item["bytes"] or 0),
                "backup": item["backup"] or "",
                "undo_basis": undo_bases.get(str(item["path"]))
                or ("backup" if item["backup"] else "none"),
                "decision": item["decision"],
                "note": item["note"] or "",
                "decided_at": _iso(item["decided_at"]),
            }
            for item in files
        ],
    }
