"""Tenant-managed answer skills.

A skill is a tenant-scoped prompt fragment stored in ``skill_definitions``:
a name, a description used for matching, and the instruction body injected into
the answer prompt. ``IPX_SKILLS_ENABLED`` remains the process-wide master
switch; per-skill ``enabled`` controls whether a row participates.

Selection is deterministic and explainable: the same lexical scorer used for
tool routing matches the question against each skill description, so picking a
skill never costs an extra model call and the same question always picks the
same skills.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from services.text_terms import terms

DEFAULT_LIMIT = 2
MAX_BODY_CHARS = 6000
MAX_SKILLS = 200


def enabled() -> bool:
    """Whether the answer pipeline should inject tenant skills at all."""
    return os.getenv("IPX_SKILLS_ENABLED", "false").strip().lower() in {"1", "true", "yes"}


def _keywords(text: str) -> set[str]:
    """Shared lexical terms for skill matching (see ``services.text_terms``)."""
    return terms(text)


@dataclass(frozen=True)
class Skill:
    id: str
    name: str
    description: str
    body: str
    scope: str = "enterprise"
    status: str = "published"
    version: int = 1
    owner_user_id: str | None = None
    agent_id: str | None = None
    department_id: str | None = None
    project_id: str | None = None
    required_tools: tuple[str, ...] = ()


def load_skills(
    db,
    tenant_id: str,
    user_id: str | None = None,
    agent_id: str | None = None,
    project_id: str | None = None,
) -> list[Skill]:
    """Published skills visible to one actor.

    Scope is resolved before ranking: enterprise/public are tenant-wide,
    personal needs the owner, agent needs the calling Agent, department needs
    the user to belong to that department, and project needs the same project.
    Ordering is stable by name.
    """
    rows = db.execute(
        "SELECT id,name,description,content,scope,status,version,owner_user_id,agent_id,"
        "department_id,project_id "
        "FROM skill_definitions WHERE tenant_id=? AND enabled=TRUE AND status='published' "
        "ORDER BY name LIMIT ?",
        (tenant_id, MAX_SKILLS),
    ).fetchall()
    department_ids: set[str] = set()
    if user_id:
        department_ids = {
            str(row["department_id"])
            for row in db.execute(
                "SELECT department_id FROM department_members WHERE tenant_id=? AND user_id=?",
                (tenant_id, user_id),
            ).fetchall()
        }
    visible: list[Skill] = []
    for row in rows:
        scope = row["scope"] or "enterprise"
        if scope in {"enterprise", "public"}:
            allowed = True
        elif scope == "personal":
            allowed = bool(user_id and row["owner_user_id"] and str(row["owner_user_id"]) == str(user_id))
        elif scope == "agent":
            allowed = bool(agent_id and row["agent_id"] and str(row["agent_id"]) == str(agent_id))
        elif scope == "department":
            allowed = bool(
                user_id and row["department_id"] and str(row["department_id"]) in department_ids
            )
        elif scope == "project":
            allowed = bool(
                project_id and row["project_id"] and str(row["project_id"]) == str(project_id)
            )
        else:
            allowed = False
        if not allowed:
            continue
        visible.append(
            Skill(
                id=str(row["id"]),
                name=row["name"],
                description=row["description"] or "",
                body=(row["content"] or "")[:MAX_BODY_CHARS],
                scope=scope,
                status=row["status"] or "published",
                version=int(row["version"] or 1),
                owner_user_id=str(row["owner_user_id"]) if row["owner_user_id"] else None,
                agent_id=str(row["agent_id"]) if row["agent_id"] else None,
                department_id=str(row["department_id"]) if row["department_id"] else None,
                project_id=str(row["project_id"]) if row["project_id"] else None,
            )
        )
    return visible


def rank_skills(skills: list[Skill], question: str, limit: int = DEFAULT_LIMIT) -> list[tuple[int, Skill]]:
    """Rank skills by shared keywords with the question; zero scores are dropped."""
    question_words = _keywords(question)
    if not question_words:
        return []
    scored: list[tuple[int, Skill]] = []
    for skill in skills:
        haystack = _keywords(f"{skill.name} {skill.description}")
        score = len(question_words & haystack)
        if score:
            scored.append((score, skill))
    scored.sort(key=lambda item: -item[0])
    return scored[:limit]


def select_skills(skills: list[Skill], question: str, limit: int = DEFAULT_LIMIT) -> list[Skill]:
    return [skill for _, skill in rank_skills(skills, question, limit)]


def render_skill_entry(
    name: str,
    body: str,
    *,
    version: int | None = None,
    description: str = "",
) -> str:
    """技能注入的统一分层格式（G3）：元数据块常驻 + 正文指令。

    元数据（名称/版本/用途）永远排在正文之前：正文被上下文预算截断时，模型
    仍知道这条技能是谁、管什么。``skills.render`` 与
    ``capabilities.render_selected`` 共用此格式，避免两处渲染漂移。
    """
    head = f"## {name}"
    if version is not None:
        head += f"（v{version}）"
    lines = [head]
    description = (description or "").strip()
    if description:
        lines.append(f"用途：{description}")
    body = (body or "").strip()
    if body:
        lines.append("")
        lines.append(body)
    return "\n".join(lines)


def render(skills: list[Skill]) -> str:
    if not skills:
        return ""
    parts = ["# 已加载技能", "以下技能与当前问题匹配，回答时必须遵守。"]
    for skill in skills:
        parts.append(
            render_skill_entry(
                skill.name, skill.body, version=skill.version, description=skill.description,
            )
        )
    return "\n\n".join(parts)


def skill_instructions(
    db,
    tenant_id: str,
    question: str,
    user_id: str | None = None,
    agent_id: str | None = None,
) -> str:
    """Instructions for the skills visible to this actor that match the question."""
    if not enabled():
        return ""
    return render(select_skills(load_skills(db, tenant_id, user_id, agent_id), question))
