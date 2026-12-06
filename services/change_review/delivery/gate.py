"""交付门禁（E2E-05b）：确定性评估「本次审查结果是否允许交付」。

门禁只读 Change Review 领域表，不调用 LLM、不改写任何行。输出是一份可冻结的
快照：阻断项、统计摘要与指纹。人工授权（APPROVE / WAIVE / REJECT）以该指纹
绑定；后续任何决策、验证、冲突或人工任务变化都会改变指纹，使旧授权自动失效。

阻断项分两类：
* 可豁免（waivable）—— 评审覆盖不足或已确认问题，允许管理员显式 WAIVE；
* 不可豁免 —— 会话未结束、验证缺失/失败、待验证人工任务未处理。必须先把
  流程推进到确定状态，不能靠一句理由跳过。
"""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from services.change_review.delivery.exceptions import SessionNotFound

DECISION_VALUES = {
    "CONFIRMED",
    "REJECTED",
    "DUPLICATE",
    "NEEDS_HUMAN",
    "INSUFFICIENT_EVIDENCE",
}

#: 需要人工放行/豁免的高严重度等级。
BLOCKING_SEVERITIES = {"CRITICAL", "HIGH"}

#: 只有这两个终态允许进入交付门禁；其余状态说明审查还没跑完。
FINISHED_STATUSES = {"completed", "partially_completed"}

OPEN_ASSIGNMENT_STATUSES = ("PENDING", "IN_REVIEW", "NEEDS_CHANGES")

#: 阻断项定义：waivable 表示允许显式 WAIVE，detail 是给前端的默认说明。
BLOCKER_RULES: dict[str, dict[str, Any]] = {
    "SESSION_NOT_FINISHED": {"waivable": False, "detail": "审查会话尚未结束"},
    "NO_DECISIONS": {
        "waivable": False,
        "detail": "存在 Finding 但没有任何 Decision，无法交付",
    },
    "HUMAN_REVIEW_OPEN": {"waivable": False, "detail": "仍有未完成的人工审核任务"},
    "VALIDATION_MISSING": {
        "waivable": False,
        "detail": "存在已确认 Finding 尚未执行确定性验证",
    },
    "VALIDATION_FAILED": {
        "waivable": False,
        "detail": "存在验证运行失败，必须重试验证",
    },
    "VALIDATION_NEEDS_HUMAN": {
        "waivable": False,
        "detail": "验证挂起等待人工，必须先在人工审核中收敛",
    },
    "AGENTS_FAILED": {
        "waivable": True,
        "detail": "部分审查 Agent 未成功，评审覆盖不完整",
    },
    "NEEDS_HUMAN_DECISIONS": {
        "waivable": True,
        "detail": "存在仍为 NEEDS_HUMAN 的决策",
    },
    "CONFLICTS_OPEN": {
        "waivable": True,
        "detail": "存在未终结的冲突组",
    },
    "CONFLICTS_NEEDS_HUMAN": {
        "waivable": True,
        "detail": "存在等待人工裁决的冲突",
    },
    "BLOCKING_FINDINGS": {
        "waivable": True,
        "detail": "存在已验证的高严重度问题，交付前应修复或显式豁免",
    },
}

#: 阻断项输出顺序固定，便于审计与前端稳定渲染。
BLOCKER_ORDER = list(BLOCKER_RULES)


def _stamp(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _load_session(db, tenant_id: str, session_id: str) -> dict[str, Any]:
    row = db.execute(
        "SELECT id,digest_id,root_run_id,created_by,status,total_files,reviewed_files,"
        "finding_count,created_at,completed_at FROM change_review_sessions "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, session_id),
    ).fetchone()
    if row is None:
        raise SessionNotFound("审查会话不存在或不属于当前租户")
    return dict(row)


def _latest_decisions(db, tenant_id: str, session_id: str) -> list[dict[str, Any]]:
    """每个 Finding 的最新一条 Decision（追加历史里的有效行）。"""
    rows = db.execute(
        "SELECT DISTINCT ON (finding_id) id,finding_id,decision_run_id,decision,"
        "severity,stage,sequence FROM change_review_decisions "
        "WHERE tenant_id=? AND session_id=? ORDER BY finding_id, sequence DESC",
        (tenant_id, session_id),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "findingId": str(row["finding_id"]),
            "decisionRunId": str(row["decision_run_id"]),
            "decision": row["decision"],
            "severity": row["severity"],
            "stage": row["stage"],
            "sequence": int(row["sequence"] or 0),
        }
        for row in rows
    ]


def _latest_human_actions(db, tenant_id: str, session_id: str) -> dict[str, dict[str, Any]]:
    rows = db.execute(
        "SELECT DISTINCT ON (h.decision_id) h.decision_id,h.action,h.new_decision,"
        "h.resolution_id,h.created_at FROM change_review_human_decisions h "
        "JOIN change_review_decisions d "
        "  ON d.tenant_id=h.tenant_id AND d.id=h.decision_id "
        "WHERE h.tenant_id=? AND d.session_id=? "
        "ORDER BY h.decision_id, h.sequence DESC",
        (tenant_id, session_id),
    ).fetchall()
    return {
        str(row["decision_id"]): {
            "action": row["action"],
            "newDecision": (row["new_decision"] or "").strip(),
            "resolutionId": str(row["resolution_id"]) if row["resolution_id"] else None,
            "createdAt": _stamp(row["created_at"]),
        }
        for row in rows
    }


def effective_decision(base: str, human: dict[str, Any] | None) -> str:
    """人工动作后的有效结论。

    ``new_decision`` 是正式裁决词表时直接采用；否则按动作映射，因为 B3-08 的
    assignment 通道把 ACCEPT/REJECT/REQUEST_REVISION 写在 action 列上。
    """
    if human is None:
        return base
    fresh = human["newDecision"].upper()
    if fresh in DECISION_VALUES:
        return fresh
    action = human["action"]
    if action in ("CONFIRM", "ACCEPT"):
        return "CONFIRMED"
    if action == "REJECT":
        return "REJECTED"
    if action in ("ESCALATE", "REQUEST_REVISION"):
        return "NEEDS_HUMAN"
    return base


def _latest_validations(db, tenant_id: str, session_id: str) -> dict[str, dict[str, Any]]:
    """每个 Finding 的最新一次验证运行（跨该 Finding 的所有 Decision）。"""
    rows = db.execute(
        "SELECT DISTINCT ON (d.finding_id) v.id,v.status,v.result,d.finding_id "
        "FROM change_review_validation_runs v "
        "JOIN change_review_decisions d "
        "  ON d.tenant_id=v.tenant_id AND d.id=v.decision_id "
        "WHERE v.tenant_id=? AND v.session_id=? "
        "ORDER BY d.finding_id, v.created_at DESC, v.id DESC",
        (tenant_id, session_id),
    ).fetchall()
    return {
        str(row["finding_id"]): {
            "runId": str(row["id"]),
            "status": row["status"],
            "result": row["result"],
        }
        for row in rows
    }


def _collect_blocker(
    blockers: list[dict[str, Any]],
    code: str,
    items: list[str],
    *,
    force: bool = False,
) -> None:
    unique = sorted({item for item in items if item})
    if not unique and not force:
        return
    rule = BLOCKER_RULES[code]
    blockers.append(
        {
            "code": code,
            "waivable": bool(rule["waivable"]),
            "count": len(unique) or 1,
            "items": unique,
            "detail": rule["detail"],
        }
    )


def evaluate_gate(db, tenant_id: str, session_id: str) -> dict[str, Any]:
    """评估交付门禁并返回冻结快照（不含授权记录）。"""
    session = _load_session(db, tenant_id, session_id)
    agents = db.execute(
        "SELECT role,status FROM change_review_agents WHERE tenant_id=? AND session_id=?",
        (tenant_id, session_id),
    ).fetchall()
    agents = [{"role": row["role"], "status": row["status"]} for row in agents]
    decisions = _latest_decisions(db, tenant_id, session_id)
    human_actions = _latest_human_actions(db, tenant_id, session_id)
    validations = _latest_validations(db, tenant_id, session_id)

    groups = db.execute(
        "SELECT id,status FROM change_review_conflict_groups "
        "WHERE tenant_id=? AND session_id=?",
        (tenant_id, session_id),
    ).fetchall()
    resolutions = db.execute(
        "SELECT id,status FROM change_review_conflict_resolutions "
        "WHERE tenant_id=? AND session_id=? AND status='NEEDS_HUMAN'",
        (tenant_id, session_id),
    ).fetchall()
    resolved_by_human = {
        action["resolutionId"]
        for action in human_actions.values()
        if action.get("resolutionId")
    }
    open_assignments = db.execute(
        "SELECT id FROM change_review_review_assignments "
        "WHERE tenant_id=? AND session_id=? AND status IN (?,?,?)",
        (tenant_id, session_id, *OPEN_ASSIGNMENT_STATUSES),
    ).fetchall()

    latest_runs = db.execute(
        "SELECT id,status,created_at FROM change_review_decision_runs "
        "WHERE tenant_id=? AND session_id=? ORDER BY created_at DESC, id DESC LIMIT 1",
        (tenant_id, session_id),
    ).fetchone()
    # 零 Finding 的审查没有可裁决对象：这类会话不应该被 NO_DECISIONS 永久挡住。
    # 是否真的允许交付仍由人工 APPROVE / WAIVE 决定，门禁只负责不制造死锁。
    findings_total = int(
        (
            db.execute(
                "SELECT count(*) AS n FROM change_review_findings "
                "WHERE tenant_id=? AND session_id=?",
                (tenant_id, session_id),
            ).fetchone()
            or {"n": 0}
        )["n"]
        or 0
    )

    blockers: list[dict[str, Any]] = []
    if session["status"] not in FINISHED_STATUSES:
        _collect_blocker(blockers, "SESSION_NOT_FINISHED", [session["status"]])
    _collect_blocker(
        blockers, "AGENTS_FAILED", [item["role"] for item in agents if item["status"] == "failed"]
    )
    _collect_blocker(blockers, "NO_DECISIONS", [], force=not decisions and findings_total > 0)

    needs_human: list[str] = []
    confirmed: list[str] = []
    validation_missing: list[str] = []
    validation_failed: list[str] = []
    validation_needs_human: list[str] = []
    blocking_findings: list[str] = []
    advisory_findings: list[str] = []
    validated_count = 0

    for decision in decisions:
        effective = effective_decision(decision["decision"], human_actions.get(decision["id"]))
        run = validations.get(decision["findingId"])
        if run and run["result"] == "VALIDATED":
            validated_count += 1
        if effective == "NEEDS_HUMAN":
            needs_human.append(decision["id"])
            continue
        if effective != "CONFIRMED":
            continue
        confirmed.append(decision["id"])
        if run is None:
            validation_missing.append(decision["id"])
            continue
        if run["status"] == "FAILED":
            validation_failed.append(decision["id"])
            continue
        if run["result"] == "NEEDS_HUMAN":
            validation_needs_human.append(decision["id"])
            continue
        if run["result"] == "VALIDATED":
            if (decision["severity"] or "").upper() in BLOCKING_SEVERITIES:
                blocking_findings.append(decision["id"])
            else:
                advisory_findings.append(decision["id"])

    _collect_blocker(blockers, "NEEDS_HUMAN_DECISIONS", needs_human)
    _collect_blocker(blockers, "CONFLICTS_OPEN", [
        str(row["id"]) for row in groups if row["status"] != "resolved"
    ])
    _collect_blocker(blockers, "CONFLICTS_NEEDS_HUMAN", [
        str(row["id"]) for row in resolutions if str(row["id"]) not in resolved_by_human
    ])
    _collect_blocker(blockers, "VALIDATION_MISSING", validation_missing)
    _collect_blocker(blockers, "VALIDATION_FAILED", validation_failed)
    _collect_blocker(blockers, "VALIDATION_NEEDS_HUMAN", validation_needs_human)
    _collect_blocker(blockers, "BLOCKING_FINDINGS", blocking_findings)
    _collect_blocker(blockers, "HUMAN_REVIEW_OPEN", [str(row["id"]) for row in open_assignments])

    order = {code: index for index, code in enumerate(BLOCKER_ORDER)}
    blockers.sort(key=lambda item: order[item["code"]])

    summary = {
        "files": int(session.get("total_files") or 0),
        "agents": len(agents),
        # 保持既有语义：findings 统计的是"有裁决的 Finding"。
        "findings": len(decisions),
        # 本次审查产出的 Finding 总数（含尚未裁决的），用于区分"零 Finding"。
        "reviewFindings": findings_total,
        "decisions": len(decisions),
        "confirmed": len(confirmed),
        "validated": validated_count,
        "needsHuman": len(needs_human),
        "blockingFindings": len(blocking_findings),
        "advisoryFindings": len(advisory_findings),
    }
    fingerprint_payload = {
        "sessionId": session_id,
        "digestId": str(session["digest_id"]),
        "decisionRunId": str(latest_runs["id"]) if latest_runs else "",
        "blockers": [{"code": item["code"], "items": item["items"]} for item in blockers],
        "decisions": sorted(
            f"{decision['findingId']}:{decision['id']}:"
            f"{effective_decision(decision['decision'], human_actions.get(decision['id']))}"
            for decision in decisions
        ),
        "validations": sorted(
            f"{finding_id}:{run['runId']}:{run['status']}:{run['result'] or ''}"
            for finding_id, run in validations.items()
        ),
        "conflicts": sorted(f"{row['id']}:{row['status']}" for row in groups),
        "resolutions": sorted(f"{row['id']}:{row['status']}" for row in resolutions),
        "assignments": sorted(str(row["id"]) for row in open_assignments),
    }
    fingerprint = hashlib.sha256(
        json.dumps(fingerprint_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    return {
        "sessionId": session_id,
        "digestId": str(session["digest_id"]),
        "decisionRunId": str(latest_runs["id"]) if latest_runs else None,
        "ready": not blockers,
        "fingerprint": fingerprint,
        "evaluatedAt": _stamp(datetime.now(UTC)),
        "summary": summary,
        "blockers": blockers,
        "agentStatuses": agents,
        "openAssignmentCount": len(open_assignments),
    }
