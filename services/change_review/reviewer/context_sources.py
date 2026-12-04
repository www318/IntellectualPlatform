"""上下文数据装载：六类资源的只读加载与属主校验。

安全边界（ContextAccess）：tenant/session 校验必须落在**每个资源**上，而不是
只在最外层查一次 Session——跨 Session/跨租户的行一旦漏网进入上下文，Reviewer
就会在错误的事实上裁决。所有加载函数都接受 ``ContextAccess`` 并逐行比对属主。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from services.change_review.reviewer.models import (
    ContextDiffExcerpt,
    ReviewerConflict,
    ReviewerFinding,
)


class ContextAccessError(ValueError):
    """请求的资源不属于当前 tenant/session，拒绝装载。"""


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


@dataclass(frozen=True)
class ContextAccess:
    """一次上下文构建的属主凭据；每个加载函数都用它做逐行校验。"""

    tenant_id: str
    session_id: str

    def check_row(self, row: Any, *, resource: str) -> None:
        if row is None:
            raise ContextAccessError(f"{resource} 不存在")
        tenant = str(row["tenant_id"]) if row["tenant_id"] is not None else ""
        if tenant != self.tenant_id:
            raise ContextAccessError(f"{resource} 不属于当前租户")
        if "session_id" in row.keys() and row["session_id"] is not None:
            session = str(row["session_id"])
            if session != self.session_id:
                raise ContextAccessError(f"{resource} 不属于当前会话")


def load_session(db, access: ContextAccess) -> dict[str, Any]:
    """装载 Review Session 与其 Diff 快照引用。"""
    row = db.execute(
        "SELECT id,tenant_id,digest_id,strategy,status,options,summary,"
        "total_files,reviewed_files,finding_count "
        "FROM change_review_sessions WHERE tenant_id=? AND id=?",
        (access.tenant_id, access.session_id),
    ).fetchone()
    access.check_row(row, resource="ReviewSession")
    return {
        "id": str(row["id"]),
        "digestId": str(row["digest_id"]),
        "strategy": row["strategy"],
        "status": row["status"],
        "options": _as_dict(row["options"]),
        "summary": _as_dict(row["summary"]),
        "totalFiles": int(row["total_files"] or 0),
        "reviewedFiles": int(row["reviewed_files"] or 0),
        "findingCount": int(row["finding_count"] or 0),
    }


def load_agents(db, access: ContextAccess) -> list[dict[str, Any]]:
    """装载参与会话的 Agent 元数据（角色/版本/模型画像）。"""
    rows = db.execute(
        "SELECT id,tenant_id,session_id,run_id,role,agent_id,agent_version_id,"
        "harness_id,model_profile_id,status,findings_count "
        "FROM change_review_agents WHERE tenant_id=? AND session_id=? "
        "ORDER BY role, id",
        (access.tenant_id, access.session_id),
    ).fetchall()
    agents: list[dict[str, Any]] = []
    for row in rows:
        access.check_row(row, resource="Agent")
        agents.append(
            {
                "agentId": str(row["id"]),
                "runId": str(row["run_id"]) if row["run_id"] else None,
                "role": row["role"],
                "agentVersionId": str(row["agent_version_id"])
                if row["agent_version_id"]
                else None,
                "harnessId": str(row["harness_id"]) if row["harness_id"] else None,
                "modelProfileId": row["model_profile_id"],
                "status": row["status"],
                "findingsCount": int(row["findings_count"] or 0),
            }
        )
    return agents


def load_findings(db, access: ContextAccess) -> list[ReviewerFinding]:
    """装载会话内全部 Finding 原始行（含证据 JSONB 与冻结的 raw_payload 引用）。"""
    rows = db.execute(
        "SELECT f.*, a.role AS agent_role FROM change_review_findings f "
        "LEFT JOIN change_review_agents a "
        "  ON a.tenant_id = f.tenant_id AND a.id = f.source_agent_id "
        "WHERE f.tenant_id=? AND f.session_id=? "
        "ORDER BY f.severity DESC, f.finding_key, f.id",
        (access.tenant_id, access.session_id),
    ).fetchall()
    findings: list[ReviewerFinding] = []
    for row in rows:
        access.check_row(row, resource="Finding")
        findings.append(_finding_from_row(row))
    return findings


def _finding_from_row(row: Any) -> ReviewerFinding:
    evidence_raw = _as_dict(row["evidence"])
    return ReviewerFinding(
        finding_id=str(row["id"]),
        session_id=str(row["session_id"]),
        source_agent_id=str(row["source_agent_id"]) if row["source_agent_id"] else None,
        source_agent_role=str(row.get("agent_role") or ""),
        finding_key=str(row["finding_key"] or ""),
        canonical_finding_id=str(row["canonical_finding_id"])
        if row["canonical_finding_id"]
        else None,
        category=str(row["category"] or ""),
        severity=str(row["severity"] or ""),
        title=str(row["title"] or ""),
        description=str(row["description"] or ""),
        file_path=str(row["file_path"] or ""),
        start_line=int(row["start_line"]) if row["start_line"] is not None else None,
        end_line=int(row["end_line"]) if row["end_line"] is not None else None,
        quote=str(row["quote"] or ""),
        confidence=float(row["confidence"] or 0.0),
        verification_status=str(row["verification_status"] or ""),
        reasoning=str(row["reasoning"] or ""),
        recommendation=str(row["recommendation"] or ""),
        status=str(row["status"] or ""),
        version=int(row["version"] or 1),
        # source_status 由 context_normalizer 结合 Diff 快照推导，装载阶段不动。
        evidence=[],
        evidence_raw=evidence_raw,
        conflict_group_ids=[],
    )


def load_conflict_groups(db, access: ContextAccess) -> list[ReviewerConflict]:
    """装载冲突组与成员；同一对 Finding 的多个冲突组原样保留。"""
    rows = db.execute(
        "SELECT id,tenant_id,session_id,conflict_type,canonical_finding_id,"
        "status,resolution,resolution_reason "
        "FROM change_review_conflict_groups WHERE tenant_id=? AND session_id=? "
        "ORDER BY conflict_type, created_at, id",
        (access.tenant_id, access.session_id),
    ).fetchall()
    groups: list[ReviewerConflict] = []
    for row in rows:
        access.check_row(row, resource="ConflictGroup")
        member_rows = db.execute(
            "SELECT m.finding_id, m.role, m.tenant_id, f.session_id "
            "FROM change_review_conflict_members m "
            "LEFT JOIN change_review_findings f "
            "  ON f.tenant_id = m.tenant_id AND f.id = m.finding_id "
            "WHERE m.tenant_id=? AND m.conflict_group_id=? "
            "ORDER BY m.role, m.finding_id",
            (access.tenant_id, row["id"]),
        ).fetchall()
        members: list[dict[str, str]] = []
        for member in member_rows:
            # 成员 Finding 必须能在本租户内解析到会话；解析不到（跨租户引用、
            # 已删除）或会话不匹配都拒绝装载，不允许悬空成员进入上下文。
            if member["session_id"] is None:
                raise ContextAccessError("ConflictMember 的 Finding 不存在或不属于当前租户")
            access.check_row(member, resource="ConflictMember")
            members.append(
                {"findingId": str(member["finding_id"]), "role": member["role"]}
            )
        groups.append(
            ReviewerConflict(
                conflict_group_id=str(row["id"]),
                conflict_type=row["conflict_type"],
                status=row["status"],
                resolution=row["resolution"],
                resolution_reason=row["resolution_reason"],
                canonical_finding_id=str(row["canonical_finding_id"])
                if row["canonical_finding_id"]
                else None,
                members=members,
            )
        )
    return groups


def load_diff_snapshot(db, access: ContextAccess) -> dict[str, Any]:
    """装载不可变 Diff 快照（change_digests.digest JSONB）。

    Digest 内容只在上传时写入，服务端永不改写——它是行号/引文定位的
    唺一事实来源。返回结构：``{"files": [{"path","status","diff",...}]}``。
    """
    row = db.execute(
        "SELECT d.id, d.tenant_id, d.digest, d.branch, d.signature "
        "FROM change_review_sessions s "
        "JOIN change_digests d ON d.tenant_id = s.tenant_id AND d.id = s.digest_id "
        "WHERE s.tenant_id=? AND s.id=?",
        (access.tenant_id, access.session_id),
    ).fetchone()
    access.check_row(row, resource="DiffSnapshot")
    digest = _as_dict(row["digest"])
    files = [item for item in _as_list(digest.get("files")) if isinstance(item, dict)]
    return {
        "digestId": str(row["id"]),
        "branch": row["branch"],
        "signature": row["signature"],
        "files": files,
    }


def load_diff_excerpts(
    snapshot: dict[str, Any],
    findings: list[ReviewerFinding],
    *,
    context_lines: int = 3,
    max_lines: int = 60,
) -> tuple[list[ContextDiffExcerpt], dict[str, int]]:
    """为每个可定位的 Finding 摘取其引用行附近的 Diff 片段。

    摘录只做窗口截取与长度裁剪，不改写任何行内容；找不到落点时不硬凑。
    返回 ``(摘录列表, finding_id -> 摘录下标)``。
    """
    files = {
        str(item.get("path") or "").lstrip("./"): item
        for item in snapshot.get("files", [])
    }
    excerpts: list[ContextDiffExcerpt] = []
    index: dict[str, int] = {}
    seen: set[tuple[str, int, int]] = set()
    for finding in findings:
        item = files.get(finding.file_path.lstrip("./"))
        if not item:
            continue
        diff_lines = str(item.get("diff") or "").splitlines()
        if not diff_lines:
            continue
        # finding.start_line 是「变更后文件」视角的行号；Diff 行无法精确
        # 反映原文件行号时退化为全文件窗口，仍只引用快照原文。
        target = finding.start_line
        if target is None or target < 1:
            start_idx, end_idx = 0, min(len(diff_lines), max_lines)
        else:
            start_idx = max(0, min(target - 1 - context_lines, len(diff_lines) - 1))
            end_idx = min(len(diff_lines), start_idx + max_lines)
        key = (finding.file_path, start_idx, end_idx)
        if key in seen:
            # 同窗口复用既有摘录；不同 Finding 各自记录下标。
            for i, excerpt in enumerate(excerpts):
                if (
                    excerpt.file_path == finding.file_path
                    and excerpt.start_line == start_idx + 1
                    and excerpt.end_line == start_idx + len(diff_lines[start_idx:end_idx])
                ):
                    index[finding.finding_id] = i
                    break
            continue
        seen.add(key)
        window = diff_lines[start_idx:end_idx]
        index[finding.finding_id] = len(excerpts)
        excerpts.append(
            ContextDiffExcerpt(
                file_path=finding.file_path,
                start_line=start_idx + 1 if window else None,
                end_line=start_idx + len(window) if window else None,
                lines=list(window),
                truncated=end_idx < len(diff_lines) or start_idx > 0,
            )
        )
    return excerpts, index
