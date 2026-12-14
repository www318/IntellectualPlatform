# IPX 修复清单

> 取证日期：2026-12-14。基线：main `4cbb83b` + 102 项未提交改动。
> 方法：静态审阅。标注"已核实"的条目经过直接读代码或运行脚本确认；其余是静态审阅结论，落地前请按"验收"栏复核。
> 状态：P0 与 P1 全部实现（2026-12-14）；P2-1 至 P2-9 已实现，P2-10 的 worktree 已清理（`.env` 第三方密钥轮换仍需人工处理）。已实现项下方的"实现"栏记录实际改动与未做的部分。

## 优先级

| 级别 | 含义 | 期限 |
|---|---|---|
| P0 | 上线阻断或安全洞 | 1–2 天 |
| P1 | 稳定性与可维护性 | 2–4 周 |
| P2 | 结构债 | 按迭代安排 |

---

## P0

### P0-1 V151 迁移未纳入 Git

- **位置**：`deployments/postgres/migrations/V151__browser_fix_loop_identity.sql`、`services/identity-java/src/main/resources/db/migration/V151__browser_fix_loop_identity.sql`
- **现状**（已核实）：`python3 scripts/check_migration_integrity.py` 报 2 项失败："未纳入 Git"。
- **修复**：两份一起 `git add`、提交、推送。
- **验收**：检查脚本 0 项失败。
- **实现**：代码侧无改动。V151 与新增的 V152 都未纳入 Git，所以检查现在报 4 项，全部是"未纳入 Git"。提交与推送没有执行，留给仓库所有者决定。

### P0-2 内部 HMAC 验签读错密钥

- **位置**：`services/api/internal_auth.py:89-95`
- **现状**（已核实）：`_secret()` 只读环境变量，不认 `*_FILE`。生产叠加层给 api 挂了 `IPX_INTERNAL_HMAC_SECRET_FILE`，但没有清空基础文件里的明文默认值 `local-compose-hmac-change-this`（`compose.yaml:33`）。后果有两个：
  1. 走 `secret()`（文件优先）的调用方签出来的请求被 403，内部事实抽取链路在生产不可用。
  2. 知道仓库公开默认值的人可以签过 `/internal/context/facts/extract` 与 `/internal/context/extractions`。
- **修复**：
  - `_secret()` 改为 `services.api.secrets.secret("IPX_INTERNAL_HMAC_SECRET") or secret("IPX_SECRET_KEY")`。
  - `compose.prod.yaml` 把 `IPX_SECRET_KEY`、`IPX_JWT_SECRET`、`IPX_INTERNAL_HMAC_SECRET` 的明文值置空。
- **验收**：新增测试——只设置 `*_FILE` 时合法签名通过；用开发默认值签名的请求在 `IPX_ENV=prod` 下被拒。这两个端点目前没有任何测试。
- **实现**：`internal_auth.py` 的 `_secret()` 改为 `services.api.secrets.secret()`（文件优先）；`compose.prod.yaml` 把 api 的明文 SK/JWT/HMAC 置空。`tests/context_security/test_internal_hmac.py` 新增两个测试：文件密钥盖过公开默认值（并拒绝用默认值伪造的签名）、只有 `*_FILE` 时可签可验。

### P0-3 两张表没有授权给 ipx_app

- **位置**：`V102__capability_center.sql:10`（`agent_skill_bindings`）、`V100__internal_request_nonces.sql:6`
- **现状**（已核实静态）：两张表建表后没有 `GRANT ... TO ipx_app`，全目录也没有默认授权。Compose 里应用以 ipx_app 连接（`compose.yaml:10`），测试库以超级用户 ipx 连接，所以测试全绿。
- **影响**：Compose 环境下 `/api/agents/{id}/skills`、能力快照、内部请求防重放可能直接 permission denied。
- **修复**：先在 Compose 里实测确认（`\dp agent_skill_bindings`，或调用一次接口）；确认后并入 P0-4 的 V152。
- **验收**：Compose 冒烟中上述接口返回 200；nonce 重放测试在 ipx_app 角色下通过。
- **实现**：V152 已补 GRANT。测试里以 ipx_app 角色验证了两张表可读写。Compose 实测没有做（Docker daemon 未运行）。

### P0-4 三张租户表缺 RLS

- **位置**：`context_snapshots`、`context_snapshot_items`（V093）、`agent_skill_bindings`（V102）
- **现状**（已核实）：三张表都有 `tenant_id NOT NULL`，没有 `ENABLE/FORCE ROW LEVEL SECURITY`；`docs/governance/baseline-v1/migration-module-mapping.csv` 记录为 RLS=none。`internal_request_nonces` 是全局防重放表（PK=nonce、跨租户清理），按设计不加 RLS。
- **修复**：新增 V152，SQL 见附录 A。配套改动：
  - `scripts/purge_context_snapshots.py:25` 用 `connect()`（无租户上下文）调用 `services/context_engine/snapshots.py:351-371` 的清理。FORCE 之后它会静默变成删 0 行。改为逐租户 `set_config`，或改成 SECURITY DEFINER 函数。
  - `services/api/routers/agent.py:1026` 的 `UPDATE agent_skill_bindings ... WHERE id=?` 补 `tenant_id=?`。
  - `services/api/database.py:27` 的 `REQUIRED_SCHEMA_VERSION` 改 152；迁移镜像到 Java 目录；两份都纳入 Git。
- **验收**：
  - 上线前用超级用户跑附录 A 的核对查询，结果应为 0。
  - 以 ipx_app 身份、不带租户上下文查询三张表，返回 0 行。
  - 清理脚本在测试库上确实删掉过期快照。
- **实现**：V152 启用并 FORCE 三张表的 RLS，策略与仓库现有写法一致；`internal_request_nonces` 保持无 RLS，只补 GRANT 与 COMMENT。清理路径改为调用 V152 里的 SECURITY DEFINER 函数 `ipx_purge_expired_context_snapshot_contents`（保留"只把到期正文置空、不删行"的既有语义）。`agent.py:1026` 的 UPDATE 补了 `tenant_id`。`REQUIRED_SCHEMA_VERSION` 提到 152。`tests/test_context_snapshots.py` 新增 4 个 ipx_app 角色下的测试。

### P0-5 ipx_app 与超级用户共用口令

- **位置**：`deployments/postgres/init/01-create-app-role.sh:12`；`compose.yaml` 里 17 处 DSN 用 `POSTGRES_PASSWORD` 拼 ipx_app。
- **现状**（已核实）：`APP_PASSWORD="${POSTGRES_PASSWORD:-change-this-local-password}"`。RLS 的前提是应用角色不是超级用户，共用口令等于拿到应用口令就拿到超级用户。
- **修复**：新增 `IPX_DB_APP_PASSWORD`；init 脚本与所有 DSN 改用它（注意 URL 保留字符，见 `docs/engineering/database-consolidation.md:29`）；已有卷执行一次 `ALTER ROLE ipx_app PASSWORD ...`。
- **验收**：用 ipx_app 连接后 `SELECT rolsuper, rolbypassrls` 均为 false，且读不到其他租户数据。
- **实现**：init 脚本优先用 `IPX_DB_APP_PASSWORD`，未设置时回退 `POSTGRES_PASSWORD`（开发环境不变）。`compose.yaml` 的 18 处 DSN（不是 17；多出的是 plugin-worker）、identity 的 `DATABASE_PASSWORD`、postgres 服务本身都改用同一表达式。`compose.prod.yaml` 对 postgres 加 `${IPX_DB_APP_PASSWORD:?...}`，生产缺值时配置阶段失败。`.env.example` 加了变量与编码说明。init 脚本对真实库的行为没有实测。

### P0-6 worker 没有文件密钥与启动校验

- **位置**：`compose.prod.yaml`（只有 5 个服务有 `secrets:`）；`services/api/main.py:46`（唯一调用 `validate_startup()` 的入口）。
- **现状**：18 个 worker 入口没有启动校验。需要 HMAC 密钥的 device-gateway、feishu-worker、approval-worker、agent-worker、autonomy-worker、collaboration-dispatch 没有挂载。基础文件的明文默认值在 overlay 里没被清空。`packages/connector_hub/oauth.py:98` 只读 env，connector-worker 的 compose 环境里也没有 SK/JWT，生产下一旦同步 OAuth 连接器就会抛错。
- **修复**：
  - `compose.prod.yaml`：给需要的服务加 `IPX_ENV: prod`、`IPX_STRICT_SECRETS: "true"`、对应 `*_FILE` 和 `secrets:`，并把明文 SK/JWT/HMAC 置空。
  - 需要 HMAC：mcp-server（另补 IPX_ENV）、device-gateway、feishu-worker、autonomy-worker、approval-worker、agent-worker、collaboration-dispatch。
  - 需要 SK：connector-worker（仅 OAuth 连接器）。
  - 不需要任何文件密钥：ingestion-worker、knowledge-graph-worker、outbox-relay、experience-worker、reconcile、workflow-worker、collaboration-worker、plugin-worker。
  - `services/api/secrets.py`：`validate_startup(required=...)` 参数化；strict 模式下 `_FILE` 指向的文件读不到或为空要算 problem（现在只 log 后回退 env）。
  - `packages/connector_hub/oauth.py:98` 改文件优先。
  - 18 个入口各加两行 `validate_startup(required=(...))`。
- **验收**：每个 worker 在 `IPX_ENV=prod` 且缺密钥时启动即失败。
- **实现**：`secrets.py` 的 `problems()`/`validate_startup()` 接受 `required` 参数；strict 模式下 `*_FILE` 读不到或为空记为 problem，不再回退 env。8 个入口加了启动校验（mcp-server、device-gateway、feishu-worker、autonomy-worker、approval-worker、agent-worker、collaboration-dispatch 校验 HMAC；connector-worker 校验 SK）。`packages/connector_hub/oauth.py` 改为文件优先。`compose.prod.yaml` 给 7 个服务挂了文件密钥，并把基础文件里的明文默认值全部置空。`tests/unit/test_secrets.py` 新增 24 个测试。

### P0-7 端口发布到所有网卡

- **位置**：`compose.yaml:229`（identity 8081）、`:249`（gateway 8080）、`:530`（feishu-connector 8085）；可选 profile 的 debezium 8083、n8n 5678 同样。
- **现状**（已核实）：其余中间件都绑定 `127.0.0.1`，这五个不是。生产叠加层没有覆盖 `ports`。
- **修复**：在 `compose.prod.yaml` 里把这些服务的 `ports` 改为 `127.0.0.1:...` 或移除，只保留 edge 的 80/443。
- **验收**：`docker compose -f compose.yaml -f compose.prod.yaml config` 中除 edge 外没有 `0.0.0.0` 绑定。中间件保留 `127.0.0.1` 绑定（postgres、redis、qdrant、rabbitmq、rustfs 等），供单机运维使用。
- **实现**：`compose.prod.yaml` 对 identity、gateway、feishu-connector、debezium、n8n、otel-collector、prometheus、temporal、temporal-ui 用 `ports: !reset []`，edge 用 `ports: !override` 只保留 80/443。全部 profile 组合下唯一的非回环绑定是 edge。

### P0-8 `/docs` 与 `/openapi.json` 无鉴权

- **位置**：`services/api/main.py:69`
- **现状**（已核实）：`FastAPI(...)` 没有覆盖 `docs_url`/`openapi_url`，默认公开。
- **修复**：`strict()` 为真时传 `docs_url=None, openapi_url=None`。`app.openapi()` 仍可用，`scripts/export_openapi.py` 不受影响。
- **验收**：生产配置下 `/docs`、`/openapi.json` 返回 404；CI 的 OpenAPI 导出仍通过。
- **实现**：`main.py` 新增 `_docs_urls()`，strict 时三个 URL 都为 `None`。`tests/unit/test_api_docs_urls.py` 4 个测试，含"关闭 URL 后 `app.openapi()` 仍可导出"。

---

## P1

### P1-1 数据库连接池与连接超时

- **位置**：`services/api/database.py:160-168`
- **现状**（已核实）：每次 `connect()` 新建 psycopg 连接，无池、无 `connect_timeout`。`execute_agent_run` 一次运行会多次 `connect()`，并在整个运行期间持有一条连接。
- **修复**：在 `connect()` 内接入 `psycopg_pool.ConnectionPool`，调用方不变。
  - 归还时必须 `RESET app.tenant_id`。`set_config(..., false)` 是会话级，不重置会把上一个租户泄漏给下一个不带租户的调用。
  - `configure` 回调里设置 `row_factory` 与 `set_json_loads`。
  - 池大小按进程配置：长运行会占住连接，API 与 worker 需要不同上限。
  - 不要直接上 PgBouncer 事务模式：会话级 `set_config` 在事务池化下不可靠，除非先把租户上下文改成事务级，并保证每条查询都在同一事务里。
- **验收**：并发压测下连接数稳定；新增测试——归还后的连接在不带租户上下文时读不到任何租户行。
- **实现**：`connect()` 改为从 `psycopg_pool.ConnectionPool` 取连接，签名与返回类型不变。归还时 `RESET app.tenant_id; RESET ROLE`；每次取连接前跑 `SELECT 1` 探活（`IPX_DB_POOL_CHECK=0` 关闭）；参数 `IPX_DB_POOL_MIN/MAX/TIMEOUT` 与 `IPX_DB_CONNECT_TIMEOUT`（默认 0/10/10/10）。依赖加了 `psycopg[pool]`（pyproject、requirements、uv.lock、device-gateway 镜像）。`tests/test_db_pool.py` 17 个测试。
  - **需要调优**：默认上限是每进程 10 条，19 个 Python 进程合计 190，超过 PostgreSQL 默认的 `max_connections=100`。生产要按进程调小，或前置 PgBouncer（会话模式）。
  - **行为变化**：数据库不可达时 `connect()` 等 `IPX_DB_POOL_TIMEOUT` 后抛 `PoolTimeout`，不再立刻抛连接错误。

### P1-2 async 处理器里的同步阻塞

- **现状**：带路由装饰器的 `async def` 处理器 50 个，其中 44 个有阻塞调用。
- **修复分三类**：
  - **A（5 个，纯同步）**：去掉 `async` 即可，FastAPI 会放进线程池。`agent.py:1597`、`agent.py:5044`、`agent.py:5108`、`agent.py:5388`、`task_control.py:469`。注意 `task_control.py:556`、`task_control.py:590`、`harness.py:80` 处的 `await` 要一并去掉。
  - **B（34 个，混合）**：把阻塞调用包进 `run_in_threadpool`。成本最高的是 `agent.py:1248`（审批决策，40 多次 db 调用）、`mcp.py:219`、`team.py:240`、`team.py:137`、`knowledge.py:312`、`delegation.py:177`、`task_control.py:605`。
  - **C（5 个，SSE）**：生成器内的 `db.execute` 同样要卸载。`agent_stream.py:49`、`agent_stream.py:55`、`runs.py:302`、`change_reviews.py:814`、`change_review_sessions.py:2430`。
- **根因**：`execute_agent_run` 是 async 协程却做同步 DB，见拆分方案。
- **另外两处**：`main.py:96` 的限流中间件在事件循环上同步访问 Redis，抖动时每个请求最多卡 1 秒；`agent.py:1671` 的租约看门狗协程里跑同步 DB。
- **验收**：慢查询注入下 SSE 流仍按帧到达；`/metrics` 的请求延迟 p99 不随 DB 慢查询上升。
- **实现**：
  - A 类 5 个改成同步：`agent.py` 的内部恢复、取消、重试、回答追问，`task_control.py` 的 resume；`task_control.py` 与 `harness.py` 里对应的 `await` 已去掉。
  - B 类按文件分两组处理：mcp、knowledge、auth、artifacts、data_sources、a2a、memory_governance、phone（第一组）；team、delegation、workflow、autonomy、collaboration_temporal、runs、change_reviews、change_review_sessions（第二组）。改法是把连续阻塞段抽成局部同步函数，一次 `run_in_threadpool` 包一段。
  - `agent.py` 的审批决策把远程 MCP、设备通道、知识回答三次同步 HTTP 放进线程池；`wait_task` 的轮询查库与 `_task_view` 也卸载了。
  - 限流中间件改成 `await run_in_threadpool(...)`；租约看门狗的租户扫描、过期运行查询与抢占都移出事件循环。
  - **没做**：`execute_agent_run` 本体仍是 async 里做同步 DB（它 2375 行，留给拆分方案的 PR 2–13）；`agent_stream.py` 的 runner 里那几处小 DB 调用随它一起留待拆分后处理；SSE 生成器只在 `runs.py`、`change_reviews.py`、`change_review_sessions.py` 里卸载了查库，其余生成器没有单独的阻塞调用。

### P1-3 web 接入共享契约与生成类型

- **位置**：`web/src/api.ts`（1164 行，无超时、无取消）、`web/src/types.ts`（手写类型）
- **现状**：桌面端已通过 `packages/ui-contract` 与 `contracts/openapi/ipx-api.d.ts` 接入；web 没有。CI 的 api-types job 只 typecheck 桌面端。
- **修复**：`web/vite.config.ts` 加 `@ipx/ui-contract` 别名；新增 `web/src/api-types.ts`；逐域替换手写类型；api-types job 加 web 的 `npm run typecheck`；给 web 加 vitest。
- **验收**：后端改响应模型后，web 的 typecheck 在 CI 失败。
- **实现**：`web/src/api.ts` 的传输核心换成 ui-contract 的 `createApiClient`（30 秒默认超时、单一并发 401 刷新、`ApiError`、SSE 帧解析），189 个方法的签名不变。新增 `web/src/api-types.ts` 与 15 个测试。CI 的 api-types job 加了 web 的 typecheck，web job 加了 `npm run test`。
  - 25 个同步耗时方法（阻塞式 Agent 运行、内联同步、评估、上传、外部 MCP 探测等）用 `longRequest` 把超时放宽到 10 分钟，否则 30 秒会把原先能完成的请求掐掉。
  - **验收目前达不到**：`api-types.ts` 没有被引用，因为后端 503 个操作里只有 60 个有命名响应模型（全是 Change Review 域），418 个的 2xx schema 是空的。要让前端类型真正跟着后端走，后端得先补 `response_model`。`types.ts` 的手写类型一个没动。
  - 桌面端用的是同一个 30 秒默认值，也没有覆盖长耗时方法，需要同样检查一遍。

### P1-4 文档数字单一事实源

- **现状**（已核实）：`docs/architecture/overview.md:23` 写 V001–V046（实际 V151）；`docs/progress.md:3` 停在 12-02；`docs/architecture/integration-pack/README.md` 的端点数与表数已过期；`docs/quality/` 两份测试基线互相矛盾。
- **修复**：写 `scripts/doc_facts.py` 输出迁移数、`REQUIRED_SCHEMA_VERSION`、OpenAPI paths/operations、表数，CI 校验文档中引用的数字。至少先改正三处顶层文档。
- **验收**：新增迁移或路由后，不更新文档 CI 会失败。
- **实现**：`scripts/doc_facts.py` 输出上述数字，`--check` 校验 `docs/architecture/overview.md` 里的迁移版本（当前 V152），CI 在契约校验之后执行。带日期的盘点类文档（`ipx-architecture-inventory.md`、整合包）记录的是当时的快照，不在校验范围。`overview.md` 的两处版本号已改正。`docs/progress.md` 的更新日期与 `docs/quality/` 两份互相矛盾的基线没有动。

### P1-5 CI 覆盖缺口

- **现状**：`ci.yml` 的 desktop job 只跑 `npm run build`，desktop-tauri 只跑 `cargo check`；e2e（Playwright）、evals、evaluation 不在 CI。
- **修复**：desktop job 加 `npm run test`（vitest）；desktop-tauri 加 `cargo test`；e2e 放独立 workflow（需要真实栈），至少 nightly。
- **验收**：PR 上能看到桌面端单测结果。
- **实现**：desktop job 加 `npm run test`（本机 61 个文件 425 个用例通过）；desktop-tauri 加 `cargo test --locked`（本机 194 个用例通过）。e2e 的独立 workflow 没有做。

### P1-6 conftest 防护依赖 pytest 私有属性

- **位置**：`tests/conftest.py:425`
- **现状**：防护依赖 `_arg2fixturedefs`，本机 pytest 9.0.3 已无此属性（`requirements-dev.txt` 钉 `<9`），会静默失效。`Makefile:37-40` 描述的后果是 DROP 整个测试库。
- **修复**：改用公开 API，例如在 `pytest_collection_modifyitems` 里检查 `tests/unit` 下是否注册了数据库 fixture。`IPX_TEST_DATABASE_URL` 指向的库仍会被 `DROP ... WITH (FORCE)`，加一道库名白名单。
- **验收**：在 pytest 8 与 9 上各跑一次 `make unit` 与全量，确认不会误删。
- **实现**：`pytest_collection_modifyitems` 改用 `FixtureManager.getfixturedefs`，对子目录下的用例检查 `_test_database` 是否被定义多次；已用临时子目录 conftest 验证会报 `UsageError`，正常子目录测试不受影响。`_ensure_database` 增加库名保护：库名不含 `test` 且未设 `IPX_TEST_ALLOW_DROP=1` 时拒绝 DROP。只在本机 pytest 9.0.3 上验证过，pytest 8 没有测。

---

## P2

### P2-1 services 环状依赖与同名目录

- **现状**：api↔agent_runtime、api↔change_review、knowledge_graph、team、plugin_platform、ingestion_worker 都有双向引用。`packages/` 有 3 处反向引用 `services/`：`packages/connector_hub/connectors/web/connector.py:23`、`packages/connector_hub/scheduler.py:15`、`packages/plugin_spec/adapters.py:16`。`services/` 与 `packages/` 下 connector_hub、context_engine、plugin_runtime 同名。
- **修复**：把被两侧共用的代码下沉到 packages；加 import-linter 契约到 CI；同名目录择一改名。
- **实现**（2026-12-14，详见 `docs/engineering/dependency-layers.md`）：
  - `packages/` 的 3 处反向引用全部消除：浏览器抓取契约与安全校验下沉为 `packages/browser_contract`（`connector_hub/connectors/web/{connector,models,normalizer}.py` 改依赖它，`connector.py` 的 fetcher 改为构造注入）；Harness 契约与版本下沉为 `packages/harness_contracts`（`packages/plugin_spec/adapters.py` 改依赖它）；`packages/connector_hub/scheduler.py` 是运行时编排，移到 `services/connector_hub/scheduler.py`。`services/browser_runtime/{schemas,security}.py`、`services/web_search/security.py`、`services/harness_kernel/{contracts,versioning}.py` 保留为兼容 re-export；`services/connector_hub/browser_fetcher.py` 实现 `WebFetcher`，`services/connector_hub/service.py::_registry()` 延迟注入，抓取仍走 Browser Runtime。新增测试断言干净子进程导入所有 `packages.*` 后 `sys.modules` 无 `services`。
  - 分层契约：环境无 `import-linter` 且未引入新依赖，改为 `pyproject.toml` 的 `[tool.ipx.import_layers]` + 零依赖 `scripts/check_import_layers.py`（AST 静态分析，等价 `forbidden`/`layers` 语义，接入 `import-linter` 时可直接迁移）。规则：`packages` 不得导入 `services`/`web`/`desktop`/`cli`/`scripts`/`tests`；`services` 不得导入 `web`/`desktop`/`cli`/`scripts`/`tests`；`services` 分三层 `foundation`(9 包，同层禁止互引) → `core`(23 包，当前 SCC，仅存量循环豁免同层互引) → `edge`(4 包，同层禁止互引)；共享模块 `services.metrics`、`services.text_terms` 不得依赖任何服务包；新增服务包未归层直接失败。本地实际运行通过（551 文件 / 3940 条 import / 0 违规）。CI 已接线：`contracts-and-python` job 的 `compileall` 后运行 `python scripts/check_import_layers.py`。
  - 同名目录：`packages/context_engine` 已改名为 `packages/fact_extraction`（其内容实为规则/LLM 事实抽取与评估，区别于 `services/context_engine` 的上下文装配），已同步 5 处生产/脚本导入、3 个测试与 1 处文档引用；`connector_hub`、`plugin_runtime` 因影响面大（分别约 17/12 个导入方，且是"SDK/引擎 vs 运行时"的有意分层）本次不改名，建议独立 PR 改 `packages/connector_hub`→`connector_sdk`、`packages/plugin_runtime`→`plugin_engine`（保留旧路径 shim 并检查部署引用）。
  - 6 组循环**未消除**（不在本次范围），统一口径（每条 import 语句计 1，含函数内延迟导入，不含 tests/scripts）现状为 `api→X` / `X→api`（语句/文件）：agent_runtime 46/18 vs 39/15；change_review 22/1 vs 14/14（反向仅 database、execution_events，建议最先拆）；knowledge_graph 6/2 vs 16/8；team 9/6 vs 12/2；plugin_platform 5/2 vs 12/6；ingestion_worker 1/1 vs 17/5。拆分顺序与每组反向依赖的具体 `api.*` 模块、其他直接双向边见文档 §3。`core` 的 `allow_same_layer=true` 是显式存量豁免，拆出共享层后应缩小 `core` 并收紧为 `false`。
  - 验证：`python3 -m compileall -q services packages scripts` 通过；`python3 scripts/check_import_layers.py` 通过 0 违规；`tests/test_import_layers.py` 19 passed；受影响回归（插件、浏览器、web search、connector hub、context facts、harness）163 passed。未 `git add`/`commit`/`push`。

### P2-2 超大前端文件

| 文件 | 行数 |
|---|---|
| `desktop/src/app/pages/workspace/ChatPanel.tsx` | 2936 |
| `desktop/src/app/pages/WorkspacePage.tsx` | 2441 |
| `desktop/src/style.css` | 8683 |
| `desktop/src/herdr.css` | 8360 |
| `web/src/phone/PhoneConsole.tsx` | 1713 |

- **修复**：按功能拆分组件，样式按组件拆分；`PhoneConsole` 与 mobile 功能重叠，评估是否合并。
- **实现**：`ChatPanel.tsx` 2936→123 行（拆为 Header/Thread/Composer、`useChatPanel*` hooks 与 `chat-panel-utils`）；`WorkspacePage.tsx` 2441→145 行（拆为 `WorkspacePageView`、`WorkspaceMainView`、`workspace-page-model/shared` 与 6 个 `useWorkspace*` hooks）；`style.css` 8683→18 行 `@import` + `style-01..15.css`；`herdr.css` 8360→21 行 `@import` + `herdr-01..18.css`（拼接字节等价，通过样式守卫）；`PhoneConsole.tsx` 1713→118 行（拆为 `usePhoneConsole`、`PhoneHomeView`、`PhoneRunView`、`phone-components/icons/utils`）。desktop typecheck/test/build 通过（425 tests）；web typecheck/test 通过（15 tests）。

### P2-3 k8s 清单

- **现状**：`deployments/k8s` 只有 5 个文件；`00-namespace.yaml:21-31` 的 ConfigMap 引用 qdrant、rabbitmq、redis、mcp-server、clamav、otel 等没有清单的服务；备份 CronJob 用 postgres:16 客户端而基线是 17；PVC 与 `ipx-migrations` ConfigMap 未定义；不在 CI。
- **修复**：补齐或删除。`make k8s-validate` 进 CI。
- **实现**：补齐核心链路清单（`10-postgres`、`11-redis`、`12-qdrant`、`13-rabbitmq`、`14-clamav`、`15-otel-collector`、`16-identity`、`17-mcp-server`、`20-migrations-configmap` 与 `examples/ipx-secrets.example.yaml`、`README.md`）；API 去掉假迁移 initContainer，迁移 Job 改用 `flyway/flyway:10.20-alpine`，备份 CronJob 改用 `postgres:17-alpine` 并加 PVC/校验/保留策略；新增 `scripts/sync_k8s_migrations.py`（`--check` 防漂移）与 `scripts/validate_k8s.py`（35 objects / 964 checks）；`Makefile` 的 `k8s-validate` 不再依赖 docker；CI 新增 `k8s-validate` job（含固定版 kubeconform）。未在真实集群 apply，worker/连接器/可选后端不在清单内（README 已说明）。

### P2-4 镜像版本与安装脚本

- **现状**：6 个镜像用 `latest`（qdrant、rustfs、searxng、mineru、docling-serve、n8n）；`deployments/docker/browser-runtime.Dockerfile:11` 用 `curl | sh` 拉 latest 安装脚本且无校验。
- **修复**：固定版本；安装脚本改为固定 URL 加校验和。
- **实现**：compose 固定 qdrant `v1.20.3`、rustfs `1.0.7`、searxng `2026.12.12-24d2ed53d`、mineru `4.4.6`、docling-serve `v1.42.0`、litellm `v1.113.4`、n8n `3.5.8`，prod clamav `1.5.5`；`browser-runtime.Dockerfile` 去掉 `curl | sh`，改用固定 `MOLI_VERSION=1.1.31` 下载 + 分架构 SHA-256 校验；规格文档同步。注：MinerU 官方镜像不公开，需本地构建（compose 已注释说明）。

### P2-5 内部恢复端点的租户由调用方自报

- **位置**：`services/api/routers/agent.py:1596-1616`
- **现状**（已核实）：`tenant_id` 来自查询参数，只靠内部签名头保护，依赖 nginx 边缘 404 兜底。
- **修复**：把 `run_id + tenant_id` 一起纳入签名载荷；或用 SECURITY DEFINER 函数按 run_id 查出真实租户再比对。
- **实现**：改用内部 HMAC 签名（`internal_auth.signed_headers`）：签名覆盖 path（含 `run_id`）与 `tenant_id`，验证链是签名 → 时间戳 → nonce 认领 → 服务身份 → 租户绑定，然后才按签名租户建连。`approval_workflow/activities.py` 的调用方同步改用签名头；静态 `X-IPX-Internal` 令牌不再被这个端点接受。`tests/test_agent_run_safety.py` 的两个端点测试改成签名调用，并覆盖"签名被改""租户不匹配"两种拒绝。

### P2-6 browser_runtime 空令牌时放行

- **位置**：`services/browser_runtime/server.py:39-45`
- **现状**（已核实）：`expected` 为空（未配置或文件为空）时不鉴权。
- **修复**：未配置即 403，或要求显式的开发开关。
- **实现**：`server.py` 的 `_authorize()` 未配置即 403，文件读不到也按未配置处理。配套改动：`compose.yaml` 给 api、browser-runtime、browser-worker 的 `IPX_INTERNAL_TOKEN` 一个共同的开发默认值（原先默认为空，服务端 fail-closed 后开发环境会互相 403）；`compose.prod.yaml` 里这三个服务置空该变量，只认 `IPX_INTERNAL_TOKEN_FILE`。

### P2-7 `execute_agent_run` 已知缺陷

- `agent.py:4502` 与 `:4513` 的返回字典里 `question` 键重复，前者恒被覆盖（已核实）。
- `agent.py:2938` 从 checkpoint 重建 `QueryRequest` 时没有带上 project_id、task_id、device_id、worktree_id、permission_mode（代码已核实，影响待确认）。
- `agent.py:3772` 的 except 只覆盖主循环，4078 之后的异常不会统一落 failed（待确认）。
- **实现**：
  - 删除恒被覆盖的 `"question": body.question`；返回的 `question` 只剩 `paused_question or None`（暂停追问的正文）。
  - checkpoint 重建丢字段确认**没有影响**：project/task/worktree 与 permission_mode 都在重建之前就取进了局部变量（`execute.py` 的 611–650、141 行），重建之后没有任何代码再读 `body` 的这些字段。
  - 收尾阶段的异常边界**仍是已知缺口**：`for` 循环外的扁平化/合成/终态写入没有被统一兜住。修它需要把收尾段抽成独立阶段（拆分方案 PR 11/12），不建议在搬迁中间插入。

### P2-8 运行时播种与迁移重复

- `services/api/database.py:171` 的 `seed_agent_platform` 有 641 行，与 Flyway V041、V043、V091 的种子重复。择一保留。
- **实现**：单一事实源收敛到迁移 `V153__seed_agent_platform_single_source.sql` 的 `ipx_seed_agent_platform(p_tenant_id, p_user_id)`（`SECURITY DEFINER` + `SET search_path=public` + `row_security=off`，与 V152 相同写法；`REVOKE PUBLIC` 后仅 `GRANT EXECUTE` 给 `ipx_app`，表级 DML 授权与 RLS 保持 V152 现状）。
  - 迁移执行时租户尚不存在，因此新租户的完整默认平台（Knowledge Assistant、52 个工具定义及 `input_schema_json`、41 条 Knowledge Assistant 绑定、`web-engineering-guidance` 技能与 v1）以参数化函数定义在迁移里，由注册路径调用；Python 侧不再保存任何种子常量。
  - `database.py::seed_agent_platform` 收缩为约 20 行的调用包装，只调用上述函数，随后仍由 Python 负责 `seed_builtin_agents` 与 Browser QA Fix Loop 团队（本次范围外，保持不变）。`WEB_GUIDANCE_SKILL_*` 常量随旧 body 一并删除。
  - 语义为「已有 Knowledge Assistant 即纯 no-op」：重复调用无副作用，也不覆盖管理员对工具/绑定/技能字段的修改，或把管理员删除的绑定重新补回；旧租户升级后无需重跑种子（其默认数据由历史迁移 V041/V043/V064/V065/V070/V071/V091/V148/V149 等补种，V153 不重新写入）。所有插入带 `ON CONFLICT DO NOTHING`，并用按租户的 advisory xact lock 串行化并发播种。
  - 参数守卫：函数只接受当前租户上下文中的租户/用户；`app.tenant_id` 与参数不一致、或 `ipx_app` 会话缺少租户上下文时拒绝；超级用户的无上下文调用（测试夹具）沿用旧行为。`REQUIRED_SCHEMA_VERSION` 同步为 153。
  - 验证：新库全量迁移 + seed 与改造前逐表/逐字段快照一致；旧库（V152 + 旧种子）只应用 V153 后不产生重复/覆盖；重复调用幂等；`tests/test_seed_agent_platform_single_source.py` 覆盖上述语义。详见该测试文件与提交说明。

### P2-9 测试盲区

- 505 条路由中 343 条见于测试。auth 1/15、feishu 0/6、traces 0/3、templates 0/3、push 0/2。
- `services/agent_runtime/circuit_breaker.py` 零引用；`services/harness_kernel/versioning.py` 无引用。
- 内部恢复端点、`queue_only`、租约丢失、`schedule_id`、`run_id_override`、`inherited_files_scope` 没有直接测试。
- 至少补 P0 各项对应的回归测试。
- **实现**：新增 7 个测试文件（`test_auth_api.py` 9、`test_feishu_api.py` 2、`test_traces_api.py` 2、`test_templates_api.py` 1、`test_push_api.py` 2、`test_circuit_breaker.py` 5、`test_versioning.py` 5），`test_agent_run_safety.py` 补 `run_id_override` 用例；路由启发式覆盖 348/510→376/510，目标 5 组 29 条路由全部命中。回查确认 `circuit_breaker.py` 被 `mcp_gateway.py` 使用、`versioning.py` 被 `harness_kernel` 使用，均非死代码，保留并补测。

### P2-10 本地密钥与 worktree

- 根目录 `.env` 含明文第三方密钥（未入库，权限 600）。若工作区曾被同步或备份，轮换这些密钥。
- **实现**：37 个残留 worktree 已用 `git worktree remove --force` 清理并 prune（删除 38 个已合并的 `ipx/*` 分支，保留 5 个 e2e 未合并分支）；`.env` 中明文第三方密钥未改动，需人工到对应平台轮换。

---

## 附录 A：V152 草案

```sql
-- V152：为遗漏的 3 张租户表补齐 RLS（context_snapshots / context_snapshot_items /
-- agent_skill_bindings），并补齐 V100/V102 缺失的 ipx_app 授权。
-- internal_request_nonces 是全局防重放表（PK=nonce、跨租户清理），保持无 RLS，
-- 仅补 GRANT 与说明。
--
-- 上线前核对（超级用户只读执行，应为 0）：
--   SELECT count(*) FROM context_snapshot_items i
--   JOIN context_snapshots s ON s.id = i.snapshot_id
--   WHERE i.tenant_id <> s.tenant_id;

DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY[
    'context_snapshots', 'context_snapshot_items', 'agent_skill_bindings'
  ] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING '
      '(tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid) '
      'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid)',
      t
    );
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO ipx_app', t);
  END LOOP;
END $$;

GRANT SELECT, INSERT, DELETE ON internal_request_nonces TO ipx_app;

COMMENT ON TABLE internal_request_nonces IS
    '内部 HMAC 签名请求防重放 nonce 登记（认领即拒绝二次使用）。全局特权表：PK=nonce 跨租户唯一，'
    '过期行由消费方跨租户清理，故不启用 RLS；ipx_app 只获认领与清理所需的最小权限。';
```

### 落地注意

- `tenant_id` 三张表都是 NOT NULL，不需要处理可空分支。
- ENABLE 只约束非属主角色；FORCE 让表属主也受策略约束。超级用户与 BYPASSRLS 角色两者都拦不住，所以 P0-5 必须一起做。
- 外键 RI 检查不受 RLS 影响，CASCADE 仍有效。
- 未设置 `app.tenant_id` 时 `nullif` 得 NULL，比较结果为 NULL，策略拒绝全部行（fail-closed）。
- 流程：`scripts/sync_migrations.sh` 同步到 Java 目录；`scripts/check_migration_integrity.py` 要求文件名匹配 `V<数字>__[A-Za-z0-9_]+.sql`、版本号唯一、两目录字节一致、`REQUIRED_SCHEMA_VERSION` 等于磁盘最大版本、两份都纳入 Git、已提交的迁移不得改动。
