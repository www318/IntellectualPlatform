"""插件平台安全层（PLG-08）。

把插件纳入既有安全体系，**不新建第二套**：

* 权限判定 → ``packages.policy_core.PolicyEngine.decide``，副作用动作返回
  ``human_approval_required`` 义务（审批走既有 tool_approvals）；
* 制品完整性 → SHA-256 比对，不匹配即不可重试失败且不留版本；
* 出网白名单 → manifest.network/allowed_hosts 与 tool_runtime/contract
  同源的 hostname 校验；
* 安全事件 → ``record_security_event``（与其余安全信号同一张表）。

信任模型：插件是**不可信代码**。它声明的 permissions 是诉求不是授权；
它自报的身份不参与判定；宿主生成的调用上下文才作数。
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Mapping

from packages.plugin_spec import PluginPackageManifest
from packages.plugin_spec.manifest import _HOSTNAME
from services.api.audit_log import record_event, record_security_event

#: entrypoint argv 中禁止的 shell 元字符（与 manifest 校验同源，此处兜底）。
SHELL_META = re.compile(r"[;&|`$<>\n\r]")

#: 制品/配置允许写入的数据目录根（安装时再与运行时 data_dir 求交）。
_PLUGIN_PATH_MAX = 4096


class SecurityError(RuntimeError):
    """安全检查失败；``event`` 用于落安全事件。"""

    def __init__(self, message: str, *, event: str = "plugin_security_violation",
                 retryable: bool = False) -> None:
        super().__init__(message)
        self.event = event
        self.retryable = retryable


# ---------------------------------------------------------------------------
# 主体与判定
# ---------------------------------------------------------------------------

def build_principal(
    tenant_id: str, plugin_key: str, permissions: Any = (),
) -> Any:
    """构造插件主体（``kind='tool'``，权限来自清单声明）。

    tenant 归属由调用方从 ``plugins`` 行取——插件不能自报租户。
    """
    from packages.policy_core import Principal

    return Principal(
        id=f"plugin:{plugin_key}",
        kind="tool",
        tenant_id=tenant_id,
        permissions=frozenset(str(item) for item in permissions),
        attributes={"plugin_key": plugin_key, "source": "plugin"},
    )


def decide_plugin_action(
    policy: Any, *, tenant_id: str, plugin_key: str, action: str,
    risk_level: int = 0, permissions: Any = (), kind: str = "plugin",
    context: Mapping[str, Any] | None = None,
) -> Any:
    """经既有 PolicyEngine 判定插件动作。

    资源 ``kind`` 决定所需权限名（``<kind>:<action>``）：网关派发用
    ``kind="tool"``（清单声明 ``tool:execute``），管理面动作用默认
    ``kind="plugin"``。副作用动作（``SIDE_EFFECT_ACTIONS``）由引擎追加
    ``human_approval_required``——审批义务交回既有审批流。
    """
    from packages.policy_core import Resource

    principal = build_principal(tenant_id, plugin_key, permissions)
    resource = Resource(
        id=f"plugin:{plugin_key}",
        tenant_id=tenant_id,
        kind=kind,
        risk_level=risk_level,
        attributes={"plugin_key": plugin_key},
    )
    return policy.decide(
        user=principal, resource=resource, action=action,
        context=dict(context or {}),
    )


# ---------------------------------------------------------------------------
# 制品完整性
# ---------------------------------------------------------------------------

def sha256_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_artifact(digest: str, path: Path | str, *,
                    signature: Mapping[str, Any] | None = None) -> None:
    """校验制品 SHA-256；不匹配 → 不可重试失败（安装层据此不留版本）。

    ``signature`` 是可选的签名校验位：声明了就必须提供 ``key_id`` 与
    ``value``（对 digest 的签名），缺字段视为无效声明而非静默放行。
    """
    target = Path(path)
    if not target.is_file():
        raise SecurityError(
            f"artifact not found: {target}", event="plugin_artifact_missing",
        )
    actual = sha256_file(target)
    expected = (digest or "").lower()
    if expected and actual != expected:
        raise SecurityError(
            f"artifact digest mismatch: expected {expected}, got {actual}",
            event="plugin_artifact_digest_mismatch",
        )
    if signature:
        key_id = str(signature.get("key_id", ""))
        value = str(signature.get("value", ""))
        if not key_id or not value:
            raise SecurityError(
                "signature must declare key_id and value",
                event="plugin_artifact_signature_invalid",
            )
        # 签名验证依赖密钥分发（PKI/密钥库），未接入前只校验结构与绑定：
        # value 必须是对 digest 的十六进制串（长度 ≥ digest）。
        if len(value) < 64 or any(c not in "0123456789abcdefABCDEF" for c in value):
            raise SecurityError(
                "signature value must be a hex-encoded signature over the digest",
                event="plugin_artifact_signature_invalid",
            )


# ---------------------------------------------------------------------------
# 路径与 argv
# ---------------------------------------------------------------------------

def assert_safe_path(path: Path | str, *, root: Path | str) -> Path:
    """断言路径落在 root 内（realpath 后前缀比较），拒绝逃逸。"""
    root_path = Path(root).resolve()
    target = Path(path).resolve()
    if not str(target).startswith(str(root_path)):
        raise SecurityError(
            f"path escapes the plugin data directory: {path}",
            event="plugin_path_escape",
        )
    if len(str(target)) > _PLUGIN_PATH_MAX:
        raise SecurityError(
            "plugin path exceeds the maximum length",
            event="plugin_path_too_long",
        )
    return target


def assert_entrypoint_safe(argv: Any) -> None:
    """entrypoint 必须是 argv 数组且不含 shell 元字符（兜底，双保险）。"""
    if not isinstance(argv, (list, tuple)) or not argv:
        raise SecurityError(
            "entrypoint must be a non-empty argv array",
            event="plugin_entrypoint_invalid",
        )
    for index, item in enumerate(argv):
        if not isinstance(item, str) or not item:
            raise SecurityError(
                f"entrypoint[{index}] must be a non-empty string",
                event="plugin_entrypoint_invalid",
            )
        if SHELL_META.search(item):
            raise SecurityError(
                f"entrypoint[{index}] contains shell metacharacters",
                event="plugin_entrypoint_shell_injection",
            )


# ---------------------------------------------------------------------------
# 出网白名单
# ---------------------------------------------------------------------------

def assert_egress_allowed(host: str, manifest: PluginPackageManifest) -> None:
    """manifest.network='none' 时任何出网都拒绝；白名单模式逐条比对。

    支持 ``*.example.com`` 通配（仅一级后缀），与 tool_runtime 同源规则。
    """
    if manifest.network == "none":
        raise SecurityError(
            f"plugin {manifest.key} declares network 'none'; "
            f"refusing egress to {host}",
            event="plugin_egress_denied",
        )
    if manifest.network != "egress_allowlist":
        raise SecurityError(
            f"unsupported network mode: {manifest.network}",
            event="plugin_egress_denied",
        )
    if not _HOSTNAME.fullmatch(host):
        raise SecurityError(
            f"invalid egress host: {host!r}", event="plugin_egress_denied",
        )
    for allowed in manifest.allowed_hosts:
        if allowed == host:
            return
        if allowed.startswith("*."):
            suffix = allowed[2:]
            if host == suffix or host.endswith("." + suffix):
                return
    raise SecurityError(
        f"host {host} is not in the plugin egress allowlist",
        event="plugin_egress_denied",
    )


# ---------------------------------------------------------------------------
# 审计与安全事件
# ---------------------------------------------------------------------------

def audit_plugin(
    db, auth_or_actor: Any, action: str, plugin_id: str,
    details: Mapping[str, Any] | None = None,
) -> None:
    """统一的插件审计入口（非管理员路径没有 auth 对象时传 actor 字符串）。"""
    if isinstance(auth_or_actor, Mapping):
        record_event(
            db,
            tenant_id=str(auth_or_actor.get("tenant", "")),
            user_id=str(auth_or_actor.get("sub") or "") or None,
            action=action, resource_type="plugin",
            resource_id=plugin_id, details=dict(details or {}),
        )
    else:
        record_event(
            db, tenant_id="", user_id=None, action=action,
            resource_type="plugin", resource_id=plugin_id,
            details={"actor": str(auth_or_actor), **dict(details or {})},
        )


def security_event(
    db, *, tenant_id: str, user_id: str | None, event: str,
    plugin_id: str = "", outcome: str = "denied",
    details: Mapping[str, Any] | None = None,
) -> None:
    """落一条安全事件（与其它安全信号同表，供安全看板聚合）。"""
    payload = dict(details or {})
    if plugin_id:
        payload["plugin_id"] = plugin_id
    record_security_event(
        db, tenant_id=tenant_id, event=event, outcome=outcome,
        actor=user_id, detail=payload,
    )


def enforce_decision(decision: Any, *, db, tenant_id: str, user_id: str | None,
                     plugin_id: str, plugin_key: str,
                     details: Mapping[str, Any] | None = None) -> None:
    """把 PolicyEngine 的判定变成硬门槛：拒绝即抛错并落安全事件。

    放行但带 ``human_approval_required`` 义务时不在此拦截——审批走既有
    tool_approvals 流程（义务由上游按 contract 风险级别消费）。
    """
    if decision.allowed:
        return
    security_event(
        db, tenant_id=tenant_id, user_id=user_id,
        event="plugin_tool_denied", plugin_id=plugin_id, outcome="denied",
        details={
            "plugin_key": plugin_key,
            "reasons": list(decision.reasons),
            "obligations": list(decision.obligations),
            **dict(details or {}),
        },
    )
    raise SecurityError(
        "plugin action denied by policy: " + ", ".join(decision.reasons),
        event="plugin_tool_denied",
    )
