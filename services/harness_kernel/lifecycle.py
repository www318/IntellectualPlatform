"""Plugin lifecycle: scoped start/stop with rollback and atomic reload.

A plugin that owns resources (listeners, timers, temp files, subprocesses,
subscriptions) returns a disposer from ``start``. The kernel guarantees:

* disposers run in reverse dependency order, so consumers stop before what
  they depend on;
* every disposer runs at most once, even if ``dispose`` is called repeatedly;
* a failed start rolls back the plugins started before it, so there is no
  half-registered assembly;
* a restart is atomic: the new assembly is resolved and started first, and the
  previous instances only stop after that succeeds.

Each assembly has exactly one :class:`LifecycleScope`. An application assembly
refuses run-scoped plugins (and vice versa), because hosting them for a longer
lifetime is exactly the leak this module exists to prevent.
"""
from __future__ import annotations

import inspect
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Iterable, Mapping, Sequence

from .contracts import CapabilityType, LifecycleScope, PluginManifest
from .profile import ProfileLayer, ResolvedProfile, resolve_profile
from .registry import PluginRegistry

Disposer = Callable[[], "Awaitable[None] | None"]
PluginStarter = Callable[["PluginContext"], "Disposer | Awaitable[Disposer | None] | None"]


class PluginLifecycleError(RuntimeError):
    """A plugin assembly could not be started, stopped or scoped."""


class PluginScopeError(PluginLifecycleError):
    """A plugin declares a lifetime that the assembly does not own."""


class PluginStartError(PluginLifecycleError):
    """A plugin failed to start; the assembly has been rolled back."""

    def __init__(self, key: str, cause: BaseException) -> None:
        super().__init__(f"plugin failed to start: {key}: {cause}")
        self.key = key
        self.cause = cause


class PluginDisposeError(PluginLifecycleError):
    """One or more disposers raised; every disposer was still attempted."""

    def __init__(self, failures: Sequence[tuple[str, BaseException]]) -> None:
        detail = ", ".join(f"{key}: {error}" for key, error in failures)
        super().__init__(f"plugin cleanup failed: {detail}")
        self.failures = tuple(failures)


@dataclass(frozen=True, slots=True)
class PluginContext:
    """What a starter receives; config is already resolved and merged."""

    key: str
    scope: LifecycleScope
    config: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)


class PluginSession:
    """The live instances started for one scope, in start order."""

    def __init__(
        self,
        scope: LifecycleScope,
        plugins: tuple[str, ...],
        disposers: Sequence[tuple[str, Disposer]],
    ) -> None:
        self.scope = scope
        self.plugins = plugins
        self._disposers = list(disposers)
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    async def dispose(self) -> None:
        """Stop every started plugin once, in reverse start order."""
        if self._closed:
            return
        self._closed = True
        disposers, self._disposers = self._disposers, []
        failures: list[tuple[str, BaseException]] = []
        for key, disposer in reversed(disposers):
            try:
                await _await(disposer())
            except Exception as error:  # every disposer still gets a chance
                failures.append((key, error))
        if failures:
            raise PluginDisposeError(failures)


async def start_session(
    manifests: Iterable[PluginManifest],
    starters: Mapping[str, PluginStarter],
    *,
    scope: LifecycleScope,
    metadata: Mapping[str, Any] | None = None,
    configs: Mapping[str, Mapping[str, Any]] | None = None,
) -> PluginSession:
    """Start ``manifests`` in the given order, rolling back on failure."""
    manifest_list = tuple(manifests)
    for manifest in manifest_list:
        if manifest.lifecycle_scope is not scope:
            raise PluginScopeError(
                f"{manifest.key} is {manifest.lifecycle_scope.value}-scoped, "
                f"cannot start it in a {scope.value} assembly"
            )
    started: list[str] = []
    disposers: list[tuple[str, Disposer]] = []
    for manifest in manifest_list:
        starter = starters.get(manifest.key)
        if starter is None:
            # Declarative plugin: nothing in-process to start.
            continue
        context = PluginContext(
            key=manifest.key,
            scope=scope,
            config=dict((configs or {}).get(manifest.key, {})),
            metadata=dict(metadata or {}),
        )
        try:
            disposer = await _await(starter(context))
        except Exception as error:
            await _rollback(disposers)
            raise PluginStartError(manifest.key, error) from error
        started.append(manifest.key)
        if disposer is not None:
            disposers.append((manifest.key, disposer))
    return PluginSession(scope, tuple(started), disposers)


class PluginHost:
    """Owns the live assembly for one scope and reloads it atomically."""

    def __init__(
        self,
        registry: PluginRegistry,
        starters: Mapping[str, PluginStarter],
        *,
        scope: LifecycleScope = LifecycleScope.APPLICATION,
        required: Iterable[str | CapabilityType] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        self._registry = registry
        self._starters = dict(starters)
        self._scope = scope
        self._required = tuple(required)
        self._metadata = dict(metadata or {})
        self._profile: ResolvedProfile | None = None
        self._session: PluginSession | None = None

    @property
    def profile(self) -> ResolvedProfile | None:
        return self._profile

    @property
    def session(self) -> PluginSession | None:
        return self._session

    async def apply(self, layers: Iterable[ProfileLayer]) -> ResolvedProfile:
        """Resolve and start ``layers``; on any failure keep the old instances."""
        profile = resolve_profile(layers, self._registry, self._required)
        manifests = self._registry.resolve(profile.plugins, self._required)
        session = await start_session(
            manifests,
            self._starters,
            scope=self._scope,
            metadata=self._metadata,
            configs=profile.configs,
        )
        previous, self._session, self._profile = self._session, session, profile
        if previous is not None:
            await previous.dispose()
        return profile

    async def close(self) -> None:
        session, self._session, self._profile = self._session, None, None
        if session is not None:
            await session.dispose()


@asynccontextmanager
async def run_plugin_scope(
    manifests: Iterable[PluginManifest],
    starters: Mapping[str, PluginStarter],
    *,
    configs: Mapping[str, Mapping[str, Any]] | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> AsyncIterator[PluginSession]:
    """Run-scoped assembly: always disposed, including on cancel/error."""
    session = await start_session(
        manifests,
        starters,
        scope=LifecycleScope.RUN,
        metadata=metadata,
        configs=configs,
    )
    try:
        yield session
    finally:
        await session.dispose()


async def _await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def _rollback(disposers: Sequence[tuple[str, Disposer]]) -> None:
    for key, disposer in reversed(disposers):
        try:
            await _await(disposer())
        except Exception:
            # The start error is the one the caller needs; rollback keeps going.
            continue
