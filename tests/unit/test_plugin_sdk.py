"""PLG-09：Python 插件 SDK（纯内存，无 DB）。

覆盖：工具注册与派发、五方法面、动态/声明式 hook 求值与优先级、
manifest 与 WP1 校验层 round-trip、示例插件清单同构、Unix socket 服务端
往返、config/secret 访问约定。
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from packages.plugin_sdk import PluginApp, PluginServer, default_app
from packages.plugin_sdk.hooks import HookDef, evaluate, normalize_verdict
from packages.plugin_spec import PluginPackageManifest
from packages.plugin_spec.rpc import read_frame, write_frame

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_DIR = REPO_ROOT / "examples" / "plugins" / "python" / "acme-cost-guard"


def _short_socket(name: str) -> Path:
    """AF_UNIX 路径上限约 104 字节；pytest tmp_path 会超限，退到 /tmp 短名。"""
    import tempfile
    import uuid

    path = Path(tempfile.gettempdir()) / f"ipx-sdk-{uuid.uuid4().hex[:8]}-{name}"
    assert len(str(path)) <= 90
    return path


def build_app() -> PluginApp:
    app = PluginApp(
        key="acme.sdktest",
        name="SDK Test",
        version="1.2.3",
        description="sdk test plugin",
        entrypoint=("python", "main.py"),
        permissions=("tool:read", "tool:execute"),
        config_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {"budget": {"type": "number"}},
            "required": ["budget"],
        },
    )

    @app.tool("echo", description="echo arguments",
              input_schema={"type": "object", "additionalProperties": False,
                            "properties": {"value": {}}})
    def echo(arguments: dict) -> dict:
        return dict(arguments)

    @app.tool
    def bare_tool(arguments: dict) -> dict:
        """registered without parentheses"""
        return {"ok": True}

    app.add_hook("tool.pre_invoke", effect="observe", tool="*",
                 message="observing")
    return app


# ---------------------------------------------------------------------------
# 工具与方法面
# ---------------------------------------------------------------------------

def test_tool_registration_and_dispatch():
    app = build_app()
    listed = app.handle("plugin.list_tools", {})["tools"]
    assert [item["name"] for item in listed] == ["echo", "bare_tool"]
    echo = listed[0]
    assert echo["description"] == "echo arguments"
    assert echo["side_effects"] is False
    assert echo["inputSchema"]["additionalProperties"] is False
    # 裸 @app.tool 用函数名注册，docstring 首行做描述。
    assert listed[1]["description"] == "registered without parentheses"

    result = app.handle(
        "plugin.call_tool",
        {"tool": "echo", "arguments": {"value": 1}, "call_id": "c-1"},
    )
    assert result == {"result": {"value": 1}, "call_id": "c-1"}

    with pytest.raises(ValueError, match="unknown tool"):
        app.handle("plugin.call_tool", {"tool": "nope", "arguments": {}})


def test_hello_and_health():
    app = build_app()
    hello = app.handle("plugin.hello", {"key": "ignored", "version": "0"})
    assert hello["key"] == "acme.sdktest"
    assert hello["version"] == "1.2.3"
    assert {"type": "tool", "id": "acme.sdktest.echo"} in hello["capabilities"]

    health = app.handle("plugin.health", {})
    assert health["ready"] is True
    assert health["tools"] == ["bare_tool", "echo"]
    assert health["uptime_s"] >= 0


def test_unknown_method_raises():
    app = build_app()
    with pytest.raises(ValueError, match="unknown method"):
        app.handle("plugin.explode", {})


def test_duplicate_tool_rejected():
    app = build_app()
    with pytest.raises(ValueError, match="duplicate"):

        @app.tool("echo")
        def again(arguments: dict) -> dict:  # pragma: no cover - 断言抛错
            return {}


# ---------------------------------------------------------------------------
# hook 求值
# ---------------------------------------------------------------------------

def test_hook_deny_priority_and_conditions():
    app = build_app()

    @app.hook("tool.pre_invoke", tool="*", effect="deny", message="too costly")
    def guard(payload):
        return float(payload.get("estimated_cost", 0)) > 1.0

    # 条件不满足 → allow；满足 → deny；deny 压过同批 observe。
    allowed = app.handle(
        "plugin.invoke_hook",
        {"event": "tool.pre_invoke",
         "payload": {"tool": "echo", "estimated_cost": 0.5}},
    )
    assert allowed["effect"] == "allow"

    denied = app.handle(
        "plugin.invoke_hook",
        {"event": "tool.pre_invoke",
         "payload": {"tool": "echo", "estimated_cost": 2.0}},
    )
    assert denied["effect"] == "deny"
    assert "too costly" in denied["message"]

    # 事件不匹配 → 不求值。
    post = app.handle(
        "plugin.invoke_hook",
        {"event": "tool.post_invoke", "payload": {"estimated_cost": 9.0}},
    )
    assert post["effect"] == "allow"


def test_hook_matching_semantics():
    payload = {"tool": "acme.gw.echo", "action": "execute", "params": {"a": 1}}
    exact = HookDef(event="tool.pre_invoke", tool="acme.gw.echo")
    prefix = HookDef(event="tool.pre_invoke", tool="acme.*")
    wildcard = HookDef(event="tool.pre_invoke", tool="*")
    wrong_action = HookDef(event="tool.pre_invoke", tool="*", action="read")
    subset = HookDef(event="tool.pre_invoke", params=(("params", {"a": 1}),))
    assert exact.matches(payload) and prefix.matches(payload)
    assert wildcard.matches(payload) and subset.matches(payload)
    assert not wrong_action.matches(payload)
    assert not HookDef(event="tool.pre_invoke", tool="other").matches(payload)


def test_hook_verdict_normalization():
    assert normalize_verdict(None, effect="deny", message="m")["effect"] == "deny"
    assert normalize_verdict(True, effect="deny", message="m")["effect"] == "deny"
    assert normalize_verdict(False, effect="deny", message="m")["effect"] == "allow"
    assert normalize_verdict(
        "require_approval", effect="deny", message="m",
    )["effect"] == "require_approval"
    assert normalize_verdict(
        {"effect": "deny", "message": "x"}, effect="observe", message="m",
    ) == {"effect": "deny", "message": "x"}
    with pytest.raises(ValueError):
        normalize_verdict(42, effect="deny", message="m")
    with pytest.raises(ValueError):
        normalize_verdict("banana", effect="deny", message="m")


def test_evaluate_priority_deny_wins():
    hooks = [
        HookDef(event="tool.pre_invoke", effect="require_approval",
                message="needs approval"),
        HookDef(event="tool.pre_invoke", effect="deny", message="blocked"),
        HookDef(event="tool.pre_invoke", effect="observe", message="seen"),
    ]
    verdict = evaluate(hooks, event="tool.pre_invoke", payload={})
    assert verdict["effect"] == "deny"
    assert "blocked" in verdict["message"]


def test_declarative_hook_serialized_dynamic_hook_not():
    app = build_app()

    @app.hook("tool.pre_invoke", effect="deny", message="dynamic only")
    def dynamic(payload):
        return True

    hooks = app.manifest()["hooks"]
    # 只有无 handler 的声明式 hook 进清单。
    assert hooks == [{
        "event": "tool.pre_invoke", "effect": "observe",
        "tool": "*", "message": "observing",
    }]


# ---------------------------------------------------------------------------
# manifest round-trip（WP1 校验层）
# ---------------------------------------------------------------------------

def test_manifest_roundtrip_validates():
    app = build_app()
    payload = app.manifest()
    manifest = PluginPackageManifest.from_dict(payload)
    assert manifest.key == "acme.sdktest"
    assert manifest.version == "1.2.3"
    assert manifest.network == "none"
    capability_ids = [cap.id for cap in manifest.capabilities]
    assert capability_ids == [
        "acme.sdktest.echo", "acme.sdktest.bare_tool",
    ]
    # digest 是键序无关的规范化摘要（两次生成一致）。
    assert manifest.digest() == PluginPackageManifest.from_dict(
        json.loads(json.dumps(payload)),
    ).digest()


def test_example_manifest_matches_generated():
    """示例插件的 ipx-plugin.json 与 app.manifest() 同构。"""
    spec = importlib.util.spec_from_file_location(
        "acme_cost_guard_example", EXAMPLE_DIR / "main.py",
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    generated = module.app.manifest()
    on_disk = json.loads(
        (EXAMPLE_DIR / "ipx-plugin.json").read_text(encoding="utf-8"),
    )
    assert generated == on_disk

    manifest = PluginPackageManifest.from_dict(generated)
    assert manifest.permissions == ("tool:read", "tool:execute")
    assert {cap.id for cap in manifest.capabilities} == {
        "acme.cost-guard.estimate",
        "acme.cost-guard.remaining_budget",
        "acme.cost-guard.auth_status",
    }
    # 动态 deny 不进清单；清单里是声明式 observe。
    assert [hook["effect"] for hook in manifest.to_dict()["hooks"]] == ["observe"]


def test_example_budget_guard_deny():
    spec = importlib.util.spec_from_file_location(
        "acme_cost_guard_guard", EXAMPLE_DIR / "main.py",
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    # 未配置预算 → 放行。
    verdict = module.app.handle(
        "plugin.invoke_hook",
        {"event": "tool.pre_invoke",
         "payload": {"tool": "x", "estimated_cost": 99.0}},
    )
    assert verdict["effect"] == "allow"

    # 直接以配置文件驱动：写 config 后超预算 → deny。
    import os
    import tempfile

    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", delete=False,
    ) as handle:
        json.dump({"budget": 1.0}, handle)
        config_path = handle.name
    os.environ["IPX_PLUGIN_CONFIG"] = config_path
    try:
        verdict = module.app.handle(
            "plugin.invoke_hook",
            {"event": "tool.pre_invoke",
             "payload": {"tool": "x", "estimated_cost": 2.0}},
        )
        assert verdict["effect"] == "deny"
        assert "budget" in verdict["message"]
        # 估算工具读到同一份配置。
        estimate = module.app.handle(
            "plugin.call_tool",
            {"tool": "estimate",
             "arguments": {"model": "acme-mini",
                           "prompt_tokens": 1_000_000,
                           "completion_tokens": 0}},
        )
        assert estimate["result"]["estimated_cost_usd"] == 0.15
    finally:
        os.environ.pop("IPX_PLUGIN_CONFIG", None)
        Path(config_path).unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Unix socket 服务端
# ---------------------------------------------------------------------------

async def _rpc(path: Path, method: str, params: dict | None = None,
               request_id: int = 1) -> dict:
    reader, writer = await asyncio.open_unix_connection(str(path))
    try:
        await write_frame(writer, {
            "id": request_id, "method": method, "params": params or {},
        })
        return await read_frame(reader)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (ConnectionError, OSError):
            pass


def test_server_roundtrip(tmp_path):
    app = build_app()
    socket_path = _short_socket("rpc.sock")

    async def scenario():
        server = PluginServer(app, socket_path)
        await server.start()
        try:
            hello = await _rpc(socket_path, "plugin.hello", request_id=7)
            assert hello["ok"] is True and hello["id"] == 7
            assert hello["result"]["key"] == "acme.sdktest"

            called = await _rpc(socket_path, "plugin.call_tool", {
                "tool": "echo", "arguments": {"value": "x"}, "call_id": "c9",
            })
            assert called["result"]["result"] == {"value": "x"}

            unknown = await _rpc(socket_path, "plugin.nope")
            assert unknown["ok"] is False
            assert "unknown method" in unknown["error"]["message"]

            bad_tool = await _rpc(socket_path, "plugin.call_tool",
                                  {"tool": "missing", "arguments": {}})
            assert bad_tool["ok"] is False
            assert "unknown tool" in bad_tool["error"]["message"]
        finally:
            await server.close()

    asyncio.run(scenario())
    assert not socket_path.exists(), "关闭后必须清理 socket"


def test_server_maps_unserializable_result_to_error(tmp_path):
    app = PluginApp(key="acme.bad", name="Bad", version="1.0.0")

    @app.tool("bad")
    def bad(arguments: dict):
        return object()  # 不可 JSON 化

    socket_path = _short_socket("bad.sock")

    async def scenario():
        server = PluginServer(app, socket_path)
        await server.start()
        try:
            reply = await _rpc(socket_path, "plugin.call_tool",
                               {"tool": "bad", "arguments": {}})
            assert reply["ok"] is False
            assert "JSON-serializable" in reply["error"]["message"]
        finally:
            await server.close()

    asyncio.run(scenario())


def test_serve_requires_socket_path():
    app = PluginApp(key="acme.nosock", name="NoSock", version="1.0.0")
    import os

    old = os.environ.pop("IPX_PLUGIN_SOCKET", None)
    try:
        with pytest.raises(RuntimeError, match="socket"):
            app.serve()
    finally:
        if old is not None:
            os.environ["IPX_PLUGIN_SOCKET"] = old


# ---------------------------------------------------------------------------
# config / secret 访问约定
# ---------------------------------------------------------------------------

def test_config_and_secret_access(tmp_path, monkeypatch):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"budget": 3}), encoding="utf-8")
    monkeypatch.setenv("IPX_PLUGIN_CONFIG", str(config_path))

    secret_file = tmp_path / "token"
    secret_file.write_text("shh-value\n", encoding="utf-8")
    monkeypatch.setenv("ACME_TOKEN_FILE", str(secret_file))
    monkeypatch.setenv("ACME_OTHER", "from-env")

    app = PluginApp(key="acme.cfg", name="Cfg", version="1.0.0")
    assert app.config == {"budget": 3}
    assert app.secret("ACME_TOKEN") == "shh-value"   # 文件优先，去掉换行
    assert app.secret("ACME_OTHER") == "from-env"    # 其次环境变量
    assert app.secret("ACME_MISSING", "fallback") == "fallback"

    # 配置文件损坏 → 空配置，不抛异常。
    config_path.write_text("{not json", encoding="utf-8")
    assert app.config == {}


def test_module_level_decorators_register_on_default_app():
    from packages.plugin_sdk import tool

    @tool("sdk_default_probe", description="probe")
    def probe(arguments: dict) -> dict:
        return {"pong": True}

    result = default_app.handle(
        "plugin.call_tool",
        {"tool": "sdk_default_probe", "arguments": {}},
    )
    assert result["result"] == {"pong": True}
    listed = {item["name"] for item in
              default_app.handle("plugin.list_tools", {})["tools"]}
    assert "sdk_default_probe" in listed
