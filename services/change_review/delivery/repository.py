"""交付授权持久化：全部 SQL 集中在此。"""
from __future__ import annotations

import json
import uuid
from datetime import UTC
from typing import Any


def stamp(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def authorization_row(row) -> dict[str, Any]:
    raw = row["waived_blockers"]
    if isinstance(raw, str):
        try:
            waived = json.loads(raw)
        except json.JSONDecodeError:
            waived = []
    else:
        waived = raw or []
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "digestId": str(row["digest_id"]),
        "decisionRunId": str(row["decision_run_id"]) if row["decision_run_id"] else None,
        "action": row["action"],
        "gateFingerprint": row["gate_fingerprint"],
        "waivedBlockers": [str(item) for item in waived],
        "reason": row["reason"] or "",
        "actorUserId": str(row["actor_user_id"]),
        "requestId": row["request_id"],
        "requestHash": row["request_hash"],
        "createdAt": stamp(row["created_at"]),
    }


def find_by_hash(db, tenant_id: str, request_hash: str):
    return db.execute(
        "SELECT * FROM change_review_delivery_authorizations "
        "WHERE tenant_id=? AND request_hash=?",
        (tenant_id, request_hash),
    ).fetchone()


def insert_authorization(
    db,
    *,
    tenant_id: str,
    session_id: str,
    digest_id: str,
    decision_run_id: str | None,
    action: str,
    gate_fingerprint: str,
    gate_snapshot: dict[str, Any],
    waived_blockers: list[str],
    reason: str,
    actor_user_id: str,
    request_id: str | None,
    request_hash: str,
):
    return db.execute(
        "INSERT INTO change_review_delivery_authorizations("
        "id,tenant_id,session_id,digest_id,decision_run_id,action,gate_fingerprint,"
        "gate_snapshot,waived_blockers,reason,actor_user_id,request_id,request_hash"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *",
        (
            str(uuid.uuid4()),
            tenant_id,
            session_id,
            digest_id,
            decision_run_id,
            action,
            gate_fingerprint,
            json.dumps(gate_snapshot, ensure_ascii=False),
            json.dumps(waived_blockers, ensure_ascii=False),
            reason[:2000],
            actor_user_id,
            (request_id or "")[:128] or None,
            request_hash,
        ),
    ).fetchone()


def latest_authorization(db, tenant_id: str, session_id: str):
    return db.execute(
        "SELECT * FROM change_review_delivery_authorizations "
        "WHERE tenant_id=? AND session_id=? ORDER BY created_at DESC, id DESC LIMIT 1",
        (tenant_id, session_id),
    ).fetchone()


def list_authorizations(
    db, tenant_id: str, session_id: str, limit: int = 50
) -> list[dict[str, Any]]:
    """最新授权在前；LIMIT 截断时保留最近的记录，而不是最旧的。"""
    rows = db.execute(
        "SELECT * FROM change_review_delivery_authorizations "
        "WHERE tenant_id=? AND session_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
        (tenant_id, session_id, max(1, min(200, limit))),
    ).fetchall()
    return [authorization_row(row) for row in rows]


# --------------------------------------------------------------------------- #
# E2E-05c：受控 Apply 记录
# --------------------------------------------------------------------------- #


def apply_row(row) -> dict[str, Any]:
    raw = row["plan_snapshot"]
    if isinstance(raw, str):
        try:
            snapshot = json.loads(raw)
        except json.JSONDecodeError:
            snapshot = {}
    else:
        snapshot = raw or {}
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "digestId": str(row["digest_id"]),
        "authorizationId": str(row["authorization_id"]),
        "gateFingerprint": row["gate_fingerprint"],
        "worktreeId": str(row["worktree_id"]),
        "deviceId": str(row["device_id"]),
        "planHash": row["plan_hash"],
        "status": row["status"],
        "fileCount": int(row["file_count"] or 0),
        "appliedCount": int(row["applied_count"] or 0),
        "alreadyAppliedCount": int(row["already_applied_count"] or 0),
        "failedCount": int(row["failed_count"] or 0),
        "error": row["error"] or "",
        "actorUserId": str(row["actor_user_id"]),
        "requestId": row["request_id"],
        "requestHash": row["request_hash"],
        "createdAt": stamp(row["created_at"]),
        "completedAt": stamp(row["completed_at"]),
        "plan": snapshot,
    }


def apply_file_row(row) -> dict[str, Any]:
    return {
        "path": row["path"],
        "changeKind": row["change_kind"],
        "status": row["status"],
        "beforeSha256": row["before_sha256"] or "",
        "afterSha256": row["after_sha256"] or "",
        "backup": row["backup"] or "",
        "error": row["error"] or "",
    }


def find_apply_by_hash(db, tenant_id: str, request_hash: str):
    return db.execute(
        "SELECT * FROM change_review_delivery_applies "
        "WHERE tenant_id=? AND request_hash=?",
        (tenant_id, request_hash),
    ).fetchone()


def get_apply(db, tenant_id: str, session_id: str, apply_id: str):
    return db.execute(
        "SELECT * FROM change_review_delivery_applies "
        "WHERE tenant_id=? AND session_id=? AND id=?",
        (tenant_id, session_id, apply_id),
    ).fetchone()


def insert_apply(
    db,
    *,
    tenant_id: str,
    session_id: str,
    digest_id: str,
    authorization_id: str,
    gate_fingerprint: str,
    worktree_id: str,
    device_id: str,
    plan_hash: str,
    plan_snapshot: dict[str, Any],
    file_count: int,
    actor_user_id: str,
    request_id: str | None,
    request_hash: str,
):
    return db.execute(
        "INSERT INTO change_review_delivery_applies("
        "id,tenant_id,session_id,digest_id,authorization_id,gate_fingerprint,"
        "worktree_id,device_id,plan_hash,plan_snapshot,status,file_count,"
        "actor_user_id,request_id,request_hash,applied_count,already_applied_count,"
        "failed_count,error"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,'applying',?,?,?,?,0,0,0,'') RETURNING *",
        (
            str(uuid.uuid4()),
            tenant_id,
            session_id,
            digest_id,
            authorization_id,
            gate_fingerprint,
            worktree_id,
            device_id,
            plan_hash,
            json.dumps(plan_snapshot, ensure_ascii=False),
            file_count,
            actor_user_id,
            (request_id or "")[:128] or None,
            request_hash,
        ),
    ).fetchone()


def insert_apply_file(
    db,
    *,
    tenant_id: str,
    apply_id: str,
    path: str,
    change_kind: str,
    status: str,
    before_sha256: str = "",
    after_sha256: str = "",
    backup: str = "",
    error: str = "",
) -> None:
    db.execute(
        "INSERT INTO change_review_delivery_apply_files("
        "id,tenant_id,apply_id,path,change_kind,status,before_sha256,after_sha256,"
        "backup,error) VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (tenant_id,apply_id,path) DO NOTHING",
        (
            str(uuid.uuid4()),
            tenant_id,
            apply_id,
            path[:4096],
            change_kind,
            status,
            before_sha256,
            after_sha256,
            backup[:500],
            error,
        ),
    )


def update_apply_status(
    db,
    *,
    tenant_id: str,
    apply_id: str,
    status: str,
    applied: int,
    already_applied: int,
    failed: int,
    error: str = "",
) -> None:
    db.execute(
        "UPDATE change_review_delivery_applies SET status=?,applied_count=?,"
        "already_applied_count=?,failed_count=?,error=?,completed_at=now() "
        "WHERE tenant_id=? AND id=? AND status='applying'",
        (status, applied, already_applied, failed, error[:4000], tenant_id, apply_id),
    )


def apply_files(db, tenant_id: str, apply_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT path,change_kind,status,before_sha256,after_sha256,backup,error "
        "FROM change_review_delivery_apply_files "
        "WHERE tenant_id=? AND apply_id=? ORDER BY path",
        (tenant_id, apply_id),
    ).fetchall()
    return [apply_file_row(row) for row in rows]


def list_applies(
    db, tenant_id: str, session_id: str, limit: int = 20
) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM change_review_delivery_applies "
        "WHERE tenant_id=? AND session_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
        (tenant_id, session_id, max(1, min(100, limit))),
    ).fetchall()
    return [apply_row(row) for row in rows]


def latest_plan_snapshot(
    db, tenant_id: str, session_id: str, worktree_id: str
) -> dict[str, Any]:
    """最近一次写入本 Worktree 的计划快照，用于识别 already_applied。"""
    row = db.execute(
        "SELECT plan_snapshot FROM change_review_delivery_applies "
        "WHERE tenant_id=? AND session_id=? AND worktree_id=? "
        "AND status IN ('applying','applied','partial','failed') "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        (tenant_id, session_id, worktree_id),
    ).fetchone()
    if row is None:
        return {}
    raw = row["plan_snapshot"]
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return value if isinstance(value, dict) else {}
    return raw if isinstance(raw, dict) else {}


def active_applying(db, tenant_id: str, session_id: str, authorization_id: str, stale_before):
    """同会话 + 授权下仍在 applying 且未超时的记录。"""
    return db.execute(
        "SELECT * FROM change_review_delivery_applies "
        "WHERE tenant_id=? AND session_id=? AND authorization_id=? "
        "AND status='applying' AND created_at > ? ORDER BY created_at DESC LIMIT 1",
        (tenant_id, session_id, authorization_id, stale_before),
    ).fetchone()


def expire_stale_applies(db, tenant_id: str, session_id: str, authorization_id: str, stale_before):
    """把中断的 applying 记录标记为 failed；只做生命周期迁移，不删历史。"""
    db.execute(
        "UPDATE change_review_delivery_applies SET status='failed',"
        "error=CASE WHEN error='' THEN 'Apply 进程中断，记录已过期' ELSE error END,"
        "completed_at=now() WHERE tenant_id=? AND session_id=? AND authorization_id=? "
        "AND status='applying' AND created_at <= ?",
        (tenant_id, session_id, authorization_id, stale_before),
    )


# --------------------------------------------------------------------------- #
# E2E-05d：受控 Commit / CI 门禁 / Merge 记录
# --------------------------------------------------------------------------- #


def commit_row(row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "digestId": str(row["digest_id"]),
        "applyId": str(row["apply_id"]),
        "authorizationId": str(row["authorization_id"]),
        "gateFingerprint": row["gate_fingerprint"],
        "worktreeId": str(row["worktree_id"]),
        "deviceId": str(row["device_id"]),
        "branch": row["branch"],
        "parentHead": str(row["parent_head"] or "").strip(),
        "commitHash": str(row["commit_hash"] or "").strip(),
        "message": row["message"],
        "fileCount": int(row["file_count"] or 0),
        "status": row["status"],
        "actorUserId": str(row["actor_user_id"]),
        "requestId": row["request_id"],
        "requestHash": row["request_hash"],
        "createdAt": stamp(row["created_at"]),
    }


def find_commit_by_hash(db, tenant_id: str, request_hash: str):
    return db.execute(
        "SELECT * FROM change_review_delivery_commits WHERE tenant_id=? AND request_hash=?",
        (tenant_id, request_hash),
    ).fetchone()


def get_commit(db, tenant_id: str, session_id: str, commit_id: str):
    return db.execute(
        "SELECT * FROM change_review_delivery_commits "
        "WHERE tenant_id=? AND session_id=? AND id=?",
        (tenant_id, session_id, commit_id),
    ).fetchone()


def insert_commit(
    db,
    *,
    tenant_id: str,
    session_id: str,
    digest_id: str,
    apply_id: str,
    authorization_id: str,
    gate_fingerprint: str,
    worktree_id: str,
    device_id: str,
    branch: str,
    parent_head: str,
    commit_hash: str,
    message: str,
    file_count: int,
    actor_user_id: str,
    request_id: str | None,
    request_hash: str,
):
    return db.execute(
        "INSERT INTO change_review_delivery_commits("
        "id,tenant_id,session_id,digest_id,apply_id,authorization_id,gate_fingerprint,"
        "worktree_id,device_id,branch,parent_head,commit_hash,message,file_count,"
        "actor_user_id,request_id,request_hash"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *",
        (
            str(uuid.uuid4()),
            tenant_id,
            session_id,
            digest_id,
            apply_id,
            authorization_id,
            gate_fingerprint,
            worktree_id,
            device_id,
            branch,
            parent_head,
            commit_hash,
            message,
            file_count,
            actor_user_id,
            (request_id or "")[:128] or None,
            request_hash,
        ),
    ).fetchone()

def ci_row(row) -> dict[str, Any]:
    raw = row["checks"]
    if isinstance(raw, str):
        try:
            checks = json.loads(raw)
        except json.JSONDecodeError:
            checks = []
    else:
        checks = raw or []
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "commitId": str(row["commit_id"]),
        "worktreeId": str(row["worktree_id"]),
        "deviceId": str(row["device_id"]),
        "result": row["result"],
        "checks": checks,
        "error": row["error"] or "",
        "actorUserId": str(row["actor_user_id"]),
        "requestId": row["request_id"],
        "requestHash": row["request_hash"],
        "createdAt": stamp(row["created_at"]),
    }


def find_ci_by_hash(db, tenant_id: str, request_hash: str):
    return db.execute(
        "SELECT * FROM change_review_delivery_ci_runs WHERE tenant_id=? AND request_hash=?",
        (tenant_id, request_hash),
    ).fetchone()


def latest_ci_run(db, tenant_id: str, commit_id: str):
    return db.execute(
        "SELECT * FROM change_review_delivery_ci_runs "
        "WHERE tenant_id=? AND commit_id=? ORDER BY created_at DESC, id DESC LIMIT 1",
        (tenant_id, commit_id),
    ).fetchone()


def insert_ci_run(
    db,
    *,
    tenant_id: str,
    session_id: str,
    commit_id: str,
    worktree_id: str,
    device_id: str,
    result: str,
    checks: list[dict[str, Any]],
    error: str = "",
    actor_user_id: str = "",
    request_id: str | None = None,
    request_hash: str = "",
):
    return db.execute(
        "INSERT INTO change_review_delivery_ci_runs("
        "id,tenant_id,session_id,commit_id,worktree_id,device_id,result,checks,error,"
        "actor_user_id,request_id,request_hash"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *",
        (
            str(uuid.uuid4()),
            tenant_id,
            session_id,
            commit_id,
            worktree_id,
            device_id,
            result,
            json.dumps(checks, ensure_ascii=False),
            error[:4000],
            actor_user_id,
            (request_id or "")[:128] or None,
            request_hash,
        ),
    ).fetchone()


def merge_row(row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "commitId": str(row["commit_id"]),
        "ciRunId": str(row["ci_run_id"]),
        "worktreeId": str(row["worktree_id"]),
        "deviceId": str(row["device_id"]),
        "targetBranch": row["target_branch"],
        "branch": row["branch"],
        "mergedCommit": str(row["merged_commit"] or "").strip(),
        "headAfter": str(row["head_after"] or "").strip(),
        "message": row["message"],
        "status": row["status"],
        "actorUserId": str(row["actor_user_id"]),
        "requestId": row["request_id"],
        "requestHash": row["request_hash"],
        "createdAt": stamp(row["created_at"]),
    }


def find_merge_by_hash(db, tenant_id: str, request_hash: str):
    return db.execute(
        "SELECT * FROM change_review_delivery_merges WHERE tenant_id=? AND request_hash=?",
        (tenant_id, request_hash),
    ).fetchone()


def insert_merge(
    db,
    *,
    tenant_id: str,
    session_id: str,
    commit_id: str,
    ci_run_id: str,
    worktree_id: str,
    device_id: str,
    target_branch: str,
    branch: str,
    merged_commit: str,
    head_after: str,
    message: str,
    actor_user_id: str,
    request_id: str | None,
    request_hash: str,
):
    return db.execute(
        "INSERT INTO change_review_delivery_merges("
        "id,tenant_id,session_id,commit_id,ci_run_id,worktree_id,device_id,"
        "target_branch,branch,merged_commit,head_after,message,"
        "actor_user_id,request_id,request_hash"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *",
        (
            str(uuid.uuid4()),
            tenant_id,
            session_id,
            commit_id,
            ci_run_id,
            worktree_id,
            device_id,
            target_branch,
            branch,
            merged_commit,
            head_after,
            message,
            actor_user_id,
            (request_id or "")[:128] or None,
            request_hash,
        ),
    ).fetchone()


# --------------------------------------------------------------------------- #
# E2E-05e：恢复与清理记录
# --------------------------------------------------------------------------- #


def recovery_row(row) -> dict[str, Any]:
    raw = row["files"]
    if isinstance(raw, str):
        try:
            files = json.loads(raw)
        except json.JSONDecodeError:
            files = []
    else:
        files = raw or []
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "worktreeId": str(row["worktree_id"]),
        "deviceId": str(row["device_id"]),
        "kind": row["kind"],
        "applyId": str(row["apply_id"]),
        "status": row["status"],
        "files": files,
        "error": row["error"] or "",
        "actorUserId": str(row["actor_user_id"]),
        "requestId": row["request_id"],
        "requestHash": row["request_hash"],
        "createdAt": stamp(row["created_at"]),
    }


def find_recovery_by_hash(db, tenant_id: str, request_hash: str):
    return db.execute(
        "SELECT * FROM change_review_delivery_recoveries "
        "WHERE tenant_id=? AND request_hash=?",
        (tenant_id, request_hash),
    ).fetchone()


def insert_recovery(
    db,
    *,
    tenant_id: str,
    session_id: str,
    worktree_id: str,
    device_id: str,
    kind: str,
    apply_id: str,
    status: str,
    files: list[dict[str, Any]],
    error: str = "",
    actor_user_id: str,
    request_id: str | None,
    request_hash: str,
):
    return db.execute(
        "INSERT INTO change_review_delivery_recoveries("
        "id,tenant_id,session_id,worktree_id,device_id,kind,apply_id,status,"
        "files,error,actor_user_id,request_id,request_hash"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *",
        (
            str(uuid.uuid4()),
            tenant_id,
            session_id,
            worktree_id,
            device_id,
            kind,
            apply_id,
            status,
            json.dumps(files, ensure_ascii=False),
            error[:4000],
            actor_user_id,
            (request_id or "")[:128] or None,
            request_hash,
        ),
    ).fetchone()


def list_recoveries(
    db, tenant_id: str, session_id: str, apply_id: str | None = None
) -> list[dict[str, Any]]:
    if apply_id:
        rows = db.execute(
            "SELECT * FROM change_review_delivery_recoveries "
            "WHERE tenant_id=? AND session_id=? AND apply_id=? "
            "ORDER BY created_at DESC, id DESC LIMIT 20",
            (tenant_id, session_id, apply_id),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM change_review_delivery_recoveries "
            "WHERE tenant_id=? AND session_id=? ORDER BY created_at DESC, id DESC LIMIT 50",
            (tenant_id, session_id),
        ).fetchall()
    return [recovery_row(row) for row in rows]


def cleanup_row(row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "worktreeId": str(row["worktree_id"]),
        "deviceId": str(row["device_id"]),
        "branch": row["branch"],
        "pathRemoved": bool(row["path_removed"]),
        "branchRemoved": bool(row["branch_removed"]),
        "branchError": row["branch_error"] or "",
        "status": row["status"],
        "error": row["error"] or "",
        "actorUserId": str(row["actor_user_id"]),
        "requestId": row["request_id"],
        "requestHash": row["request_hash"],
        "createdAt": stamp(row["created_at"]),
    }


def find_cleanup_by_hash(db, tenant_id: str, request_hash: str):
    return db.execute(
        "SELECT * FROM change_review_delivery_cleanups "
        "WHERE tenant_id=? AND request_hash=?",
        (tenant_id, request_hash),
    ).fetchone()


def insert_cleanup(
    db,
    *,
    tenant_id: str,
    session_id: str,
    worktree_id: str,
    device_id: str,
    branch: str,
    path_removed: bool,
    branch_removed: bool,
    branch_error: str,
    status: str,
    error: str,
    actor_user_id: str,
    request_id: str | None,
    request_hash: str,
):
    return db.execute(
        "INSERT INTO change_review_delivery_cleanups("
        "id,tenant_id,session_id,worktree_id,device_id,branch,path_removed,"
        "branch_removed,branch_error,status,error,actor_user_id,request_id,request_hash"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *",
        (
            str(uuid.uuid4()),
            tenant_id,
            session_id,
            worktree_id,
            device_id,
            branch,
            path_removed,
            branch_removed,
            branch_error[:2000],
            status,
            error[:4000],
            actor_user_id,
            (request_id or "")[:128] or None,
            request_hash,
        ),
    ).fetchone()


def list_cleanups(db, tenant_id: str, session_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM change_review_delivery_cleanups "
        "WHERE tenant_id=? AND session_id=? ORDER BY created_at DESC, id DESC LIMIT 20",
        (tenant_id, session_id),
    ).fetchall()
    return [cleanup_row(row) for row in rows]
