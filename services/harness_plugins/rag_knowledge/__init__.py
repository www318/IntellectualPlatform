"""Builtin Knowledge RAG plugin.

This module is the single retrieval + grounded-answer implementation behind
``/api/knowledge-bases/{id}/query`` and the Agent's ``knowledge_search`` tool.
Keeping both surfaces here is what makes their citations, ACL filtering and
prompt context identical.

It also owns the knowledge-scoped concepts (the knowledge base id and the
knowledge tools), so the Harness kernel and the Agent facade can stay free of
them: without a knowledge base the plugin is simply not assembled.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from services.api import graph_retrieval
from services.api.document_acl import filter_visible_hits
from services.api.hybrid_retrieval import retrieve as hybrid_retrieve
from services.context_engine.bundle import build_context
from services.harness_kernel.contracts import (
    Capability,
    CapabilityType,
    LifecycleScope,
    PluginManifest,
    PluginTrust,
)
from services.knowledge_graph.tools import KG_TOOL_NAMES
from services.model_gateway.answer import generate_answer, stream_answer
from services.observability import record_exception, span

PLUGIN_KEY = "ipx.rag.knowledge"
KNOWLEDGE_SEARCH = "knowledge_search"
#: Tools that only make sense while a knowledge base is assembled.
KNOWLEDGE_TOOL_NAMES = frozenset({KNOWLEDGE_SEARCH, "compare_versions"}) | KG_TOOL_NAMES

MANIFEST = PluginManifest(
    key=PLUGIN_KEY,
    name="Knowledge RAG",
    version="1.0.0",
    trust=PluginTrust.BUILTIN,
    capabilities=(
        Capability(CapabilityType.RETRIEVER, "knowledge"),
        Capability(CapabilityType.TOOL, KNOWLEDGE_SEARCH),
        Capability(CapabilityType.TOOL, "compare_versions"),
        *(Capability(CapabilityType.TOOL, name) for name in sorted(KG_TOOL_NAMES)),
        Capability(CapabilityType.ANSWER, "grounded"),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "knowledge_base_id": {"type": "string"},
            "top_k": {"type": "integer", "minimum": 1, "maximum": 50},
        },
    },
    permissions=("knowledge:read", "tool:execute"),
    description="Retrieval over one knowledge base with grounded answers.",
    lifecycle_scope=LifecycleScope.RUN,
)


def is_knowledge_tool(tool_name: str | None) -> bool:
    """Whether a tool is contributed by this plugin."""
    return str(tool_name or "") in KNOWLEDGE_TOOL_NAMES


@dataclass(frozen=True, slots=True)
class KnowledgeRag:
    """One RAG plugin instance scoped to a run and a knowledge base."""

    db: Any
    tenant_id: str
    kb_id: str
    user_id: str | None = None
    agent_id: str | None = None
    run_id: str | None = None
    client: Any = None
    history: list[dict[str, str]] = field(default_factory=list)

    def answer(
        self, question: str, limit: int, *, retrieval_query: str | None = None, db=None,
    ) -> dict:
        """Retrieve then answer, traced as one operation with its retrieval shape."""
        database = db or self.db
        with span("ipx.knowledge.answer", {
            "ipx.tenant_id": self.tenant_id, "ipx.knowledge_base_id": self.kb_id,
            "ipx.limit": limit,
        }) as current:
            try:
                hits = self._retrieve(retrieval_query or question, limit, current, db=database)
                # 规范、偏好、事实与技能由 Context Engine 统一组装并标注来源，
                # 调用点不再各自拼接提示词。
                bundle = build_context(database, self.tenant_id, question, self.user_id, self.agent_id)
                result = generate_answer(
                    database, self.tenant_id, question, hits,
                    facts=self._facts(database, question, hits, bundle.facts_lines),
                    instructions=bundle.instructions,
                    run_id=self.run_id, client=self.client, history=self.history,
                )
                if current is not None:
                    current.set_attribute("ipx.answer_mode", result.get("mode", ""))
                    current.set_attribute("ipx.context_items", len(bundle.items))
                return result
            except Exception as error:
                record_exception(current, error)
                raise

    async def answer_streaming(
        self, question: str, limit: int, on_delta=None, *, retrieval_query: str | None = None, db=None,
    ) -> dict:
        """Retrieve then answer, publishing the answer while it is written.

        The retrieval half is shared with :meth:`answer`; only the answering
        half differs, so the two paths cannot drift apart on what gets
        retrieved or which context is attached.
        """
        database = db or self.db
        with span("ipx.knowledge.answer.stream", {
            "ipx.tenant_id": self.tenant_id, "ipx.knowledge_base_id": self.kb_id,
            "ipx.limit": limit,
        }) as current:
            try:
                hits = self._retrieve(retrieval_query or question, limit, current, db=database)
                bundle = build_context(database, self.tenant_id, question, self.user_id, self.agent_id)
                result = await stream_answer(
                    database, self.tenant_id, question, hits,
                    facts=self._facts(database, question, hits, bundle.facts_lines),
                    instructions=bundle.instructions,
                    on_delta=on_delta, run_id=self.run_id, client=self.client,
                    history=self.history,
                )
                if current is not None:
                    current.set_attribute("ipx.answer_mode", result.get("mode", ""))
                    current.set_attribute("ipx.context_items", len(bundle.items))
                return result
            except Exception as error:
                record_exception(current, error)
                raise

    def prepare_plan(self, plan) -> None:
        """Stamp this plugin's knowledge base onto its retrieval steps.

        An approval resumes without the request context, so the stored step
        arguments must be self-contained. The planner may also invent a
        placeholder such as ``default``, which would only fail later.
        """
        for step in plan.steps:
            if step.tool == KNOWLEDGE_SEARCH:
                step.arguments["knowledge_base_id"] = self.kb_id

    def _facts(self, database, question: str, hits: list[dict], facts_lines: list[str]) -> list[str]:
        """事实段 + 局部图谱社区摘要（可见范围内、最多 2 跳）。"""
        facts = list(facts_lines)
        if not graph_retrieval.enabled():
            return facts
        summary = graph_retrieval.community_summary(
            database, self.tenant_id, self.kb_id, question,
            user_id=self.user_id,
            document_ids=[str(hit.get("document_id")) for hit in hits if hit.get("document_id")],
        )
        text = graph_retrieval.community_summary_text(summary)
        if text:
            facts.append(text)
        return facts

    def _retrieve(self, question: str, limit: int, current, *, db=None) -> list[dict]:
        database = db or self.db
        hits = hybrid_retrieve(database, self.tenant_id, self.kb_id, question, limit,
                               user_id=self.user_id)
        hits = filter_visible_hits(database, self.tenant_id, self.user_id, hits)
        if current is not None:
            current.set_attribute("ipx.hit_count", len(hits))
            current.set_attribute(
                "ipx.top_score", float(hits[0].get("score", 0)) if hits else 0.0,
            )
        return hits


def assemble(
    db,
    tenant_id: str,
    kb_id: str | None,
    *,
    user_id: str | None = None,
    agent_id: str | None = None,
    run_id: str | None = None,
    client: Any = None,
) -> KnowledgeRag | None:
    """Assemble the plugin for a run, or ``None`` when no knowledge base is bound."""
    if not kb_id:
        return None
    return KnowledgeRag(
        db=db, tenant_id=tenant_id, kb_id=kb_id,
        user_id=user_id, agent_id=agent_id, run_id=run_id, client=client,
    )


def answer(
    db,
    tenant_id: str,
    kb_id: str,
    question: str,
    limit: int,
    user_id: str | None = None,
    agent_id: str | None = None,
    run_id: str | None = None,
    client: Any = None,
) -> dict:
    """Module-level entry point for callers that do not need the instance."""
    rag = assemble(
        db, tenant_id, kb_id, user_id=user_id, agent_id=agent_id,
        run_id=run_id, client=client,
    )
    if rag is None:
        raise ValueError("a knowledge base is required")
    return rag.answer(question, limit)


async def answer_streaming(
    db,
    tenant_id: str,
    kb_id: str,
    question: str,
    limit: int,
    user_id: str | None = None,
    agent_id: str | None = None,
    on_delta=None,
    run_id: str | None = None,
    client: Any = None,
) -> dict:
    """Streaming counterpart of :func:`answer`."""
    rag = assemble(
        db, tenant_id, kb_id, user_id=user_id, agent_id=agent_id,
        run_id=run_id, client=client,
    )
    if rag is None:
        raise ValueError("a knowledge base is required")
    return await rag.answer_streaming(question, limit, on_delta=on_delta)
