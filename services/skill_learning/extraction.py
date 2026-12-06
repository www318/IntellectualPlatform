"""E2E-06-05-02：从真实成功的交付事件提取 Skill Candidate。

只提取结构化的多步骤成功链路（apply → commit → ci → merge），不调用模型：

* 同一项目内出现 ≥2 条完整成功链路 → 置信度 0.85，可进入静态评估；
* 只有 1 条 → 置信度 0.5，只生成候选，评估不会通过，不能自动发布；
* 失败/恢复事件只写 ``failure_handling``，不会单独生成成功流程；
* 候选按 (流程, 项目) 去重，多次运行只追加来源，不复制候选。

证据引用必须是真实事件的 dedupe_key / session_id，不允许用模型生成的步骤冒充。
"""
from __future__ import annotations

import uuid
from typing import Any, Iterable

from services.experience import extraction as event_extraction
from services.skill_learning import domain, sources as source_service

PROCEDURE_KIND = "controlled_delivery"
TITLE = "受控交付操作流程"
BASE_NAME = "controlled-delivery"
STRONG_CONFIDENCE = 0.85
WEAK_CONFIDENCE = 0.5

_STEPS = [
    "确认交付授权仍为最新，且门禁指纹与当前评估一致",
    "生成 Apply 计划并核对 planHash",
    "执行受控 Apply，核对逐文件写入结果",
    "以同一 Apply 记录提交 Commit",
    "运行本地 CI，逐文件核对 afterSha256",
    "引用 verified 的 CI 记录执行 --no-ff Merge",
    "记录审计并清理已合并的 Worktree",
]

_REQUIRED_EVENTS = (
    "delivery.applied",
    "delivery.committed",
    "delivery.ci_verified",
    "delivery.merged",
)


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _chain(group: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    """返回一条完整成功链路；缺任一终态则返回 None。"""
    latest = event_extraction.rules.latest_by_name(list(group))
    if not all(name in latest for name in _REQUIRED_EVENTS):
        return None
    merged = latest["delivery.merged"]
    return {
        "project_id": merged.get("project_id"),
        "session_id": merged.get("session_id"),
        "events": latest,
        "evidence_ref": _text(merged.get("dedupe_key"))[:200],
    }


def _recovery_note(group: Iterable[dict[str, Any]]) -> str:
    latest = event_extraction.rules.latest_by_name(list(group))
    recovered = latest.get("delivery.recovery_succeeded")
    if not recovered:
        return ""
    summary = recovered.get("summary") or {}
    return (
        "交付失败后的恢复：使用 Apply 备份还原 modified 文件、删除 added 文件，"
        f"回读校验后确认 {summary.get('files', 0)} 个文件一致"
    )


def _content(project_id: str | None, chain_count: int, failure_handling: str) -> str:
    steps = "\n".join(f"{index}. {step}" for index, step in enumerate(_STEPS, start=1))
    scope = f"项目 {project_id[:8]}" if project_id else "当前租户的受控交付"
    parts = [
        f"# {TITLE}",
        "",
        f"适用场景：{scope} 中需要人工批准、可回读验证的代码交付。",
        f"证据：{chain_count} 条完整的 apply→commit→ci→merge 成功链路。",
        "",
        f"步骤：\n{steps}",
        "",
        "约束：",
        "- 高风险操作仍由当前 Run 的工具策略与人工审批决定，技能不授予权限。",
        "- 授权、门禁或 files_scope 任何一项变化都必须重新确认。",
        "- CI 未 verified 之前不得 Merge。",
    ]
    if failure_handling:
        parts.extend(["", f"失败处理：{failure_handling}"])
    return "\n".join(parts)


def _steps_payload() -> list[dict[str, Any]]:
    return [
        {"order": index, "action": step, "expected": "与真实交付记录一致"}
        for index, step in enumerate(_STEPS, start=1)
    ]


def _upsert(
    db,
    tenant_id: str,
    *,
    project_id: str | None,
    chains: list[dict[str, Any]],
    failure_handling: str,
) -> tuple[str, bool]:
    dedupe_key = domain.candidate_dedupe_key(PROCEDURE_KIND, project_id=project_id)
    existing = db.execute(
        "SELECT * FROM skill_candidates WHERE tenant_id=? AND dedupe_key=?",
        (tenant_id, dedupe_key),
    ).fetchone()
    confidence = STRONG_CONFIDENCE if len(chains) >= 2 else WEAK_CONFIDENCE
    content = _content(project_id, len(chains), failure_handling)
    steps = _steps_payload()
    required: list[str] = []
    scope = "project" if project_id else "enterprise"
    name = BASE_NAME if not project_id else f"{BASE_NAME}-{project_id.replace('-', '')[:8]}"
    description = "从真实成功的受控交付链路提取：授权、Apply、Commit、CI、Merge 的完整顺序"
    purpose = "在授权范围内安全完成一次可验证的代码交付"
    preconditions = [
        "存在最新且未被撤销的交付授权",
        "Worktree 与 files_scope 有效",
        "本地 CI 可用",
    ]
    expected_outputs = ["合并到目标分支的提交", "可追溯的 Apply/Commit/CI 记录"]
    digest = domain.content_hash(
        name=name, description=description, content=content,
        scope=scope, project_id=project_id, tools=required,
    )
    if existing is None:
        candidate_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO skill_candidates("
            "id,tenant_id,project_id,dedupe_key,name,description,purpose,preconditions,steps,"
            "required_tools,expected_outputs,failure_handling,content,content_hash,confidence,"
            "scope,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'pending')",
            (
                candidate_id, tenant_id, project_id, dedupe_key, name, description, purpose,
                preconditions, steps, required, expected_outputs, failure_handling,
                content, digest, confidence, scope,
            ),
        )
        return candidate_id, True

    candidate_id = str(existing["id"])
    status = str(existing["status"])
    # 已发布/已拒绝/已要求修改的候选不被自动改写；新证据只追加来源。
    if status in {"published", "rejected", "changes_requested"}:
        return candidate_id, False
    new_status = "pending" if str(existing["content_hash"] or "") != digest else status
    db.execute(
        "UPDATE skill_candidates SET project_id=?,name=?,description=?,purpose=?,preconditions=?,"
        "steps=?,required_tools=?,expected_outputs=?,failure_handling=?,content=?,content_hash=?,"
        "confidence=?,scope=?,status=?,updated_at=now() WHERE id=? AND tenant_id=?",
        (
            project_id, name, description, purpose, preconditions, steps, required,
            expected_outputs, failure_handling, content, digest, confidence, scope,
            new_status, candidate_id, tenant_id,
        ),
    )
    return candidate_id, False


def extract_candidates(
    db,
    tenant_id: str,
    *,
    project_id: str | None = None,
    limit: int = 1000,
) -> dict[str, int]:
    """从事件证据提取/更新候选；返回计数，重复运行幂等。"""
    events = event_extraction.load_events(db, tenant_id, limit=limit)
    groups = event_extraction.group_events(events)

    chains_by_project: dict[str | None, list[dict[str, Any]]] = {}
    recovery_by_project: dict[str | None, list[str]] = {}
    for group in groups.values():
        if project_id and all(str(item.get("project_id") or "") != project_id for item in group):
            continue
        chain = _chain(group)
        anchor_project = (
            chain["project_id"] if chain
            else next((item.get("project_id") for item in group if item.get("project_id")), None)
        )
        if chain:
            chains_by_project.setdefault(anchor_project, []).append(chain)
        note = _recovery_note(group)
        if note:
            recovery_by_project.setdefault(anchor_project, []).append(note)

    counts = {
        "events": len(events),
        "projects": 0,
        "candidates": 0,
        "created": 0,
        "sources_added": 0,
        "unchanged": 0,
    }
    for project, chains in chains_by_project.items():
        if project_id and project != project_id:
            continue
        counts["projects"] += 1
        failure_handling = "；".join(dict.fromkeys(recovery_by_project.get(project) or []))
        candidate_id, created = _upsert(
            db, tenant_id, project_id=project, chains=chains, failure_handling=failure_handling,
        )
        counts["candidates"] += 1
        counts["created" if created else "unchanged"] += 1
        for chain in chains:
            session_id = chain.get("session_id")
            if not session_id:
                continue
            added = source_service.insert_source(
                db, tenant_id, candidate_id,
                source_type="experience_session", source_id=str(session_id),
                project_id=project, evidence_ref=chain.get("evidence_ref") or "",
                contribution="apply→commit→ci→merge",
            )
            if added:
                counts["sources_added"] += 1
    db.commit()
    return counts
