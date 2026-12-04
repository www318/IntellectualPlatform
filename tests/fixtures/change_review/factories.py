"""可重复构造的 Change Review 测试数据（真实 PostgreSQL）。

所有构造器只写测试库，调用方负责 commit / 关闭连接。场景函数返回关键 ID，
供后续断言与清理使用。
"""
from __future__ import annotations

import uuid
from typing import Any

from testlib import register_account, runtime_app_connection

DEFAULT_DIFF = (
    "@@ -1,3 +1,3 @@\n def auth(user):\n"
    "-    old()\n+    verify(user)\n     return 1\n"
)


def new_tenant(label: str) -> dict[str, Any]:
    """注册一个独立租户账号（自带 token）。"""
    return register_account(label, email=f"{label.lower().replace(' ', '-')}-{uuid.uuid4()}@example.test")


def tenant_db(tenant_id: str):
    """以运行时角色打开连接并设置租户上下文。"""
    db = runtime_app_connection()
    db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
    db.commit()
    return db


def create_session(
    db,
    tenant_id: str,
    *,
    files: list[dict[str, str]] | None = None,
    status: str = "completed",
) -> tuple[str, str]:
    digest_id, session_id = str(uuid.uuid4()), str(uuid.uuid4())
    payload = {"files": files if files is not None else [{"path": "src/auth.py", "diff": DEFAULT_DIFF}]}
    db.execute(
        "INSERT INTO change_digests(id,tenant_id,branch,signature,digest) VALUES(?,?,?,?,?)",
        (digest_id, tenant_id, "feature/review", f"sig-{uuid.uuid4().hex[:8]}", payload),
    )
    db.execute(
        "INSERT INTO change_review_sessions(id,tenant_id,digest_id,strategy,status) "
        "VALUES(?,?,?,'full',?)",
        (session_id, tenant_id, digest_id, status),
    )
    return session_id, digest_id


def create_run(db, tenant_id: str, session_id: str, *, status: str = "SUCCEEDED") -> str:
    run_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_decision_runs(id,tenant_id,session_id,logical_execution_id,"
        "input_fingerprint,configuration_hash,context_snapshot,context_fingerprint,status) "
        "VALUES(?,?,?,?,?,?,'{}',?,?)",
        (
            run_id,
            tenant_id,
            session_id,
            f"logical-{uuid.uuid4()}",
            "input",
            "config",
            "a" * 64,
            status,
        ),
    )
    return run_id


def create_agent(
    db,
    tenant_id: str,
    session_id: str,
    *,
    role: str = "security",
    status: str = "succeeded",
    findings_count: int = 1,
) -> str:
    agent_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_agents(id,tenant_id,session_id,role,status,findings_count,"
        "prompt_tokens,completion_tokens,latency_ms,cost_usd,completed_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,now())",
        (agent_id, tenant_id, session_id, role, status, findings_count, 100, 50, 1200, 0.002),
    )
    return agent_id


def create_finding(
    db,
    tenant_id: str,
    session_id: str,
    *,
    agent_id: str | None = None,
    role: str = "security",
    severity: str = "HIGH",
    quote: str = "verify(user)",
    path: str = "src/auth.py",
    title: str = "Missing authorization",
    start_line: int = 3,
) -> str:
    finding_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_findings(id,tenant_id,session_id,source_agent_id,finding_key,"
        "category,severity,title,description,file_path,start_line,end_line,quote,confidence,"
        "verification_status,reasoning,recommendation,status,evidence,raw_payload,version) "
        "VALUES(?,?,?,?,?,'SECURITY',?,?,'description',?,?,?,?,0.9,'EVIDENCE_VALID','r','fix',"
        "'validated',?,'{\"raw\":true}',1)",
        (
            finding_id,
            tenant_id,
            session_id,
            agent_id,
            f"key-{uuid.uuid4().hex[:8]}",
            severity,
            title,
            path,
            start_line,
            start_line,
            quote,
            {},
        ),
    )
    return finding_id


def create_decision(
    db,
    tenant_id: str,
    session_id: str,
    run_id: str,
    finding_id: str,
    *,
    verdict: str = "CONFIRMED",
    severity: str = "HIGH",
    confidence: float = 0.9,
    reasoning: str = "diff verified",
    evidence: list[dict[str, Any]] | None = None,
) -> str:
    """通过正式服务写决策（同时落 evidence_snapshot 与证据表）。"""
    from services.change_review.reviewer.decision_persistence import create_decision as persist
    from services.change_review.reviewer.models import ReviewerEvidence

    items = [
        ReviewerEvidence(
            file_path=item.get("file_path", "src/auth.py"),
            start_line=item.get("start_line", 3),
            end_line=item.get("end_line", 3),
            quote=item.get("quote", "verify(user)"),
            evidence_type=item.get("evidence_type", "diff"),
            validation_status=item.get("validation_status", "VALID"),
        )
        for item in (
            evidence
            if evidence is not None
            else [{"file_path": "src/auth.py", "quote": "verify(user)"}]
        )
    ]
    decision = persist(
        db,
        tenant_id=tenant_id,
        session_id=session_id,
        decision_run_id=run_id,
        finding_id=finding_id,
        decision=verdict,
        severity=severity,
        confidence=confidence,
        reasoning_summary=reasoning,
        evidence=items,
    )
    return decision.id


def create_conflict(
    db,
    tenant_id: str,
    session_id: str,
    finding_ids: list[str],
    *,
    conflict_type: str = "severity_disagreement",
    status: str = "open",
    resolution: str = "",
    reason: str = "",
) -> str:
    group_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_conflict_groups(id,tenant_id,session_id,conflict_type,"
        "canonical_finding_id,status,resolution,resolution_reason,resolved_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (
            group_id,
            tenant_id,
            session_id,
            conflict_type,
            finding_ids[0] if finding_ids else None,
            status,
            resolution,
            reason,
            None if status == "open" else "now()",
        ),
    )
    for finding_id in finding_ids:
        db.execute(
            "INSERT INTO change_review_conflict_members(id,tenant_id,conflict_group_id,finding_id,role) "
            "VALUES(?,?,?,?,?)",
            (str(uuid.uuid4()), tenant_id, group_id, finding_id, "reviewer"),
        )
    return group_id


def create_resolution(
    db,
    tenant_id: str,
    session_id: str,
    run_id: str,
    group_id: str,
    *,
    resolution: str = "severity_adopted",
    status: str = "RESOLVED",
    rationale: str = "diff evidence supports HIGH",
    members: list[dict[str, Any]] | None = None,
) -> str:
    resolution_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_conflict_resolutions(id,tenant_id,session_id,decision_run_id,"
        "conflict_group_id,conflict_type,resolution,status,canonical_finding_id,rationale,"
        "evidence_snapshot,resolver_version,request_hash) "
        "VALUES(?,?,?,?,?,'severity_disagreement',?,?,NULL,?, '[]'::jsonb,'v1',?)",
        (
            resolution_id,
            tenant_id,
            session_id,
            run_id,
            group_id,
            resolution,
            status,
            rationale,
            f"{uuid.uuid4().hex}{uuid.uuid4().hex}"[:64],
        ),
    )
    for member in members or []:
        db.execute(
            "INSERT INTO change_review_conflict_resolution_members(id,tenant_id,resolution_id,"
            "finding_id,suggested_verdict,suggested_severity,reason) VALUES(?,?,?,?,?,?,?)",
            (
                str(uuid.uuid4()),
                tenant_id,
                resolution_id,
                member["finding_id"],
                member.get("suggested_verdict", "CONFIRMED"),
                member.get("suggested_severity", "HIGH"),
                member.get("reason", ""),
            ),
        )
    return resolution_id


# --- 场景 -------------------------------------------------------------------


def scenario_normal(db, tenant_id: str) -> dict[str, Any]:
    """A：一个 Finding、两条 Evidence、一个 Reviewer、一个 PROPOSED Decision。"""
    session_id, _ = create_session(db, tenant_id)
    run_id = create_run(db, tenant_id, session_id)
    agent_id = create_agent(db, tenant_id, session_id)
    finding_id = create_finding(db, tenant_id, session_id, agent_id=agent_id)
    decision_id = create_decision(
        db,
        tenant_id,
        session_id,
        run_id,
        finding_id,
        evidence=[
            {"file_path": "src/auth.py", "quote": "verify(user)"},
            {"file_path": "src/auth.py", "quote": "return 1", "start_line": 4},
        ],
    )
    db.commit()
    return {
        "session_id": session_id,
        "run_id": run_id,
        "agent_id": agent_id,
        "finding_id": finding_id,
        "decision_id": decision_id,
    }


def scenario_conflict(db, tenant_id: str) -> dict[str, Any]:
    """B：两个 Reviewer 对同一问题给出不同严重度，产生冲突组与裁决。"""
    session_id, _ = create_session(db, tenant_id)
    run_id = create_run(db, tenant_id, session_id)
    security = create_agent(db, tenant_id, session_id, role="security")
    performance = create_agent(db, tenant_id, session_id, role="performance")
    high = create_finding(
        db, tenant_id, session_id, agent_id=security, role="security", severity="HIGH"
    )
    low = create_finding(
        db,
        tenant_id,
        session_id,
        agent_id=performance,
        role="performance",
        severity="LOW",
        title="Minor auth overhead",
    )
    high_decision = create_decision(
        db, tenant_id, session_id, run_id, high, severity="HIGH", evidence=[]
    )
    low_decision = create_decision(
        db,
        tenant_id,
        session_id,
        run_id,
        low,
        verdict="REJECTED",
        severity="LOW",
        evidence=[],
    )
    group_id = create_conflict(db, tenant_id, session_id, [high, low])
    resolution_id = create_resolution(
        db,
        tenant_id,
        session_id,
        run_id,
        group_id,
        members=[
            {"finding_id": high, "suggested_severity": "HIGH", "reason": "unverified token"},
            {"finding_id": low, "suggested_severity": "LOW", "reason": "overhead only"},
        ],
    )
    db.commit()
    return {
        "session_id": session_id,
        "run_id": run_id,
        "group_id": group_id,
        "resolution_id": resolution_id,
        "high_finding": high,
        "low_finding": low,
        "high_decision": high_decision,
        "low_decision": low_decision,
    }


def scenario_validated(db, tenant_id: str) -> dict[str, Any]:
    """C：PROPOSED 经正式 Validator 通过，追加 VALIDATED。"""
    from services.change_review.validator.service import run_decision_validation

    session_id, _ = create_session(db, tenant_id)
    run_id = create_run(db, tenant_id, session_id)
    finding_id = create_finding(db, tenant_id, session_id)
    proposed_id = create_decision(db, tenant_id, session_id, run_id, finding_id, evidence=[])
    db.commit()
    result = run_decision_validation(db, tenant_id, session_id, proposed_id)
    db.commit()
    return {
        "session_id": session_id,
        "run_id": run_id,
        "finding_id": finding_id,
        "proposed_id": proposed_id,
        "validated_id": result.get("validatedDecisionId"),
        "result": result,
        "validation_run_id": result.get("validationRunId"),
    }


def scenario_validation_failed(db, tenant_id: str) -> dict[str, Any]:
    """D：引文不在 Diff 中 -> 验证失败，Decision 仍是 PROPOSED，但留有失败记录。"""
    from services.change_review.validator.service import run_decision_validation

    session_id, _ = create_session(db, tenant_id)
    run_id = create_run(db, tenant_id, session_id)
    finding_id = create_finding(
        db, tenant_id, session_id, quote="not-in-the-diff", title="Hallucinated evidence"
    )
    proposed_id = create_decision(
        db, tenant_id, session_id, run_id, finding_id, evidence=[]
    )
    db.commit()
    result = run_decision_validation(db, tenant_id, session_id, proposed_id)
    db.commit()
    return {
        "session_id": session_id,
        "run_id": run_id,
        "finding_id": finding_id,
        "proposed_id": proposed_id,
        "result": result,
        "validation_run_id": result.get("validationRunId"),
    }
