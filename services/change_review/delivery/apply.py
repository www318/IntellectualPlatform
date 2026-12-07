"""E2E-05c：把已授权的审查 Diff 受控应用到设备本地 Worktree。

设计约束：
* 唯一放行依据是 05b 的交付授权：``authorization_id`` 必须是最新一条记录、
  动作必须是 APPROVE / WAIVE，且重新评估的门禁指纹与授权时完全一致；
* 先出计划、再写入：计划通过设备只读工具读取目标文件，服务端模拟 hunk 匹配，
  给出 before/after SHA-256 与冲突项；写入时把 before SHA-256 作为设备侧
  ``expected_sha256``，文件在计划之后被改动会直接拒绝，不会覆盖用户内容；
* 追加式 Apply 记录：每次真正尝试都新增一行，逐文件记录结果与备份凭证；
* 不执行 git commit / CI，也不修改任何审查决策。
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from services.api.database import is_integrity_error
from services.agent_runtime.files_scope import (
    FilesScopeError,
    ScopeDecision,
    authorize,
    normalize_path,
    normalize_scope,
    record_decision,
)
from services.change_review.delivery import gate as gate_module
from services.change_review.delivery import repository, service
from services.change_review.delivery.exceptions import (
    ApplyFailed,
    ApplyInProgress,
    ApplyPlanChanged,
    ApplyPlanConflict,
    ApplyTargetInvalid,
    AuthorizationNotFound,
    AuthorizationSuperseded,
    GateFingerprintConflict,
    GateNotReady,
    InvalidAuthorization,
    NotPermitted,
    SessionNotFound,
)
from services.experience import publisher

GRANTING_ACTIONS = ("APPROVE", "WAIVE")
APPLICABLE_WORKTREE_STATUSES = {"ready", "completed"}
APPLYABLE_CHANGE_KINDS = {"modified", "added"}
DEVICE_TIMEOUT_MS = 60_000
#: 超过这个时长仍停留在 applying 的记录视为进程中断，允许新的尝试接管。
STALE_APPLY_AFTER = timedelta(minutes=15)

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class DiffError(ValueError):
    """Diff 无法安全应用；``code`` 会出现在计划里。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Hunk:
    old: str
    new: str


@dataclass(frozen=True)
class ParsedDiff:
    hunks: tuple[Hunk, ...]
    added_only: bool
    final_newline: bool
    additions: int
    deletions: int


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# --------------------------------------------------------------------------- #
# Diff 解析与匹配（与设备端 local_apply_patch 的语义保持一致）
# --------------------------------------------------------------------------- #


def parse_unified_diff(diff: str) -> ParsedDiff:
    """解析 git unified diff；hunk 行数与头部不一致时判定为截断。"""
    text = diff or ""
    if not text.strip():
        raise DiffError("NO_DIFF", "变更快照没有可应用的 Diff")
    added_only = "--- /dev/null" in text
    hunks: list[Hunk] = []
    additions = deletions = 0
    final_newline = True
    lines = text.split("\n")
    index = 0
    while index < len(lines):
        header = _HUNK.match(lines[index])
        if header is None:
            index += 1
            continue
        old_count = int(header.group(2) or 1)
        new_count = int(header.group(4) or 1)
        old_parts: list[str] = []
        new_parts: list[str] = []
        old_seen = new_seen = 0
        last_prefix = ""
        index += 1
        while index < len(lines):
            line = lines[index]
            if _HUNK.match(line):
                break
            if line.startswith("\\"):
                if last_prefix == "+":
                    final_newline = False
                index += 1
                continue
            if not line:
                index += 1
                break
            prefix, body = line[0], line[1:]
            if prefix == " ":
                old_parts.append(body)
                new_parts.append(body)
                old_seen += 1
                new_seen += 1
            elif prefix == "-":
                old_parts.append(body)
                old_seen += 1
                deletions += 1
            elif prefix == "+":
                new_parts.append(body)
                new_seen += 1
                additions += 1
            else:
                break
            last_prefix = prefix
            index += 1
        if old_seen != old_count or new_seen != new_count:
            raise DiffError(
                "DIFF_INCOMPLETE",
                "Diff 不完整（可能被截断），不能作为写入依据",
            )
        hunks.append(Hunk(old="\n".join(old_parts), new="\n".join(new_parts)))
    if not hunks:
        raise DiffError("NO_HUNKS", "Diff 没有可应用的 hunk")
    return ParsedDiff(tuple(hunks), added_only, final_newline, additions, deletions)


def added_content(parsed: ParsedDiff) -> str:
    """新增文件的目标内容；保留原文件是否以换行结尾。"""
    parts: list[str] = []
    for hunk in parsed.hunks:
        if hunk.new:
            parts.extend(hunk.new.split("\n"))
    content = "\n".join(parts)
    if parsed.final_newline and content:
        content += "\n"
    return content


def _split_lines(text: str) -> list[str]:
    parts = text.split("\n")
    if parts and parts[-1] == "":
        parts.pop()
    return [part[:-1] if part.endswith("\r") else part for part in parts]


def _normalized(lines: list[str]) -> list[tuple[int, str]]:
    return [(index, line.strip()) for index, line in enumerate(lines) if line.strip()]


def _replace_normalized(content: str, old: str, new: str) -> tuple[str | None, str | None]:
    old_norm = _normalized(_split_lines(old))
    if not old_norm:
        return None, "HUNK_MISMATCH"
    content_lines = _split_lines(content)
    content_norm = _normalized(content_lines)
    starts: list[int] = []
    for start in range(0, len(content_norm) - len(old_norm) + 1):
        if all(
            content_norm[start + offset][1] == value
            for offset, (_, value) in enumerate(old_norm)
        ):
            starts.append(start)
    if len(starts) > 1:
        return None, "AMBIGUOUS_CONTEXT"
    if not starts:
        return None, "HUNK_MISMATCH"
    start = starts[0]
    first = content_norm[start][0]
    last = content_norm[start + len(old_norm) - 1][0]
    newline = "\r\n" if "\r\n" in content else "\n"
    rebuilt = content_lines[:first] + _split_lines(new) + content_lines[last + 1 :]
    result = newline.join(rebuilt)
    if content.endswith("\n"):
        result += newline
    return result, None


def apply_hunks(content: str, hunks: tuple[Hunk, ...]) -> tuple[str | None, str | None]:
    """按设备端规则模拟一次 patch；返回 (新内容, 冲突代码)。"""
    current = content
    for hunk in hunks:
        if not hunk.old:
            return None, "NO_CONTEXT"
        positions = current.count(hunk.old)
        if positions == 1:
            current = current.replace(hunk.old, hunk.new, 1)
            continue
        if positions > 1:
            return None, "AMBIGUOUS_CONTEXT"
        current, code = _replace_normalized(current, hunk.old, hunk.new)
        if code:
            return None, code
        assert current is not None
    if current == content:
        return None, "NO_CHANGE"
    return current, None


# --------------------------------------------------------------------------- #
# 目标与授权
# --------------------------------------------------------------------------- #


def _load_session(db, tenant_id: str, session_id: str) -> dict[str, Any]:
    row = db.execute(
        "SELECT id,digest_id,status,created_by FROM change_review_sessions "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, session_id),
    ).fetchone()
    if row is None:
        raise SessionNotFound("审查会话不存在或不属于当前租户")
    return {
        "id": str(row["id"]),
        "digestId": str(row["digest_id"]),
        "status": row["status"],
        "createdBy": str(row["created_by"]) if row["created_by"] else None,
    }


def load_target(
    db,
    tenant_id: str,
    worktree_id: str,
    allowed_statuses: set[str] | None = None,
    status_error: str = "Worktree 当前状态不允许 Apply",
) -> dict[str, Any]:
    """Worktree / 设备 / 工作区 / 仓库必须全部属于当前租户且仍可用。"""
    row = db.execute(
        "SELECT w.id,w.project_id,w.repository_id,w.workspace_id,w.task_id,w.device_id,"
        "w.branch,w.path,w.base_commit,w.status,d.status AS device_status,"
        "pw.status AS workspace_status,pw.git_root,t.files_scope,pr.repository_identity "
        "FROM agent_worktrees w "
        "JOIN devices d ON d.id=w.device_id AND d.tenant_id=w.tenant_id "
        "JOIN project_workspaces pw ON pw.id=w.workspace_id AND pw.tenant_id=w.tenant_id "
        "AND pw.device_id::text=w.device_id::text "
        "JOIN tasks t ON t.id=w.task_id AND t.tenant_id=w.tenant_id "
        "JOIN project_repositories pr ON pr.id=w.repository_id AND pr.tenant_id=w.tenant_id "
        "WHERE w.id=? AND w.tenant_id=?",
        (worktree_id, tenant_id),
    ).fetchone()
    if row is None:
        raise ApplyTargetInvalid("Worktree 不存在或不属于当前租户")
    if str(row["device_status"]) != "active":
        raise ApplyTargetInvalid("Worktree 设备未激活")
    if str(row["workspace_status"]) not in {"active", "dirty"}:
        raise ApplyTargetInvalid("Worktree 工作区当前不可用")
    statuses = allowed_statuses or APPLICABLE_WORKTREE_STATUSES
    if str(row["status"]) not in statuses:
        raise ApplyTargetInvalid(status_error)
    if not row["files_scope"]:
        raise ApplyTargetInvalid("Task 未配置 files_scope，不能执行受控 Apply")
    try:
        scope = normalize_scope(row["files_scope"])
    except FilesScopeError as error:
        raise ApplyTargetInvalid("Task files_scope 无效") from error
    return {
        "worktreeId": str(row["id"]),
        "projectId": str(row["project_id"]),
        "repositoryId": str(row["repository_id"]),
        "workspaceId": str(row["workspace_id"]),
        "taskId": str(row["task_id"]),
        "deviceId": str(row["device_id"]),
        "branch": str(row["branch"]),
        "baseCommit": str(row["base_commit"]),
        "status": str(row["status"]),
        "path": str(row["path"]),
        "gitRoot": str(row["git_root"]),
        "repositoryIdentity": str(row["repository_identity"]),
        "scope": scope,
    }


def _execution_context(target: dict[str, Any]) -> dict[str, Any]:
    """设备侧上下文只来自服务端校验过的 Worktree 行，绝不取请求参数。"""
    return {
        "worktree_id": target["worktreeId"],
        "project_id": target["projectId"],
        "repository_id": target["repositoryId"],
        "repository_identity": target["repositoryIdentity"],
        "workspace_id": target["workspaceId"],
        "task_id": target["taskId"],
        "device_id": target["deviceId"],
        "path": target["path"],
        "git_root": target["gitRoot"],
        "branch": target["branch"],
        "base_commit": target["baseCommit"],
        "files_scope": target["scope"],
    }


def _device_call(
    tenant_id: str,
    device_id: str,
    execution_context: dict[str, Any],
    tool: str,
    arguments: dict[str, Any],
) -> Any:
    from services.agent_runtime.device_tools import call_device_tool

    return call_device_tool(
        tenant_id,
        tool,
        arguments,
        timeout_ms=DEVICE_TIMEOUT_MS,
        device_id=device_id,
        execution_context=execution_context,
    )


def _is_missing_file(error: Exception) -> bool:
    return "does not exist" in str(error).lower()


def _load_authorization(
    db, *, tenant_id: str, session_id: str, authorization_id: str
) -> dict[str, Any]:
    row = db.execute(
        "SELECT * FROM change_review_delivery_authorizations "
        "WHERE tenant_id=? AND session_id=? AND id=?",
        (tenant_id, session_id, authorization_id),
    ).fetchone()
    if row is None:
        raise AuthorizationNotFound("交付授权不存在或不属于当前会话")
    latest = repository.latest_authorization(db, tenant_id, session_id)
    if latest is None or str(latest["id"]) != str(authorization_id):
        raise AuthorizationSuperseded(
            "该授权已被更新的记录替换或撤销，请重新确认交付授权",
            latest=repository.authorization_row(latest) if latest else None,
        )
    record = repository.authorization_row(row)
    if record["action"] not in GRANTING_ACTIONS:
        raise AuthorizationSuperseded("该记录不是放行动作，不能执行 Apply")
    return record


def _check_gate(db, tenant_id: str, session_id: str, authorization: dict[str, Any]) -> None:
    gate = gate_module.evaluate_gate(db, tenant_id, session_id)
    brief = {
        "sessionId": gate["sessionId"],
        "digestId": gate["digestId"],
        "decisionRunId": gate["decisionRunId"],
        "ready": gate["ready"],
        "fingerprint": gate["fingerprint"],
        "summary": gate["summary"],
        "blockers": gate["blockers"],
    }
    if authorization["gateFingerprint"] != gate["fingerprint"]:
        raise GateFingerprintConflict(
            "门禁状态在授权后发生变化，必须重新确认交付授权", latest=brief
        )
    if authorization["digestId"] != gate["digestId"]:
        raise GateFingerprintConflict(
            "授权绑定的 Digest 与当前会话不一致", latest=brief
        )
    if authorization["action"] == "APPROVE" and not gate["ready"]:
        raise GateNotReady("门禁未通过，APPROVE 授权不能执行 Apply", latest=brief)
    if authorization["action"] == "WAIVE":
        waived = set(authorization["waivedBlockers"])
        uncovered = [
            item["code"] for item in gate["blockers"] if item["code"] not in waived
        ]
        if uncovered:
            raise GateNotReady(
                f"存在未豁免的阻断项：{', '.join(uncovered)}", latest=brief
            )


def _digest_files(db, tenant_id: str, digest_id: str) -> list[dict[str, Any]]:
    row = db.execute(
        "SELECT digest FROM change_digests WHERE tenant_id=? AND id=?",
        (tenant_id, digest_id),
    ).fetchone()
    if row is None:
        raise SessionNotFound("变更快照不存在")
    digest = row["digest"]
    if isinstance(digest, str):
        try:
            digest = json.loads(digest)
        except json.JSONDecodeError:
            digest = {}
    files = digest.get("files") if isinstance(digest, dict) else None
    return [item for item in (files or []) if isinstance(item, dict)]


# --------------------------------------------------------------------------- #
# 计划
# --------------------------------------------------------------------------- #


def _file_item(
    *,
    path: str,
    kind: str,
    state: str,
    conflict_code: str | None,
    reason: str,
    before_sha: str = "",
    after_sha: str = "",
    hunks: int = 0,
    additions: int = 0,
    deletions: int = 0,
) -> dict[str, Any]:
    return {
        "path": path,
        "changeKind": kind,
        "state": state,
        "conflictCode": conflict_code,
        "reason": reason,
        "beforeSha256": before_sha,
        "afterSha256": after_sha,
        "hunks": hunks,
        "additions": additions,
        "deletions": deletions,
    }


def _prior_after_sha(
    prior: dict[str, Any], digest_id: str, path: str
) -> str:
    if not prior or prior.get("digestId") != digest_id:
        return ""
    for item in prior.get("files") or []:
        if isinstance(item, dict) and item.get("path") == path:
            return str(item.get("afterSha256") or "")
    return ""


def _plan_file(
    *,
    raw: dict[str, Any],
    target: dict[str, Any],
    prior: dict[str, Any],
    digest_id: str,
) -> dict[str, Any]:
    relative = str(raw.get("path") or "").strip()
    try:
        path = normalize_path(relative)
    except FilesScopeError as error:
        return _file_item(
            path=relative or "(empty)",
            kind="unknown",
            state="conflict",
            conflict_code="INVALID_PATH",
            reason=str(error),
        )
    decision = authorize(target["scope"], path, "write")
    if not decision.allowed:
        return _file_item(
            path=path,
            kind="unknown",
            state="conflict",
            conflict_code="OUT_OF_SCOPE",
            reason=decision.reason or "路径不在 files_scope 允许范围内",
        )

    declared = str(raw.get("status") or "modified").strip().lower()
    try:
        parsed = parse_unified_diff(str(raw.get("diff") or ""))
    except DiffError as error:
        return _file_item(
            path=path,
            kind=declared if declared in APPLYABLE_CHANGE_KINDS else "unsupported",
            state="conflict",
            conflict_code=error.code,
            reason=str(error),
        )
    kind = "added" if parsed.added_only else declared
    if kind not in APPLYABLE_CHANGE_KINDS:
        return _file_item(
            path=path,
            kind=kind or "unsupported",
            state="conflict",
            conflict_code="UNSUPPORTED_CHANGE",
            reason="本阶段只支持修改与新增文件；删除/重命名留给后续交付步骤",
            hunks=len(parsed.hunks),
            additions=parsed.additions,
            deletions=parsed.deletions,
        )

    context = _execution_context(target)
    try:
        result = _device_call(
            target["tenantId"], target["deviceId"], context, "local_read_file", {"path": path}
        )
    except Exception as error:  # noqa: BLE001 - 设备错误统一转为计划冲突
        if _is_missing_file(error):
            current = None
        else:
            return _file_item(
                path=path,
                kind=kind,
                state="conflict",
                conflict_code="DEVICE_ERROR",
                reason=str(error)[:500],
                hunks=len(parsed.hunks),
                additions=parsed.additions,
                deletions=parsed.deletions,
            )
    else:
        current = str(result.get("content") or "") if isinstance(result, dict) else ""

    base = {
        "kind": kind,
        "hunks": len(parsed.hunks),
        "additions": parsed.additions,
        "deletions": parsed.deletions,
    }
    if kind == "added":
        content = added_content(parsed)
        target_sha = _sha256(content)
        if current is not None:
            if _sha256(current) == target_sha:
                return _file_item(
                    path=path,
                    **base,
                    state="already_applied",
                    conflict_code=None,
                    reason="新增文件已存在且内容一致",
                    before_sha=_sha256(current),
                    after_sha=target_sha,
                )
            return _file_item(
                path=path,
                **base,
                state="conflict",
                conflict_code="FILE_EXISTS",
                reason="计划新增的文件在 Worktree 中已存在且内容不同",
                before_sha=_sha256(current),
            )
        return _file_item(
            path=path,
            **base,
            state="ready",
            conflict_code=None,
            reason="新增文件",
            after_sha=target_sha,
        )

    if current is None:
        return _file_item(
            path=path,
            **base,
            state="conflict",
            conflict_code="MISSING_FILE",
            reason="计划修改的文件在 Worktree 中不存在",
        )
    before_sha = _sha256(current)
    prior_after = _prior_after_sha(prior, digest_id, path)
    if prior_after and prior_after == before_sha:
        return _file_item(
            path=path,
            **base,
            state="already_applied",
            conflict_code=None,
            reason="上一次 Apply 已写入该文件，内容一致",
            before_sha=before_sha,
            after_sha=prior_after,
        )
    updated, code = apply_hunks(current, parsed.hunks)
    if code or updated is None:
        return _file_item(
            path=path,
            **base,
            state="conflict",
            conflict_code=code or "HUNK_MISMATCH",
            reason="Diff 的旧文本与 Worktree 当前内容不一致",
            before_sha=before_sha,
        )
    return _file_item(
        path=path,
        **base,
        state="ready",
        conflict_code=None,
        reason="可应用",
        before_sha=before_sha,
        after_sha=_sha256(updated),
    )


def _build_plan(
    db, *, tenant_id: str, session_id: str, worktree_id: str
) -> dict[str, Any]:
    session = _load_session(db, tenant_id, session_id)
    target = load_target(db, tenant_id, worktree_id)
    target["tenantId"] = tenant_id
    digest_files = _digest_files(db, tenant_id, session["digestId"])
    prior = repository.latest_plan_snapshot(db, tenant_id, session_id, worktree_id)

    items: list[dict[str, Any]] = []
    device_failed = ""
    for raw in sorted(digest_files, key=lambda item: str(item.get("path") or "")):
        if device_failed:
            relative = str(raw.get("path") or "").strip()
            try:
                path = normalize_path(relative)
            except FilesScopeError:
                path = relative or "(empty)"
            items.append(
                _file_item(
                    path=path,
                    kind="unknown",
                    state="conflict",
                    conflict_code="DEVICE_ERROR",
                    reason=f"设备不可用，未继续探测：{device_failed}"[:500],
                )
            )
            continue
        item = _plan_file(
            raw=raw, target=target, prior=prior, digest_id=session["digestId"]
        )
        if item["conflictCode"] == "DEVICE_ERROR":
            device_failed = item["reason"]
        items.append(item)

    errors: list[dict[str, str]] = []
    if not digest_files:
        errors.append({"code": "NO_FILES", "detail": "变更快照没有可交付的文件"})
    conflicts = [item for item in items if item["state"] == "conflict"]
    ready = not errors and not conflicts
    summary = {
        "files": len(items),
        "ready": sum(1 for item in items if item["state"] == "ready"),
        "alreadyApplied": sum(
            1 for item in items if item["state"] == "already_applied"
        ),
        "conflicts": len(conflicts),
        "additions": sum(item["additions"] for item in items),
        "deletions": sum(item["deletions"] for item in items),
    }
    identity = {
        "sessionId": session_id,
        "digestId": session["digestId"],
        "worktreeId": worktree_id,
        "deviceId": target["deviceId"],
        "files": [
            {
                "path": item["path"],
                "changeKind": item["changeKind"],
                "state": item["state"],
                "beforeSha256": item["beforeSha256"],
                "afterSha256": item["afterSha256"],
                "conflictCode": item["conflictCode"],
            }
            for item in items
        ],
    }
    plan_hash = hashlib.sha256(_canonical(identity).encode("utf-8")).hexdigest()
    return {
        "sessionId": session_id,
        "digestId": session["digestId"],
        "worktreeId": worktree_id,
        "deviceId": target["deviceId"],
        "worktreeStatus": str(
            db.execute(
                "SELECT status FROM agent_worktrees WHERE tenant_id=? AND id=?",
                (tenant_id, worktree_id),
            ).fetchone()["status"]
        ),
        "planHash": plan_hash,
        "ready": ready,
        "summary": summary,
        "errors": errors,
        "files": items,
        "evaluatedAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }


def build_plan(
    db, *, tenant_id: str, session_id: str, worktree_id: str, user_id: str | None
) -> dict[str, Any]:
    """生成只读 Apply 计划；需要与授权相同的权限。"""
    _load_session(db, tenant_id, session_id)
    if not service.can_authorize(
        db, tenant_id=tenant_id, session_id=session_id, user_id=user_id
    ):
        raise NotPermitted("只有租户管理员或会话创建者可以生成 Apply 计划")
    return _build_plan(db, tenant_id=tenant_id, session_id=session_id, worktree_id=worktree_id)


# --------------------------------------------------------------------------- #
# 执行
# --------------------------------------------------------------------------- #


def _record_scope(
    db, *, tenant_id: str, target: dict[str, Any], path: str, allowed: bool, reason: str
) -> None:
    record_decision(
        db,
        tenant_id=tenant_id,
        run_id=None,
        task_id=target["taskId"],
        worktree_id=target["worktreeId"],
        device_id=target["deviceId"],
        operation="delivery_apply",
        decision=ScopeDecision(allowed, path, None if allowed else reason),
    )
    db.commit()


def _write_file(
    *,
    tenant_id: str,
    target: dict[str, Any],
    item: dict[str, Any],
    raw: dict[str, Any],
    context: dict[str, Any],
) -> dict[str, Any]:
    path = item["path"]
    if item["state"] == "already_applied":
        return {
            "path": path,
            "changeKind": item["changeKind"],
            "status": "already_applied",
            "beforeSha256": item["beforeSha256"],
            "afterSha256": item["afterSha256"],
            "backup": "",
            "error": "",
        }
    parsed = parse_unified_diff(str(raw.get("diff") or ""))
    if item["changeKind"] == "added":
        result = _device_call(
            tenant_id,
            target["deviceId"],
            context,
            "local_write_file",
            {"path": path, "content": added_content(parsed)},
        )
        backup = str(result.get("backup") or "") if isinstance(result, dict) else ""
        return {
            "path": path,
            "changeKind": "added",
            "status": "applied",
            "beforeSha256": "",
            "afterSha256": item["afterSha256"],
            "backup": backup,
            "error": "",
        }
    result = _device_call(
        tenant_id,
        target["deviceId"],
        context,
        "local_apply_patch",
        {
            "path": path,
            "edits": [{"old": hunk.old, "new": hunk.new} for hunk in parsed.hunks],
            "expected_sha256": item["beforeSha256"],
        },
    )
    backup = str(result.get("backup") or "") if isinstance(result, dict) else ""
    return {
        "path": path,
        "changeKind": "modified",
        "status": "applied",
        "beforeSha256": item["beforeSha256"],
        "afterSha256": item["afterSha256"],
        "backup": backup,
        "error": "",
    }


def execute(
    db,
    *,
    tenant_id: str,
    session_id: str,
    actor_user_id: str,
    authorization_id: str,
    worktree_id: str,
    plan_hash: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """校验授权与计划后写入 Worktree；返回追加式 Apply 记录。"""
    _load_session(db, tenant_id, session_id)
    if not service.can_authorize(
        db, tenant_id=tenant_id, session_id=session_id, user_id=actor_user_id
    ):
        raise NotPermitted("只有租户管理员或会话创建者可以执行 Apply")
    if not (plan_hash or "").strip():
        raise InvalidAuthorization("planHash 不能为空")
    authorization = _load_authorization(
        db, tenant_id=tenant_id, session_id=session_id, authorization_id=authorization_id
    )
    _check_gate(db, tenant_id, session_id, authorization)
    session = _load_session(db, tenant_id, session_id)
    if authorization["digestId"] != session["digestId"]:
        raise AuthorizationSuperseded("授权绑定的 Digest 与当前会话不一致")

    # 幂等重放必须先于重新规划：成功写入后 Worktree 已变化，重新生成的 planHash
    # 必然不同；同一请求重放应直接返回首次 Apply 的结果，而不是报“计划已变化”。
    payload = {
        "sessionId": session_id,
        "authorizationId": authorization_id,
        "worktreeId": worktree_id,
        "planHash": plan_hash,
        "actorUserId": actor_user_id,
    }
    request_hash = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
    existing = repository.find_apply_by_hash(db, tenant_id, request_hash)
    if existing is not None:
        return {
            "apply": repository.apply_row(existing),
            "files": repository.apply_files(db, tenant_id, str(existing["id"])),
            "reused": True,
        }

    plan = _build_plan(db, tenant_id=tenant_id, session_id=session_id, worktree_id=worktree_id)
    if plan["planHash"] != plan_hash:
        raise ApplyPlanChanged("计划已变化，请重新读取 Apply 计划后再确认", latest=plan)
    if not plan["ready"]:
        raise ApplyPlanConflict("计划中仍有冲突文件，不能执行 Apply", latest=plan)

    stale_before = datetime.now(UTC) - STALE_APPLY_AFTER
    repository.expire_stale_applies(
        db, tenant_id, session_id, authorization_id, stale_before
    )
    active = repository.active_applying(
        db, tenant_id, session_id, authorization_id, stale_before
    )
    if active is not None:
        raise ApplyInProgress(
            "同一授权已有进行中的 Apply", latest=repository.apply_row(active)
        )
    db.commit()

    target = load_target(db, tenant_id, worktree_id)
    target["tenantId"] = tenant_id
    context = _execution_context(target)
    try:
        db.execute("SAVEPOINT delivery_apply_insert")
        row = repository.insert_apply(
            db,
            tenant_id=tenant_id,
            session_id=session_id,
            digest_id=session["digestId"],
            authorization_id=authorization_id,
            gate_fingerprint=authorization["gateFingerprint"],
            worktree_id=worktree_id,
            device_id=target["deviceId"],
            plan_hash=plan_hash,
            plan_snapshot={
                "digestId": session["digestId"],
                "planHash": plan_hash,
                "files": plan["files"],
            },
            file_count=len(plan["files"]),
            actor_user_id=actor_user_id,
            request_id=request_id,
            request_hash=request_hash,
        )
        db.execute("RELEASE SAVEPOINT delivery_apply_insert")
        db.commit()
    except Exception as error:  # noqa: BLE001 - 并发同 hash 统一转复用
        db.execute("ROLLBACK TO SAVEPOINT delivery_apply_insert")
        if is_integrity_error(error):
            raced = repository.find_apply_by_hash(db, tenant_id, request_hash)
            if raced is not None:
                return {
                    "apply": repository.apply_row(raced),
                    "files": repository.apply_files(db, tenant_id, str(raced["id"])),
                    "reused": True,
                }
        raise

    apply_id = str(row["id"])
    digest_by_path = {
        str(item.get("path") or "").strip(): item for item in _digest_files(
            db, tenant_id, session["digestId"]
        )
    }
    applied = already = failed = 0
    failure = ""
    skip_reason = ""
    for item in plan["files"]:
        if skip_reason:
            repository.insert_apply_file(
                db,
                tenant_id=tenant_id,
                apply_id=apply_id,
                path=item["path"],
                change_kind=item["changeKind"],
                status="failed",
                before_sha256=item["beforeSha256"],
                after_sha256=item["afterSha256"],
                error=skip_reason,
            )
            failed += 1
            db.commit()
            continue
        _record_scope(
            db,
            tenant_id=tenant_id,
            target=target,
            path=item["path"],
            allowed=True,
            reason="",
        )
        try:
            record = _write_file(
                tenant_id=tenant_id,
                target=target,
                item=item,
                raw=digest_by_path.get(item["path"]) or {},
                context=context,
            )
        except Exception as error:  # noqa: BLE001 - 设备错误必须逐文件留痕
            message = str(error)[:2000] or "Apply 失败"
            repository.insert_apply_file(
                db,
                tenant_id=tenant_id,
                apply_id=apply_id,
                path=item["path"],
                change_kind=item["changeKind"],
                status="failed",
                before_sha256=item["beforeSha256"],
                after_sha256=item["afterSha256"],
                error=message,
            )
            failed += 1
            failure = failure or f"{item['path']}: {message}"
            skip_reason = "未执行：前序文件 Apply 失败"
            db.commit()
            continue
        repository.insert_apply_file(
            db,
            tenant_id=tenant_id,
            apply_id=apply_id,
            path=record["path"],
            change_kind=record["changeKind"],
            status=record["status"],
            before_sha256=record["beforeSha256"],
            after_sha256=record["afterSha256"],
            backup=record["backup"],
            error=record["error"],
        )
        if record["status"] == "already_applied":
            already += 1
        else:
            applied += 1
        db.commit()

    status = "applied" if failed == 0 else ("partial" if applied + already else "failed")
    repository.update_apply_status(
        db,
        tenant_id=tenant_id,
        apply_id=apply_id,
        status=status,
        applied=applied,
        already_applied=already,
        failed=failed,
        error=failure,
    )
    # E2E-06-01a：交付终态写入经验事件；失败不影响 Apply 结果。
    publisher.emit(
        db,
        tenant_id=tenant_id,
        source_type="delivery_apply",
        source_id=apply_id,
        event="delivery.applied" if status == "applied" else "delivery.apply_failed",
        summary={
            "status": status,
            "files": len(plan["files"]),
            "applied": applied,
            "already_applied": already,
            "failed": failed,
            "error_present": bool(failure),
        },
        project_id=target["projectId"],
        session_id=session_id,
        worktree_id=worktree_id,
        actor_user_id=actor_user_id,
    )
    db.commit()
    stored = repository.get_apply(db, tenant_id, session_id, apply_id)
    result = {
        "apply": repository.apply_row(stored),
        "files": repository.apply_files(db, tenant_id, apply_id),
        "reused": False,
    }
    if status != "applied":
        raise ApplyFailed("Apply 未完全成功，请按文件结果重试", latest=result)
    return result


def history(db, *, tenant_id: str, session_id: str, limit: int = 20) -> dict[str, Any]:
    _load_session(db, tenant_id, session_id)
    items = repository.list_applies(db, tenant_id, session_id, limit=limit)
    for item in items:
        item["files"] = repository.apply_files(db, tenant_id, item["id"])
    return {"sessionId": session_id, "items": items}


__all__ = [
    "DiffError",
    "apply_hunks",
    "added_content",
    "build_plan",
    "execute",
    "history",
    "load_target",
    "parse_unified_diff",
]
