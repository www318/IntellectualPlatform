"""B3-03-07 E2E 验收：真实 Diff -> Context 快照 -> Reviewer LLM -> 建议 -> 账本。

模型调用走真实 `OpenAIChatClient`（httpx.MockTransport 模拟 Provider 响应），
覆盖 Model Profile 解析、Provider usage 解析、结构化输出、建议持久化、
成本归因全链路。
"""
from __future__ import annotations

import httpx
import json
import uuid

from testlib import register_account

from services.api import database
from services.change_review.reviewer import execution_service, persistence
from services.change_review.reviewer.context_builder import build_reviewer_context
from services.change_review.reviewer.llm_models import (
    REVIEWER_OUTPUT_SCHEMA_VERSION,
    evidence_ref_id,
)

FP_PLACEHOLDER = None  # 运行时以快照指纹回填


def _provider_response(payload: dict, *, prompt_tokens: int = 900, completion_tokens: int = 260) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": "reviewer-e2e-model",
            "choices": [
                {
                    "message": {"content": json.dumps(payload)},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "prompt_tokens_details": {"cached_tokens": 100},
                "completion_tokens_details": {"reasoning_tokens": 40},
            },
        },
    )


def _account(tag: str):
    account = register_account(f"Reviewer E2E {tag}", email=f"e2e-{tag}@example.test")
    tenant_id = account["user"]["tenant_id"]
    return tenant_id, database.connect(tenant_id)


_DIFF = "@@ -1,4 +1,4 @@\n def auth(user):\n-    query = f\"SELECT * FROM u WHERE id={user.id}\"\n+    query = f\"SELECT * FROM users WHERE id={user.id}\"\n     return db.run(query)\n"


def _seed_realistic(db, tenant_id: str) -> tuple[str, str, dict]:
    """真实 diff + 4 Agent + 3 Finding + 1 冲突组 -> Context 快照 + Run。"""
    digest_id, session_id = str(uuid.uuid4()), str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_digests(id,tenant_id,branch,signature,digest) VALUES(?,?,?,?,?)",
        (
            digest_id, tenant_id, "feat/auth", f"sig-{uuid.uuid4().hex[:6]}",
            {"files": [{"path": "src/auth.py", "status": "modified", "diff": _DIFF}]},
        ),
    )
    db.execute(
        "INSERT INTO change_review_sessions(id,tenant_id,digest_id,strategy,status) "
        "VALUES(?,?,?,'full','completed')",
        (session_id, tenant_id, digest_id),
    )
    agents = []
    for role in ("code", "security", "test", "architecture"):
        agent_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO change_review_agents(id,tenant_id,session_id,role,status) "
            "VALUES(?,?,?,?,'succeeded')",
            (agent_id, tenant_id, session_id, role),
        )
        agents.append(agent_id)
    finding_ids = []
    specs = [
        ("SQL injection in auth query", "HIGH", agents[1], "SELECT * FROM users WHERE id="),
        ("Same SQL injection", "MEDIUM", agents[0], "SELECT * FROM users WHERE id="),
        ("Untested auth path", "LOW", agents[2], "return db.run(query)"),
    ]
    for index, (title, severity, agent_id, quote) in enumerate(specs):
        fid = str(uuid.uuid4())
        finding_ids.append(fid)
        db.execute(
            "INSERT INTO change_review_findings("
            "id,tenant_id,session_id,source_agent_id,finding_key,category,severity,"
            "title,description,file_path,start_line,end_line,quote,confidence,"
            "verification_status,reasoning,recommendation,status,evidence,raw_payload,version"
            ") VALUES(?,?,?,?,?, 'SECURITY',?,?,?, 'src/auth.py',2,3,?,0.8,"
            "'EVIDENCE_VALID','r','rec','validated',?, '{\"raw\": true}',1)",
            (
                fid, tenant_id, session_id, agent_id, f"e2e-{index}",
                severity, title, f"desc {title}",
                quote, {"file": "src/auth.py", "start_line": 2, "end_line": 3, "quote": quote},
            ),
        )
    group_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_conflict_groups(id,tenant_id,session_id,conflict_type,status) "
        "VALUES(?,?,?,'SEVERITY_CONFLICT','open')",
        (group_id, tenant_id, session_id),
    )
    for fid in finding_ids[:2]:
        db.execute(
            "INSERT INTO change_review_conflict_members(id,tenant_id,conflict_group_id,finding_id,role) "
            "VALUES(?,?,?,?, 'member')",
            (str(uuid.uuid4()), tenant_id, group_id, fid),
        )
    run_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_decision_runs(id,tenant_id,session_id,"
        "logical_execution_id,input_fingerprint,configuration_hash) "
        "VALUES(?,?,?,'l-e2e','f-e2e','c-e2e')",
        (run_id, tenant_id, session_id),
    )
    db.commit()

    # 真实 Context Builder 冻结快照（含冲突展开、证据定位、摘录）。
    build_reviewer_context(db, tenant_id, session_id, run_id, budget=None)
    db.commit()
    row = db.execute(
        "SELECT context_snapshot, context_fingerprint FROM change_review_decision_runs "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, run_id),
    ).fetchone()
    from services.change_review.reviewer.context_builder import decode_stored_snapshot

    return session_id, run_id, decode_stored_snapshot(row["context_snapshot"])


def _e2e_output(snapshot: dict) -> dict:
    decisions = []
    for index, finding in enumerate(snapshot["findings"]):
        finding_id = finding["findingId"]
        conflict_ids = list(finding.get("conflictGroupIds") or [])
        if index == 0:
            verdict, confidence = "CONFIRMED", 0.92
            rationale = "Diff shows unparameterized SQL built from user input."
        elif index == 1:
            verdict, confidence = "DUPLICATE", 0.85
            rationale = "Restates the same SQL injection; severity conflict noted."
        else:
            verdict, confidence = "NEEDS_HUMAN", 0.55
            rationale = "Test coverage claim needs a human to check the suite."
        decisions.append(
            {
                "finding_id": finding_id,
                "verdict": verdict,
                "confidence": confidence,
                "rationale": rationale,
                "evidence_ids": [evidence_ref_id(finding_id, 0)],
                "conflict_group_ids": conflict_ids,
                "missing_evidence": ["test execution log"] if verdict == "NEEDS_HUMAN" else [],
            }
        )
    return {
        "schema_version": REVIEWER_OUTPUT_SCHEMA_VERSION,
        "context_fingerprint": "",  # 运行时回填
        "overall_assessment": "One real SQL injection, one duplicate, one needs review.",
        "decisions": decisions,
        "unresolved_questions": ["Is the auth query covered by integration tests?"],
        "summary": "Proposed 3 decisions awaiting deterministic validation.",
    }


def test_e2e_real_diff_to_proposed_decisions_and_cost():
    tenant_id, db = _account("full")
    try:
        session_id, run_id, snapshot = _seed_realistic(db, tenant_id)
        payload = _e2e_output(snapshot)
        fingerprint = db.execute(
            "SELECT context_fingerprint FROM change_review_decision_runs "
            "WHERE tenant_id=? AND id=?",
            (tenant_id, run_id),
        ).fetchone()["context_fingerprint"]
        payload["context_fingerprint"] = fingerprint

        # 价格版本：验收成本归因。
        db.execute(
            "INSERT INTO model_prices(id,tenant_id,provider,model,price_version,"
            "input_price_per_million,output_price_per_million,"
            "cached_input_price_per_million,cache_write_price_per_million) "
            "VALUES(?,?,?,?,1,1.0,2.0,0.5,0.2)",
            (str(uuid.uuid4()), tenant_id, "openai", "reviewer-e2e-model"),
        )
        db.commit()

        def transport_handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            assert body["messages"][0]["role"] == "system"
            user = body["messages"][1]["content"]
            assert "<<<UNTRUSTED_REVIEW_DATA>>>" in user
            return _provider_response(payload)

        from services.model_gateway.client import OpenAIChatClient

        client = OpenAIChatClient(
            "https://llm.example.test/v1",
            "test-key",
            "reviewer-e2e-model",
            transport=httpx.MockTransport(transport_handler),
        )

        result = execution_service.run_reviewer_execution(
            db, tenant_id, run_id, lambda: client, provider="openai"
        )
        assert result["status"] == "SUCCEEDED"

        # 1. 建议：3 条 PROPOSED，verdict 语义覆盖 CONFIRMED/DUPLICATE/NEEDS_HUMAN。
        proposals = persistence.get_proposed_decisions(db, tenant_id, run_id)
        assert len(proposals) == 3
        verdicts = sorted(item["verdict"] for item in proposals)
        assert verdicts == ["CONFIRMED", "DUPLICATE", "NEEDS_HUMAN"]
        stage_row = db.execute(
            "SELECT DISTINCT stage FROM change_review_decisions WHERE tenant_id=?",
            (tenant_id,),
        ).fetchone()
        assert stage_row["stage"] == "PROPOSED"  # 不标记为最终确认

        # 2. 执行审计：raw + parsed + fingerprint + prompt 版本。
        execution = db.execute(
            "SELECT * FROM change_review_reviewer_executions "
            "WHERE tenant_id=? AND decision_run_id=?",
            (tenant_id, run_id),
        ).fetchone()
        assert execution["status"] == "SUCCEEDED"
        assert execution["context_fingerprint"] == fingerprint
        assert execution["prompt_version"] == "reviewer-prompt-v1"
        assert execution["response_hash"]
        parsed = execution["parsed_output"]
        if isinstance(parsed, str):
            parsed = json.loads(parsed)
        assert parsed["schemaVersion"] == REVIEWER_OUTPUT_SCHEMA_VERSION

        # 3. 用量与成本：Provider 真实 usage 归因到 purpose=reviewer。
        usage = db.execute(
            "SELECT * FROM model_usage WHERE tenant_id=? AND purpose='reviewer'",
            (tenant_id,),
        ).fetchone()
        assert usage["prompt_tokens"] == 900
        assert usage["completion_tokens"] == 260
        assert usage["cached_input_tokens"] == 100
        assert usage["reasoning_tokens"] == 40
        assert usage["cost_status"] == "priced"
        assert float(usage["cost_usd"]) > 0
        assert usage["step_id"] == run_id

        # 4. Run 状态与计数。
        run = db.execute(
            "SELECT status, total_findings, confirmed_count, needs_human_count "
            "FROM change_review_decision_runs WHERE tenant_id=? AND id=?",
            (tenant_id, run_id),
        ).fetchone()
        assert run["status"] == "SUCCEEDED"
        assert run["total_findings"] == 3
        assert run["confirmed_count"] == 1
        assert run["needs_human_count"] == 1

        # 5. 幂等：重放同输入不再调模型、不重复计费。
        usage_count_before = db.execute(
            "SELECT COUNT(*) FROM model_usage WHERE tenant_id=? AND purpose='reviewer'",
            (tenant_id,),
        ).fetchone()["count"]
        replay = execution_service.run_reviewer_execution(db, tenant_id, run_id, lambda: client)
        assert replay["status"] == "SUCCEEDED" and replay["reused"]
        usage_count_after = db.execute(
            "SELECT COUNT(*) FROM model_usage WHERE tenant_id=? AND purpose='reviewer'",
            (tenant_id,),
        ).fetchone()["count"]
        assert usage_count_after == usage_count_before
    finally:
        db.close()
