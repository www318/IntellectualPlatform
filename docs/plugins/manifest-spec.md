# IPX Plugin Manifest 规范 v1

- 状态：Frozen（PLG-01 交付物）
- 实现：`packages/plugin_spec/`（manifest.py / adapters.py / rpc.py / schema/ipx-plugin.schema.json）
- 测试：`tests/unit/test_plugin_spec.py`、`tests/unit/test_plugin_spec_rpc.py`

## 1. 插件包结构

```
my-plugin/
├── ipx-plugin.json        # 必需：包清单（本规范）
├── README.md
├── schemas/               # 可选：config/input 的 JSON Schema 引用
├── src/ 或 main.py        # 入口由 entrypoint 指定
├── tests/
└── dist/                  # 构建产物
```

清单是**声明，不是授权**：`permissions` 表达诉求，授予由管理员审批完成（PLG-08）。Manifest 注册 ≠ Package 安装 ≠ 启用，三者是独立操作。

## 2. 字段

| 字段 | 类型 | 必需 | 说明 |
|---|---|---|---|
| `key` | string | ✔ | 全局稳定、小写带命名空间，`^[a-z][a-z0-9_.\-]{1,127}$`，如 `acme.cost-guard` |
| `name` | string | ✔ | 展示名，≤200 字符 |
| `version` | string | ✔ | 严格 SemVer `x.y.z` |
| `type` | enum | | `tool` / `connector` / `model_provider` / `trigger` / `ui_extension` / `knowledge`，默认 `tool` |
| `description` | string | | ≤4000 字符 |
| `risk_level` | int 0..3 | | 默认 0 |
| `runtime` | enum | | `process`（默认）/ `container`；第三方生产插件应使用 container |
| `entrypoint` | string[] | ✔ | **argv 数组，直接 exec，不经 shell**；含 `;&\|$<>\n\r` 等元字符直接拒绝 |
| `capabilities` | array | | `{type, id}`；type ∈ model/tool/retriever/agent/answer/context；id 同 key 规则；不可重复 |
| `requires` / `optional_requires` | array | | `"type:id"` 字符串或 `{type, id, version?}`；version 为 semver range；两者不可有交集 |
| `permissions` | string[] | | `<resource>:<action>`，如 `tool:execute`、`knowledge:read` |
| `hooks` | array | | 声明式 hook，见 §3 |
| `config_schema` | object | | JSON Schema Draft 2020-12；`type` 必须为 `object` 且**必须显式声明 `additionalProperties`** |
| `compatibility` | string | | 空格分隔的 semver 比较器，如 `>=1.0.0 <2.0.0` |
| `lifecycle_scope` | enum | | `application`（默认）/ `workspace` / `run` |
| `network` | enum | | `none`（默认）/ `egress_allowlist` |
| `allowed_hosts` | string[] | | 仅 `egress_allowlist` 时有效且必填；hostname 规则（支持 `*.` 前缀） |
| `sandbox` | object | | `max_memory_mb` 16..4096、`max_cpu_seconds` 0..600、`timeout_seconds` 0..3600（与 `tool_runtime/contract.py` 边界一致） |
| `marketplace` | object | | `publisher` / `summary` / `icon` / `categories[]` / `docs_url` |

顶层 `additionalProperties: false`——未知字段直接拒绝，不做静默忽略。

### 2.1 权限语义

- 权限格式与 `policy_core` / L1 清单一致：`^[a-z][a-z0-9_]*:[a-z][a-z0-9_*]*$`；
- 声明 ≠ 授予：安装时进入 `plugin_permissions` 审批流，管理员可逐项批准；
- 凭证不进清单、不进普通配置：配置值只允许 `{"$secret": "<NAME>"}` 引用，真实值由 `<NAME>_FILE` 文件注入（`services/api/secrets.py`）。

## 3. Hooks

| 字段 | 取值 |
|---|---|
| `event` | `tool.pre_invoke` / `tool.post_invoke` |
| `effect` | `deny` / `require_approval` / `observe` |
| `tool` | 精确名、`*`、前缀 `acme.*` |
| `action` | `""` / `read` / `execute` |
| `params` / `message` | 任意 object / string |

强制语义（由 `packages/plugin_runtime` 校验，注册时复检）：

1. `tool.post_invoke` 只允许 `observe`——执行已发生，事后拒绝没有意义；
2. `deny` / `require_approval` 需要 `tool:execute` 或 `tool:*` 权限；
3. `observe` 需要 `tool:read` 或 `tool:*` 权限——插件不能干预它无权接触的能力。

## 4. 适配关系

`packages/plugin_spec/adapters.py` 提供单向翻译（包清单是超集）：

- `to_kernel_manifest()` → `services.harness_kernel.contracts.PluginManifest`，**trust 固定 `subprocess`**——L3 插件在内核中只被描述，永不进程内加载（registry.py 边界）；
- `to_l1_manifest()` → `packages.plugin_runtime.PluginManifest`，只保留 permissions + hooks + 元数据，接入 run 装配与工具前后的治理钩子。

被丢弃的字段（runtime / entrypoint / sandbox / marketplace）由 plugin_platform 的安装器与运行时消费。

## 5. 摘要（digest）

`PluginPackageManifest.digest()` = 规范化 JSON（`sort_keys` + 紧凑分隔符 + `ensure_ascii=False`）的 SHA-256，键序无关。安装时以 digest 校验制品完整性（SHA-256 比对），签名字段为可选扩展（`plugin_versions.signature_json`）。

## 6. RPC 帧协议（v1，冻结）

Unix Domain Socket 上的长度前缀 JSON：

```
+----------------+------------------+
| u32 大端长度    | UTF-8 JSON body |
+----------------+------------------+
```

- 单帧上限 `MAX_FRAME_BYTES = 1 MiB`，**长度头先校验**，超限在分配 body 前拒绝；
- body 必须是 JSON object；损坏/截断抛 `RpcFrameError`，对端干净关闭传播 `IncompleteReadError`；
- 响应约定：成功 `{"id", "ok": true, "result"}`，失败 `{"id", "ok": false, "error": {"code", "message"}}`。

### 6.1 方法面（服务端由 PLG-09 SDK 实现）

| 方法 | 方向 | 说明 |
|---|---|---|
| `plugin.hello` | 宿主→插件 | 握手：返回 key/version/capabilities |
| `plugin.health` | 宿主→插件 | 健康检查：ready/latency/tools |
| `plugin.list_tools` | 宿主→插件 | 工具清单（含 input_schema） |
| `plugin.call_tool` | 宿主→插件 | `{tool, arguments, call_id}` → 结果或错误 |
| `plugin.invoke_hook` | 宿主→插件 | `{event, payload}` → hook 裁决 |

宿主侧 `RpcClient` 在 `services/plugin_platform/runtime/`（PLG-06）。调用上下文（tenant_id/actor/run_id/trace_id/deadline）由**可信宿主**生成并校验，插件自报的身份一律不信任。

## 7. 示例

```json
{
  "key": "acme.cost-guard",
  "name": "Cost Guard",
  "version": "1.0.0",
  "type": "tool",
  "runtime": "process",
  "entrypoint": ["python", "-m", "main"],
  "capabilities": [{"type": "tool", "id": "acme.estimate"}],
  "permissions": ["tool:read", "tool:execute"],
  "hooks": [
    {"event": "tool.pre_invoke", "effect": "deny", "tool": "*",
     "message": "budget exceeded"}
  ],
  "config_schema": {
    "type": "object",
    "additionalProperties": false,
    "properties": {"budget": {"type": "number"}}
  },
  "compatibility": ">=1.0.0 <2.0.0",
  "network": "egress_allowlist",
  "allowed_hosts": ["api.acme.example"],
  "sandbox": {"max_memory_mb": 256, "max_cpu_seconds": 30, "timeout_seconds": 30}
}
```

完整可运行示例见 `examples/plugins/python/acme-cost-guard/`（PLG-09）。
