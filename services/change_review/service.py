"""Multi-Agent Change Review 编排：Digest → 专业 Agent → Finding → 报告。

只复用现有基础设施：execution_runs/run_events（Trace 自动投影）、agent_versions、
model_usage/cost_entries、change_digests。模型调用并行，所有 DB 写入留在主事务里。
"""
from __future__ import annotations

import json
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC
from decimal import Decimal
from typing import Any, Callable

from services.api.execution_events import append_run_event, ensure_execution_run, mark_execution_status
from services.change_review.agents import build_messages, reviewer_messages
from services.change_review.conflict import detect_conflicts
from services.change_review.conflict.persistence import persist_groups
from services.change_review.conflict.resolver import resolve_groups
from services.change_review.deduplicator import deduplicate
from services.change_review.evidence import validate_finding
from services.change_review.finding_versions import append_version, record_initial_version
from services.change_review.planner import plan_tasks
from services.change_review.schemas import Finding, SEVERITY_ORDER, canonical_key, parse_findings
from services.experience import publisher
from services.model_gateway.client import ChatClient
from services.model_gateway.usage import record_usage

ClientFactory = Callable[[], ChatClient | None]


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _stamp(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _provider_for_profile(db, tenant_id: str, profile_id: str) -> str:
    if not profile_id:
        return ""
    try:
        row = db.execute(
            "SELECT v.name AS provider FROM model_profiles p "
            "JOIN model_providers v ON v.id=p.provider_id AND v.tenant_id=p.tenant_id "
            "WHERE p.id=? AND p.tenant_id=?",
            (profile_id, tenant_id),
        ).fetchone()
    except Exception:
        return ""
    return str(row["provider"]) if row and row.get("provider") else ""


def _call(messages: list[dict[str, str]], factory: ClientFactory):
    client = factory()
    if client is None:
        return None, "尚未配置可用的模型"
    try:
        return client.complete(messages, temperature=0.1, max_tokens=6000), ""
    except Exception as error:  # noqa: BLE001 - 单个 Agent 失败不能拖垮整场审查
        return None, str(error)[:500]


def _cost(db, tenant_id: str, run_id: str) -> float:
    row = db.execute(
        "SELECT COALESCE(SUM(amount),0) AS amount FROM cost_entries "
        "WHERE tenant_id=? AND execution_id=?",
        (tenant_id, run_id),
    ).fetchone()
    return float(row["amount"] or 0) if row else 0.0


def _evidence(finding: Finding, digest: dict[str, Any]) -> str:
    return validate_finding(finding, digest)


#: 会话终态：这些状态下再次启动执行不会重新调用模型。
TERMINAL_SESSION_STATUSES = ("completed", "failed", "partially_completed", "cancelled")


def prepare_review(
    db,
    *,
    tenant_id: str,
    created_by: str | None,
    digest_row: dict[str, Any],
    strategy: str,
    team_id: str | None,
    options: dict[str, Any],
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """冻结本轮审查输入并登记 Agent，不调用模型。

    会话以 ``prepared`` 落库，调用方随后可以立刻拿到 session id 订阅
    ``GET .../sessions/{sid}/events``，再决定何时执行 :func:`execute_review`。

    ``idempotency_key`` 由客户端为一次用户操作生成：重复提交（连点、网络重试）
    复用同一个会话，不会因为重复点击创建第二个审查任务。
    """
    if idempotency_key:
        existing = db.execute(
            "SELECT id, root_run_id, status, summary FROM change_review_sessions "
            "WHERE tenant_id=? AND idempotency_key=?",
            (tenant_id, idempotency_key),
        ).fetchone()
        if existing is not None:
            return {
                "review_id": str(existing["id"]),
                "root_run_id": str(existing["root_run_id"]) if existing["root_run_id"] else "",
                "status": str(existing["status"]),
                "summary": _as_dict(existing["summary"]),
                "reused": True,
            }
    digest = _as_dict(digest_row.get("digest"))
    tasks, skipped = plan_tasks(digest, options)
    session_id = str(uuid.uuid4())
    root_run_id = str(uuid.uuid4())
    files = [item for item in digest.get("files", []) if isinstance(item, dict)]

    db.execute(
        "INSERT INTO change_review_sessions("
        "id,tenant_id,digest_id,root_run_id,created_by,team_id,strategy,status,options,total_files,"
        "idempotency_key"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            session_id,
            tenant_id,
            str(digest_row["id"]),
            root_run_id,
            created_by,
            team_id,
            strategy,
            "prepared",
            options,
            len(files),
            (idempotency_key or "")[:128] or None,
        ),
    )
    ensure_execution_run(
        db, tenant_id, root_run_id, status="queued",
        created_by=created_by, kind="workflow",
    )
    db.execute(
        "UPDATE execution_runs SET parent_run_id=NULL WHERE tenant_id=? AND id=?",
        (tenant_id, root_run_id),
    )

    agents: dict[str, dict[str, Any]] = {}
    for task in tasks:
        agent_id = str(uuid.uuid4())
        run_id = str(uuid.uuid4())
        role = task.role
        profile_id = str((options.get("agents") or {}).get(role, {}).get("model_profile_id") or options.get("model_profile_id") or "")
        version_id = (options.get("agents") or {}).get(role, {}).get("agent_version_id")
        harness_id = (options.get("agents") or {}).get(role, {}).get("harness_id")
        agent_row_id = agent_id
        db.execute(
            "INSERT INTO change_review_agents("
            "id,tenant_id,session_id,run_id,role,agent_id,agent_version_id,harness_id,"
            "model_profile_id,status,files_count"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                agent_row_id, tenant_id, session_id, run_id, role, agent_id,
                version_id, harness_id, profile_id, "queued", len(task.files),
            ),
        )
        ensure_execution_run(
            db, tenant_id, run_id, status="queued",
            created_by=created_by, kind="agent",
        )
        db.execute(
            "UPDATE execution_runs SET parent_run_id=? WHERE tenant_id=? AND id=?",
            (root_run_id, tenant_id, run_id),
        )
        agents[role] = {
            "id": agent_row_id,
            "run_id": run_id,
            "task": task,
            "profile_id": profile_id,
            "version_id": version_id,
            "harness_id": harness_id,
        }

    for item in skipped:
        agent_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO change_review_agents("
            "id,tenant_id,session_id,role,status,skip_reason"
            ") VALUES(?,?,?,?,?,?)",
            (agent_id, tenant_id, session_id, item.role, "skipped", item.reason),
        )

    db.commit()
    return {
        "review_id": session_id,
        "root_run_id": root_run_id,
        "status": "prepared",
        "summary": {
            "strategy": strategy,
            "plannedAgents": [task.role for task in tasks],
            "skipped": [{"role": item.role, "reason": item.reason} for item in skipped],
        },
    }


def run_review(
    db,
    *,
    tenant_id: str,
    created_by: str | None,
    digest_row: dict[str, Any],
    strategy: str,
    team_id: str | None,
    options: dict[str, Any],
    client_factory: ClientFactory,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """同步完成一次审查：先冻结输入，再执行模型调用。"""
    prepared = prepare_review(
        db,
        tenant_id=tenant_id,
        created_by=created_by,
        digest_row=digest_row,
        strategy=strategy,
        team_id=team_id,
        options=options,
        idempotency_key=idempotency_key,
    )
    return execute_review(
        db,
        tenant_id=tenant_id,
        session_id=prepared["review_id"],
        client_factory=client_factory,
    )


def execute_review(
    db,
    *,
    tenant_id: str,
    session_id: str,
    client_factory: ClientFactory,
    claimed: bool = False,
) -> dict[str, Any]:
    """执行（或恢复）一个已 prepared 的会话：模型调用 → Finding → 冲突 → 报告。

    幂等：会话已是终态时直接返回既有摘要，不重复调用模型、不重复计费。
    ``claimed=True`` 表示调用方已经用乐观锁把会话推进到 running（例如
    ``POST .../sessions/{sid}/start``），此时跳过重复认领。
    """
    session = db.execute(
        "SELECT * FROM change_review_sessions WHERE tenant_id=? AND id=?",
        (tenant_id, session_id),
    ).fetchone()
    if session is None:
        raise ValueError(f"审查会话不存在：{session_id}")
    session = dict(session)
    root_run_id = str(session.get("root_run_id") or "")
    created_by = str(session["created_by"]) if session.get("created_by") else None
    strategy = str(session.get("strategy") or "full")
    options = _as_dict(session.get("options"))
    if str(session.get("status") or "") in TERMINAL_SESSION_STATUSES:
        return {
            "review_id": session_id,
            "root_run_id": root_run_id,
            "status": session["status"],
            "summary": _as_dict(session.get("summary")),
            "reused": True,
        }

    digest_row = db.execute(
        "SELECT * FROM change_digests WHERE tenant_id=? AND id=?",
        (tenant_id, str(session["digest_id"])),
    ).fetchone()
    if digest_row is None:
        raise ValueError("变更快照不存在")
    digest_row = dict(digest_row)
    digest = _as_dict(digest_row.get("digest"))
    tasks, _skipped = plan_tasks(digest, options)
    tasks_by_role = {task.role: task for task in tasks}

    agent_rows = db.execute(
        "SELECT * FROM change_review_agents WHERE tenant_id=? AND session_id=? "
        "AND status <> 'skipped' ORDER BY created_at, id",
        (tenant_id, session_id),
    ).fetchall()
    agents: dict[str, dict[str, Any]] = {}
    for row in agent_rows:
        role = str(row["role"])
        task = tasks_by_role.get(role)
        if task is None:
            continue
        agents[role] = {
            "id": str(row["id"]),
            "run_id": str(row["run_id"]) if row["run_id"] else "",
            "task": task,
            "profile_id": str(row["model_profile_id"] or ""),
            "version_id": row["agent_version_id"],
            "harness_id": row["harness_id"],
        }
    skipped = _skipped

    # 认领执行：只有 prepared/pending 的会话能进入 running。并发或重复点击
    # 「启动审查」时，输家拿不到行，直接返回当前状态，不会产生第二个批次。
    if not claimed:
        claimed_row = db.execute(
            "UPDATE change_review_sessions SET status='running' "
            "WHERE tenant_id=? AND id=? AND status NOT IN ('running',"
            + ",".join(f"'{item}'" for item in TERMINAL_SESSION_STATUSES)
            + ") RETURNING id",
            (tenant_id, session_id),
        ).fetchone()
        if claimed_row is None:
            db.rollback()
            current = db.execute(
                "SELECT status, summary FROM change_review_sessions WHERE tenant_id=? AND id=?",
                (tenant_id, session_id),
            ).fetchone()
            return {
                "review_id": session_id,
                "root_run_id": root_run_id,
                "status": str(current["status"]) if current else "unknown",
                "summary": _as_dict(current["summary"]) if current else {},
                "reused": True,
            }
        db.commit()
    append_run_event(
        tenant_id, root_run_id,
        {"type": "run", "status": "running", "message": f"审查启动：{len(agents)} 个 Agent"},
        kind="workflow", created_by=created_by,
    )
    for role, record in agents.items():
        append_run_event(
            tenant_id, record["run_id"],
            {"type": "step_started", "name": role, "files": len(record["task"].files)},
        )
        append_run_event(
            tenant_id, root_run_id,
            {"type": "team_task_started", "role": role, "run_id": record["run_id"]},
            kind="workflow",
        )

    # 只有模型调用放线程池；DB 写入保持单连接，避免并发事务互相踩踏。
    pending: dict[str, tuple[Any, str]] = {}
    parallel = max(1, min(4, int(options.get("max_parallel_agents") or 4)))
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        futures = {
            pool.submit(_call, build_messages(record["task"], digest), client_factory): role
            for role, record in agents.items()
        }
        for future in as_completed(futures):
            role = futures[future]
            result, error = future.result()
            pending[role] = (result, error)

    provider = _provider_for_profile(db, tenant_id, str(options.get("model_profile_id") or ""))
    all_findings: list[tuple[str, Finding]] = []
    reviewed_files: set[str] = set()
    failures = 0

    for role, record in agents.items():
        result, error = pending[role]
        model = getattr(result, "model", "")
        if result is None:
            failures += 1
            db.execute(
                "UPDATE change_review_agents SET status='failed', error=? WHERE tenant_id=? AND id=?",
                (error, tenant_id, record["id"]),
            )
            record_usage(
                db, tenant_id, "change_review", model=model, provider=provider,
                latency_ms=0, status="error", run_id=record["run_id"],
                agent_execution_id=record["id"],
                details={"role": role, "reason": "model_call_failed"},
            )
            append_run_event(
                tenant_id, record["run_id"],
                {"type": "error", "message": error[:200]},
            )
            continue
        try:
            findings, summary = parse_findings(result.text)
        except (ValueError, json.JSONDecodeError) as parse_error:
            failures += 1
            db.execute(
                "UPDATE change_review_agents SET status='failed', error=? WHERE tenant_id=? AND id=?",
                (str(parse_error)[:500], tenant_id, record["id"]),
            )
            record_usage(
                db, tenant_id, "change_review", model=model, provider=provider,
                prompt_tokens=result.prompt_tokens, completion_tokens=result.completion_tokens,
                cached_input_tokens=result.cached_input_tokens,
                reasoning_tokens=result.reasoning_tokens, latency_ms=result.latency_ms,
                status="error", run_id=record["run_id"],
                agent_execution_id=record["id"],
                details={"role": role, "reason": "unusable_output"},
            )
            append_run_event(
                tenant_id, record["run_id"],
                {"type": "error", "message": str(parse_error)[:200]},
            )
            continue

        for finding in findings:
            # 原始 Agent 输出先冻结，后续验证/裁决只追加版本，不覆盖它。
            raw_payload = finding.model_dump()
            finding.verification_status = _evidence(finding, digest)
            evidence = {
                "file": finding.file_path,
                "start_line": finding.start_line,
                "end_line": finding.end_line,
                "quote": finding.quote,
                "status": finding.verification_status,
            }
            finding_key = f"{finding.category}:{finding.file_path}:{finding.start_line or 0}:{finding.title[:60]}"
            finding_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO change_review_findings("
                "id,tenant_id,session_id,source_agent_id,finding_key,category,severity,title,description,"
                "file_path,start_line,end_line,quote,confidence,verification_status,reasoning,recommendation,"
                "status,evidence,raw_payload,version"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    finding_id, tenant_id, session_id, record["id"], finding_key[:128],
                    finding.category, finding.severity, finding.title[:300], finding.description,
                    finding.file_path, finding.start_line, finding.end_line, finding.quote,
                    finding.confidence, finding.verification_status, finding.reasoning,
                    finding.recommendation, "validated", evidence, raw_payload, 1,
                ),
            )
            record_initial_version(
                db, tenant_id, finding_id,
                created_by=created_by, reason=f"agent:{role}",
            )
            all_findings.append((finding_id, finding))
        reviewed_files.update(str(item.get("path")) for item in record["task"].files)
        amount = _cost(db, tenant_id, record["run_id"])
        db.execute(
            "UPDATE change_review_agents SET status='succeeded', findings_count=?, "
            "prompt_tokens=?, completion_tokens=?, latency_ms=?, cost_usd=?, "
            "completed_at=now() WHERE tenant_id=? AND id=?",
            (
                len(findings), result.prompt_tokens, result.completion_tokens,
                result.latency_ms, amount, tenant_id, record["id"],
            ),
        )
        record_usage(
            db, tenant_id, "change_review", model=model, provider=provider,
            prompt_tokens=result.prompt_tokens, completion_tokens=result.completion_tokens,
            cached_input_tokens=result.cached_input_tokens,
            reasoning_tokens=result.reasoning_tokens, latency_ms=result.latency_ms,
            status="ok", run_id=record["run_id"],
            agent_execution_id=record["id"],
            details={"role": role, "findings": len(findings), "summary": summary[:200]},
        )
        append_run_event(
            tenant_id, record["run_id"],
            {"type": "step_finished", "name": role, "findings": len(findings), "cost_usd": amount},
        )
        append_run_event(
            tenant_id, root_run_id,
            {"type": "team_task_finished", "role": role, "findings": len(findings)},
            kind="workflow",
        )

    # 冲突检测：确定性分组，语义裁决留给 Reviewer（Batch 3）。
    conflict_groups = resolve_groups(detect_conflicts(all_findings))
    conflict_group_ids = persist_groups(db, tenant_id, session_id, conflict_groups)

    # Reviewer 只做语义复核；客观事实已经由 evidence.py 验证完毕。
    canonical = deduplicate([finding for _, finding in all_findings])
    canonical_ids: dict[str, str] = {}
    for finding_id, finding in all_findings:
        canonical_ids.setdefault(canonical_key(finding), finding_id)
    for finding_id, finding in all_findings:
        append_version(
            db, tenant_id, finding_id,
            changes={"canonical_finding_id": canonical_ids.get(canonical_key(finding))},
            created_by=created_by, reason="deduplication",
        )
    reviewer_summary = "无需复核的 Finding"
    if canonical:
        payload = [
            item.model_dump(include={"category", "severity", "title", "description", "file_path", "start_line", "quote", "confidence", "verification_status"})
            for item in canonical
        ]
        result, error = _call(reviewer_messages(payload), client_factory)
        if result is None:
            reviewer_summary = f"Reviewer 不可用：{error[:120]}"
        else:
            try:
                _, reviewer_summary = parse_findings(result.text)
            except (ValueError, json.JSONDecodeError):
                reviewer_summary = "Reviewer 输出无法解析；保留证据验证后的 Finding"
            record_usage(
                db, tenant_id, "change_review", model=getattr(result, "model", ""), provider=provider,
                prompt_tokens=result.prompt_tokens, completion_tokens=result.completion_tokens,
                cached_input_tokens=result.cached_input_tokens,
                reasoning_tokens=result.reasoning_tokens, latency_ms=result.latency_ms,
                status="ok", run_id=root_run_id,
                details={"role": "reviewer"},
            )

    status = "completed" if failures == 0 else ("failed" if not agents else "partially_completed")
    summary = {
        "strategy": strategy,
        "reviewer": reviewer_summary,
        "severity_counts": {
            level: sum(1 for item in canonical if item.severity == level)
            for level in SEVERITY_ORDER
        },
        "evidence_counts": {
            "valid": sum(1 for item in canonical if item.verification_status == "EVIDENCE_VALID"),
            "invalid": sum(1 for item in canonical if item.verification_status == "EVIDENCE_INVALID"),
        },
        "skipped": [{"role": item.role, "reason": item.reason} for item in skipped],
        "conflictGroups": {
            "total": len(conflict_groups),
            "byType": {
                conflict_type: sum(
                    1 for item in conflict_groups if item.conflict_type == conflict_type
                )
                for conflict_type in sorted(
                    {item.conflict_type for item in conflict_groups}
                )
            },
            "ids": conflict_group_ids,
        },
    }
    total_cost = sum(_cost(db, tenant_id, record["run_id"]) for record in agents.values())
    db.execute(
        "UPDATE change_review_sessions SET status=?, reviewed_files=?, finding_count=?, "
        "summary=?, estimated_cost_usd=?, completed_at=now() WHERE tenant_id=? AND id=?",
        (status, len(reviewed_files), len(canonical), summary, total_cost, tenant_id, session_id),
    )
    # E2E-06-01a：终态证据与业务行同事务提交；发布失败不影响审查结果。
    publisher.emit(
        db,
        tenant_id=tenant_id,
        source_type="change_review_session",
        source_id=session_id,
        event="review.completed" if status != "failed" else "review.failed",
        summary={
            "status": status,
            "strategy": strategy,
            "files": len(reviewed_files),
            "findings": len(canonical),
            "severity": summary.get("severity_counts", {}),
            "evidence": summary.get("evidence_counts", {}),
            "conflicts": (summary.get("conflictGroups") or {}).get("total", 0),
            "skipped_roles": [item.get("role", "") for item in summary.get("skipped") or []],
            "agent_count": len(agents),
        },
        session_id=session_id,
        actor_user_id=created_by,
    )
    db.commit()
    if status != "failed":
        append_run_event(
            tenant_id, root_run_id,
            {
                "type": "done", "status": "succeeded" if status == "completed" else "partial",
                "findings": len(canonical), "cost_usd": total_cost,
            },
            kind="workflow", created_by=created_by,
        )
    else:
        mark_execution_status(tenant_id, root_run_id, "failed")
        append_run_event(tenant_id, root_run_id, {"type": "error", "message": "所有 Agent 均失败"}, kind="workflow")
    return {"review_id": session_id, "root_run_id": root_run_id, "status": status, "summary": summary}


def mark_review_failed(
    db,
    *,
    tenant_id: str,
    session_id: str,
    error: str,
) -> None:
    """执行过程整体失败时收敛会话状态，让「重试」有明确起点。

    只在会话仍处于 running 时生效；已经终结的会话不会被覆盖。
    """
    row = db.execute(
        "SELECT root_run_id, status FROM change_review_sessions WHERE tenant_id=? AND id=?",
        (tenant_id, session_id),
    ).fetchone()
    if row is None or str(row["status"]) != "running":
        return
    db.execute(
        "UPDATE change_review_sessions SET status='failed', "
        "summary=jsonb_set(COALESCE(summary,'{}'::jsonb), '{error}', to_jsonb(?::text), true), "
        "completed_at=now() WHERE tenant_id=? AND id=? AND status='running'",
        (str(error)[:1000], tenant_id, session_id),
    )
    # E2E-06-01a：执行失败同样是经验来源；只记录错误摘要，不记录堆栈。
    publisher.emit(
        db,
        tenant_id=tenant_id,
        source_type="change_review_session",
        source_id=session_id,
        event="review.failed",
        summary={"status": "failed", "error": str(error)[:300]},
        session_id=session_id,
    )
    db.commit()
    root_run_id = str(row["root_run_id"] or "")
    if root_run_id:
        mark_execution_status(tenant_id, root_run_id, "failed")
        append_run_event(
            tenant_id, root_run_id,
            {"type": "error", "message": str(error)[:200]},
            kind="workflow",
        )


def build_report(db, tenant_id: str, session_id: str) -> dict[str, Any]:
    session = db.execute(
        "SELECT * FROM change_review_sessions WHERE tenant_id=? AND id=?",
        (tenant_id, session_id),
    ).fetchone()
    if not session:
        return {}
    finding_rows = db.execute(
        "SELECT f.*, a.role AS agent_role FROM change_review_findings f "
        "LEFT JOIN change_review_agents a ON a.id=f.source_agent_id "
        "WHERE f.tenant_id=? AND f.session_id=? ORDER BY f.created_at",
        (tenant_id, session_id),
    ).fetchall()
    agent_rows = db.execute(
        "SELECT role,status,findings_count,prompt_tokens,completion_tokens,cost_usd,error,skip_reason "
        "FROM change_review_agents WHERE tenant_id=? AND session_id=? ORDER BY role",
        (tenant_id, session_id),
    ).fetchall()
    return {
        "id": session_id,
        "digestId": str(session["digest_id"]),
        "rootRunId": str(session["root_run_id"]) if session["root_run_id"] else None,
        "status": session["status"],
        "strategy": session["strategy"],
        "totalFiles": int(session["total_files"] or 0),
        "reviewedFiles": int(session["reviewed_files"] or 0),
        "findingCount": int(session["finding_count"] or 0),
        "costUsd": float(session["estimated_cost_usd"] or 0),
        "summary": _as_dict(session["summary"]),
        "agents": [dict(row) for row in agent_rows],
        "findings": [dict(row) for row in finding_rows],
    }


def build_review_report(db, tenant_id: str, session_id: str) -> dict[str, Any]:
    """一次审查的完整报告（CR-17）。

    全部字段来自服务端事实：Digest、Reviewer 执行、Finding、Decision、Evidence、
    冲突与人工裁决、验证记录、成本与执行时间线。未解决问题显式列出，不做推断。
    """
    session = db.execute(
        "SELECT * FROM change_review_sessions WHERE tenant_id=? AND id=?",
        (tenant_id, session_id),
    ).fetchone()
    if not session:
        return {}
    root_run_id = str(session["root_run_id"]) if session["root_run_id"] else ""

    digest_row = db.execute(
        "SELECT id,branch,signature,stats,batch_count,status,created_at,updated_at,digest "
        "FROM change_digests WHERE tenant_id=? AND id=?",
        (tenant_id, str(session["digest_id"])),
    ).fetchone()
    digest_files = _as_list(_as_dict(digest_row["digest"]).get("files")) if digest_row else []

    agents = [
        {
            "id": str(row["id"]),
            "role": row["role"],
            "status": row["status"],
            "findingsCount": int(row["findings_count"] or 0),
            "filesCount": int(row["files_count"] or 0),
            "promptTokens": int(row["prompt_tokens"] or 0),
            "completionTokens": int(row["completion_tokens"] or 0),
            "latencyMs": int(row["latency_ms"] or 0),
            "costUsd": float(row["cost_usd"] or 0),
            "error": row["error"] or "",
            "skipReason": row["skip_reason"] or "",
            "modelProfileId": row["model_profile_id"] or "",
            "completedAt": _stamp(row["completed_at"]),
        }
        for row in db.execute(
            "SELECT * FROM change_review_agents WHERE tenant_id=? AND session_id=? "
            "ORDER BY role, id",
            (tenant_id, session_id),
        ).fetchall()
    ]

    findings = [
        {
            "id": str(row["id"]),
            "canonicalFindingId": str(row["canonical_finding_id"])
            if row["canonical_finding_id"]
            else None,
            "sourceAgentRole": row["agent_role"] or "",
            "category": row["category"],
            "severity": row["severity"],
            "title": row["title"],
            "description": row["description"],
            "filePath": row["file_path"],
            "startLine": row["start_line"],
            "endLine": row["end_line"],
            "quote": row["quote"],
            "confidence": float(row["confidence"] or 0),
            "verificationStatus": row["verification_status"],
            "status": row["status"],
            "version": int(row["version"] or 1),
            "createdAt": _stamp(row["created_at"]),
        }
        for row in db.execute(
            "SELECT f.*, a.role AS agent_role FROM change_review_findings f "
            "LEFT JOIN change_review_agents a "
            "  ON a.tenant_id=f.tenant_id AND a.id=f.source_agent_id "
            "WHERE f.tenant_id=? AND f.session_id=? ORDER BY f.created_at, f.id",
            (tenant_id, session_id),
        ).fetchall()
    ]

    decision_runs = [
        {
            "id": str(row["id"]),
            "status": row["status"],
            "totalFindings": int(row["total_findings"] or 0),
            "confirmedCount": int(row["confirmed_count"] or 0),
            "rejectedCount": int(row["rejected_count"] or 0),
            "needsHumanCount": int(row["needs_human_count"] or 0),
            "contextFingerprint": row["context_fingerprint"] or "",
            "startedAt": _stamp(row["started_at"]),
            "completedAt": _stamp(row["completed_at"]),
            "createdAt": _stamp(row["created_at"]),
        }
        for row in db.execute(
            "SELECT * FROM change_review_decision_runs WHERE tenant_id=? AND session_id=? "
            "ORDER BY created_at, id",
            (tenant_id, session_id),
        ).fetchall()
    ]

    decisions = [
        {
            "id": str(row["id"]),
            "decisionRunId": str(row["decision_run_id"]),
            "findingId": str(row["finding_id"]),
            "verdict": row["decision"],
            "severity": row["severity"],
            "confidence": float(row["confidence"]) if row["confidence"] is not None else None,
            "stage": row["stage"],
            "reasoningSummary": row["reasoning_summary"] or "",
            "sequence": int(row["sequence"] or 0),
            "createdAt": _stamp(row["created_at"]),
        }
        for row in db.execute(
            "SELECT * FROM change_review_decisions WHERE tenant_id=? AND session_id=? "
            "ORDER BY sequence",
            (tenant_id, session_id),
        ).fetchall()
    ]

    evidence = [
        {
            "id": str(row["id"]),
            "decisionId": str(row["decision_id"]),
            "filePath": row["file_path"],
            "startLine": row["start_line"],
            "endLine": row["end_line"],
            "quote": row["quote"],
            "type": row["evidence_type"],
            "validationStatus": row["validation_status"],
            "excerptHash": (row["excerpt_hash"] or "").strip() or None,
        }
        for row in db.execute(
            "SELECT e.* FROM change_review_decision_evidence e "
            "JOIN change_review_decisions d "
            "  ON d.tenant_id=e.tenant_id AND d.id=e.decision_id "
            "WHERE e.tenant_id=? AND d.session_id=? ORDER BY e.created_at, e.id",
            (tenant_id, session_id),
        ).fetchall()
    ]

    conflicts = []
    for group in db.execute(
        "SELECT * FROM change_review_conflict_groups WHERE tenant_id=? AND session_id=? "
        "ORDER BY conflict_type, created_at, id",
        (tenant_id, session_id),
    ).fetchall():
        members = [
            {"findingId": str(row["finding_id"]), "role": row["role"]}
            for row in db.execute(
                "SELECT finding_id, role FROM change_review_conflict_members "
                "WHERE tenant_id=? AND conflict_group_id=? ORDER BY role, finding_id",
                (tenant_id, str(group["id"])),
            ).fetchall()
        ]
        arbitrations = [
            {
                "id": str(row["id"]),
                "action": row["action"],
                "status": row["status"],
                "canonicalFindingId": str(row["canonical_finding_id"])
                if row["canonical_finding_id"]
                else None,
                "rationale": row["rationale"] or "",
                "previousVersion": int(row["previous_version"]),
                "newVersion": int(row["new_version"]),
                "actorUserId": str(row["actor_user_id"]),
                "createdAt": _stamp(row["created_at"]),
            }
            for row in db.execute(
                "SELECT * FROM change_review_conflict_arbitrations "
                "WHERE tenant_id=? AND conflict_group_id=? ORDER BY created_at, id",
                (tenant_id, str(group["id"])),
            ).fetchall()
        ]
        conflicts.append(
            {
                "id": str(group["id"]),
                "conflictType": group["conflict_type"],
                "status": group["status"],
                "resolution": group["resolution"] or "",
                "resolutionReason": group["resolution_reason"] or "",
                "canonicalFindingId": str(group["canonical_finding_id"])
                if group["canonical_finding_id"]
                else None,
                "version": int(group["version"] or 1),
                "createdAt": _stamp(group["created_at"]),
                "resolvedAt": _stamp(group["resolved_at"]) if group["resolved_at"] else None,
                "members": members,
                "arbitrations": arbitrations,
            }
        )

    assignments = [
        {
            "id": str(row["id"]),
            "decisionId": str(row["decision_id"]),
            "status": row["status"],
            "assignedUserId": str(row["assigned_user_id"]) if row["assigned_user_id"] else None,
            "version": int(row["version"]),
            "createdBy": str(row["created_by"]),
            "createdAt": _stamp(row["created_at"]),
            "updatedAt": _stamp(row["updated_at"]),
        }
        for row in db.execute(
            "SELECT * FROM change_review_review_assignments WHERE tenant_id=? AND session_id=? "
            "ORDER BY created_at, id",
            (tenant_id, session_id),
        ).fetchall()
    ]
    human_decisions = [
        {
            "id": str(row["id"]),
            "decisionId": str(row["decision_id"]),
            "assignmentId": str(row["assignment_id"]) if row["assignment_id"] else None,
            "actorUserId": str(row["actor_user_id"]),
            "action": row["action"],
            "verdict": row["verdict"],
            "previousDecision": row["previous_decision"],
            "newDecision": row["new_decision"],
            "reason": row["reason"] or "",
            "sequence": int(row["sequence"] or 0),
            "createdAt": _stamp(row["created_at"]),
        }
        for row in db.execute(
            "SELECT h.* FROM change_review_human_decisions h "
            "JOIN change_review_decisions d "
            "  ON d.tenant_id=h.tenant_id AND d.id=h.decision_id "
            "WHERE h.tenant_id=? AND d.session_id=? ORDER BY h.sequence",
            (tenant_id, session_id),
        ).fetchall()
    ]

    validations = [
        {
            "id": str(row["id"]),
            "decisionId": str(row["decision_id"]),
            "decisionRunId": str(row["decision_run_id"]),
            "status": row["status"],
            "result": row["result"] or "",
            "validatorVersion": row["validator_version"] or "",
            "error": row["error"] or "",
            "createdAt": _stamp(row["created_at"]),
        }
        for row in db.execute(
            "SELECT v.* FROM change_review_validation_runs v "
            "JOIN change_review_decisions d "
            "  ON d.tenant_id=v.tenant_id AND d.id=v.decision_id "
            "WHERE v.tenant_id=? AND d.session_id=? ORDER BY v.created_at, v.id",
            (tenant_id, session_id),
        ).fetchall()
    ]

    reviewer_executions = [
        {
            "id": str(row["id"]),
            "decisionRunId": str(row["decision_run_id"]),
            "status": row["status"],
            "provider": row["provider"] or "",
            "model": row["model"] or "",
            "promptVersion": row["prompt_version"] or "",
            "promptTokens": int(row["prompt_tokens"] or 0),
            "completionTokens": int(row["completion_tokens"] or 0),
            "latencyMs": int(row["latency_ms"] or 0),
            "costUsd": float(row["cost_usd"] or 0),
            "error": row["error"] or "",
            "createdAt": _stamp(row["created_at"]),
        }
        for row in db.execute(
            "SELECT * FROM change_review_reviewer_executions "
            "WHERE tenant_id=? AND session_id=? ORDER BY created_at, id",
            (tenant_id, session_id),
        ).fetchall()
    ]

    timeline = [
        {
            "sequence": int(row["sequence"]),
            "type": row["event_type"],
            "createdAt": _stamp(row["created_at"]),
            "payload": _as_dict(row["payload"]),
        }
        for row in db.execute(
            "SELECT sequence,event_type,payload,created_at FROM run_events "
            "WHERE tenant_id=? AND run_id=? ORDER BY sequence",
            (tenant_id, root_run_id),
        ).fetchall()
    ] if root_run_id else []

    open_assignment_statuses = ("PENDING", "IN_REVIEW", "NEEDS_CHANGES")
    unresolved = {
        "needsHumanDecisions": [item["id"] for item in decisions if item["verdict"] == "NEEDS_HUMAN"],
        "openConflicts": [
            item["id"] for item in conflicts if item["status"] in ("open", "escalated")
        ],
        "openAssignments": [
            item["id"] for item in assignments if item["status"] in open_assignment_statuses
        ],
        "invalidEvidenceFindings": [
            item["id"]
            for item in findings
            if item["verificationStatus"] == "EVIDENCE_INVALID"
        ],
        "failedValidations": [item["id"] for item in validations if item["status"] == "FAILED"],
        "failedAgents": [item["role"] for item in agents if item["status"] == "failed"],
    }

    return {
        "session": {
            "id": session_id,
            "digestId": str(session["digest_id"]),
            "rootRunId": root_run_id or None,
            "strategy": session["strategy"],
            "status": session["status"],
            "totalFiles": int(session["total_files"] or 0),
            "reviewedFiles": int(session["reviewed_files"] or 0),
            "findingCount": int(session["finding_count"] or 0),
            "costUsd": float(session["estimated_cost_usd"] or 0),
            "summary": _as_dict(session["summary"]),
            "createdAt": _stamp(session["created_at"]),
            "completedAt": _stamp(session["completed_at"]),
        },
        "digest": {
            "id": str(digest_row["id"]),
            "branch": digest_row["branch"] or "",
            "signature": digest_row["signature"] or "",
            "stats": _as_dict(digest_row["stats"]),
            "fileCount": len(digest_files),
            "batchCount": int(digest_row["batch_count"] or 0),
            "status": digest_row["status"] or "",
            "createdAt": _stamp(digest_row["created_at"]),
            "updatedAt": _stamp(digest_row["updated_at"]),
        }
        if digest_row
        else None,
        "agents": agents,
        "findings": findings,
        "decisionRuns": decision_runs,
        "decisions": decisions,
        "evidence": evidence,
        "conflicts": conflicts,
        "humanReview": {"assignments": assignments, "humanDecisions": human_decisions},
        "validations": validations,
        "reviewerExecutions": reviewer_executions,
        "cost": {
            "sessionUsd": float(session["estimated_cost_usd"] or 0),
            "agentsUsd": sum(item["costUsd"] for item in agents),
            "reviewerExecutionsUsd": sum(item["costUsd"] for item in reviewer_executions),
            "promptTokens": sum(item["promptTokens"] for item in agents)
            + sum(item["promptTokens"] for item in reviewer_executions),
            "completionTokens": sum(item["completionTokens"] for item in agents)
            + sum(item["completionTokens"] for item in reviewer_executions),
        },
        "timeline": timeline,
        "unresolved": unresolved,
    }
