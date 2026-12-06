"""E2E-05e：交付审计与失败恢复。

三件事：
1. **审计**：把授权 → Apply → Commit → CI → Merge → 恢复/清理串成一条时间线，
   并在服务端记录之间做一致性校验（不只罗列，要能发现断链）。
2. **失败恢复**：撤销尚未 commit 的 Apply（modified 用 backup 还原、added 用
   设备删除），或还原单个文件；CI 可对同一 commit 重跑（修复 05d 的“重跑永远
   返回首次结果”缺陷）。
3. **清理**：移除已交付 Worktree 目录并尝试安全删除分支；分支未合并时保留，
   状态记为 partial。

安全前提：所有设备写入都先做全量预检——当前内容必须等于 Apply 的
``afterSha256``，modified 必须有 backup，路径必须在 files_scope 内；预检不通过
时不写入任何文件。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from services.api.database import is_integrity_error
from services.agent_runtime.files_scope import authorize
from services.change_review.delivery import apply as apply_module
from services.change_review.delivery import commit as commit_module
from services.change_review.delivery import repository, service
from services.change_review.delivery.exceptions import (
    ApplyFailed,
    ApplyTargetInvalid,
    InvalidAuthorization,
    NotPermitted,
)
from services.experience import publisher

CLEANUP_BLOCKED_STATUSES = ("running", "reserved")
REAPPLY_KINDS = ("ROLLBACK_APPLY", "RESTORE_FILE")

#: 恢复结果的终态 → 经验事件名（成功/部分/失败三分）。
RECOVERY_EVENTS = {
    "recovered": "delivery.recovery_succeeded",
    "partial": "delivery.recovery_partial",
    "failed": "delivery.recovery_failed",
}
CLEANUP_EVENTS = {
    "removed": "delivery.cleanup_completed",
    "partial": "delivery.cleanup_partial",
    "failed": "delivery.cleanup_failed",
}


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _require_actor(db, tenant_id: str, session_id: str, user_id: str) -> None:
    apply_module._load_session(db, tenant_id, session_id)
    if not service.can_authorize(
        db, tenant_id=tenant_id, session_id=session_id, user_id=user_id
    ):
        raise NotPermitted("只有租户管理员或会话创建者可以执行交付恢复")


# --------------------------------------------------------------------------- #
# 审计
# --------------------------------------------------------------------------- #


def _commits(db, tenant_id: str, session_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM change_review_delivery_commits "
        "WHERE tenant_id=? AND session_id=? ORDER BY created_at DESC, id DESC LIMIT 20",
        (tenant_id, session_id),
    ).fetchall()
    items = []
    for row in rows:
        item = repository.commit_row(row)
        ci = repository.latest_ci_run(db, tenant_id, item["id"])
        item["ci"] = repository.ci_row(ci) if ci else None
        items.append(item)
    return items


def _merges(db, tenant_id: str, session_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM change_review_delivery_merges "
        "WHERE tenant_id=? AND session_id=? ORDER BY created_at DESC, id DESC LIMIT 20",
        (tenant_id, session_id),
    ).fetchall()
    return [repository.merge_row(row) for row in rows]


def _consistency(
    applies: list[dict[str, Any]],
    commits: list[dict[str, Any]],
    merges: list[dict[str, Any]],
    recoveries: list[dict[str, Any]],
    worktree: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    applied_by_id = {item["id"]: item for item in applies}
    rolled_back = {
        item["applyId"]
        for item in recoveries
        if item["kind"] == "ROLLBACK_APPLY" and item["status"] in ("recovered", "partial")
    }

    def add(code: str, ok: bool, detail: str) -> None:
        checks.append({"code": code, "ok": ok, "detail": detail})

    if not applies:
        add("APPLY_PRESENT", False, "会话还没有任何 Apply 记录")
    for commit in commits:
        apply_record = applied_by_id.get(commit["applyId"])
        if apply_record is None:
            add(
                "COMMIT_BINDS_APPLY",
                False,
                f"Commit {commit['id']} 引用了不属于本会话的 Apply",
            )
            continue
        applied_files = [
            item
            for item in _plan_files(apply_record)
            if item.get("state") in ("ready", "already_applied")
        ]
        add(
            "COMMIT_FILE_COUNT",
            commit["fileCount"] == len(applied_files),
            f"Commit 记录 {commit['fileCount']} 个文件，Apply 计划 {len(applied_files)} 个",
        )
        add(
            "APPLY_NOT_ROLLED_BACK",
            commit["applyId"] not in rolled_back,
            "该 Apply 未被回滚"
            if commit["applyId"] not in rolled_back
            else "该 Apply 已被回滚却仍存在 Commit 记录",
        )
        ci = commit.get("ci")
        if ci is None:
            add("CI_PRESENT", False, "已提交但还没有 CI 校验记录")
            continue
        add("CI_RESULT", ci["result"] == "verified", f"最新 CI 结果：{ci['result']}")
        expected = {
            item["path"]: item["afterSha256"]
            for item in applied_files
        }
        mismatch = [
            check["path"]
            for check in ci["checks"]
            if expected.get(check["path"], "") != check["expectedSha256"]
        ]
        add(
            "CI_MATCHES_APPLY",
            not mismatch,
            "CI 校验的期望哈希与 Apply 计划的 afterSha256 一致"
            if not mismatch
            else f"这些文件的期望哈希与 Apply 不一致：{', '.join(mismatch[:5])}",
        )
    for merge in merges:
        commit_ids = {item["id"]: item for item in commits}
        target = commit_ids.get(merge["commitId"])
        if target is None:
            add("MERGE_BINDS_COMMIT", False, "Merge 引用了不属于本会话的 Commit")
            continue
        ci = target.get("ci")
        add(
            "MERGE_FOLLOWS_CI",
            bool(ci and ci["result"] == "verified" and merge["ciRunId"] == ci["id"]),
            "Merge 引用的 CI 记录与最新校验一致",
        )
        add(
            "MERGE_HEAD_MOVED",
            bool(merge["headAfter"]) and merge["headAfter"] != merge["mergedCommit"],
            "合并后目标分支 HEAD 已前进"
            if bool(merge["headAfter"]) and merge["headAfter"] != merge["mergedCommit"]
            else "合并后目标分支 HEAD 未前进",
        )
    if worktree is not None and commits:
        latest = commits[0]
        add(
            "WORKTREE_BASE_SYNCED",
            worktree.get("baseCommit", "").strip() == latest["commitHash"].strip(),
            "Worktree base_commit 已同步到最新 Commit",
        )
    return checks


def _plan_files(apply_record: dict[str, Any]) -> list[dict[str, Any]]:
    """Apply 记录里固化的计划文件（不再查库，保证审计读同一份快照）。"""
    plan = apply_record.get("plan") or {}
    return [item for item in plan.get("files") or [] if isinstance(item, dict)]


def audit(db, *, tenant_id: str, session_id: str) -> dict[str, Any]:
    """交付审计视图：时间线 + 一致性校验 + 可恢复动作。"""
    apply_module._load_session(db, tenant_id, session_id)
    applies = repository.list_applies(db, tenant_id, session_id, limit=20)
    commits = _commits(db, tenant_id, session_id)
    merges = _merges(db, tenant_id, session_id)
    recoveries = repository.list_recoveries(db, tenant_id, session_id)
    cleanups = repository.list_cleanups(db, tenant_id, session_id)

    worktree: dict[str, Any] | None = None
    if applies:
        row = db.execute(
            "SELECT id,branch,path,status,base_commit FROM agent_worktrees "
            "WHERE tenant_id=? AND id=?",
            (tenant_id, applies[0]["worktreeId"]),
        ).fetchone()
        if row is not None:
            worktree = {
                "id": str(row["id"]),
                "branch": row["branch"],
                "path": row["path"],
                "status": row["status"],
                "baseCommit": row["base_commit"],
            }
    gate = commit_module._gate_brief(db, tenant_id, session_id)

    steps: list[dict[str, Any]] = []
    authorization = repository.latest_authorization(db, tenant_id, session_id)
    if authorization is not None:
        record = repository.authorization_row(authorization)
        steps.append(
            {
                "stage": "authorization",
                "at": record["createdAt"],
                "status": record["action"],
                "record": record,
            }
        )
    for item in applies:
        steps.append(
            {
                "stage": "apply",
                "at": item["createdAt"],
                "status": item["status"],
                "record": item,
            }
        )
    for item in commits:
        steps.append(
            {
                "stage": "commit",
                "at": item["createdAt"],
                "status": item["status"],
                "record": item,
            }
        )
        if item.get("ci"):
            steps.append(
                {
                    "stage": "ci",
                    "at": item["ci"]["createdAt"],
                    "status": item["ci"]["result"],
                    "record": item["ci"],
                }
            )
    for item in merges:
        steps.append(
            {
                "stage": "merge",
                "at": item["createdAt"],
                "status": item["status"],
                "record": item,
            }
        )
    for item in recoveries:
        steps.append(
            {
                "stage": "recovery",
                "at": item["createdAt"],
                "status": item["status"],
                "record": item,
            }
        )
    for item in cleanups:
        steps.append(
            {
                "stage": "cleanup",
                "at": item["createdAt"],
                "status": item["status"],
                "record": item,
            }
        )
    steps.sort(key=lambda item: item["at"])

    consistency = _consistency(applies, commits, merges, recoveries, worktree)
    return {
        "sessionId": session_id,
        "digestId": gate["digestId"],
        "gate": gate,
        "worktree": worktree,
        "counts": {
            "applies": len(applies),
            "commits": len(commits),
            "merges": len(merges),
            "recoveries": len(recoveries),
            "cleanups": len(cleanups),
        },
        "steps": steps,
        "consistency": consistency,
        "consistent": all(item["ok"] for item in consistency),
        "recoverable": _recoverable(applies, commits, merges, recoveries, worktree),
    }


def _recoverable(
    applies: list[dict[str, Any]],
    commits: list[dict[str, Any]],
    merges: list[dict[str, Any]],
    recoveries: list[dict[str, Any]],
    worktree: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    committed_applies = {item["applyId"] for item in commits}
    rolled_back = {
        item["applyId"] for item in recoveries if item["kind"] == "ROLLBACK_APPLY"
    }
    # Apply 是覆盖式写入：只有会话里**最新一条** apply 且尚未产生 commit 时，
    # 回滚才不会撤销后续交付。
    latest_apply = applies[0] if applies else None
    if (
        latest_apply is not None
        and latest_apply["status"] == "applied"
        and latest_apply["id"] not in committed_applies
        and latest_apply["id"] not in rolled_back
        and not commits
    ):
        actions.append(
            {
                "action": "ROLLBACK_APPLY",
                "applyId": latest_apply["id"],
                "reason": "最新 Apply 已写入但尚未提交，可完整撤销",
            }
        )
    for commit in commits:
        ci = commit.get("ci")
        if ci is not None and ci["result"] != "verified":
            actions.append(
                {
                    "action": "RETRY_CI",
                    "commitId": commit["id"],
                    "reason": "最新校验未通过，修复后可重新校验",
                }
            )
        if ci is not None and ci["result"] == "verified" and not any(
            merge["commitId"] == commit["id"] for merge in merges
        ):
            actions.append(
                {
                    "action": "RETRY_MERGE",
                    "commitId": commit["id"],
                    "reason": "校验已通过但尚未合并",
                }
            )
    if worktree is not None and worktree["status"] not in ("removed",) + CLEANUP_BLOCKED_STATUSES:
        actions.append(
            {
                "action": "CLEANUP_WORKTREE",
                "worktreeId": worktree["id"],
                "reason": "目录可释放；分支未合并时仅移除目录",
            }
        )
    return actions


def recovery_plan(db, *, tenant_id: str, session_id: str) -> dict[str, Any]:
    view = audit(db, tenant_id=tenant_id, session_id=session_id)
    return {
        "sessionId": session_id,
        "consistent": view["consistent"],
        "worktree": view["worktree"],
        "actions": view["recoverable"],
    }


# --------------------------------------------------------------------------- #
# 回滚 Apply
# --------------------------------------------------------------------------- #


def _apply_files(db, tenant_id: str, apply_id: str) -> list[dict[str, Any]]:
    return [
        item
        for item in repository.apply_files(db, tenant_id, apply_id)
        if item["status"] in ("applied", "already_applied")
    ]


def _preflight(
    *,
    files: list[dict[str, Any]],
    tenant_id: str,
    target: dict[str, Any],
    context: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """全量预检：返回 (可执行计划, 冲突项)。冲突项非空时不得写入任何文件。"""
    plan: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for item in files:
        path = item["path"]
        operation = "delete" if item["changeKind"] == "added" else "write"
        decision = authorize(target["scope"], path, operation)
        if not decision.allowed:
            conflicts.append(
                {
                    "path": path,
                    "code": "OUT_OF_SCOPE",
                    "reason": decision.reason or f"{operation} 不在 files_scope 内",
                }
            )
            continue
        current: str | None = None
        try:
            result = apply_module._device_call(
                tenant_id, target["deviceId"], context, "local_read_file", {"path": path}
            )
            current = str(result.get("content") or "")
        except Exception as error:  # noqa: BLE001 - 缺失与设备错误分开处理
            if apply_module._is_missing_file(error):
                current = None
            else:
                conflicts.append(
                    {
                        "path": path,
                        "code": "DEVICE_ERROR",
                        "reason": str(error)[:300],
                    }
                )
                continue
        if item["changeKind"] == "added":
            if current is None:
                plan.append({"path": path, "kind": "added", "action": "already_removed"})
                continue
            if _sha256(current) != item["afterSha256"]:
                conflicts.append(
                    {
                        "path": path,
                        "code": "CONTENT_CHANGED",
                        "reason": "文件内容在 Apply 之后被修改，不能自动删除",
                    }
                )
                continue
            plan.append({"path": path, "kind": "added", "action": "delete"})
            continue
        if current is None:
            conflicts.append(
                {"path": path, "code": "MISSING_FILE", "reason": "文件已不存在"}
            )
            continue
        if not item["backup"]:
            conflicts.append(
                {"path": path, "code": "NO_BACKUP", "reason": "设备没有该文件的备份"}
            )
            continue
        if _sha256(current) != item["afterSha256"]:
            conflicts.append(
                {
                    "path": path,
                    "code": "CONTENT_CHANGED",
                    "reason": "文件内容在 Apply 之后被修改，不能自动还原",
                }
            )
            continue
        plan.append(
            {
                "path": path,
                "kind": "modified",
                "action": "restore",
                "backup": item["backup"],
                "beforeSha256": item["beforeSha256"],
            }
        )
    return plan, conflicts


def _execute_plan(
    *,
    tenant_id: str,
    target: dict[str, Any],
    context: dict[str, Any],
    plan: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int, str]:
    results: list[dict[str, Any]] = []
    failures = 0
    first_error = ""
    for step in plan:
        path = step["path"]
        before_sha = step.get("beforeSha256", "")
        if step["action"] == "already_removed":
            results.append(
                {
                    "path": path,
                    "changeKind": step["kind"],
                    "status": "already_removed",
                    "beforeSha256": before_sha,
                    "error": "",
                }
            )
            continue
        try:
            if step["action"] == "delete":
                apply_module._device_call(
                    tenant_id, target["deviceId"], context, "local_delete_file", {"path": path}
                )
            else:
                apply_module._device_call(
                    tenant_id,
                    target["deviceId"],
                    context,
                    "local_restore_backup",
                    {"path": path, "backup": step["backup"]},
                )
        except Exception as error:  # noqa: BLE001 - 逐文件留痕后继续
            failures += 1
            first_error = first_error or f"{path}: {error}"
            results.append(
                {
                    "path": path,
                    "changeKind": step["kind"],
                    "status": "failed",
                    "beforeSha256": before_sha,
                    "error": str(error)[:500],
                }
            )
            continue
        results.append(
            {
                "path": path,
                "changeKind": step["kind"],
                "status": "reverted" if step["action"] == "restore" else "deleted",
                "beforeSha256": before_sha,
                "error": "",
            }
        )
    return results, failures, first_error


def _verify_reverted(
    *,
    tenant_id: str,
    target: dict[str, Any],
    context: dict[str, Any],
    results: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """执行后回读校验：modified 必须等于 beforeSha256，added 必须不存在。"""
    verified: list[dict[str, Any]] = []
    failures = 0
    for item in results:
        if item["status"] in ("failed",):
            verified.append(item)
            continue
        try:
            result = apply_module._device_call(
                tenant_id,
                target["deviceId"],
                context,
                "local_read_file",
                {"path": item["path"]},
            )
            current: str | None = str(result.get("content") or "")
        except Exception as error:  # noqa: BLE001
            if apply_module._is_missing_file(error):
                current = None
            else:
                failures += 1
                verified.append({**item, "status": "failed", "error": str(error)[:300]})
                continue
        if item["status"] == "deleted":
            ok = current is None
        elif item["status"] == "already_removed":
            ok = current is None
        else:
            ok = current is not None and _sha256(current) == item.get("beforeSha256", "")
        if not ok:
            failures += 1
            verified.append(
                {**item, "status": "failed", "error": "恢复后内容与预期不一致"}
            )
        else:
            verified.append(item)
    return verified, failures


def rollback_apply(
    db,
    *,
    tenant_id: str,
    session_id: str,
    actor_user_id: str,
    apply_id: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """撤销一次尚未 commit 的 Apply（modified 还原、added 删除）。"""
    _require_actor(db, tenant_id, session_id, actor_user_id)
    row = repository.get_apply(db, tenant_id, session_id, apply_id)
    if row is None:
        raise ApplyTargetInvalid("Apply 记录不存在或不属于当前会话")
    apply_record = repository.apply_row(row)
    if apply_record["status"] != "applied":
        raise ApplyFailed(
            f"只有 status='applied' 的 Apply 可以撤销（当前 {apply_record['status']}）",
            latest=apply_record,
        )
    committed = db.execute(
        "SELECT id FROM change_review_delivery_commits "
        "WHERE tenant_id=? AND apply_id=? LIMIT 1",
        (tenant_id, apply_id),
    ).fetchone()

    payload = {
        "sessionId": session_id,
        "applyId": apply_id,
        "kind": "ROLLBACK_APPLY",
        "actorUserId": actor_user_id,
    }
    request_hash = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
    # 幂等重放先于“已提交/已回滚”判定：同一请求重试应返回原记录。
    existing = repository.find_recovery_by_hash(db, tenant_id, request_hash)
    if existing is not None:
        return {"recovery": repository.recovery_row(existing), "reused": True}
    if committed is not None:
        raise ApplyFailed(
            "该 Apply 已提交为 commit，不能用备份回滚；请使用 git revert",
            latest=apply_record,
        )
    latest = repository.list_applies(db, tenant_id, session_id, limit=1)
    if not latest or latest[0]["id"] != apply_id:
        raise ApplyFailed(
            "只能回滚会话中最新一次 Apply；旧 Apply 已被后续写入覆盖",
            latest=apply_record,
        )
    if any(
        item["kind"] == "ROLLBACK_APPLY" and item["status"] == "recovered"
        for item in repository.list_recoveries(db, tenant_id, session_id, apply_id)
    ):
        raise ApplyFailed("该 Apply 已经回滚过", latest=apply_record)

    target = apply_module.load_target(db, tenant_id, apply_record["worktreeId"])
    target["tenantId"] = tenant_id
    context = apply_module._execution_context(target)
    files = _apply_files(db, tenant_id, apply_id)
    plan, conflicts = _preflight(
        files=files, tenant_id=tenant_id, target=target, context=context
    )
    if conflicts:
        error = "预检未通过，未写入任何文件"
        record = repository.insert_recovery(
            db,
            tenant_id=tenant_id,
            session_id=session_id,
            worktree_id=apply_record["worktreeId"],
            device_id=target["deviceId"],
            kind="ROLLBACK_APPLY",
            apply_id=apply_id,
            status="failed",
            files=conflicts,
            error=error,
            actor_user_id=actor_user_id,
            request_id=request_id,
            request_hash=request_hash,
        )
        # E2E-06-01a：预检阻断是一条失败经验（只保留冲突代码集合）。
        publisher.emit(
            db,
            tenant_id=tenant_id,
            source_type="delivery_recovery",
            source_id=str(record["id"]),
            event=RECOVERY_EVENTS["failed"],
            summary={
                "kind": "ROLLBACK_APPLY",
                "status": "failed",
                "blocked": True,
                "conflicts": len(conflicts),
                "codes": sorted({str(item.get("code", "")) for item in conflicts}),
            },
            project_id=target["projectId"],
            session_id=session_id,
            worktree_id=apply_record["worktreeId"],
            actor_user_id=actor_user_id,
        )
        db.commit()
        raise ApplyFailed(
            error, latest={"recovery": repository.recovery_row(record), "conflicts": conflicts}
        )

    results, failures, first_error = _execute_plan(
        tenant_id=tenant_id, target=target, context=context, plan=plan
    )
    verified, verify_failures = _verify_reverted(
        tenant_id=tenant_id, target=target, context=context, results=results
    )
    failures += verify_failures
    status = "recovered" if failures == 0 else ("partial" if failures < len(plan) else "failed")
    record = repository.insert_recovery(
        db,
        tenant_id=tenant_id,
        session_id=session_id,
        worktree_id=apply_record["worktreeId"],
        device_id=target["deviceId"],
        kind="ROLLBACK_APPLY",
        apply_id=apply_id,
        status=status,
        files=verified,
        error=first_error,
        actor_user_id=actor_user_id,
        request_id=request_id,
        request_hash=request_hash,
    )
    # E2E-06-01a：回滚结果（完整/部分/失败）是失败恢复经验的主要来源。
    publisher.emit(
        db,
        tenant_id=tenant_id,
        source_type="delivery_recovery",
        source_id=str(record["id"]),
        event=RECOVERY_EVENTS.get(status, RECOVERY_EVENTS["failed"]),
        summary={
            "kind": "ROLLBACK_APPLY",
            "status": status,
            "files": len(verified),
            "failed": failures,
            "modified": sum(1 for item in plan if item["kind"] == "modified"),
            "added": sum(1 for item in plan if item["kind"] == "added"),
        },
        project_id=target["projectId"],
        session_id=session_id,
        worktree_id=apply_record["worktreeId"],
        actor_user_id=actor_user_id,
    )
    db.commit()
    stored = repository.find_recovery_by_hash(db, tenant_id, request_hash)
    result = {"recovery": repository.recovery_row(stored), "reused": False}
    if status != "recovered":
        raise ApplyFailed("回滚未完全成功，请按文件结果处理", latest=result)
    return result


def restore_file(
    db,
    *,
    tenant_id: str,
    session_id: str,
    actor_user_id: str,
    apply_id: str,
    path: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """还原 Apply 中单个未提交的 modified 文件。"""
    _require_actor(db, tenant_id, session_id, actor_user_id)
    row = repository.get_apply(db, tenant_id, session_id, apply_id)
    if row is None:
        raise ApplyTargetInvalid("Apply 记录不存在或不属于当前会话")
    apply_record = repository.apply_row(row)
    if apply_record["status"] != "applied":
        raise ApplyFailed("只有 status='applied' 的 Apply 可以还原", latest=apply_record)
    committed = db.execute(
        "SELECT id FROM change_review_delivery_commits WHERE tenant_id=? AND apply_id=? LIMIT 1",
        (tenant_id, apply_id),
    ).fetchone()
    if committed is not None:
        raise ApplyFailed("该 Apply 已提交，不能用备份还原", latest=apply_record)
    files = [item for item in _apply_files(db, tenant_id, apply_id) if item["path"] == path]
    if not files:
        raise ApplyTargetInvalid("该路径不属于这次 Apply 的写入范围")
    payload = {
        "sessionId": session_id,
        "applyId": apply_id,
        "path": path,
        "kind": "RESTORE_FILE",
        "actorUserId": actor_user_id,
    }
    request_hash = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
    existing = repository.find_recovery_by_hash(db, tenant_id, request_hash)
    if existing is not None:
        return {"recovery": repository.recovery_row(existing), "reused": True}

    target = apply_module.load_target(db, tenant_id, apply_record["worktreeId"])
    target["tenantId"] = tenant_id
    context = apply_module._execution_context(target)
    plan, conflicts = _preflight(
        files=files, tenant_id=tenant_id, target=target, context=context
    )
    if conflicts:
        record = repository.insert_recovery(
            db,
            tenant_id=tenant_id,
            session_id=session_id,
            worktree_id=apply_record["worktreeId"],
            device_id=target["deviceId"],
            kind="RESTORE_FILE",
            apply_id=apply_id,
            status="failed",
            files=conflicts,
            error="预检未通过，未写入任何文件",
            actor_user_id=actor_user_id,
            request_id=request_id,
            request_hash=request_hash,
        )
        # E2E-06-01a：单文件还原的预检阻断同样留痕。
        publisher.emit(
            db,
            tenant_id=tenant_id,
            source_type="delivery_recovery",
            source_id=str(record["id"]),
            event=RECOVERY_EVENTS["failed"],
            summary={
                "kind": "RESTORE_FILE",
                "status": "failed",
                "blocked": True,
                "conflicts": len(conflicts),
                "codes": sorted({str(item.get("code", "")) for item in conflicts}),
            },
            project_id=target["projectId"],
            session_id=session_id,
            worktree_id=apply_record["worktreeId"],
            actor_user_id=actor_user_id,
        )
        db.commit()
        raise ApplyFailed(
            "预检未通过，未写入任何文件",
            latest={"recovery": repository.recovery_row(record), "conflicts": conflicts},
        )
    results, failures, first_error = _execute_plan(
        tenant_id=tenant_id, target=target, context=context, plan=plan
    )
    verified, verify_failures = _verify_reverted(
        tenant_id=tenant_id, target=target, context=context, results=results
    )
    failures += verify_failures
    status = "recovered" if failures == 0 else "failed"
    record = repository.insert_recovery(
        db,
        tenant_id=tenant_id,
        session_id=session_id,
        worktree_id=apply_record["worktreeId"],
        device_id=target["deviceId"],
        kind="RESTORE_FILE",
        apply_id=apply_id,
        status=status,
        files=verified,
        error=first_error,
        actor_user_id=actor_user_id,
        request_id=request_id,
        request_hash=request_hash,
    )
    # E2E-06-01a：单文件还原结果。
    publisher.emit(
        db,
        tenant_id=tenant_id,
        source_type="delivery_recovery",
        source_id=str(record["id"]),
        event=RECOVERY_EVENTS.get(status, RECOVERY_EVENTS["failed"]),
        summary={
            "kind": "RESTORE_FILE",
            "status": status,
            "files": len(verified),
            "failed": failures,
        },
        project_id=target["projectId"],
        session_id=session_id,
        worktree_id=apply_record["worktreeId"],
        actor_user_id=actor_user_id,
    )
    db.commit()
    stored = repository.find_recovery_by_hash(db, tenant_id, request_hash)
    result = {"recovery": repository.recovery_row(stored), "reused": False}
    if status != "recovered":
        raise ApplyFailed("文件还原失败", latest=result)
    return result


# --------------------------------------------------------------------------- #
# 清理
# --------------------------------------------------------------------------- #


def cleanup_worktree(
    db,
    *,
    tenant_id: str,
    session_id: str,
    actor_user_id: str,
    worktree_id: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """移除 Worktree 目录并尝试安全删除分支（未合并时保留分支）。"""
    _require_actor(db, tenant_id, session_id, actor_user_id)
    payload = {
        "sessionId": session_id,
        "worktreeId": worktree_id,
        "kind": "CLEANUP_WORKTREE",
        "actorUserId": actor_user_id,
    }
    request_hash = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
    existing = repository.find_cleanup_by_hash(db, tenant_id, request_hash)
    if existing is not None:
        return {"cleanup": repository.cleanup_row(existing), "reused": True}

    # 只能清理本会话真正交付过的 Worktree，避免会话创建者释放租户内任意目录。
    history = db.execute(
        "SELECT 1 FROM change_review_delivery_applies "
        "WHERE tenant_id=? AND session_id=? AND worktree_id=? LIMIT 1",
        (tenant_id, session_id, worktree_id),
    ).fetchone()
    if history is None:
        history = db.execute(
            "SELECT 1 FROM change_review_delivery_commits "
            "WHERE tenant_id=? AND session_id=? AND worktree_id=? LIMIT 1",
            (tenant_id, session_id, worktree_id),
        ).fetchone()
    if history is None:
        raise ApplyTargetInvalid("该 Worktree 不属于当前会话的交付记录，不能清理")

    target = apply_module.load_target(
        db,
        tenant_id,
        worktree_id,
        allowed_statuses={"ready", "completed", "failed", "cleanup_pending"},
        status_error="Worktree 正在被运行占用，不能清理",
    )
    if target["status"] in CLEANUP_BLOCKED_STATUSES:
        raise ApplyTargetInvalid("Worktree 正在被运行占用，不能清理")
    target["tenantId"] = tenant_id
    context = apply_module._execution_context(target)
    try:
        result = apply_module._device_call(
            tenant_id,
            target["deviceId"],
            context,
            "local_git_cleanup",
            {"expected_branch": target["branch"]},
        )
    except Exception as error:  # noqa: BLE001 - 设备错误统一 409 留痕
        raise ApplyFailed(f"设备清理失败：{error}", latest={"worktreeId": worktree_id}) from None

    path_removed = bool(result.get("removed"))
    branch_removed = bool(result.get("branchRemoved"))
    branch_error = str(result.get("branchError") or "")
    if path_removed and branch_removed:
        status = "removed"
    elif path_removed:
        status = "partial"
    else:
        status = "failed"
    record = repository.insert_cleanup(
        db,
        tenant_id=tenant_id,
        session_id=session_id,
        worktree_id=worktree_id,
        device_id=target["deviceId"],
        branch=target["branch"],
        path_removed=path_removed,
        branch_removed=branch_removed,
        branch_error=branch_error,
        status=status,
        error="" if path_removed else "目录移除未确认",
        actor_user_id=actor_user_id,
        request_id=request_id,
        request_hash=request_hash,
    )
    if path_removed:
        db.execute(
            "UPDATE agent_worktrees SET status='removed', updated_at=now() "
            "WHERE tenant_id=? AND id=?",
            (tenant_id, worktree_id),
        )
    # E2E-06-01a：清理结果（含未合并分支被保留的原因）。
    publisher.emit(
        db,
        tenant_id=tenant_id,
        source_type="delivery_cleanup",
        source_id=str(record["id"]),
        event=CLEANUP_EVENTS.get(status, CLEANUP_EVENTS["failed"]),
        summary={
            "status": status,
            "path_removed": path_removed,
            "branch_removed": branch_removed,
            "branch_error_present": bool(branch_error),
        },
        project_id=target["projectId"],
        session_id=session_id,
        worktree_id=worktree_id,
        actor_user_id=actor_user_id,
    )
    db.commit()
    stored = repository.find_cleanup_by_hash(db, tenant_id, request_hash)
    result_value = {"cleanup": repository.cleanup_row(stored), "reused": False}
    if status == "failed":
        raise ApplyFailed("Worktree 目录移除失败", latest=result_value)
    return result_value


def retry_ci(
    db,
    *,
    tenant_id: str,
    session_id: str,
    actor_user_id: str,
    commit_id: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """对同一 commit 重新执行校验（不走幂等，真实重跑）。"""
    return commit_module.run_ci(
        db,
        tenant_id=tenant_id,
        session_id=session_id,
        actor_user_id=actor_user_id,
        commit_id=commit_id,
        request_id=request_id,
        idempotency_key=None,
    )


__all__ = [
    "audit",
    "cleanup_worktree",
    "recovery_plan",
    "restore_file",
    "retry_ci",
    "rollback_apply",
]
