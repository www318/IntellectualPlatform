"""Scoped plugin lifecycle: ordering, rollback, idempotency and atomic reload."""
from __future__ import annotations

import asyncio

import pytest

from services.harness_kernel.contracts import (
    Capability,
    LifecycleScope,
    PluginManifest,
    PluginTrust,
    Requirement,
)
from services.harness_kernel.lifecycle import (
    PluginDisposeError,
    PluginHost,
    PluginScopeError,
    PluginStartError,
    run_plugin_scope,
    start_session,
)
from services.harness_kernel.profile import PluginSelection, ProfileLayer
from services.harness_kernel.registry import PluginRegistry


def _manifest(
    key: str,
    *,
    capabilities=(),
    requires=(),
    scope: LifecycleScope = LifecycleScope.APPLICATION,
) -> PluginManifest:
    return PluginManifest(
        key=key,
        name=key,
        version="1.0.0",
        trust=PluginTrust.BUILTIN,
        capabilities=tuple(Capability(item[0], item[1]) for item in capabilities),
        requires=tuple(requires),
        lifecycle_scope=scope,
    )


def _registry(*manifests: PluginManifest) -> PluginRegistry:
    registry = PluginRegistry()
    for manifest in manifests:
        registry.register(manifest)
    return registry


def test_start_order_is_dependencies_first_and_dispose_is_reverse():
    events: list[str] = []
    registry = _registry(
        _manifest(
            "ipx.agent.native",
            capabilities=(("agent", "plan"),),
            requires=(Requirement("tool", "filesystem"),),
        ),
        _manifest("ipx.tool.workspace", capabilities=(("tool", "filesystem"),)),
    )

    def starter(event: str):
        def start(context):
            events.append(f"start:{context.key}")
            return lambda: events.append(f"stop:{context.key}")
        return start

    async def scenario():
        manifests = registry.resolve(["ipx.agent.native"])
        session = await start_session(
            manifests,
            {"ipx.tool.workspace": starter("tool"), "ipx.agent.native": starter("agent")},
            scope=LifecycleScope.APPLICATION,
        )
        assert session.plugins == ("ipx.tool.workspace", "ipx.agent.native")
        await session.dispose()
        await session.dispose()
        return session

    session = asyncio.run(scenario())
    assert events == [
        "start:ipx.tool.workspace",
        "start:ipx.agent.native",
        "stop:ipx.agent.native",
        "stop:ipx.tool.workspace",
    ]
    assert session.closed


def test_failed_start_rolls_back_previous_plugins_in_reverse():
    events: list[str] = []
    registry = _registry(
        _manifest("ipx.alpha", capabilities=(("tool", "alpha"),)),
        _manifest("ipx.beta", capabilities=(("tool", "beta"),)),
    )

    async def scenario():
        manifests = registry.resolve(["ipx.alpha", "ipx.beta"])
        with pytest.raises(PluginStartError, match="ipx.beta"):
            await start_session(
                manifests,
                {
                    "ipx.alpha": lambda context: lambda: events.append("stop:alpha"),
                    "ipx.beta": lambda context: _boom(),
                },
                scope=LifecycleScope.APPLICATION,
            )

    async def _boom():
        raise RuntimeError("boom")

    asyncio.run(scenario())
    assert events == ["stop:alpha"]


def test_session_refuses_plugins_of_another_scope():
    registry = _registry(_manifest("ipx.run.listener", scope=LifecycleScope.RUN))

    async def scenario():
        with pytest.raises(PluginScopeError, match="run-scoped"):
            await start_session(
                registry.resolve(["ipx.run.listener"]),
                {"ipx.run.listener": lambda context: None},
                scope=LifecycleScope.APPLICATION,
            )

    asyncio.run(scenario())


def test_sync_and_async_starters_and_missing_starters_are_supported():
    registry = _registry(
        _manifest("ipx.alpha", capabilities=(("tool", "alpha"),)),
        _manifest("ipx.beta", capabilities=(("tool", "beta"),)),
        _manifest("ipx.declarative", capabilities=(("tool", "declarative"),)),
    )
    seen: list[tuple[str, dict]] = []

    async def async_start(context):
        seen.append(("beta", dict(context.config)))
        return None

    async def scenario():
        session = await start_session(
            registry.resolve(["ipx.alpha", "ipx.beta", "ipx.declarative"]),
            {
                "ipx.alpha": lambda context: seen.append(("alpha", dict(context.config))),
                "ipx.beta": async_start,
            },
            scope=LifecycleScope.APPLICATION,
            configs={"ipx.alpha": {"limit": 3}},
        )
        assert session.plugins == ("ipx.alpha", "ipx.beta")
        await session.dispose()

    asyncio.run(scenario())
    assert seen == [("alpha", {"limit": 3}), ("beta", {})]


def test_dispose_attempts_every_disposer_and_reports_failures():
    registry = _registry(
        _manifest("ipx.alpha", capabilities=(("tool", "alpha"),)),
        _manifest("ipx.beta", capabilities=(("tool", "beta"),)),
    )
    events: list[str] = []

    def failing(context):
        def stop():
            events.append("stop:beta")
            raise RuntimeError("cannot release")
        return stop

    async def scenario():
        session = await start_session(
            registry.resolve(["ipx.alpha", "ipx.beta"]),
            {
                "ipx.alpha": lambda context: lambda: events.append("stop:alpha"),
                "ipx.beta": failing,
            },
            scope=LifecycleScope.APPLICATION,
        )
        with pytest.raises(PluginDisposeError, match="ipx.beta"):
            await session.dispose()
        await session.dispose()  # idempotent even after a failure

    asyncio.run(scenario())
    assert events == ["stop:beta", "stop:alpha"]


def test_host_reload_starts_new_assembly_before_stopping_old():
    registry = _registry(
        _manifest("ipx.alpha", capabilities=(("tool", "alpha"),)),
        _manifest("ipx.beta", capabilities=(("tool", "beta"),)),
    )
    events: list[str] = []

    def starter(name: str):
        def start(context):
            events.append(f"start:{name}")
            return lambda: events.append(f"stop:{name}")
        return start

    async def scenario():
        host = PluginHost(
            registry,
            {"ipx.alpha": starter("alpha"), "ipx.beta": starter("beta")},
        )
        first = await host.apply([ProfileLayer("ipx.default", (PluginSelection("ipx.alpha"),))])
        assert first.plugins == ("ipx.alpha",)
        await host.apply([ProfileLayer("ipx.default", (PluginSelection("ipx.beta"),))])
        assert host.profile.plugins == ("ipx.beta",)
        await host.close()

    asyncio.run(scenario())
    assert events == ["start:alpha", "start:beta", "stop:alpha", "stop:beta"]


def test_host_keeps_old_instances_when_reload_fails():
    registry = _registry(
        _manifest("ipx.alpha", capabilities=(("tool", "alpha"),)),
        _manifest("ipx.beta", capabilities=(("tool", "beta"),)),
    )
    events: list[str] = []

    async def failing(context):
        raise RuntimeError("cannot start")

    async def scenario():
        host = PluginHost(
            registry,
            {
                "ipx.alpha": lambda context: lambda: events.append("stop:alpha"),
                "ipx.beta": failing,
            },
        )
        await host.apply([ProfileLayer("ipx.default", (PluginSelection("ipx.alpha"),))])
        with pytest.raises(PluginStartError):
            await host.apply([ProfileLayer("ipx.default", (PluginSelection("ipx.beta"),))])
        assert host.profile.plugins == ("ipx.alpha",)
        assert host.session is not None and not host.session.closed
        await host.close()

    asyncio.run(scenario())
    assert events == ["stop:alpha"]


def test_host_keeps_old_instances_when_resolution_fails():
    registry = _registry(_manifest("ipx.alpha", capabilities=(("tool", "alpha"),)))

    async def scenario():
        host = PluginHost(registry, {"ipx.alpha": lambda context: lambda: None})
        await host.apply([ProfileLayer("ipx.default", (PluginSelection("ipx.alpha"),))])
        with pytest.raises(Exception, match="unknown plugin"):
            await host.apply([
                ProfileLayer("ipx.default", (PluginSelection("ipx.alpha", config={"x": 1}),)),
                ProfileLayer("bad", (PluginSelection("ipx.missing"),)),
            ])
        assert host.profile.layers == ("ipx.default",)
        assert host.profile.configs["ipx.alpha"] == {}
        await host.close()

    asyncio.run(scenario())


def test_run_scope_disposes_on_error():
    registry = _registry(_manifest("ipx.run.listener", scope=LifecycleScope.RUN))
    events: list[str] = []

    async def scenario():
        manifests = registry.resolve(["ipx.run.listener"])
        with pytest.raises(RuntimeError, match="run failed"):
            async with run_plugin_scope(
                manifests,
                {"ipx.run.listener": lambda context: lambda: events.append("stop:listener")},
                metadata={"run_id": "r1"},
            ) as session:
                assert session.scope is LifecycleScope.RUN
                raise RuntimeError("run failed")

    asyncio.run(scenario())
    assert events == ["stop:listener"]
