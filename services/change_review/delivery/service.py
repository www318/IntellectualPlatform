"""交付授权服务层（E2E-05b）。

流程约束：
* APPROVE 只在门禁 ready 时成立；
* WAIVE 只允许豁免 ``waivable=true`` 的阻断项，且必须逐项列出；
* REJECT 随时可提交，用于撤销此前的放行意图；
* 授权记录追加式、按 request_hash 幂等，不修改任何审查数据。

权限：租户管理员或会话创建者。身份一律来自认证上下文。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from services.api.database import is_integrity_error
from services.change_review.delivery import repository
from services.change_review.delivery.exceptions import (
    GateFingerprintConflict,
    GateNotReady,
    InvalidAuthorization,
    InvalidWaiver,
    NotPermitted,
    SessionNotFound,
)
from services.change_review.delivery.gate import (
    evaluate_gate,
)
from services.change_review.human_review import policies

ACTIONS = ("APPROVE", "WAIVE", "REJECT")
GRANTING_ACTIONS = ("APPROVE", "WAIVE")
MIN_WAIVE_REASON = 10
MAX_REASON = 2000


def _session_owner(db, tenant_id: str, session_id: str) -> str | None:
    row = db.execute(
        "SELECT created_by FROM change_review_sessions WHERE tenant_id=? AND id=?",
        (tenant_id, session_id),
    ).fetchone()
    if row is None:
        raise SessionNotFound("审查会话不存在或不属于当前租户")
    return str(row["created_by"]) if row["created_by"] else None


def can_authorize(db, *, tenant_id: str, session_id: str, user_id: str | None) -> bool:
    if not user_id:
        return False
    owner = _session_owner(db, tenant_id, session_id)
    if owner and owner == str(user_id):
        return True
    return policies.is_tenant_admin(db, tenant_id, user_id)


def _gate_brief(gate: dict[str, Any]) -> dict[str, Any]:
    return {
        "sessionId": gate["sessionId"],
        "digestId": gate["digestId"],
        "decisionRunId": gate["decisionRunId"],
        "ready": gate["ready"],
        "fingerprint": gate["fingerprint"],
        "summary": gate["summary"],
        "blockers": gate["blockers"],
    }


def _granted(record: dict[str, Any] | None, fingerprint: str) -> bool:
    return bool(
        record
        and record["action"] in GRANTING_ACTIONS
        and record["gateFingerprint"] == fingerprint
    )


def _allowed_actions(gate: dict[str, Any], *, permitted: bool) -> list[str]:
    if not permitted:
        return []
    if gate["ready"]:
        return ["APPROVE", "REJECT"]
    if all(item["waivable"] for item in gate["blockers"]):
        return ["WAIVE", "REJECT"]
    return ["REJECT"]


def current_authorization(db, tenant_id: str, session_id: str) -> dict[str, Any] | None:
    row = repository.latest_authorization(db, tenant_id, session_id)
    return repository.authorization_row(row) if row else None


def gate_view(
    db, *, tenant_id: str, session_id: str, user_id: str | None
) -> dict[str, Any]:
    """门禁 + 当前授权 + 当前用户可执行的动作。"""
    gate = evaluate_gate(db, tenant_id, session_id)
    record = current_authorization(db, tenant_id, session_id)
    permitted = can_authorize(
        db, tenant_id=tenant_id, session_id=session_id, user_id=user_id
    )
    return {
        **_gate_brief(gate),
        "evaluatedAt": gate["evaluatedAt"],
        "agentStatuses": gate["agentStatuses"],
        "openAssignmentCount": gate["openAssignmentCount"],
        "authorization": record,
        "deliveryGranted": _granted(record, gate["fingerprint"]),
        "canAuthorize": permitted,
        "allowedActions": _allowed_actions(gate, permitted=permitted),
    }


def authorize(
    db,
    *,
    tenant_id: str,
    session_id: str,
    actor_user_id: str,
    action: str,
    reason: str,
    expected_fingerprint: str | None = None,
    waived_blockers: list[str] | tuple[str, ...] = (),
    request_id: str | None = None,
) -> dict[str, Any]:
    """追加一条交付授权记录（APPROVE / WAIVE / REJECT）。"""
    normalized = (action or "").strip().upper()
    if normalized not in ACTIONS:
        raise InvalidAuthorization(f"非法授权动作：{action}")
    text = (reason or "").strip()
    if not text:
        raise InvalidAuthorization("授权理由不能为空")
    if len(text) > MAX_REASON:
        raise InvalidAuthorization(f"授权理由不能超过 {MAX_REASON} 字符")
    if normalized == "WAIVE" and len(text) < MIN_WAIVE_REASON:
        raise InvalidWaiver(f"豁免必须给出至少 {MIN_WAIVE_REASON} 字符的理由")

    gate = evaluate_gate(db, tenant_id, session_id)
    if not can_authorize(
        db, tenant_id=tenant_id, session_id=session_id, user_id=actor_user_id
    ):
        raise NotPermitted("只有租户管理员或会话创建者可以授权交付")

    if expected_fingerprint and expected_fingerprint != gate["fingerprint"]:
        raise GateFingerprintConflict(
            "门禁状态已变化，请重新读取后再授权", latest=_gate_brief(gate)
        )

    waived = sorted(
        {str(item).strip().upper() for item in waived_blockers if str(item).strip()}
    )
    if normalized == "APPROVE" and gate["blockers"]:
        raise GateNotReady(
            "交付门禁未通过，不能直接批准；请先处理阻断项或显式 WAIVE",
            latest=_gate_brief(gate),
        )
    if normalized == "WAIVE":
        codes = {item["code"]: item for item in gate["blockers"]}
        if not waived:
            raise InvalidWaiver("WAIVE 必须列出要豁免的阻断项")
        unknown = [code for code in waived if code not in codes]
        if unknown:
            raise InvalidWaiver(f"当前门禁不存在这些阻断项：{', '.join(unknown)}")
        not_waivable = [code for code in waived if not codes[code]["waivable"]]
        if not_waivable:
            raise InvalidWaiver(f"这些阻断项不允许豁免：{', '.join(not_waivable)}")
    elif waived:
        raise InvalidAuthorization("只有 WAIVE 可以指定 waivedBlockers")

    payload = {
        "sessionId": session_id,
        "actorUserId": actor_user_id,
        "action": normalized,
        "reason": text,
        "gateFingerprint": gate["fingerprint"],
        "expectedFingerprint": expected_fingerprint or "",
        "waivedBlockers": waived,
    }
    request_hash = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    existing = repository.find_by_hash(db, tenant_id, request_hash)
    if existing is not None:
        return {
            "authorization": repository.authorization_row(existing),
            "gate": _gate_brief(gate),
            "reused": True,
        }

    try:
        db.execute("SAVEPOINT delivery_authorization_insert")
        row = repository.insert_authorization(
            db,
            tenant_id=tenant_id,
            session_id=session_id,
            digest_id=gate["digestId"],
            decision_run_id=gate["decisionRunId"],
            action=normalized,
            gate_fingerprint=gate["fingerprint"],
            gate_snapshot=gate,
            waived_blockers=waived,
            reason=text,
            actor_user_id=actor_user_id,
            request_id=request_id,
            request_hash=request_hash,
        )
        db.execute("RELEASE SAVEPOINT delivery_authorization_insert")
    except Exception as error:  # noqa: BLE001 - 并发同 hash 插入统一转复用
        db.execute("ROLLBACK TO SAVEPOINT delivery_authorization_insert")
        if is_integrity_error(error):
            raced = repository.find_by_hash(db, tenant_id, request_hash)
            if raced is not None:
                return {
                    "authorization": repository.authorization_row(raced),
                    "gate": _gate_brief(gate),
                    "reused": True,
                }
        raise
    return {
        "authorization": repository.authorization_row(row),
        "gate": _gate_brief(gate),
        "reused": False,
    }


def authorization_history(
    db, *, tenant_id: str, session_id: str, limit: int = 50
) -> dict[str, Any]:
    gate = evaluate_gate(db, tenant_id, session_id)
    newest_first = repository.list_authorizations(db, tenant_id, session_id, limit=limit)
    current = newest_first[0] if newest_first else None
    return {
        "sessionId": session_id,
        "gateFingerprint": gate["fingerprint"],
        "deliveryGranted": _granted(current, gate["fingerprint"]),
        "current": current,
        "items": list(reversed(newest_first)),
    }
