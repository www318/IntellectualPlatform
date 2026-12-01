"""上下文组装：把四类来源合成一份带来源标注、带预算的上下文包。

Agent 的上下文来源有四处，此前在三个调用点各自拼字符串：

* 企业规范 / 历史经验（``context_conventions``，管理员维护，常驻注入）；
* 用户偏好与长期记忆（``agent_memories``，按用户 / Agent 收敛）；
* 项目事实（``facts``，时序 + 文档 ACL，按问题实体召回）；
* 企业技能（``skill_definitions``，按问题关键词匹配后注入）。

分散拼接的后果是顺序、预算和来源都不受控：一段技能正文就能吃光提示词预算，
模型也分不清某句话来自规范、记忆还是文档。这里把四类来源统一成
``ContextItem``，按固定优先级装进字符预算，并在每条上标注来源；调用点只需要
``bundle.prompt_text()``（规划用）与 ``bundle.facts_lines`` / ``bundle.instructions``
（回答用），不再各自拼装。

预算按来源分别计算而不是共用一个池子，是为了让"必须遵守的规范"永远有位置，
不会被一次召回的二十条事实挤掉。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Iterable, Mapping

#: 渲染顺序即优先级：规范与经验在前，技能正文在最后。
SECTION_ORDER = ("conventions", "experience", "preferences", "facts", "skills")

SECTION_TITLES = {
    "conventions": "企业规范",
    "experience": "历史经验",
    "preferences": "用户偏好与记忆",
    "facts": "项目事实",
    "skills": "企业技能",
}

#: 每类来源的字符预算。规范与经验是常驻约束，事实与技能是召回结果。
SECTION_BUDGET = {
    "conventions": 3000,
    "experience": 2000,
    "preferences": 1500,
    "facts": 2000,
    "skills": 5000,
}

#: 规范 / 经验的行内截断下限：低于这个长度就整条丢弃，没有信息量。
MIN_ITEM_CHARS = 120


def conventions_enabled() -> bool:
    """企业规范是否参与注入。

    默认开启：它只读本租户自己维护的表，不产生外部调用，空表时等于无操作；
    与需要第三方配置的能力不同，没有必要默认关闭。
    """
    return os.getenv("IPX_CONTEXT_CONVENTIONS", "true").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class ContextItem:
    """一条带来源的上下文；``label`` 只用于技能的小标题。"""

    section: str
    text: str
    source: str = ""
    label: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"section": self.section, "source": self.source, "label": self.label, "text": self.text}


@dataclass(frozen=True, slots=True)
class ContextBundle:
    """一次任务开始时的上下文快照。"""

    items: tuple[ContextItem, ...] = ()
    dropped: Mapping[str, int] = field(default_factory=dict)
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def empty(self) -> bool:
        return not self.items

    def section(self, name: str) -> tuple[ContextItem, ...]:
        return tuple(item for item in self.items if item.section == name)

    @property
    def facts_lines(self) -> list[str]:
        """给 ``generate_answer`` 的事实行；这些行自带来源文档。"""
        return [item.text for item in self.items if item.section == "facts"]

    @property
    def instructions(self) -> str:
        """回答提示词：规范、经验、偏好与技能（事实走检索参数，不重复注入）。"""
        return self.render(exclude=("facts",))

    def prompt_text(self) -> str:
        """规划提示词：包含事实，模型需要知道「谁负责什么」才能选工具。"""
        return self.render()

    def render(self, exclude: Iterable[str] = ()) -> str:
        skipped = set(exclude)
        if not self.items:
            return ""
        lines = [
            "# 上下文（IPX Context 自动组装）",
            "以下内容按来源标注：企业规范与历史经验必须遵守，用户记忆体现偏好，项目事实只来自已授权的文档。",
        ]
        for name in SECTION_ORDER:
            if name in skipped:
                continue
            items = [item for item in self.items if item.section == name]
            if not items:
                continue
            lines.extend(["", f"## {SECTION_TITLES[name]}"])
            for item in items:
                if item.section == "skills":
                    lines.extend([f"### {item.label}", "", item.text])
                elif item.source:
                    lines.append(f"- {item.text}（来源：{item.source}）")
                else:
                    lines.append(f"- {item.text}")
            omitted = int(self.dropped.get(name, 0))
            if omitted:
                lines.append(f"（另有 {omitted} 条因上下文预算被省略）")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at.isoformat(),
            "empty": self.empty,
            "items": [item.to_dict() for item in self.items],
            "sections": {
                name: {
                    "count": len(self.section(name)),
                    "dropped": int(self.dropped.get(name, 0)),
                    "chars": sum(len(item.text) for item in self.section(name)),
                }
                for name in SECTION_ORDER
            },
            "prompt": self.prompt_text(),
        }


def _pack(section: str, candidates: Iterable[ContextItem], budget: int) -> tuple[list[ContextItem], int]:
    """按预算装填；返回保留项与因超预算丢弃的条数。"""
    kept: list[ContextItem] = []
    used = 0
    dropped = 0
    for item in candidates:
        cost = len(item.text) + len(item.source) + 4
        remaining = budget - used
        if cost <= remaining:
            kept.append(item)
            used += cost
            continue
        # 第一条就放不下时截断正文，保证每一类来源至少有一条进提示词。
        if not kept and remaining >= MIN_ITEM_CHARS:
            keep = remaining - len(item.source) - 20
            kept.append(ContextItem(section=section, text=item.text[:keep] + "…",
                                    source=item.source, label=item.label))
            used = budget
            continue
        dropped += 1
    return kept, dropped


def list_conventions(
    db,
    tenant_id: str,
    user_id: str | None,
    agent_id: str | None = None,
    *,
    include_archived: bool = False,
) -> list[dict]:
    """当前用户可见的规范与经验。

    可见性规则与技能一致：租户级人人可见，部门级要求用户属于该部门，Agent 级
    要求调用方就是那个 Agent。规则放在 SQL 之外的 Python 里，是为了让"为什么
    这条没注入"能直接读出来。
    """
    clauses = ["tenant_id=?"]
    params: list[Any] = [tenant_id]
    if not include_archived:
        clauses.append("status='active'")
    rows = db.execute(
        "SELECT id,kind,scope,department_id,agent_id,title,content,priority,status,"
        "created_by,created_at,updated_at FROM context_conventions "
        f"WHERE {' AND '.join(clauses)} ORDER BY priority DESC, created_at ASC",
        tuple(params),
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
    visible: list[dict] = []
    for row in rows:
        scope = row["scope"] or "tenant"
        if scope == "tenant":
            allowed = True
        elif scope == "department":
            allowed = bool(row["department_id"] and str(row["department_id"]) in department_ids)
        elif scope == "agent":
            allowed = bool(agent_id and row["agent_id"] and str(row["agent_id"]) == str(agent_id))
        else:
            allowed = False
        if not allowed:
            continue
        visible.append({
            "id": str(row["id"]),
            "kind": row["kind"],
            "scope": scope,
            "department_id": str(row["department_id"]) if row["department_id"] else None,
            "agent_id": str(row["agent_id"]) if row["agent_id"] else None,
            "title": row["title"],
            "content": row["content"],
            "priority": int(row["priority"]),
            "status": row["status"],
            "created_by": str(row["created_by"]) if row["created_by"] else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        })
    return visible


def _convention_items(rows: list[dict], kind: str) -> list[ContextItem]:
    section = "conventions" if kind == "convention" else "experience"
    prefix = "规范" if kind == "convention" else "经验"
    items: list[ContextItem] = []
    for row in rows:
        if row["kind"] != kind:
            continue
        items.append(ContextItem(
            section=section,
            text=f"{row['title']}：{row['content']}",
            source=f"{prefix}「{row['title']}」",
        ))
    return items


def _memory_items(
    db, tenant_id: str, user_id: str | None, agent_id: str | None, question: str,
) -> list[ContextItem]:
    if not user_id:
        return []
    from services.agent_runtime import memory as memory_service

    if memory_service.ignores_memory(question):
        return []

    return [
        ContextItem(
            section="preferences",
            text=(f"[{item['kind']}] {item['content']}" + (
                "（较旧，引用前请复核）"
                if item.get("created_at") and hasattr(item["created_at"], "date")
                and (datetime.now(UTC) - item["created_at"]).days > 30 else ""
            )),
            source=f"记忆 {str(item['id'])[:8]}",
        )
        for item in memory_service.load_memories(db, tenant_id, user_id, agent_id, query=question)
    ]


def _skill_items(db, tenant_id: str, user_id: str | None, agent_id: str | None,
                 question: str) -> list[ContextItem]:
    from services.agent_runtime import skills

    if not skills.enabled():
        return []
    chosen = skills.select_skills(skills.load_skills(db, tenant_id, user_id, agent_id), question)
    return [
        ContextItem(section="skills", text=skill.body, label=skill.name, source=f"技能「{skill.name}」")
        for skill in chosen
    ]


def _fact_items(db, tenant_id: str, user_id: str | None, question: str) -> list[ContextItem]:
    """事实行已经带文档来源与时间窗口，不再叠加第二层标注。"""
    from services.api import context_facts

    return [
        ContextItem(section="facts", text=line, source="")
        for line in context_facts.answer_facts(db, tenant_id, user_id, question)
    ]


def build_context(
    db,
    tenant_id: str,
    question: str,
    user_id: str | None = None,
    agent_id: str | None = None,
    *,
    budget: Mapping[str, int] | None = None,
) -> ContextBundle:
    """组装一次任务开始时的上下文。

    任何一类来源为空都不影响其余来源；读取失败向上抛出，不做静默降级——
    上下文缺失会让模型给出看似合理但无依据的答案，比直接报错更难排查。
    """
    limits = {**SECTION_BUDGET, **(budget or {})}
    items: list[ContextItem] = []
    dropped: dict[str, int] = {}

    if conventions_enabled():
        rows = list_conventions(db, tenant_id, user_id, agent_id)
        for kind, section in (("convention", "conventions"), ("experience", "experience")):
            kept, lost = _pack(section, _convention_items(rows, kind), limits[section])
            items.extend(kept)
            if lost:
                dropped[section] = lost

    for section, candidates in (
        ("preferences", _memory_items(db, tenant_id, user_id, agent_id, question)),
        ("facts", _fact_items(db, tenant_id, user_id, question)),
        ("skills", _skill_items(db, tenant_id, user_id, agent_id, question)),
    ):
        kept, lost = _pack(section, candidates, limits[section])
        items.extend(kept)
        if lost:
            dropped[section] = lost

    return ContextBundle(items=tuple(items), dropped=dropped)
