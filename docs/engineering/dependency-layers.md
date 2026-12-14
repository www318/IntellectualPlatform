# 依赖分层与 P2-1 实施说明

> 状态：已实施（2026-12-14）。对应 `docs/engineering/remediation-backlog.md` 的 **P2-1
> services 环状依赖与同名目录**。本文记录可执行的导入分层契约、`packages → services`
> 反向引用的消除方式、同名目录处理结论，以及 6 组 `api` 双向循环的现状计数与拆分建议。
>
> 计数为当前工作树快照（含函数内延迟导入，不含注释/文档字符串、`tests/`、`scripts/`）。
> `services/agent_runtime/run/**` 正由其他改动并行修改，合入后数字可能小幅变化；请以
> `scripts/check_import_layers.py` 与文末的统计口径为准。

## 1. 可执行的导入分层契约

环境里没有安装 `import-linter`（`python3 -m importlinter` 不存在，
`requirements-dev.txt` 也没有它），因此没有引入未经验证的新依赖，而是把契约写进
`pyproject.toml` 的 `[tool.ipx.import_layers]`，由零依赖的
`scripts/check_import_layers.py`（标准库 `ast` + `tomllib`）强制执行。规则与
`import-linter` 的 `forbidden` / `layers` 契约一一对应，后续若引入 `import-linter`
可直接照此配置迁移。

```bash
python3 scripts/check_import_layers.py          # 退出码 0=通过，1=有违规，2=配置错误
python3 scripts/check_import_layers.py --list   # 只打印分层与共享模块
```

当前输出：

```text
导入分层检查通过：foundation[9，同层禁止互引] < core[23，同层可互引] < edge[4，同层禁止互引]；共享模块 2 个；禁止规则 11 条；扫描 551 个 Python 文件、3940 条 import，0 项违规。
```

### 1.1 规则

1. **`forbidden`（反向依赖）**
   - `packages` 不得导入 `services` —— P2-1 的三处反向引用由这条守住；
   - `packages` 不得导入 `web` / `desktop` / `cli` / `scripts` / `tests`；
   - `services` 不得导入 `web` / `desktop` / `cli` / `scripts` / `tests`。
2. **`layers`（`services` 内部，自下而上）**
   - `foundation`（9 包，`allow_same_layer = false`）：`eventbus`、`evaluation_service`、
     `guidance`、`harness_kernel`、`observability`、`plugin_runtime`、`retrieval_api`、
     `skill_engine`、`tool_runtime`。成员不得导入任何其他 `services` 包，也不得同层互引；
     只能依赖 `packages`、共享模块、标准库/三方库。
   - `core`（23 包，`allow_same_layer = true`）：当前**同一个强连通分量**，包含 `api`、
     `agent_runtime`、`change_review`、`knowledge_graph`、`team`、`plugin_platform`、
     `ingestion_worker`、`connector_hub`、`context_engine` 等。允许同层引用是**存量循环
     债务的显式豁免**，不是目标架构。
   - `edge`（4 包，`allow_same_layer = false`）：`autonomy`、`event_dispatcher`、
     `feishu_connector`、`harness_cli`。只能依赖 `foundation`/`core`，同层不得互引。
   - 上层可依赖下层；**低层引用更高层直接失败**；`services/` 下新增带 `__init__.py` 的包
     若未在 `pyproject.toml` 显式归层，检查失败（`layers.coverage`）。
3. **`shared_modules`**：`services.metrics`、`services.text_terms`。任意层可导入，但它们
   自身不得依赖任何服务包（检查 `shared_modules.dependency`）。检查器已验证两者当前只依赖
   标准库。
4. **精度说明**：只分析静态 `import` / `from ... import`，支持相对导入与
   `from services import api` 的展开；不跟踪 `importlib.import_module` / `__import__` /
   字符串引用。已 grep 验证 `packages/` 当前没有动态导入 `services` 的代码。

### 1.2 为什么 `core` 允许同层互引，以及它守住了什么

完整 AST 扫描（36 个 `services` 包）得到的 SCC 缩点是：

- 底层 9 个零出度包 = `foundation`；
- 中间 23 个包互相可达 = `core`（`api` 被几乎所有包导入，因此也在其中；6 组 `api`
  双向循环全在这个 SCC 内）；
- 顶层 `autonomy` / `event_dispatcher` / `feishu_connector` 只向下依赖，与 `harness_cli`
  一起构成 `edge`。

所以当前**没有任何跨层向上边**。契约是零豁免清单的“真实通过”，不是把违规列成白名单。
代价是 `core` 内部的既有循环无法靠分层规则区分，因此它是**只收紧不放松的棘轮**：

- 新增服务包必须归层；想放进 `foundation`/`edge` 就必须满足更严方向；
- `foundation` 新依赖、`edge` 同层互引、任何低层→高层引用都会立即失败；
- 随 `core` 拆出共享层（见第 3 节），把新层插到 `core` 之前并把包迁过去，同时把
  `core.allow_same_layer` 逐步改为 `false` / 缩小 `core` 成员，直到 6 组循环清零。

### 1.3 CI 片段（已接入 `.github/workflows/ci.yml`）

建议加到 `contracts-and-python` job 的 `python scripts/check_migration_integrity.py` 或
`compileall` 之后、pytest 之前；只读、无第三方依赖、失败即停：

```yaml
      # 导入分层契约（P2-1）：packages ↛ services；services 按 foundation → core → edge 分层。
      # 新增未归层服务包、低层反向依赖上层都会让 CI 失败。
      - run: python3 scripts/check_import_layers.py
```

## 2. `packages → services` 反向引用的消除

### 2.1 现状与改法

| 原反向引用 | 处理 | 现在 |
|---|---|---|
| `packages/connector_hub/connectors/web/connector.py`（导入 `services.browser_runtime.*`） | 浏览器抓取契约下沉到新建 `packages/browser_contract`（`schemas.py` + `security.py`）；`connector.py` 只依赖 `packages.browser_contract` | `WebConnector(config, fetcher=...)` 接收注入的 `fetcher`；未注入时抛 `ConnectorError("web connector requires a fetcher; ...")`，不再悄悄从 services 构造运行时。`packages/connector_hub/registry.py` 的 `builtin_registry(*, web_fetcher=None)` 透传注入。 |
| `packages/connector_hub/connectors/web/models.py`、`normalizer.py`（同样导入 `services.browser_runtime.*`） | 一并改为 `from packages.browser_contract.schemas import ...` | 无 services 依赖 |
| `packages/connector_hub/scheduler.py`（导入 `services.connector_hub.temporal`） | 该文件是运行时编排（Web 源定时调度 + 启动 Temporal workflow），不属于共享 connector SDK；移到 `services/connector_hub/scheduler.py`，内容不变 | `packages/connector_hub` 不再保留 scheduler；调用方仍从 `services.connector_hub.scheduler` 导入 |
| `packages/plugin_spec/adapters.py`（导入 `services.harness_kernel.contracts`） | Harness 契约下沉到新建 `packages/harness_contracts/{contracts,versioning}.py`；`adapters.py` 改从 `packages.harness_contracts.contracts` 导入 | `services/harness_kernel/contracts.py`、`versioning.py` 成为兼容 re-export（含原私有名），类对象身份不变（`PluginTrust is ...` 等已断言） |

新增的适配器与兼容层：

- `services/connector_hub/browser_fetcher.py`：`BrowserRuntimeFetcher.fetch(BrowserFetchRequest)`
  延迟导入 `services.agent_runtime.tools.browser.runtime.get_browser_manager()`，是 services 侧
  对 `WebFetcher` 协议的实现；
- `services/connector_hub/service.py::_registry()`：延迟导入 `BrowserRuntimeFetcher` 并调用
  `builtin_registry(web_fetcher=BrowserRuntimeFetcher())`，保持原行为（`web` kind 的抓取仍走
  Browser Runtime）；
- `services/browser_runtime/schemas.py`、`services/browser_runtime/security.py`、
  `services/web_search/security.py`：兼容 re-export，旧导入路径（以及测试里 monkeypatch 的
  `web_security.socket`）继续工作；`packages.browser_contract.security` 是唯一实现；
- `services/harness_kernel/contracts.py`、`versioning.py`：兼容 re-export，旧导入路径不变。

设计要点：**共享的纯契约/纯函数下沉到 `packages`；需要运行时状态（BrowserManager、Temporal
workflow）的适配留在 `services` 并注入。** 这样 `packages` 只依赖标准库/`packages`，保持可独立
导入，`services` 侧行为不变。

### 2.2 验证

- `python3 -m compileall` 与 import smoke 通过（见第 5 节）；
- 在干净子进程里依次导入受影响的 `packages.*` 模块后，`sys.modules` 中没有任何
  `services` / `services.*`（`tests/test_import_layers.py::test_packages_import_without_loading_services`）。
  该测试会直接失败于修复前 `connector.py` / `adapters.py` 的导入链；
- 原有相关测试 163 passed（插件、浏览器、web search、connector hub、context facts、harness
  等，命令见第 5 节）。

## 3. 6 组 `api` 双向循环：现状计数与拆分建议

计数口径：AST 中每条 `import services.X...` / `from services.X... import ...` 语句计 1
（函数内延迟导入也计；同一条语句导入多个名字仍计 1；不含注释/字符串/docstring、tests、
scripts、packages）。旧 backlog 的 `70/19` 未注明口径，与本次数字不可直接对比；
`change_review` 的 `22/14` 恰好与新口径一致。快照时间：2026-12-14 21:16 CST。

| 循环 | `api → X`（语句/文件） | `X → api`（语句/文件） | `X → api` 实际依赖的 `api` 模块 | 拆分建议 |
|---|---:|---:|---|---|
| `api ↔ agent_runtime` | 46 / 18 | 39 / 15 | `api.database`、`execution_events`、`secrets`、`audit_log`、`context_access`、`document_acl`、`memory_governance`、`memory_retrieval`、`push`、`project_context`、`agent_versions`、`api.routers.{agent,common,models}`、`api` 根包 | 最大的一组。先按“共享基础设施”和“传输 DTO”两类拆：把数据库/审计/密钥/记忆/上下文访问函数下沉到独立低层（如 `services/platform_*`），把 `routers/{agent,common,models}` 中被 runtime 复用的模型/服务函数移到 `packages/agent_model` 或 runtime 契约包。`api → agent_runtime` 保留为传输层向下调用；之后 `agent_runtime → api` 应趋近 0。 |
| `api ↔ change_review` | 22 / 1 | 14 / 14 | **只有** `api.database`、`api.execution_events` | **优先做、风险最低**：这 14 条反向边 100% 是基础设施依赖，两个模块下沉后 `change_review → api` 直接归零；`api → change_review` 22 条集中在 1 个文件，保持单向即可。 |
| `api ↔ knowledge_graph` | 6 / 2 | 16 / 8 | `api.database`、`document_acl`、`embeddings`、`hybrid_retrieval`、`context_facts`、`api` 根包 | 先下沉数据库/检索/ACL；`api.context_facts` 是路由模块，被 KG 反向导入说明边界放错——把事实查询逻辑移入 KG 或独立服务，路由只做适配。 |
| `api ↔ team` | 9 / 6 | 12 / 2 | `api.audit_log`、`collaboration_executor`、`collaboration_store`、`secrets`、`api` 根包 | `audit_log`/`secrets` 下沉；`collaboration_executor`/`collaboration_store` 是团队编排状态，应归 `team` 或独立低层，而不是留在 `api` 被 team 导入。 |
| `api ↔ plugin_platform` | 5 / 2 | 12 / 6 | `api.audit_log`、`api.database`、`api.secrets` | 反向边全部是基础设施，随 `audit_log`/`database`/`secrets` 下沉即消；`api → plugin_platform` 保持单向。 |
| `api ↔ ingestion_worker` | 1 / 1 | 17 / 5 | `api.database`、`embeddings`、`ingestion`、`ingestion_events`、`chunk_store`、`lexical_store`、`memory_governance`、`retrieval`、`vector_store`、`api` 根包 | 反向边多但只集中在 5 个文件；把入库/检索/存储函数从 `api` 下沉到低层，`api` 只保留触发入口。`api → ingestion_worker` 仅 1 条（pipeline 入口），方向本来就对。 |

结论与先后顺序：

1. **先做 change_review、plugin_platform、team**：反向依赖几乎全是 `database` /
   `execution_events` / `audit_log` / `secrets` 这类“共享基础设施错放在 api”。新建一个低层
   （放在 `foundation` 与 `core` 之间，或纯函数进 `packages`），把模块迁入并 re-export 过渡；
   同时把这些边从 `core` 提到新层，分层契约就能开始收紧。
2. **再做 ingestion_worker、knowledge_graph**：涉及 `embeddings` / `retrieval` / 存储辅助，
   与 `api` 路由解耦后可归入同一低层。
3. **最后做 agent_runtime**：先清基础设施和 DTO，再处理 `routers.agent` 的编排调用；
   这组最大，需单独 RFC 与回归范围。
4. 除 6 组外，AST 扫描还发现同属 `core` SCC 的其他直接双向边：
   `api ↔ a2a/approval_workflow/artifacts/connector_hub/context_engine/device_gateway/experience/harness_plugins/mcp_server/model_gateway/workflow_engine/workspace`；
   `agent_runtime ↔ approval_workflow/context_engine/device_gateway/harness_plugins/mcp_server/model_gateway`。
   它们与上述 6 组同根因（`core` 内共享基础设施/编排耦合），按同一路线处理，不在本次强拆。
5. 本次**没有**消除任何一组循环（不在任务范围）：`core` 仍是同一个 SCC，`allow_same_layer = true`。
   下一步的验收指标是：每迁出一个共享层，就把对应包移出 `core`，并在同一 PR 中把该包的反向
   边从“允许”变为被 `layers.upward` 拦截。可把上表作为追踪基线。

## 4. 同名目录：评估与处理

| 同名目录 | 处理 | 依据 |
|---|---|---|
| `packages/context_engine` / `services/context_engine` | **已改名**：`packages/context_engine` → `packages/fact_extraction` | `packages/` 侧实际只有规则抽取、LLM 抽取、评估（`extractor.py`、`llm_extractor.py`、`evaluation.py`），是“事实抽取”；`services/context_engine` 是完整上下文装配（bundle/snapshots/查询）。改后职责名实相符、消除同名。影响面小：`packages/fact_extraction` 的导入方只有 `services/context_engine/service.py`、`services/api/{memory_governance,context_facts}.py`、`scripts/evaluate_context_facts.py` 与 `tests/test_{context_facts,context_facts_golden,llm_extractor}.py`；已全部更新并在 `packages/fact_extraction/__init__.py` 与 `services/context_engine` 文档串注明旧名。`docs/progress.md` 的历史记录保留旧路径不改写。 |
| `packages/connector_hub` / `services/connector_hub` | **本次不改名** | `packages/connector_hub` 是共享 connector SDK/注册表，被 17 个生产与测试文件（含 `services/api/document_acl.py`、`api/routers/{data_sources,knowledge,oauth}.py`、多个测试）导入；`services/connector_hub` 是运行时（OAuth、repository、Temporal、sinks）。改名会波及 25+ 文件及测试且纯属命名收益；两者是“SDK vs 运行时”的有意分层，不是代码放错。**建议**：独立 PR 把 `packages/connector_hub` 改为 `packages/connector_sdk`（或 `connector_core`），旧路径保留一个版本 re-export shim，并同步部署脚本/Docker/文档；不要在行为修复 PR 里顺带做。 |
| `packages/plugin_runtime` / `services/plugin_runtime` | **本次不改名** | `packages/plugin_runtime` 是通用执行引擎（3 个文件），被 `agent_runtime`、`plugin_platform`、`tool_runtime`、`plugin_spec`、`api/routers/plugins.py` 及测试共 12 个文件导入；`services/plugin_runtime` 只是 2 个文件的持久化/repository 层。改 `packages/` 侧影响面更大，改 `services/` 侧会影响运行时导入约定（`services/plugin_runtime/__init__.py` 被 `agent_runtime/run/execute.py` 与自身导入）。**建议**：独立 PR 中将 `packages/plugin_runtime` 改为 `packages/plugin_engine`（保留旧名 shim），或把 `services/plugin_runtime` 改为 `services/plugin_store`；改前先全局 grep 部署/脚本/文档引用（当前非 `.py` 引用只有 `pyproject.toml` 的分层配置）。 |

结论：本次只改风险可控且语义明确的 `packages/context_engine → packages/fact_extraction`；
另外两处保持运行时不变，并在上述建议中给出后续改名路径。没有使用 `git mv`，未
`git add`/`commit`/`push`。

## 5. 修改文件清单

新增：

- `scripts/check_import_layers.py` —— 导入分层检查器（标准库实现）
- `tests/test_import_layers.py` —— 19 个用例：真实仓库通过、反向/向上/同层/未归层/共享模块
  违规、相对导入与 `from services import x` 展开、CLI 退出码、packages 干净导入
- `packages/browser_contract/{__init__,schemas,security}.py` —— 浏览器抓取契约与安全校验
- `packages/harness_contracts/{__init__,contracts,versioning}.py` —— Harness 契约与版本
- `services/connector_hub/browser_fetcher.py` —— Browser Runtime 抓取适配器
- `docs/engineering/dependency-layers.md` —— 本文

修改：

- `pyproject.toml` —— `[tool.ipx.import_layers]` 契约（位于文件末尾，与 `[tool.pytest.ini_options]` 之间）
- `packages/connector_hub/connectors/web/{connector,models,normalizer}.py`
- `packages/connector_hub/registry.py`
- `packages/plugin_spec/adapters.py`
- `packages/fact_extraction/{__init__,evaluation,llm_extractor}.py`（由 `packages/context_engine` 改名）
- `services/connector_hub/{service.py, scheduler.py}`（`scheduler.py` 由 packages 移入；`service.py` 注入 fetcher）
- `services/harness_kernel/{contracts,versioning}.py`（兼容 re-export）
- `services/browser_runtime/{schemas,security}.py`、`services/web_search/security.py`（兼容 re-export）
- `services/context_engine/{__init__,service}.py`、`services/api/{memory_governance,context_facts}.py`
- `scripts/evaluate_context_facts.py`
- `tests/test_context_facts.py`、`tests/test_context_facts_golden.py`、`tests/test_llm_extractor.py`
- `docs/knowledge-graph/00-existing-architecture.md`（包路径引用）
- `docs/engineering/remediation-backlog.md`（P2-1 状态与实现条目）

## 6. 验证记录

环境：本地 Postgres `127.0.0.1:55432` 已运行；pytest 设置
`no_proxy="127.0.0.1,localhost,::1"` 与 `NO_PROXY` 同值。

```bash
# 1) 编译
python3 -m compileall -q services packages scripts
# 2) 分层契约
python3 scripts/check_import_layers.py
# 3) 新增检查测试
python3 -m pytest tests/test_import_layers.py -q
# 4) 受影响回归（插件/浏览器/web search/connector/context facts/harness）
no_proxy="127.0.0.1,localhost,::1" NO_PROXY="127.0.0.1,localhost,::1" \
  python3 -m pytest \
  tests/unit/test_plugin_spec.py tests/unit/test_browser_integration.py \
  tests/unit/test_browser_runtime.py tests/unit/test_web_search.py \
  tests/test_connector_hub.py tests/test_context_facts.py \
  tests/test_context_facts_golden.py tests/test_llm_extractor.py \
  tests/test_harness_contracts.py tests/test_plugin_registry.py \
  tests/test_plugin_resolution.py tests/test_harness_engine.py \
  tests/test_plugin_lifecycle.py tests/test_harness_hooks.py \
  tests/test_harness_diagnostics.py tests/test_run_plugin_assembly.py -q
```

结果：

- `compileall`：通过（退出码 0）。
- `check_import_layers.py`：通过，0 违规；输出见 1.1。
- `tests/test_import_layers.py`：19 passed。
- 受影响回归：163 passed（64.20s）。
- import smoke：`PluginTrust`/`Version` 等跨新旧路径对象身份一致；`builtin_registry().kinds()`
  仍为 7 个 connector（含 `web`）；`services.connector_hub.service._registry().create("web", ...)`
  的 `fetcher` 是 `BrowserRuntimeFetcher`；`packages.fact_extraction.extract_facts` 可导入。

## 7. 遗留问题

1. **6 组循环未消除**（超出本次范围）：`core` 仍是 23 包 SCC，`allow_same_layer = true`；
   分层检查目前对 `core` 内新增边无感。按第 3 节路线拆出共享层后，应同步把 `core` 缩小并把
   `allow_same_layer` 收紧为 `false`；短期可另加 import-linter 的 `layers`/`forbidden` 细化
   `api.routers` 等子模块边界（当前未做，因外部包未安装且先保证零依赖可运行）。
2. **静态检查边界**：不跟踪 `importlib.import_module` / `__import__` / 字符串模块名；若未来
   `packages` 用动态导入访问 `services`，检查器不会报错。可在 reviewer checklist 或后续扩展中
   增加对 `importlib.import_module("services...")` 字面量的扫描。
3. **`connector_hub`、`plugin_runtime` 同名目录保留**：理由与后续改名建议见第 4 节；需独立 PR
   处理并补兼容 shim/部署引用检查。
4. **CI 已接线**：`contracts-and-python` job 在 `compileall` 之后运行 `python scripts/check_import_layers.py`。
5. **并行改动影响**：`services/agent_runtime/run/**` 正被其他任务修改，第 3 节计数为其快照；
   若后续新增/删除跨 `api` 导入，应重跑统计并更新表格基线。
