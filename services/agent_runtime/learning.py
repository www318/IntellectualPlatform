"""Learning Loop v1: distill completed Agent runs into reviewable skill candidates.

Candidates are deterministic templates, not LLM-generated prose. Evaluation is
static: it checks that the source run completed, every step succeeded, the
tool sequence is documented, and the candidate has enough content. Publishing
still requires an administrator decision.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, datetime

PASS_SCORE = 0.6
MAX_CANDIDATES = 200


def enabled() -> bool:
    return os.getenv("IPX_LEARNING_ENABLED", "false").strip().lower() in {"1", "true", "yes"}


def _view(row) -> dict:
    item = dict(row)
    for key in ("id", "agent_id", "run_id", "conversation_id", "published_skill_id", "created_by", "reviewed_by"):
        item[key] = str(item[key]) if item.get(key) else None
    evaluation = item.pop("evaluation_json", {}) or {}
    if isinstance(evaluation, str):
        try:
            evaluation = json.loads(evaluation)
        except ValueError:
            evaluation = {}
    item["evaluation"] = evaluation
    return item


def _steps(db, tenant_id: str, run_id: str) -> list[dict]:
    return [
        dict(row)
        for row in db.execute(
            "SELECT step_index,tool_name,status,error FROM agent_run_steps "
            "WHERE tenant_id=? AND run_id=? ORDER BY step_index",
            (tenant_id, run_id),
        ).fetchall()
    ]


def _content(question: str, steps: list[dict]) -> str:
    sequence = "\n".join(
        f"{index}. {step['tool_name']} — {step['status']}"
        for index, step in enumerate(steps, start=1)
    )
    return (
        f"# 经验：{question[:120]}\n\n"
        f"适用场景：{question[:300]}\n\n"
        f"成功路径：\n{sequence}\n\n"
        "约束：\n"
        "- 高风险工具仍需人工审批。\n"
        "- 仅在相同业务场景复用。\n"
        "- 数字、日期和结论必须回到原文核对。"
    )


def create_candidate_from_run(
    db,
    tenant_id: str,
    run_id: str,
    created_by: str | None = None,
) -> tuple[dict | None, bool]:
    """Create (or reuse) one candidate for a completed run."""
    existing = db.execute(
        "SELECT * FROM skill_candidates WHERE tenant_id=? AND run_id=?",
        (tenant_id, run_id),
    ).fetchone()
    if existing:
        return _view(existing), False
    run = db.execute(
        "SELECT id,user_id,agent_id,conversation_id,question,answer,status "
        "FROM agent_runs WHERE id=? AND tenant_id=?",
        (run_id, tenant_id),
    ).fetchone()
    if not run or run["status"] != "completed":
        return None, False
    steps = _steps(db, tenant_id, run_id)
    if not steps:
        return None, False
    candidate_id = str(uuid.uuid4())
    agent_id = str(run["agent_id"]) if run["agent_id"] else None
    creator = created_by or (str(run["user_id"]) if run["user_id"] else None)
    db.execute(
        "INSERT INTO skill_candidates(id,tenant_id,agent_id,run_id,conversation_id,name,description,"
        "content,scope,status,created_by) VALUES(?,?,?,?,?,?,?,?,?, 'pending', ?)",
        (
            candidate_id, tenant_id, agent_id, run_id,
            str(run["conversation_id"]) if run["conversation_id"] else None,
            f"learned-{str(run_id).replace('-', '')[:8]}",
            f"从成功运行提炼：{run['question'][:180]}",
            _content(run["question"], steps),
            "agent" if agent_id else "enterprise",
            creator,
        ),
    )
    db.commit()
    return evaluate_candidate(db, tenant_id, candidate_id), True


def evaluate_candidate(db, tenant_id: str, candidate_id: str) -> dict:
    candidate = get_candidate(db, tenant_id, candidate_id)
    if not candidate:
        raise ValueError("learning candidate not found")
    steps = _steps(db, tenant_id, candidate["run_id"])
    run = db.execute(
        "SELECT status FROM agent_runs WHERE id=? AND tenant_id=?",
        (candidate["run_id"], tenant_id),
    ).fetchone()
    completed = [step for step in steps if step["status"] in {"completed", "succeeded"}]
    tools = [step["tool_name"] for step in steps]
    checks = {
        "run_completed": bool(run and run["status"] == "completed"),
        "has_steps": bool(steps),
        "all_steps_completed": bool(steps) and len(completed) == len(steps),
        "tools_documented": bool(tools) and all(tool in candidate["content"] for tool in tools),
        "content_length": len(candidate["content"]) >= 80,
    }
    score = round(
        0.25 * checks["run_completed"]
        + 0.2 * checks["has_steps"]
        + 0.3 * checks["all_steps_completed"]
        + 0.15 * checks["tools_documented"]
        + 0.1 * checks["content_length"],
        3,
    )
    status = candidate["status"]
    if status not in {"published", "rejected"}:
        status = "evaluated" if score >= PASS_SCORE else "pending"
    evaluation = {
        "checks": checks,
        "score": score,
        "passed": score >= PASS_SCORE,
        "run_status": run["status"] if run else "",
        "tool_sequence": tools,
        "step_count": len(steps),
        "evaluated_at": datetime.now(UTC).isoformat(),
    }
    db.execute(
        "UPDATE skill_candidates SET score=?,status=?,evaluation_json=?,updated_at=now() "
        "WHERE id=? AND tenant_id=?",
        (score, status, evaluation, candidate_id, tenant_id),
    )
    db.commit()
    return get_candidate(db, tenant_id, candidate_id)


def get_candidate(db, tenant_id: str, candidate_id: str) -> dict | None:
    row = db.execute(
        "SELECT * FROM skill_candidates WHERE id=? AND tenant_id=?",
        (candidate_id, tenant_id),
    ).fetchone()
    return _view(row) if row else None


def list_candidates(
    db,
    tenant_id: str,
    *,
    status: str | None = None,
    limit: int = 50,
) -> list[dict]:
    clauses = ["c.tenant_id=?"]
    params: list = [tenant_id]
    if status:
        clauses.append("c.status=?")
        params.append(status)
    rows = db.execute(
        "SELECT c.*,a.name AS agent_name FROM skill_candidates c "
        "LEFT JOIN agent_definitions a ON a.id=c.agent_id AND a.tenant_id=c.tenant_id "
        f"WHERE {' AND '.join(clauses)} ORDER BY c.created_at DESC LIMIT ?",
        (*params, max(1, min(limit, MAX_CANDIDATES))),
    ).fetchall()
    return [_view(row) for row in rows]
