"""Skill 效果观察指标（E2E-06-07）。

这是一个**观察层**，不是因果评估器。平台没有“技能被调用”的事件，只有：

* ``agent_runs.capability_snapshot_json``：本次 Run 曝光了哪些技能版本；
* Run 终态、开始/更新时间（耗时代理）；
* ``model_usage``：归因到 Run 的 Token；
* ``agent_run_steps``：工具步骤与错误数；
* ``approval_count`` / ``resume_count``：审批与恢复次数。

因此本模块只回答“曝光了某技能的 Run 后来表现如何”，不回答“技能是否让
结果变好”。所有差异都是描述性的，未控制任务难度、Agent、模型、项目和时间。
"""
from __future__ import annotations

import json
import statistics
from datetime import UTC, datetime, timedelta
from typing import Any, Iterable

#: 计入结果统计的终态；running / waiting_approval 不参与完成率。
TERMINAL = {"completed", "failed", "error", "cancelled"}
#: 低于该样本量不返回比率，避免用 1–2 次运行下结论。
MIN_SAMPLE = 5
#: 分母口径：单次 Run 的“技能曝光”，不是技能调用次数。
EXPOSURE_UNIT = "run_exposure"
ATTRIBUTION_NOTES = [
    "本报告只观察『技能是否出现在 Run 的能力快照中』，不证明技能被调用或影响了结果。",
    "完成率、Token、耗时差异未控制任务难度、Agent、模型、项目与时间等混杂因素，不能作为因果结论。",
    "样本不足时比率返回 null，不使用 0 或猜测值。",
    "这些指标不得用于自动晋升、下架技能或评价个人。",
    "缺少能力快照或 Token 记录的 Run 列入 uncounted，不按 0 处理。",
]


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _snapshot(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        if not raw.strip():
            return None
        try:
            value = json.loads(raw)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None
    return None


def _skills(document: dict[str, Any]) -> list[dict[str, Any]]:
    items = document.get("skills")
    if not isinstance(items, list):
        return []
    skills: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        skills.append({
            "skill_id": _text(item.get("id")),
            "name": _text(item.get("name")) or _text(item.get("id"))[:8],
            "version": int(item.get("version") or 0),
            "content_digest": _text(item.get("content_digest")),
            "pinned": bool(item.get("pinned")),
        })
    return skills


def _duration_ms(row: dict[str, Any]) -> float | None:
    created, updated = row.get("created_at"), row.get("updated_at")
    if not isinstance(created, datetime) or not isinstance(updated, datetime):
        return None
    return max(0.0, (updated - created).total_seconds() * 1000)


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator < MIN_SAMPLE:
        return None
    return round(numerator / denominator, 4)


def _metrics(
    runs: list[dict[str, Any]],
    tokens: dict[str, int],
    steps: dict[str, dict[str, int]],
) -> dict[str, Any]:
    terminal = [run for run in runs if run["status"] in TERMINAL]
    completed = [run for run in terminal if run["status"] == "completed"]
    durations = [
        value for value in (_duration_ms(run) for run in terminal)
        if value is not None
    ]
    token_values = [tokens[str(run["id"])] for run in terminal if str(run["id"]) in tokens]
    total_steps = sum(steps.get(str(run["id"]), {}).get("steps", 0) for run in runs)
    error_steps = sum(steps.get(str(run["id"]), {}).get("errors", 0) for run in runs)
    approvals = [int(run.get("approval_count") or 0) for run in terminal]
    completed_rate = _rate(len(completed), len(terminal))
    return {
        "runs": len(runs),
        "terminal_runs": len(terminal),
        "completed": len(completed),
        "failed": len(terminal) - len(completed),
        "completed_rate": completed_rate,
        "failure_rate": None if completed_rate is None else round(1 - completed_rate, 4),
        "sufficient_sample": len(terminal) >= MIN_SAMPLE,
        "avg_tokens": round(statistics.fmean(token_values), 1) if token_values else None,
        "tokens_covered_runs": len(token_values),
        "avg_duration_ms": round(statistics.fmean(durations), 1) if durations else None,
        "duration_ms_p50": round(statistics.median(durations), 1) if durations else None,
        "tool_error_rate": round(error_steps / total_steps, 4) if total_steps else None,
        "tool_steps": total_steps,
        "tool_errors": error_steps,
        "avg_approvals": round(statistics.fmean(approvals), 2) if approvals else None,
    }


def _delta(skill: dict[str, Any], baseline: dict[str, Any]) -> dict[str, float | None]:
    def diff(key: str) -> float | None:
        left, right = skill.get(key), baseline.get(key)
        if left is None or right is None:
            return None
        return round(float(left) - float(right), 4)

    return {
        "completed_rate": diff("completed_rate"),
        "avg_tokens": diff("avg_tokens"),
        "avg_duration_ms": diff("avg_duration_ms"),
        "tool_error_rate": diff("tool_error_rate"),
    }


def _load_runs(
    db, tenant_id: str, cutoff: datetime, *, project_id, agent_id, limit: int,
) -> list[dict[str, Any]]:
    clauses = ["tenant_id=?", "created_at>=?"]
    params: list[Any] = [tenant_id, cutoff]
    if project_id:
        clauses.append("project_id=?")
        params.append(project_id)
    if agent_id:
        clauses.append("agent_id=?")
        params.append(agent_id)
    rows = db.execute(
        "SELECT id,agent_id,project_id,status,created_at,updated_at,approval_count,resume_count,"
        "capability_snapshot_json FROM agent_runs "
        f"WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?",
        (*params, max(1, min(int(limit), 10000))),
    ).fetchall()
    return [dict(row) for row in rows]


def _load_usage(db, tenant_id: str, cutoff: datetime) -> dict[str, int]:
    rows = db.execute(
        "SELECT run_id,SUM(prompt_tokens+completion_tokens) AS tokens FROM model_usage "
        "WHERE tenant_id=? AND created_at>=? AND run_id IS NOT NULL GROUP BY run_id",
        (tenant_id, cutoff),
    ).fetchall()
    return {str(row["run_id"]): int(row["tokens"] or 0) for row in rows}


def _load_steps(db, tenant_id: str, cutoff: datetime) -> dict[str, dict[str, int]]:
    rows = db.execute(
        "SELECT run_id,COUNT(*) AS steps,"
        "COUNT(*) FILTER (WHERE status NOT IN ('completed','succeeded')) AS errors "
        "FROM agent_run_steps WHERE tenant_id=? AND created_at>=? GROUP BY run_id",
        (tenant_id, cutoff),
    ).fetchall()
    return {
        str(row["run_id"]): {"steps": int(row["steps"] or 0), "errors": int(row["errors"] or 0)}
        for row in rows
    }


def observe(
    db,
    tenant_id: str,
    *,
    days: int = 30,
    project_id: str | None = None,
    agent_id: str | None = None,
    skill_id: str | None = None,
    limit_runs: int = 5000,
) -> dict[str, Any]:
    """按技能版本聚合观察指标；返回计数、描述性差异与未计数项。"""
    days = max(1, min(int(days), 365))
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=days)
    runs = _load_runs(
        db, tenant_id, cutoff, project_id=project_id, agent_id=agent_id, limit=limit_runs,
    )
    tokens = _load_usage(db, tenant_id, cutoff)
    steps = _load_steps(db, tenant_id, cutoff)

    grouped: dict[tuple[str, int], dict[str, Any]] = {}
    baseline_runs: list[dict[str, Any]] = []
    without_snapshot = 0
    invalid_snapshot = 0
    without_usage = 0
    seen: set[tuple[str, str, int]] = set()
    for run in runs:
        raw = run.get("capability_snapshot_json")
        document = _snapshot(raw)
        if document is None:
            if raw and str(raw).strip():
                invalid_snapshot += 1
            else:
                without_snapshot += 1
            continue
        if str(run["id"]) not in tokens:
            without_usage += 1
        exposed = _skills(document)
        if not exposed:
            baseline_runs.append(run)
            continue
        for skill in exposed:
            if skill_id and skill["skill_id"] != skill_id:
                continue
            key = (skill["skill_id"], skill["version"])
            entry = grouped.setdefault(key, {
                "skill_id": skill["skill_id"],
                "name": skill["name"],
                "version": skill["version"],
                "content_digest": skill["content_digest"],
                "exposures": 0,
                "runs": [],
            })
            marker = (str(run["id"]), skill["skill_id"], skill["version"])
            if marker in seen:
                continue
            seen.add(marker)
            entry["exposures"] += 1
            if run["status"] in TERMINAL:
                entry["runs"].append(run)

    baseline = _metrics(baseline_runs, tokens, steps)
    skills: list[dict[str, Any]] = []
    for entry in grouped.values():
        metrics = _metrics(entry["runs"], tokens, steps)
        skills.append({
            "skill_id": entry["skill_id"],
            "name": entry["name"],
            "version": entry["version"],
            "content_digest": entry["content_digest"],
            "exposures": entry["exposures"],
            **metrics,
            "deltas_vs_baseline": _delta(metrics, baseline),
        })
    skills.sort(key=lambda item: (item["skill_id"], item["version"]))

    return {
        "generated_at": now.isoformat(),
        "window": {"days": days, "from": cutoff.isoformat(), "to": now.isoformat()},
        "filters": {
            "project_id": project_id, "agent_id": agent_id, "skill_id": skill_id,
            "limit_runs": limit_runs,
        },
        "attribution": {
            "mode": "observational",
            "unit": EXPOSURE_UNIT,
            "causal_claim": False,
            "exposure_is_not_usage": True,
            "min_sample": MIN_SAMPLE,
            "notes": ATTRIBUTION_NOTES,
        },
        "baseline": {
            "definition": "same-window runs with a capability snapshot but no selected skills",
            **baseline,
        },
        "skills": skills,
        "uncounted": {
            "runs": len(runs),
            "runs_without_snapshot": without_snapshot,
            "invalid_snapshots": invalid_snapshot,
            "runs_without_usage": without_usage,
            "non_terminal_runs": len(runs) - sum(
                1 for run in runs if run["status"] in TERMINAL
            ),
        },
    }


def observe_runs(
    db,
    tenant_id: str,
    *,
    days: int = 30,
    project_id: str | None = None,
    agent_id: str | None = None,
    skill_id: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Run 级追溯：某次运行曝光了哪些技能版本，以及观察到的结果。"""
    days = max(1, min(int(days), 365))
    cutoff = datetime.now(UTC) - timedelta(days=days)
    runs = _load_runs(
        db, tenant_id, cutoff, project_id=project_id, agent_id=agent_id,
        limit=max(1, min(int(limit), 500)),
    )
    tokens = _load_usage(db, tenant_id, cutoff)
    steps = _load_steps(db, tenant_id, cutoff)
    items: list[dict[str, Any]] = []
    for run in runs:
        document = _snapshot(run.get("capability_snapshot_json"))
        exposed = _skills(document) if document else []
        if skill_id and not any(item["skill_id"] == skill_id for item in exposed):
            continue
        created = run.get("created_at")
        items.append({
            "run_id": str(run["id"]),
            "agent_id": str(run["agent_id"]) if run.get("agent_id") else None,
            "project_id": str(run["project_id"]) if run.get("project_id") else None,
            "status": run["status"],
            "terminal": run["status"] in TERMINAL,
            "created_at": created.astimezone(UTC).isoformat() if isinstance(created, datetime) else None,
            "duration_ms": _duration_ms(run),
            "tokens": tokens.get(str(run["id"])),
            "tool_steps": steps.get(str(run["id"]), {}).get("steps"),
            "tool_errors": steps.get(str(run["id"]), {}).get("errors"),
            "approval_count": int(run.get("approval_count") or 0),
            "resume_count": int(run.get("resume_count") or 0),
            "snapshot_present": document is not None,
            "skills": exposed,
        })
    return items
