"""Learning Loop v1: distill completed Agent runs into reviewable skill candidates.

Candidates are deterministic templates, not LLM-generated prose. Evaluation is
static: it checks that the source evidence completed, every step succeeded, the
tool sequence is documented, and the candidate has enough content. Publishing
still requires an administrator decision.

E2E-06-05 extends the original single-run loop without replacing it:

* 一个候选可以有多个来源（``skill_candidate_sources``），``run_id`` 只是兼容
  Learning v1 的可空快速索引；
* 候选带结构化字段（purpose / preconditions / steps / required_tools /
  expected_outputs / failure_handling），规则提取不再只写一段自由文本；
* 去重由 ``dedupe_key`` 决定，不再依赖 ``UNIQUE(tenant, run_id)``。
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, datetime

from services.skill_learning import domain

PASS_SCORE = 0.6
MAX_CANDIDATES = 200
#: 单一成功证据的默认置信度；低于发布门槛，只能等待更多来源或人工确认。
LOW_CONFIDENCE = 0.5
#: 完成的多步骤 Run 属于结构化成功证据，可以进入静态评估。
RUN_CONFIDENCE = 0.8


def enabled() -> bool:
    return os.getenv("IPX_LEARNING_ENABLED", "false").strip().lower() in {"1", "true", "yes"}


def _view(row) -> dict:
    item = dict(row)
    for key in (
        "id", "agent_id", "run_id", "conversation_id", "skill_id", "project_id",
        "published_skill_id", "published_version_id", "created_by", "reviewed_by",
    ):
        item[key] = str(item[key]) if item.get(key) else None
    for key in ("preconditions", "steps", "required_tools", "expected_outputs"):
        item[key] = domain.json_list(item.get(key))
    evaluation = item.pop("evaluation_json", {}) or {}
    if isinstance(evaluation, str):
        try:
            evaluation = json.loads(evaluation)
        except ValueError:
            evaluation = {}
    item["evaluation"] = evaluation
    try:
        item["confidence"] = float(item.get("confidence") or 0.0)
    except (TypeError, ValueError):
        item["confidence"] = 0.0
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


def _structured_steps(steps: list[dict]) -> list[dict]:
    return [
        {
            "order": int(step.get("step_index") or index),
            "action": str(step["tool_name"]),
            "tool": str(step["tool_name"]),
            "status": str(step.get("status") or ""),
        }
        for index, step in enumerate(steps, start=1)
    ]


def add_source(
    db,
    tenant_id: str,
    candidate_id: str,
    *,
    source_type: str,
    source_id: str,
    project_id: str | None = None,
    evidence_ref: str = "",
    contribution: str = "",
) -> bool:
    """幂等追加一个候选来源；重复关联返回 False。"""
    if source_type not in domain.SOURCE_TYPES:
        raise ValueError("unsupported source type")
    cursor = db.execute(
        "INSERT INTO skill_candidate_sources("
        "id,tenant_id,candidate_id,source_type,source_id,project_id,evidence_ref,contribution"
        ") VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT (tenant_id, candidate_id, source_type, source_id) DO NOTHING",
        (
            str(uuid.uuid4()), tenant_id, candidate_id, source_type, source_id,
            project_id, (evidence_ref or "")[:200], (contribution or "")[:200],
        ),
    )
    return bool(getattr(cursor, "rowcount", 0))


def create_candidate_from_run(
    db,
    tenant_id: str,
    run_id: str,
    created_by: str | None = None,
) -> tuple[dict | None, bool]:
    """Create (or reuse) one candidate for a completed run."""
    dedupe_key = domain.candidate_dedupe_key("run", subject=run_id)
    existing = db.execute(
        "SELECT * FROM skill_candidates WHERE tenant_id=? AND dedupe_key=?",
        (tenant_id, dedupe_key),
    ).fetchone()
    if existing:
        return _view(existing), False
    run = db.execute(
        "SELECT id,user_id,agent_id,conversation_id,project_id,question,answer,status "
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
    project_id = str(run["project_id"]) if run["project_id"] else None
    structured = _structured_steps(steps)
    tools = domain.required_tools(step["tool_name"] for step in steps)
    name = f"learned-{str(run_id).replace('-', '')[:8]}"
    description = f"从成功运行提炼：{run['question'][:180]}"
    content = _content(run["question"], steps)
    digest = domain.content_hash(
        name=name, description=description, content=content,
        scope="agent" if agent_id else "enterprise",
        project_id=project_id, tools=tools,
    )
    db.execute(
        "INSERT INTO skill_candidates("
        "id,tenant_id,agent_id,run_id,conversation_id,project_id,dedupe_key,name,description,"
        "purpose,preconditions,steps,required_tools,expected_outputs,failure_handling,"
        "content,content_hash,confidence,scope,status,created_by"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'pending', ?)",
        (
            candidate_id, tenant_id, agent_id, run_id,
            str(run["conversation_id"]) if run["conversation_id"] else None,
            project_id, dedupe_key, name, description,
            f"复现一次已成功的多步骤执行：{run['question'][:300]}",
            [], structured, tools,
            [f"完成原任务：{run['question'][:200]}"],
            "",
            content, digest, RUN_CONFIDENCE,
            "agent" if agent_id else "enterprise",
            creator,
        ),
    )
    add_source(
        db, tenant_id, candidate_id,
        source_type="run", source_id=run_id, project_id=project_id,
        evidence_ref=f"agent_run_steps:{len(steps)}",
        contribution=f"completed run with {len(steps)} steps",
    )
    db.commit()
    return evaluate_candidate(db, tenant_id, candidate_id), True


def evaluate_candidate(db, tenant_id: str, candidate_id: str) -> dict:
    candidate = get_candidate(db, tenant_id, candidate_id)
    if not candidate:
        raise ValueError("learning candidate not found")
    source_rows = db.execute(
        "SELECT source_type,source_id,project_id FROM skill_candidate_sources "
        "WHERE tenant_id=? AND candidate_id=?",
        (tenant_id, candidate_id),
    ).fetchall()
    sources = [dict(row) for row in source_rows]
    steps = candidate.get("steps") or []
    tools = candidate.get("required_tools") or []

    if candidate.get("run_id"):
        run_steps = _steps(db, tenant_id, str(candidate["run_id"]))
        run = db.execute(
            "SELECT status FROM agent_runs WHERE id=? AND tenant_id=?",
            (candidate["run_id"], tenant_id),
        ).fetchone()
        completed = [step for step in run_steps if step["status"] in {"completed", "succeeded"}]
        checks = {
            "run_completed": bool(run and run["status"] == "completed"),
            "has_steps": bool(run_steps),
            "all_steps_completed": bool(run_steps) and len(completed) == len(run_steps),
            "tools_documented": bool(run_steps) and all(
                step["tool_name"] in candidate["content"] for step in run_steps
            ),
            "content_length": len(candidate["content"]) >= 80,
        }
        tool_sequence = [step["tool_name"] for step in run_steps]
        score = round(
            0.25 * checks["run_completed"]
            + 0.2 * checks["has_steps"]
            + 0.3 * checks["all_steps_completed"]
            + 0.15 * checks["tools_documented"]
            + 0.1 * checks["content_length"],
            3,
        )
    else:
        checks = {
            "has_sources": bool(sources),
            "source_project_consistent": _projects_consistent(candidate, sources),
            "steps_documented": bool(steps),
            "tools_declared": all(
                not (isinstance(step, dict) and step.get("tool")) or step.get("tool") in tools
                for step in steps
            ),
            "content_length": len(candidate["content"]) >= 80,
        }
        score = round(
            0.25 * checks["has_sources"]
            + 0.25 * checks["source_project_consistent"]
            + 0.3 * checks["steps_documented"]
            + 0.1 * checks["tools_declared"]
            + 0.1 * checks["content_length"],
            3,
        )
        tool_sequence = [str(step.get("tool") or step.get("action") or "") for step in steps if isinstance(step, dict)]

    # 低置信度证据可以通过静态检查，但不能进入可发布状态：单次成功不足以
    # 证明这是一条稳定的可复用流程。
    evidence_ok = float(candidate.get("confidence") or 0.0) >= PASS_SCORE
    passed = score >= PASS_SCORE and evidence_ok
    status = candidate["status"]
    if status not in {"published", "rejected", "changes_requested"}:
        status = "evaluated" if passed else "pending"
    evaluation = {
        "checks": checks,
        "score": score,
        "passed": passed,
        "evidence_ok": evidence_ok,
        "confidence": float(candidate.get("confidence") or 0.0),
        "source_count": len(sources),
        "tool_sequence": tool_sequence,
        "step_count": len(steps) if steps else len(tool_sequence),
        "evaluated_at": datetime.now(UTC).isoformat(),
    }
    db.execute(
        "UPDATE skill_candidates SET score=?,status=?,evaluation_json=?,content_hash=?,updated_at=now() "
        "WHERE id=? AND tenant_id=?",
        (
            score, status, evaluation,
            domain.content_hash(
                name=candidate["name"], description=candidate["description"],
                content=candidate["content"], scope=candidate["scope"],
                project_id=candidate.get("project_id"), tools=tools,
            ),
            candidate_id, tenant_id,
        ),
    )
    db.commit()
    return get_candidate(db, tenant_id, candidate_id)


def _projects_consistent(candidate: dict, sources: list[dict]) -> bool:
    expected = candidate.get("project_id")
    if not expected:
        return True
    return bool(sources) and all(
        str(source.get("project_id") or "") == str(expected) for source in sources
    )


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
    project_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    clauses = ["c.tenant_id=?"]
    params: list = [tenant_id]
    if status:
        clauses.append("c.status=?")
        params.append(status)
    if project_id:
        clauses.append("c.project_id=?")
        params.append(project_id)
    rows = db.execute(
        "SELECT c.*,a.name AS agent_name FROM skill_candidates c "
        "LEFT JOIN agent_definitions a ON a.id=c.agent_id AND a.tenant_id=c.tenant_id "
        f"WHERE {' AND '.join(clauses)} ORDER BY c.created_at DESC LIMIT ?",
        (*params, max(1, min(limit, MAX_CANDIDATES))),
    ).fetchall()
    return [_view(row) for row in rows]
