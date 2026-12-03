"""Run-scoped builtin plugin assembly and kernel hook enforcement."""
from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from conftest import register_account
from services.agent_runtime.execution import make_executor
from services.agent_runtime.orchestrator import PlanStep, TransientToolError
from services.harness_kernel import (
    ExtensionPoint,
    Hook,
    HookDecision,
    HookKind,
    HookRegistry,
)
from services.harness_plugins.assembly import assemble_run_plugins


def _assemble(knowledge_base_id: str | None, hook_registry: HookRegistry | None = None):
    async def scenario():
        return await assemble_run_plugins(
            question="支付规范是什么？",
            tools=[],
            planner=None,
            existing_plan=None,
            context="",
            max_steps=6,
            model_profile_id="profile-1",
            db=None,
            tenant_id="t1",
            user_id="u1",
            agent_id="a1",
            run_id="r1",
            knowledge_base_id=knowledge_base_id,
            chat_client=None,
            hook_registry=hook_registry,
        )

    return asyncio.run(scenario())


def _close(assembly) -> None:
    asyncio.run(assembly.close())


def test_profile_assembles_native_and_knowledge_in_a_run_scope():
    assembly = _assemble("kb1")
    try:
        assert assembly.profile.plugins == ("ipx.agent.native", "ipx.rag.knowledge")
        assert assembly.session.scope.value == "run"
        assert assembly.native is not None
        assert assembly.rag is not None
        assert assembly.rag.kb_id == "kb1"
        assert assembly.profile.configs["ipx.agent.native"]["max_steps"] == 6
        assert (
            assembly.profile.configs["ipx.rag.knowledge"]["knowledge_base_id"] == "kb1"
        )
    finally:
        _close(assembly)
    assert assembly.session.closed is True


def test_without_a_knowledge_base_only_the_native_plugin_is_selected():
    assembly = _assemble(None)
    try:
        assert assembly.profile.plugins == ("ipx.agent.native",)
        assert assembly.rag is None
        assert "ipx.rag.knowledge" not in assembly.profile.configs
    finally:
        _close(assembly)


def _insert_tool(db, tenant_id: str, name: str) -> None:
    db.execute(
        "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level) "
        "VALUES(?,?,?,'1.0.0','test tool',?,'builtin','LOW')",
        (str(uuid.uuid4()), tenant_id, name,
         json.dumps({"type": "object", "properties": {}, "additionalProperties": False})),
    )
    db.commit()


def test_kernel_hook_denies_before_transport():
    from services.api import database

    account = register_account("Kernel Hook Tenant")
    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        agent_id = database.seed_agent_platform(db, tenant_id, account["user"]["id"])
        _insert_tool(db, tenant_id, "erp.update")
        registry = HookRegistry()
        registry.register(Hook(
            key="ipx.policy", point=ExtensionPoint.TOOL_BEFORE_EXECUTE,
            kind=HookKind.DECISION, kernel=True,
            handler=lambda payload: HookDecision.deny("blocked by kernel"),
        ))
        called: list[str] = []

        async def scenario():
            assembly = await assemble_run_plugins(
                question="更新 ERP", tools=[], planner=None, existing_plan=None,
                context="", max_steps=6, model_profile_id=None,
                db=db, tenant_id=tenant_id, user_id=account["user"]["id"],
                agent_id=agent_id, run_id="run-hook", knowledge_base_id=None,
                chat_client=None, hook_registry=registry,
            )
            try:
                executor = make_executor(
                    db, tenant_id,
                    {
                        "tenant_id": tenant_id,
                        "user_id": account["user"]["id"],
                        "agent_id": agent_id,
                    },
                    "secret",
                    builtin_handler=lambda name, args: called.append(name) or {"ok": True},
                    hooks=assembly.hooks,
                )
                step = PlanStep(step_id="s1", tool="erp.update", arguments={})
                return await executor(step, {})
            finally:
                await assembly.close()

        with pytest.raises(TransientToolError) as exc:
            asyncio.run(scenario())
        assert exc.value.reason == "policy_denied"
        assert "blocked by kernel" in str(exc.value)
        assert called == []
    finally:
        db.close()
