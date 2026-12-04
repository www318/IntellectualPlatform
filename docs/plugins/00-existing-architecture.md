# PLG-00 · 现有架构审计（插件平台）

- 审计日期：2026-12-04
- 审计方式：只读代码与迁移文件盘点，未修改业务代码、Schema 或测试
- 对齐方案：《IPX 插件管理完整设计与实现流程》（参考 Dify Plugin Daemon / Backstage / Grafana / n8n）
- 后续工作包：PLG-01 ~ PLG-13（见 `.trae/documents/ipx-plugin-platform-implementation.md`）

## 1. 结论摘要

IPX 的插件能力不是从零开始，但现状是「三层声明式治理」而非「可运行的插件平台」：

1. **已有（L1 声明式 hook）**：`packages/plugin_runtime/manifest.py` 定义 `PluginManifest`/`HookSpec`（权限形如 `<resource>:<action>`，hook effect 为 deny/require_approval/observe），`engine.py` 提供 `pre_invoke/post_invoke` 执行；已接入 `services/api/routers/agent.py`（run 装配）与 `services/tool_runtime/runtime.py`（`GovernedToolRuntime._run_pre_hooks/_run_post_hooks`）。
2. **已有（L2 内核扩展点）**：`services/harness_kernel/contracts.py` 的 `PluginManifest` 支持 trust=declarative|builtin|subprocess、capabilities、requires、config_schema、compatibility；`registry.py` **仅允许 builtin 进程内注册**，docstring 明确 subprocess 插件永不进主进程；`hooks.py` 提供 4 个 ExtensionPoint。
3. **已有（L3 注册与治理）**：`services/api/routers/plugins.py` 提供 `/api/plugins` CRUD、`require_admin`、审计、落库前 manifest 校验（非法声明 400）；租户级 `plugins` 表（V052 + V054）。
4. **完全没有**：插件版本/制品记录、安装任务、独立 Runtime（进程/容器）、RPC 协议、配置引擎（Schema 校验 + secret 引用 + 版本）、生命周期状态机、Capability Gateway（把插件工具同步进 tool_definitions）、插件市场、插件级用量观测、desktop 多页面插件 UI。
5. **方案与现状的冲突**：方案假设的 `plugin_versions/plugin_installations/plugin_runtime_instances` 等 13 张表均不存在；方案的「插件类型六分类」与现有 `plugins.kind`（自由字符串）不兼容；方案文档中的 schema 版本 114 是旧记载——**当前代码 `REQUIRED_SCHEMA_VERSION = 123`，最新迁移 `V123__knowledge_graph_agent_tools.sql`**。

因此后续任务必须「扩展」而不是「重写」：保留现有 `plugins` 表作为租户实例锚点、保留 L1/L2 治理语义，把新平台做成 L3 运行时（manifest 描述 + 独立进程/容器执行），能力出口复用既有 Tool Registry / MCP / 审批 / 审计 / 成本账本。

## 2. 能力矩阵（PLG-00 ~ PLG-13）

| 阶段 | 现状 | 证据 |
|---|---|---|
| PLG-00 审计 | 本文档 | — |
| PLG-01 Manifest 规范 | 部分：L1 `PluginManifest` + L2 `harness_kernel.PluginManifest` 各一套，无磁盘包清单与 RPC 协议 | `packages/plugin_runtime/manifest.py`、`services/harness_kernel/contracts.py` |
| PLG-02 Registry | 部分：`plugins` 单表 CRUD，无版本/制品/来源/签名 | V052、V054、`services/api/routers/plugins.py` |
| PLG-03 Installer | 无：注册即落库，无安装任务/校验/解压 | `services/api/routers/plugins.py` |
| PLG-04 配置引擎 | 部分：`plugins.config` JSONB 自由存储，无 Schema 校验、无 secret 引用、无版本 | V052；harness 的 `config_schema_json` 模式（V053）可作模板 |
| PLG-05 生命周期 | 部分：只有 `enabled` 布尔，无状态机 | V052 `enabled BOOLEAN` |
| PLG-06 Runtime | 无：grep 无 `docker run`/子进程 RPC；无任何插件执行代码 | — |
| PLG-07 Capability Gateway | 部分：`tool_definitions`/`agent_tool_bindings`（V013）与 MCP 路由存在，但无 plugin 来源 | `services/api/routers/mcp.py` |
| PLG-08 权限与安全 | 部分：require_admin + manifest 声明校验 + 审计；无签名/digest/egress/资源限制 | `services/api/routers/plugins.py`、`packages/policy_core` |
| PLG-09 SDK | 无 | `packages/skill_sdk`/`connector_sdk` 可作包组织模板 |
| PLG-10 desktop UI | 部分：单页 CRUD（列表/注册/启停） | `desktop/src/app/pages/PluginsPage.tsx` |
| PLG-11 Marketplace | 无 | — |
| PLG-12 Observability | 部分：全局 tool_executions/traces/cost_ledger/metrics 存在，无插件归属维度 | `services/api/execution_events.py`、`services/api/cost_ledger.py`、`services/metrics.py` |
| PLG-13 E2E | 无：`/api/plugins` 无任何 API 测试 | `tests/` 无对应文件 |

## 3. 数据模型现状

权威迁移在 `deployments/postgres/migrations/`，Java Flyway 镜像在 `services/identity-java/src/main/resources/db/migration/`；启动闸门为 `services/api/database.py` 的 `REQUIRED_SCHEMA_VERSION = 123`（**更正**：`docs/knowledge-graph/00-existing-architecture.md` 中的 114 是旧记载）。同步脚本 `scripts/sync_migrations.sh`，一致性由 `tests/test_schema_version.py` 强制。

### 3.1 `plugins`（V052 + V054）

```sql
id UUID PK, tenant_id UUID, key VARCHAR(128), name, kind VARCHAR(64) DEFAULT 'product',
version VARCHAR(64) DEFAULT '1.0.0', description, enabled BOOLEAN DEFAULT TRUE,
config JSONB DEFAULT '{}', permissions_json JSONB, hooks_json JSONB,
created_at, updated_at
UNIQUE(tenant_id, key)
FORCE ROW LEVEL SECURITY + tenant_isolation policy + GRANT TO ipx_app
```

缺口：无 `state`（生命周期）、`runtime_kind`、版本表、制品摘要、签名、配置版本、运行实例、调用记录。`config` 是无 Schema 的自由 JSONB；V054 注释约定**凭证一律不得放进配置，沿用环境变量名引用约定**。

### 3.2 可直接复用的既有表

| 表 | 迁移 | 复用方式 |
|---|---|---|
| `tool_definitions` / `agent_tool_bindings` | V013 | 插件工具同步目标（PLG-07 加 `source/plugin_id` 列） |
| `tool_executions` | V013 | 插件调用账本（PLG-12 加 `plugin_id` 列） |
| `tool_approvals` | V013 | 有副作用插件工具的审批，不新建审批表 |
| `traces` / `spans` | 既有 | 插件调用 span（`services/observability/agent`） |
| `cost_entries` | 既有 | 插件成本（`services/api/cost_ledger.py`） |
| `audit_log` / `security_events` | 既有 | `services/api/audit_log.py::record_event`（dedupe_key 幂等） |

## 4. 代码模块现状与复用清单

| 能力 | 模块 | 插件平台接入方式 |
|---|---|---|
| 插件 CRUD + 审计 | `services/api/routers/plugins.py` | 扩展端点落点（versions/install/config/usage） |
| 请求模型 | `services/api/routers/models.py` | 新增 `PluginVersionRequest` 等 |
| L1 权限/hook 语义 | `packages/plugin_runtime/manifest.py` | WP1 适配器目标（`to_l1_manifest`） |
| L2 契约 | `services/harness_kernel/contracts.py` | WP1 复用 `Capability`/`Requirement`，trust=SUBPROCESS |
| 治理工具运行时 | `services/tool_runtime/runtime.py` | `ToolExecutor` 协议（L47）为 Gateway 接入缝；治理顺序不改 |
| 生产工具派发 | `services/agent_runtime/mcp_gateway.py`、`execution.py` | tool_executions 落账写法参考 |
| MCP | `services/api/routers/mcp.py`、`services/agent_runtime/mcp_client.py` | 插件工具 MCP 桥参考 |
| Secret | `services/api/secrets.py::secret()`（`<NAME>_FILE`） | 配置引擎 secret 引用解析 |
| 异步任务 | `services/outbox_relay/relay.py` | claim/lease/backoff 模式照抄（PLG-03 jobs） |
| 策略引擎 | `packages/policy_core` | 插件调用前 `decide`，副作用 → 审批义务 |
| 审计入口 | `services/api/routers/common.py::audit` | 所有写端点统一 `plugin.*` action |
| 配置校验模板 | `services/api/routers/harnesses.py::_validate_harness_config` | PLG-04 写入前校验模式 |
| Compose worker 模板 | `deployments/compose/compose.yaml`（approval-worker 等） | `plugin-worker` 照抄 |
| desktop 页面样板 | `desktop/src/app/pages/PluginsPage.tsx` | PLG-10 改造基线（管理员门禁、useConfirm、toast） |

## 5. 工程闸门（硬约束）

1. **迁移三件套**：迁移文件 + `REQUIRED_SCHEMA_VERSION` + Java 镜像（`scripts/sync_migrations.sh`），漏一项 `tests/test_schema_version.py` 即红。本计划占 V124 ~ V130。
2. **RLS 模板**：新租户表照抄 V052 的 `DO $$ ... FORCE ROW LEVEL SECURITY + tenant_isolation policy` + `GRANT TO ipx_app`。
3. **测试分层**：`make unit`（`IPX_UNIT_ONLY=1 pytest tests/unit`，纯内存）；带库测试 `python3 -m pytest tests/<file> -q`（PG `127.0.0.1:55432`，`make infra-up`）；desktop `npm run typecheck && npm test`。
4. **desktop 护栏**：新增视图必须同时改 `desktop/src/router.ts` + `desktop/src/app/dispatch.ts`（`dispatch.test.ts` 覆盖率强制），导航在 `desktop/src/modes.ts`。
5. **测试命名避让**：`tests/test_plugin_lifecycle.py`、`tests/test_plugin_registry.py` 已属 harness_kernel；新测试用 `*_state_machine`、`*_registry_api`。

## 6. 与方案的关键修正

| 方案表述 | 审计结论 | 修正 |
|---|---|---|
| schema 版本 114 | 实际 `REQUIRED_SCHEMA_VERSION = 123` | 以代码与 `test_schema_version.py` 为准；本计划迁移 V124~V130 |
| 13 张 plugin_* 新表 | 均不存在，但 `plugins` 单表已够做实例锚点 | 增量新增，不改写 V052/V054 |
| 配置 JSONB 升级为 Schema 驱动 | 现有 `config` 无 Schema | 新增 `plugin_config_versions`，旧 `config` 保留兼容并提供迁移路径 |
| 插件六类型 | `plugins.kind` 自由字符串 | 新 manifest `type` 字段约束，落库沿用 `kind` 列 |
| 不在主进程加载第三方插件 | harness_kernel 已强制该边界 | 保持；L3 走独立进程/容器 + Unix Socket RPC |
| 前端六页面 | 现仅单页 `PluginsPage.tsx` | 只改 desktop/，新增 detail/market 两页 + 升级列表页 |
| 复用审批/审计/成本 | 已存在且是唯一入口 | 禁止新建第二套 |

## 7. PLG-01 进入条件

- [x] 确认当前迁移版本 123，本计划占用 V124~V130
- [x] 确认复用面：L1/L2 manifest、tool_definitions、audit、secrets、policy_core、outbox lease 模式
- [x] 确认 L3 插件永不进主进程（harness_kernel registry 边界保留）
- [ ] 冻结 `ipx-plugin.json` 字段与 RPC 帧协议（PLG-01 交付 `docs/plugins/manifest-spec.md`）
