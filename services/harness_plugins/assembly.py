"""Run-scoped assembly of the built-in Agent plugins.

The chat facade used to construct the native Agent and the knowledge RAG
directly, which meant the kernel's Profile, Registry and lifecycle code was
never on the conversation path. This module is now the single place that turns
a run into plugin instances:

* what is assembled comes from a ``ProfileLayer`` resolved by the builtin
  ``PluginRegistry`` (the facade no longer decides plugin presence);
* instances start in a ``LifecycleScope.RUN`` session, so a plugin cannot
  outlive the run it belongs to and cleanup is owned in one place;
* each plugin is built by its manifest key, and only the run inputs it needs
  are passed through a starter closure.

The assembled native Agent still owns planning/normalisation and the RAG plugin
still owns retrieval, so turning assembly into a profile does not change what a
run does.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping, Sequence

from services.agent_runtime.orchestrator import Plan
from services.agent_runtime.planner import Planner
from services.harness_kernel import (
    HookRegistry,
    HookRunner,
    LifecycleScope,
    PluginContext,
    PluginSession,
    ProfileLayer,
    PluginSelection,
    ResolvedProfile,
    resolve_profile,
    start_session,
)
from services.harness_plugins import agent_native, builtin_registry, rag_knowledge

if TYPE_CHECKING:
    from services.harness_plugins.agent_native import NativeAgent
    from services.harness_plugins.rag_knowledge import KnowledgeRag


@dataclass(slots=True)
class RunPluginAssembly:
    """The resolved profile and the live instances of one run."""

    profile: ResolvedProfile
    session: PluginSession
    native: "NativeAgent | None"
    rag: "KnowledgeRag | None"
    hooks: HookRunner

    async def close(self) -> None:
        """Dispose the run scope; repeat calls are no-ops by contract."""
        await self.session.dispose()


async def assemble_run_plugins(
    *,
    question: str,
    tools: Sequence[Mapping[str, Any]],
    planner: Planner | None,
    existing_plan: Plan | None,
    context: str,
    max_steps: int,
    model_profile_id: str | None,
    db: Any,
    tenant_id: str,
    user_id: str,
    agent_id: str,
    run_id: str,
    knowledge_base_id: str | None,
    chat_client: Any,
    hook_registry: HookRegistry | None = None,
) -> RunPluginAssembly:
    """Resolve the run profile and start its plugins in a RUN session."""
    registry = builtin_registry()
    selections = [
        PluginSelection(
            agent_native.PLUGIN_KEY,
            config={
                "max_steps": int(max_steps),
                **({"model_profile_id": model_profile_id} if model_profile_id else {}),
            },
        )
    ]
    if knowledge_base_id:
        # 没有知识库时插件不参与装配，其工具也就不会出现在规划器里。
        selections.append(PluginSelection(
            rag_knowledge.PLUGIN_KEY,
            config={"knowledge_base_id": knowledge_base_id},
        ))
    profile = resolve_profile(
        [ProfileLayer("ipx.run", tuple(selections))], registry,
    )
    manifests = registry.resolve(profile.plugins)
    instances: dict[str, Any] = {}

    def native_starter(context_: PluginContext):
        instances[context_.key] = agent_native.assemble(
            question=question,
            tools=tools,
            planner=planner,
            existing_plan=existing_plan,
            context=context,
        )
        return None

    def rag_starter(context_: PluginContext):
        instances[context_.key] = rag_knowledge.assemble(
            db, tenant_id, str(context_.config.get("knowledge_base_id") or ""),
            user_id=user_id, agent_id=agent_id, run_id=run_id, client=chat_client,
        )
        return None

    session = await start_session(
        manifests,
        {
            agent_native.PLUGIN_KEY: native_starter,
            rag_knowledge.PLUGIN_KEY: rag_starter,
        },
        scope=LifecycleScope.RUN,
        metadata={
            "run_id": run_id, "tenant_id": tenant_id,
            "user_id": user_id, "agent_id": agent_id,
        },
        configs=profile.configs,
    )
    return RunPluginAssembly(
        profile=profile,
        session=session,
        native=instances.get(agent_native.PLUGIN_KEY),
        rag=instances.get(rag_knowledge.PLUGIN_KEY),
        hooks=HookRunner(hook_registry or HookRegistry()),
    )
