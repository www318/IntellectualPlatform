"""E2E-05d：受控 Commit / 本地 CI 门禁 / Merge。

链路约束：
* Commit 只接受 05c 里 ``status='applied'`` 的 Apply 记录；提交的路径就是
  Apply 写入的文件列表，设备端会再次逐路径过 files_scope 并校验 expected_head；
* Commit 成功后回写 ``agent_worktrees.base_commit``，让后续受控设备调用的
  HEAD 校验继续成立；
* CI 是本地受控校验门禁：commit 后服务端通过设备只读工具逐文件比对 HEAD
  内容 SHA-256 与 Apply 计划的 ``afterSha256``；merge 必须引用一条
  ``result='verified'`` 的 CI 记录；
* Merge 在主 checkout（git_root）执行 ``--no-ff`` 合并，目标分支由请求显式
  指定并由设备端复核；冲突时设备端自动 abort，服务端记录失败并以 409 返回；
* 不 push 远端、不触发外部 CI；失败恢复留给 E2E-05e。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from services.api.database import is_integrity_error
from services.change_review.delivery import apply as apply_module
from services.change_review.delivery import repository, service
from services.change_review.delivery.exceptions import (
    ApplyFailed,
    ApplyTargetInvalid,
    AuthorizationSuperseded,
    GateFingerprintConflict,
    InvalidAuthorization,
    NotPermitted,
)
from services.experience import publisher

BRANCH_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-/")


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _valid_branch(value: str) -> bool:
    return (
        bool(value)
        and value != "HEAD"
        and not value.startswith("-")
        and len(value) <= 200
        and all(char in BRANCH_CHARS for char in value)
        and ".." not in value.split("/")
        and ".git" not in value.split("/")
    )


def _load_apply(db, tenant_id: str, session_id: str, apply_id: str) -> dict[str, Any]:
    row = repository.get_apply(db, tenant_id, session_id, apply_id)
    if row is None:
        raise ApplyTargetInvalid("Apply 记录不存在或不属于当前会话")
    record = repository.apply_row(row)
    if record["status"] != "applied":
        raise ApplyFailed(
            f"只有 status='applied' 的 Apply 可以提交（当前 {record['status']}）",
            latest=record,
        )
    return record


def _load_commit(db, tenant_id: str, session_id: str, commit_id: str) -> dict[str, Any]:
    row = repository.get_commit(db, tenant_id, session_id, commit_id)
    if row is None:
        raise ApplyTargetInvalid("Commit 记录不存在或不属于当前会话")
    return repository.commit_row(row)


def _checked_authorization(
    db, tenant_id: str, session_id: str, authorization_id: str
) -> dict[str, Any]:
    """Commit / Merge 复用 Apply 时的授权链：必须仍是最新放行且指纹未漂移。"""
    latest = repository.latest_authorization(db, tenant_id, session_id)
    if latest is None or str(latest["id"]) != str(authorization_id):
        raise AuthorizationSuperseded(
            "交付授权已被更新的记录替换或撤销，请重新确认后再提交",
            latest=repository.authorization_row(latest) if latest else None,
        )
    record = repository.authorization_row(latest)
    gate = _gate_brief(db, tenant_id, session_id)
    if record["gateFingerprint"] != gate["fingerprint"]:
        raise GateFingerprintConflict(
            "门禁状态在授权后发生变化，必须重新确认交付授权", latest=gate
        )
    return record


def _gate_brief(db, tenant_id: str, session_id: str) -> dict[str, Any]:
    from services.change_review.delivery import gate as gate_module

    gate = gate_module.evaluate_gate(db, tenant_id, session_id)
    return {
        "sessionId": gate["sessionId"],
        "digestId": gate["digestId"],
        "ready": gate["ready"],
        "fingerprint": gate["fingerprint"],
        "summary": gate["summary"],
        "blockers": gate["blockers"],
    }


def _applied_files(db, tenant_id: str, apply_id: str) -> list[dict[str, Any]]:
    rows = repository.apply_files(db, tenant_id, apply_id)
    return [row for row in rows if row["status"] in ("applied", "already_applied")]


# --------------------------------------------------------------------------- #
# Commit
# --------------------------------------------------------------------------- #


def execute_commit(
    db,
    *,
    tenant_id: str,
    session_id: str,
    actor_user_id: str,
    apply_id: str,
    message: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """把 Apply 写入的文件提交为一个 Worktree commit（设备端受控 git）。"""
    apply_module._load_session(db, tenant_id, session_id)
    if not service.can_authorize(
        db, tenant_id=tenant_id, session_id=session_id, user_id=actor_user_id
    ):
        raise NotPermitted("只有租户管理员或会话创建者可以提交交付")
    text = (message or "").strip()
    if not text:
        raise InvalidAuthorization("提交说明不能为空")
    if len(text) > 2000:
        raise InvalidAuthorization("提交说明不能超过 2000 字符")

    apply_record = _load_apply(db, tenant_id, session_id, apply_id)
    authorization = _checked_authorization(
        db, tenant_id, session_id, apply_record["authorizationId"]
    )
    if apply_record["gateFingerprint"] != authorization["gateFingerprint"]:
        raise GateFingerprintConflict(
            "Apply 与当前授权的门禁指纹不一致，请重新走 Apply → Commit 链路"
        )

    payload = {
        "sessionId": session_id,
        "applyId": apply_id,
        "message": text,
        "actorUserId": actor_user_id,
    }
    request_hash = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
    existing = repository.find_commit_by_hash(db, tenant_id, request_hash)
    if existing is not None:
        return {"commit": repository.commit_row(existing), "reused": True}

    target = apply_module.load_target(db, tenant_id, apply_record["worktreeId"])
    target["tenantId"] = tenant_id
    context = apply_module._execution_context(target)
    files = _applied_files(db, tenant_id, apply_id)
    if not files:
        raise ApplyFailed("Apply 记录没有可提交的文件", latest=apply_record)
    try:
        result = apply_module._device_call(
            tenant_id,
            target["deviceId"],
            context,
            "local_git_commit",
            {
                "message": text,
                "paths": [item["path"] for item in files],
                "expected_head": target["baseCommit"],
            },
        )
    except Exception as error:  # noqa: BLE001 - 设备错误统一转 409 留痕
        raise ApplyFailed(f"设备提交失败：{error}", latest=apply_record) from None

    commit_hash = str(result.get("commit") or "")
    parent = str(result.get("parent") or "")
    branch = str(result.get("branch") or target["branch"])
    if len(commit_hash) != 40:
        raise ApplyFailed("设备返回的 commit id 无效", latest=apply_record)
    try:
        db.execute("SAVEPOINT delivery_commit_insert")
        row = repository.insert_commit(
            db,
            tenant_id=tenant_id,
            session_id=session_id,
            digest_id=apply_record["digestId"],
            apply_id=apply_id,
            authorization_id=apply_record["authorizationId"],
            gate_fingerprint=authorization["gateFingerprint"],
            worktree_id=apply_record["worktreeId"],
            device_id=target["deviceId"],
            branch=branch,
            parent_head=parent or target["baseCommit"],
            commit_hash=commit_hash,
            message=text,
            file_count=len(files),
            actor_user_id=actor_user_id,
            request_id=request_id,
            request_hash=request_hash,
        )
        db.execute("RELEASE SAVEPOINT delivery_commit_insert")
    except Exception as error:  # noqa: BLE001 - 并发同 hash 统一转复用
        db.execute("ROLLBACK TO SAVEPOINT delivery_commit_insert")
        if is_integrity_error(error):
            raced = repository.find_commit_by_hash(db, tenant_id, request_hash)
            if raced is not None:
                return {"commit": repository.commit_row(raced), "reused": True}
        raise
    # HEAD 前进后回写 base_commit，让后续受控设备调用的校验继续成立。
    db.execute(
        "UPDATE agent_worktrees SET base_commit=?, updated_at=now() "
        "WHERE tenant_id=? AND id=?",
        (commit_hash, tenant_id, apply_record["worktreeId"]),
    )
    # E2E-06-01a：提交是交付链路的成功经验来源。
    publisher.emit(
        db,
        tenant_id=tenant_id,
        source_type="delivery_commit",
        source_id=str(row["id"]),
        event="delivery.committed",
        summary={
            "branch": branch,
            "file_count": len(files),
            "parent_matches_expected": (parent or target["baseCommit"]) == target["baseCommit"],
        },
        project_id=target["projectId"],
        session_id=session_id,
        worktree_id=apply_record["worktreeId"],
        actor_user_id=actor_user_id,
    )
    db.commit()
    stored = repository.get_commit(db, tenant_id, session_id, str(row["id"]))
    return {"commit": repository.commit_row(stored), "reused": False}


# --------------------------------------------------------------------------- #
# CI（本地受控校验门禁）
# --------------------------------------------------------------------------- #


def run_ci(
    db,
    *,
    tenant_id: str,
    session_id: str,
    actor_user_id: str,
    commit_id: str,
    request_id: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """逐文件比对 HEAD 内容 SHA-256 与 Apply 计划，记录真实校验结果。

    同一 commit 允许多次校验（设备临时故障、人工修复后重跑）：未提供
    ``Idempotency-Key`` 时每次都新增记录，最新一条作为 merge 门禁；
    提供了则按 key 幂等重放。
    """
    apply_module._load_session(db, tenant_id, session_id)
    if not service.can_authorize(
        db, tenant_id=tenant_id, session_id=session_id, user_id=actor_user_id
    ):
        raise NotPermitted("只有租户管理员或会话创建者可以执行交付校验")
    commit = _load_commit(db, tenant_id, session_id, commit_id)
    if commit["status"] != "committed":
        raise ApplyFailed("只有已提交的 commit 可以执行校验", latest=commit)

    payload: dict[str, Any] = {
        "sessionId": session_id,
        "commitId": commit_id,
        "kind": "ci",
    }
    if (idempotency_key or "").strip():
        payload["key"] = idempotency_key.strip()[:128]
    else:
        payload["nonce"] = uuid.uuid4().hex
    request_hash = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
    existing = repository.find_ci_by_hash(db, tenant_id, request_hash)
    if existing is not None:
        return {"ci": repository.ci_row(existing), "reused": True}

    target = apply_module.load_target(db, tenant_id, commit["worktreeId"])
    target["tenantId"] = tenant_id
    context = apply_module._execution_context(target)
    files = _applied_files(db, tenant_id, commit["applyId"])
    checks: list[dict[str, Any]] = []
    failures = 0
    for item in files:
        path = item["path"]
        expected = item["afterSha256"]
        try:
            result = apply_module._device_call(
                tenant_id, target["deviceId"], context,
                "local_read_file", {"path": path},
            )
            actual = hashlib.sha256(
                str(result.get("content") or "").encode("utf-8")
            ).hexdigest()
            ok = actual == expected
            error = ""
        except Exception as error:  # noqa: BLE001 - 读取失败按校验失败留痕
            actual = ""
            ok = False
            error = str(error)[:500]
        if not ok:
            failures += 1
        checks.append(
            {
                "path": path,
                "expectedSha256": expected,
                "actualSha256": actual,
                "ok": ok,
                "error": error,
            }
        )
    result_value = "verified" if failures == 0 else "failed"
    try:
        db.execute("SAVEPOINT delivery_ci_insert")
        row = repository.insert_ci_run(
            db,
            tenant_id=tenant_id,
            session_id=session_id,
            commit_id=commit_id,
            worktree_id=commit["worktreeId"],
            device_id=target["deviceId"],
            result=result_value,
            checks=checks,
            error="" if failures == 0 else f"{failures} 个文件校验失败",
            actor_user_id=actor_user_id,
            request_id=request_id,
            request_hash=request_hash,
        )
        db.execute("RELEASE SAVEPOINT delivery_ci_insert")
        # E2E-06-01a：校验结果（通过/不通过）都是经验证据。
        publisher.emit(
            db,
            tenant_id=tenant_id,
            source_type="delivery_ci_run",
            source_id=str(row["id"]),
            event="delivery.ci_verified" if result_value == "verified" else "delivery.ci_failed",
            summary={
                "result": result_value,
                "checks": len(checks),
                "failed": failures,
            },
            project_id=target["projectId"],
            session_id=session_id,
            worktree_id=commit["worktreeId"],
            actor_user_id=actor_user_id,
        )
        db.commit()
    except Exception as error:  # noqa: BLE001
        db.execute("ROLLBACK TO SAVEPOINT delivery_ci_insert")
        if is_integrity_error(error):
            raced = repository.find_ci_by_hash(db, tenant_id, request_hash)
            if raced is not None:
                return {"ci": repository.ci_row(raced), "reused": True}
        raise
    stored = repository.latest_ci_run(db, tenant_id, commit_id)
    ci = repository.ci_row(stored)
    if ci["result"] != "verified":
        raise ApplyFailed("交付校验未通过，不能合并", latest=ci)
    return {"ci": ci, "reused": False}


# --------------------------------------------------------------------------- #
# Merge
# --------------------------------------------------------------------------- #


def execute_merge(
    db,
    *,
    tenant_id: str,
    session_id: str,
    actor_user_id: str,
    commit_id: str,
    target_branch: str,
    message: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """把 Worktree 分支 --no-ff 合并回目标分支（设备端受控 git）。"""
    apply_module._load_session(db, tenant_id, session_id)
    if not service.can_authorize(
        db, tenant_id=tenant_id, session_id=session_id, user_id=actor_user_id
    ):
        raise NotPermitted("只有租户管理员或会话创建者可以合并交付")
    text = (message or "").strip()
    if not text:
        raise InvalidAuthorization("合并说明不能为空")
    if len(text) > 2000:
        raise InvalidAuthorization("合并说明不能超过 2000 字符")
    branch_name = (target_branch or "").strip()
    if not _valid_branch(branch_name):
        raise ApplyTargetInvalid("目标分支名不合法")

    commit = _load_commit(db, tenant_id, session_id, commit_id)
    if commit["status"] != "committed":
        raise ApplyFailed("只有已提交的 commit 可以合并", latest=commit)
    ci = repository.latest_ci_run(db, tenant_id, commit_id)
    if ci is None:
        raise ApplyFailed("合并前必须先通过交付校验（CI）", latest=commit)
    ci_record = repository.ci_row(ci)
    if ci_record["result"] != "verified":
        raise ApplyFailed("交付校验未通过，不能合并", latest=ci_record)

    payload = {
        "sessionId": session_id,
        "commitId": commit_id,
        "targetBranch": branch_name,
        "actorUserId": actor_user_id,
    }
    request_hash = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
    existing = repository.find_merge_by_hash(db, tenant_id, request_hash)
    if existing is not None:
        return {"merge": repository.merge_row(existing), "reused": True}

    target = apply_module.load_target(db, tenant_id, commit["worktreeId"])
    target["tenantId"] = tenant_id
    context = apply_module._execution_context(target)
    try:
        result = apply_module._device_call(
            tenant_id,
            target["deviceId"],
            context,
            "local_git_merge",
            {
                "target_branch": branch_name,
                "expected_head": commit["commitHash"],
                "message": text,
            },
        )
    except Exception as error:  # noqa: BLE001 - 设备错误（含冲突 abort）统一转 409
        raise ApplyFailed(f"设备合并失败：{error}", latest=commit) from None

    head_after = str(result.get("head") or "")
    if len(head_after) != 40:
        raise ApplyFailed("设备返回的合并 HEAD 无效", latest=commit)
    try:
        db.execute("SAVEPOINT delivery_merge_insert")
        row = repository.insert_merge(
            db,
            tenant_id=tenant_id,
            session_id=session_id,
            commit_id=commit_id,
            ci_run_id=ci_record["id"],
            worktree_id=commit["worktreeId"],
            device_id=target["deviceId"],
            target_branch=branch_name,
            branch=commit["branch"],
            merged_commit=commit["commitHash"],
            head_after=head_after,
            message=text,
            actor_user_id=actor_user_id,
            request_id=request_id,
            request_hash=request_hash,
        )
        db.execute("RELEASE SAVEPOINT delivery_merge_insert")
    except Exception as error:  # noqa: BLE001
        db.execute("ROLLBACK TO SAVEPOINT delivery_merge_insert")
        if is_integrity_error(error):
            raced = repository.find_merge_by_hash(db, tenant_id, request_hash)
            if raced is not None:
                return {"merge": repository.merge_row(raced), "reused": True}
        raise
    db.execute(
        "UPDATE agent_worktrees SET status='completed', updated_at=now() "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, commit["worktreeId"]),
    )
    # E2E-06-01a：合并成功是整条交付链路的终态证据。
    publisher.emit(
        db,
        tenant_id=tenant_id,
        source_type="delivery_merge",
        source_id=str(row["id"]),
        event="delivery.merged",
        summary={
            "target_branch": branch_name,
            "source_branch": commit["branch"],
            "merged_commit": commit["commitHash"],
            "head_after": head_after,
            "ci_run_id": ci_record["id"],
        },
        project_id=target["projectId"],
        session_id=session_id,
        worktree_id=commit["worktreeId"],
        actor_user_id=actor_user_id,
    )
    db.commit()
    stored = db.execute(
        "SELECT * FROM change_review_delivery_merges WHERE tenant_id=? AND id=?",
        (tenant_id, str(row["id"])),
    ).fetchone()
    return {"merge": repository.merge_row(stored), "reused": False}


def history(db, *, tenant_id: str, session_id: str) -> dict[str, Any]:
    apply_module._load_session(db, tenant_id, session_id)
    commits = db.execute(
        "SELECT * FROM change_review_delivery_commits WHERE tenant_id=? AND session_id=? "
        "ORDER BY created_at DESC, id DESC LIMIT 20",
        (tenant_id, session_id),
    ).fetchall()
    items = []
    for row in commits:
        item = repository.commit_row(row)
        ci = repository.latest_ci_run(db, tenant_id, item["id"])
        item["ci"] = repository.ci_row(ci) if ci else None
        merges = db.execute(
            "SELECT * FROM change_review_delivery_merges WHERE tenant_id=? AND commit_id=? "
            "ORDER BY created_at DESC, id DESC LIMIT 5",
            (tenant_id, item["id"]),
        ).fetchall()
        item["merges"] = [repository.merge_row(merge) for merge in merges]
        items.append(item)
    return {"sessionId": session_id, "items": items}


__all__ = [
    "execute_commit",
    "execute_merge",
    "history",
    "run_ci",
]
