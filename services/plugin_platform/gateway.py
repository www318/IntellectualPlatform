"""Capability Gateway（PLG-07）：插件能力接入既有工具治理链。

三条出口，全部复用既有体系，不新建第二套：

1. **工具目录**：把运行中插件的 manifest.capabilities 同步进
   ``tool_definitions``（source='plugin'），Agent 侧经既有
   ``agent_tool_bindings`` 发现——插件工具与 MCP 工具对 Agent 等价；
2. **调用派发**：``PluginCapabilityGateway.dispatch`` → supervisor 实例 →
   ``RpcClient.plugin.call_tool``，写 ``tool_executions`` 账本；
3. **hooks**：运行中插件的声明式 hook 转成 L1 ``PluginRuntime``，
   供 ``agent.py`` 现有装配点合并（fail-closed 语义不变）。

治理顺序不变：策略判定（WP8 注入）→ L1 pre hooks → 派发 → 落账 → post hooks。
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Mapping

from packages.plugin_runtime import HookSpec, PluginManifest, PluginRuntime
from packages.policy_core import PolicyEngine
from services import metrics
from services.observability.agent import (
    AgentTraceContext,
    ensure_trace,
    record_span,
)
from services.plugin_platform import registry
from services.plugin_platform import security as plugin_security
from services.plugin_platform.runtime.base import CALL_TOOL, INVOKE_HOOK
from services.plugin_platform.supervisor import PluginSupervisor

logger = logging.getLogger("ipx.plugin.gateway")

#: 默认策略引擎：插件主体的权限只能来自清单声明（无角色放大）。
#: 网关派发要求清单声明 ``tool:execute``——未声明即 fail-closed 拒绝。
_DEFAULT_POLICY = PolicyEngine()

#: 工具名前缀：<plugin_key>.<tool>，对齐 ToolContract 的小写命名空间正则。
def plugin_tool_name(plugin_key: str, tool_name: str) -> str:
    return f"{plugin_key}.{tool_name}"


RISK_LABELS = {0: "LOW", 1: "MEDIUM", 2: "HIGH", 3: "CRITICAL"}


class GatewayError(RuntimeError):
    """网关派发失败。"""

    def __init__(self, message: str, *, code: str = "gateway_error") -> None:
        super().__init__(message)
        self.code = code


def sync_plugin_tools(db, *, tenant_id: str, plugin_id: str) -> list[str]:
    """把插件 manifest 的 capabilities 同步进 tool_definitions。

    返回新增/更新的工具名列表。插件未启用（enabled=false）或无安装版本
    时不产出工具——目录里不会出现调不动的工具。
    """
    plugin = registry.get_plugin(db, tenant_id, plugin_id)
    if not plugin:
        raise GatewayError("plugin not found", code="not_found")
    version = plugin.get("current_version") or (
        (registry.list_versions(db, tenant_id, plugin_id) or [None])[0]
    )
    if not version:
        return []
    manifest = version["manifest"]
    if not isinstance(manifest, Mapping):
        manifest = json.loads(manifest)

    desired: dict[str, dict[str, Any]] = {}
    if plugin["enabled"]:
        key_prefix = plugin["key"] + "."
        for capability in manifest.get("capabilities", []):
            if capability.get("type") != "tool":
                continue
            raw_id = capability.get("id", "")
            # 目录名 = 清单里的能力 id（作者已按插件 key 命名空间化）；
            # 只有裸 id 才补前缀。派发短名 = 去掉插件 key 前缀。
            name = raw_id if "." in raw_id else f"{key_prefix}{raw_id}"
            if name.startswith(key_prefix):
                short = name[len(key_prefix):]
            else:
                short = name.split(".", 1)[-1]
            desired[name] = {
                "short": short,
                "description": capability.get("description")
                or manifest.get("description", "")[:1000],
                "input_schema": capability.get("inputSchema")
                or capability.get("input_schema")
                or {"type": "object", "properties": {},
                    "additionalProperties": False},
                "risk_level": RISK_LABELS.get(
                    int(manifest.get("risk_level", 0)), "LOW",
                ),
                "side_effects": bool(capability.get("side_effects")),
            }

    existing_rows = db.execute(
        "SELECT id, name FROM tool_definitions "
        "WHERE tenant_id=? AND plugin_id=?",
        (tenant_id, plugin_id),
    ).fetchall()
    existing = {row["name"]: str(row["id"]) for row in existing_rows}

    synced: list[str] = []
    for name, spec in desired.items():
        schema = dict(spec["input_schema"])
        # ToolContract 要求显式 additionalProperties；目录层同样收紧。
        schema.setdefault("type", "object")
        schema.setdefault("properties", {})
        schema.setdefault("additionalProperties", False)
        if name in existing:
            db.execute(
                "UPDATE tool_definitions SET description=?, input_schema_json=?, "
                "    risk_level=?, enabled=true, plugin_version_id=? "
                "WHERE id=? AND tenant_id=?",
                (
                    spec["description"][:1000],
                    json.dumps(schema, ensure_ascii=False),
                    spec["risk_level"], version["id"],
                    existing[name], tenant_id,
                ),
            )
        else:
            db.execute(
                "INSERT INTO tool_definitions"
                "(id,tenant_id,name,version,description,input_schema_json,"
                " transport,server_id,remote_name,execution_mode,risk_level,"
                " enabled,source,plugin_id,plugin_version_id) "
                "VALUES(?,?,?,?,?,?,'plugin',NULL,?,'REMOTE',?,true,"
                " 'plugin',?,?)",
                (
                    str(uuid.uuid4()), tenant_id, name, version["version"],
                    spec["description"][:1000],
                    json.dumps(schema, ensure_ascii=False),
                    spec["short"], spec["risk_level"],
                    plugin_id, version["id"],
                ),
            )
        synced.append(name)

    # 清理：capabilities 移除或插件禁用 → 目录中禁用（保留历史执行引用）。
    for name, tool_id in existing.items():
        if name not in desired:
            db.execute(
                "UPDATE tool_definitions SET enabled=false "
                "WHERE id=? AND tenant_id=?",
                (tool_id, tenant_id),
            )
    db.commit()
    return synced


def plugin_tool_names(db, tenant_id: str, plugin_id: str) -> list[str]:
    rows = db.execute(
        "SELECT name FROM tool_definitions "
        "WHERE tenant_id=? AND plugin_id=? AND enabled=true ORDER BY name",
        (tenant_id, plugin_id),
    ).fetchall()
    return [row["name"] for row in rows]


class PluginCapabilityGateway:
    """按租户定位插件实例并派发调用；持有 supervisor 句柄。"""

    def __init__(self, supervisor: PluginSupervisor) -> None:
        self.supervisor = supervisor

    # ------------------------------------------------------------------
    async def dispatch(
        self, *, tenant_id: str, tool: str, arguments: Mapping[str, Any],
        run_id: str = "", trace_id: str = "", actor: str = "agent",
        timeout: float = 10.0, policy: Any = None,
    ) -> Any:
        """派发一次插件工具调用：定位 → 策略判定 → 健康 → RPC → 落账。"""
        from services.api.database import connect

        db = connect(tenant_id)
        started = time.monotonic()
        execution_id = str(uuid.uuid4())
        try:
            resolved = self._resolve(db, tenant_id, tool)
            if resolved is None:
                raise GatewayError(
                    f"no running plugin provides tool {tool!r}",
                    code="tool_not_found",
                )
            plugin_id, plugin_key, short_name = resolved

            # PLG-12：一次插件调用一条 span + 一个指标。遥测写失败只降级，
            # 绝不改变业务结果（record_span/ensure_trace 自带 never-raise）。
            trace_id = trace_id or uuid.uuid4().hex[:32]
            ctx = AgentTraceContext(
                trace_id=trace_id,
                span_id=uuid.uuid4().hex[:16],
                tenant_id=tenant_id,
                agent_run_id=run_id,
            )
            ensure_trace(db, ctx, status="running")
            outcome = "failed"
            span_attributes: dict[str, Any] = {
                "plugin": plugin_key,
                "plugin_id": plugin_id,
                "tool": tool,
                "actor": actor,
                "run_id": run_id,
            }
            try:
                # PLG-08：调用前经 PolicyEngine 判定（fail-closed）。权限取自当前
                # 安装版本的清单声明；未声明 tool:execute 的插件在这里被拒绝，
                # 且落 plugin_tool_denied 安全事件。
                plugin = registry.get_plugin(db, tenant_id, plugin_id) or {}
                permissions: Any = ()
                version = plugin.get("current_version")
                if version:
                    manifest = version.get("manifest") or {}
                    if not isinstance(manifest, Mapping):
                        manifest = json.loads(manifest)
                    permissions = manifest.get("permissions") or ()
                decision = plugin_security.decide_plugin_action(
                    policy if policy is not None else _DEFAULT_POLICY,
                    tenant_id=tenant_id, plugin_key=plugin_key,
                    action="execute", kind="tool",
                    permissions=permissions,
                    context={"actor": actor, "tool": tool},
                )
                plugin_security.enforce_decision(
                    decision, db=db, tenant_id=tenant_id, user_id=actor,
                    plugin_id=plugin_id, plugin_key=plugin_key,
                    details={"tool": tool},
                )

                instance = self.supervisor.active_instance(db, tenant_id, plugin_id)
                if not instance:
                    raise GatewayError(
                        f"plugin {plugin_key} is not running", code="not_running",
                    )
                runtime = self.supervisor.runtime_by_mode(instance.mode)
                context = {
                    "tenant_id": tenant_id,
                    "actor": actor,
                    "run_id": run_id,
                    "trace_id": trace_id,
                }
                try:
                    result = await runtime.call_tool(
                        instance, tool=short_name, arguments=dict(arguments),
                        call_id=execution_id, context=context, timeout=timeout,
                    )
                except Exception as error:
                    self._record_execution(
                        db, tenant_id=tenant_id, plugin_id=plugin_id,
                        execution_id=execution_id, tool=tool, arguments=arguments,
                        status="failed", error=str(error),
                        duration_ms=int((time.monotonic() - started) * 1000),
                        run_id=run_id, actor=actor,
                    )
                    raise GatewayError(str(error), code="plugin_call_failed") from error

                self._record_execution(
                    db, tenant_id=tenant_id, plugin_id=plugin_id,
                    execution_id=execution_id, tool=tool, arguments=arguments,
                    status="succeeded", result=result,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    run_id=run_id, actor=actor,
                )
                outcome = "succeeded"
                return result
            except Exception as error:
                span_attributes["error"] = str(error)[:500]
                raise
            finally:
                duration_ms = int((time.monotonic() - started) * 1000)
                span_attributes["duration_ms"] = duration_ms
                try:
                    record_span(
                        db, ctx, span_type="tool",
                        name=f"plugin.{plugin_key}.{tool}",
                        status=outcome,
                        attributes=span_attributes,
                        ended_at=datetime.now(timezone.utc),
                    )
                    db.commit()
                except Exception:  # pragma: no cover - 遥测降级
                    logger.debug("plugin span write failed", exc_info=True)
                try:
                    metrics.inc(
                        "ipx_plugin_calls_total",
                        {"plugin": plugin_key, "outcome": outcome},
                    )
                except Exception:  # pragma: no cover - 遥测降级
                    logger.debug("plugin metrics failed", exc_info=True)
        finally:
            db.close()

    def _resolve(self, db, tenant_id: str, tool: str):
        """工具名 → (plugin_id, plugin_key, 插件内短名)。"""
        row = db.execute(
            "SELECT p.id, p.key, p.enabled, td.remote_name "
            "FROM tool_definitions td JOIN plugins p ON p.id = td.plugin_id "
            "WHERE td.tenant_id=? AND td.name=? AND td.enabled=true "
            "  AND td.source='plugin'",
            (tenant_id, tool),
        ).fetchone()
        if not row or not row["enabled"]:
            return None
        return str(row["id"]), row["key"], row["remote_name"] or tool

    @staticmethod
    def _record_execution(
        db, *, tenant_id: str, plugin_id: str, execution_id: str,
        tool: str, arguments: Mapping[str, Any], status: str,
        duration_ms: int, run_id: str, actor: str,
        error: str = "", result: Any = None,
    ) -> None:
        """写 tool_executions 账本（PLG-12 归属列在此落下）。"""
        tool_row = db.execute(
            "SELECT id, version FROM tool_definitions "
            "WHERE tenant_id=? AND name=? AND source='plugin' LIMIT 1",
            (tenant_id, tool),
        ).fetchone()
        db.execute(
            "INSERT INTO tool_executions"
            "(id,tenant_id,tool_id,tool_name,status,tool_version,"
            " arguments_json,result_json,error,duration_ms,plugin_id,"
            " completed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,now())",
            (
                execution_id, tenant_id,
                str(tool_row["id"]) if tool_row else None,
                tool, status,
                (tool_row["version"] if tool_row else ""),
                json.dumps(dict(arguments), ensure_ascii=False, default=str),
                json.dumps(result if isinstance(result, (dict, list)) else {},
                           ensure_ascii=False, default=str)[:20000]
                if status == "succeeded" else "{}",
                error[:1000], duration_ms, plugin_id,
            ),
        )
        db.commit()

    # ------------------------------------------------------------------
    async def list_tools(self, tenant_id: str, plugin_id: str) -> list[dict]:
        """经运行时 RPC 拉取插件自述工具清单（用于校验目录同步的准确性）。"""
        from services.api.database import connect

        db = connect(tenant_id)
        try:
            instance = self.supervisor.active_instance(db, tenant_id, plugin_id)
        finally:
            db.close()
        if not instance:
            raise GatewayError("plugin is not running", code="not_running")
        runtime = self.supervisor.runtime_by_mode(instance.mode)
        payload = await runtime.call(instance, "plugin.list_tools", {})
        tools = payload.get("tools") or []
        return [dict(item) for item in tools if isinstance(item, Mapping)]

    async def invoke_hook(
        self, *, tenant_id: str, plugin_id: str, event: str,
        payload: Mapping[str, Any], timeout: float = 5.0,
    ) -> dict[str, Any]:
        """把 L1 hook 事件转给运行中插件裁决（deny/observe/require_approval）。"""
        from services.api.database import connect

        db = connect(tenant_id)
        try:
            instance = self.supervisor.active_instance(db, tenant_id, plugin_id)
        finally:
            db.close()
        if not instance:
            # 插件没在跑：fail-closed 交给调用方决定（默认放行由调用方负责）。
            raise GatewayError("plugin is not running", code="not_running")
        runtime = self.supervisor.runtime_by_mode(instance.mode)
        result = await runtime.call(
            instance, INVOKE_HOOK,
            {"event": event, "payload": dict(payload)}, timeout=timeout,
        )
        return dict(result)

    def hooks_for(self, tenant_id: str, plugin_id: str) -> PluginRuntime | None:
        """把运行中插件的声明式 hooks 转为 L1 PluginRuntime（供 agent 装配合并）。"""
        from services.api.database import connect

        db = connect(tenant_id)
        try:
            plugin = registry.get_plugin(db, tenant_id, plugin_id)
            if not plugin or not plugin["enabled"]:
                return None
            version = plugin.get("current_version")
            if not version:
                return None
            manifest = version["manifest"]
            if not isinstance(manifest, Mapping):
                manifest = json.loads(manifest)
        finally:
            db.close()
        raw_hooks = manifest.get("hooks") or []
        if not raw_hooks:
            return None
        try:
            l1 = PluginManifest(
                key=manifest["key"], name=manifest.get("name", manifest["key"]),
                version=manifest.get("version", "0.0.0"),
                permissions=tuple(manifest.get("permissions") or ()),
                hooks=tuple(HookSpec.from_dict(dict(item)) for item in raw_hooks),
            )
        except (ValueError, KeyError) as error:
            logger.warning("plugin %s hooks rejected: %s", plugin["key"], error)
            return None
        return PluginRuntime([l1])


class PluginToolExecutor:
    """``services.tool_runtime.runtime.ToolExecutor`` 的插件实现。

    同步治理上下文 → 异步 RPC 的桥：在事件循环线程里用
    ``run_coroutine_threadsafe`` 等待，超时由 gateway 层控制。
    """

    def __init__(self, gateway: PluginCapabilityGateway) -> None:
        self.gateway = gateway

    def execute(
        self, contract: Any, arguments: Mapping[str, Any], policy: Any = None,
    ) -> Any:
        import asyncio

        name = getattr(contract, "name", "")
        tenant_id = _current_tenant()
        loop = asyncio.get_event_loop()
        if loop.is_running():
            future = asyncio.run_coroutine_threadsafe(
                self.gateway.dispatch(
                    tenant_id=tenant_id, tool=name,
                    arguments=dict(arguments),
                ),
                loop,
            )
            return future.result(
                timeout=getattr(contract, "timeout_seconds", 30.0) + 5.0,
            )
        return loop.run_until_complete(self.gateway.dispatch(
            tenant_id=tenant_id, tool=name, arguments=dict(arguments),
        ))


_tenant_holder: dict[str, str] = {}


def _current_tenant() -> str:
    tenant = _tenant_holder.get("tenant_id", "")
    if not tenant:
        raise GatewayError(
            "no tenant context bound for plugin tool execution",
            code="no_tenant",
        )
    return tenant


def bind_tenant(tenant_id: str) -> None:
    """执行前由调用方绑定租户上下文（单线程请求内使用）。"""
    _tenant_holder["tenant_id"] = tenant_id


def clear_tenant() -> None:
    _tenant_holder.pop("tenant_id", None)
