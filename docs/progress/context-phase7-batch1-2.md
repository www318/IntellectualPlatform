# IPX Context Engine Phase 7 · Batch 1 & 2

**范围**：Batch 1 Tenant Isolation & HMAC；Batch 2 Qdrant & Graph Security。
**约束**：真实 PostgreSQL、真实 Qdrant（测试隔离集合）、跨租户攻击测试、
Python/Java Flyway 一致性、不修改与本批次无关的业务模块。
**状态**：两批完成，按指令停止，等待下一阶段。

---

## 1. 数据访问清单（Code Audit）

记忆域全部数据访问路径及其租户来源/授权方式（✓=本批已核验或加固）：

| 文件 | 函数 | 表 / 存储 | 租户来源 | 授权与过滤 | 状态 |
| --- | --- | --- | --- | --- | --- |
| `services/api/context_facts.py` | `extract_and_store`、`add_alias` | `facts`、`fact_evidence`、`entities`、`entity_aliases` | 调用方传参（JWT / 签名租户） | SQL 全带 `tenant_id=?` + FORCE RLS | ✓ |
| `services/api/memory_governance.py` | `propose_*`、`decide_*`、`list_*`、`detect/resolve_fact_conflict` | `fact_candidates`、`memory_candidates`、`fact_conflicts`、`facts` | 调用方传参 | SQL 全带 `tenant_id=?` + `require_admin` + RLS | ✓ |
| `services/api/entity_resolution.py` | `resolve_entity_id`、`link_fact_relations`、`multi_hop_neighbors`、`related_entity_names` | `entities`、`entity_aliases`、`entity_relations` | 调用方传参 | SQL 过滤 + RLS；**本批给图遍历的 entities join 补 `e.tenant_id=?`** | ✓ 加固 |
| `services/api/memory_retrieval.py` | `index_memory`、`remove_memory`、`hybrid_rank_memories` | Qdrant `ipx_memories_<dim>` | 调用方传参 | **本批**：`all_point_ids(tenant)`、payload 校验、删除带租户过滤 | ✓ 加固 |
| `services/agent_runtime/memory.py` | `store_memory`、`load_memories`、`propagate_memory_deletion`、`summarize_conversation` | `agent_memories`、`conversation_summaries`、`memory_candidates` | 调用方传参 | SQL 全带 `tenant_id=?` + RLS | ✓ |
| `services/api/vector_store.py` | `QdrantVectorStore` / `MemoryVectorStore` 全部方法 | Qdrant `ipx_chunks_<dim>` / `ipx_memories_<dim>` | **本批起参数强制** | 写入校验 payload 租户；读/删一律叠加租户过滤；id 不能绕过租户 | ✓ 加固 |
| `services/ingestion_worker/reconcile.py` | `expected_points`、`check_drift`、`repair` | `document_chunks`、`documents`、`ingestion_jobs` + 向量全集 | **服务身份**（跨租户维护） | 逐租户 `set_config` 走 RLS；向量侧改用显式 `*_service` 维护通道 | ✓ |
| `services/api/routers/memory_governance.py` | `/internal/context/*` | `outbox_events`、`facts` | **本批起=HMAC 签名租户** | 六元组签名 + nonce 防重放 + 租户绑定 | ✓ 加固 |
| `services/api/routers/memory_governance.py` | `/api/context/*` 治理面 | 候选/冲突/别名表 | JWT（`current_user`） | `require_admin` + RLS | ✓ |
| `services/api/database.py` | `connect`、`get_db`、`set_tenant_context` | 全表 | Bearer / 显式参数 | 短连接无池，每次 connect 重设 `app.tenant_id`，无复用泄漏面 | ✓ |
| `services/device_gateway/protocol.py` | `internal_token`（遗留） | — | 常量 HMAC（可重放） | **本批起 `/internal/context/*` 不再接受**；设备通道自身未动 | ✓ 收口 |

---

## 2. Batch 1 · Tenant Isolation & HMAC

### 2.1 统一访问上下文（新增 `services/api/context_access.py`）

- `ContextAccess` 冻结 dataclass：`tenant_id`（UUID 强校验）、`user_id`、`roles`、
  `allowed_projects`（Project ACL 预留）、`source ∈ {user, service, worker, internal}`。
- `ContextAccess.from_auth(auth)`：租户**只认** `auth["tenant"]`（JWT 解析结果），
  请求体里的 `tenant_id` 一律不作为授权依据。
- `ContextAccess.service(tenant_id, source=...)`：Worker / 内部服务身份。
- `tenant_of()`：过渡期兼容入口。
- internal 端点已接入：`_signed_context` 返回 `ContextAccess.service(signed_tenant,
  source="internal")`，业务执行用 `access.tenant_id`。

### 2.2 PostgreSQL RLS 验证（真实库实测）

对迁移后的真实测试库逐表核查（`pg_class` + `pg_policy`）：

| 表 | RLS | FORCE | 策略 |
| --- | --- | --- | --- |
| `facts` / `fact_evidence` / `fact_candidates` / `memory_candidates` / `fact_conflicts` | ✓ | ✓ | `tenant_id = NULLIF(current_setting('app.tenant_id', true),'')::uuid` |
| `agent_memories` / `conversation_summaries` | ✓ | ✓ | 同上 |
| `entities` / `entity_aliases` / `entity_relations` | ✓ | ✓ | 同上 |
| `outbox_events` | ✓ | ✓ | 同上 |
| `internal_request_nonces` | — | — | 全局防重放基础设施（无租户数据面），与既有 `mcp_request_nonces` 同定位，**故意不加 RLS** |

- **运行时角色**：生产 DSN 用非超级用户 `ipx_app`（compose 明确注释
  "Non-superuser on purpose: the tenant isolation guarantee is RLS"）；测试库的
  `ipx` 是超级用户（旁路 RLS，仅用于布置数据），故 RLS 断言经
  `runtime_connection()`（`SET ROLE ipx_app`）验证——这是仓库既有模式
  （`tests/test_sql_adapter.py` 同款）。
- **连接复用**：`database.connect()` 每次新建短连接、不设连接池，且建连即
  `set_config('app.tenant_id', ..., false)`（session 级），无跨租户复用泄漏面。
- **实测**：`tests/context_security/test_memory_tenant_isolation.py` 以运行时角色
  执行不带 `WHERE tenant_id` 的裸查询，facts/agent_memories/conversation_summaries
  均只见本租户行。

### 2.3 HMAC 加固（新增 `services/api/internal_auth.py`）

- **签名规范**：与 MCP 通道共用既有 `ipx-mcp-context-v1`
  （`services/mcp_server/auth.py`），HMAC-SHA256 绑定
  `version + tenant_id + user_id + agent_id + approval_id + Timestamp + Nonce +
  Method + Path + SHA256(Body)`——Method/Path/Timestamp/Nonce/BodyHash/Tenant
  六元组全覆盖，避免与 MCP 头名（`x-ipx-signature` 等）出现双协议歧义。
- **验证顺序**（不可调整）：① 签名（纯计算）→ ② 时间戳窗口（±300s）→
  ③ nonce 原子认领（`INSERT ... ON CONFLICT DO NOTHING RETURNING`，重放即拒，
  3600s 过期清理）→ ④ 租户授权绑定（body 租户 == 签名租户）→ ⑤ 以签名租户
  设 PG 上下文后执行。实现拆为 `begin_verification`（①②）+ `claim_nonce`（③）+
  `authorize_tenant`（④），端点在两者之间用**签名租户**建连（签名已验真）。
- **secret**：`IPX_INTERNAL_HMAC_SECRET`（缺省回退 `IPX_SECRET_KEY`）。
- **旧通道关闭**：`device_gateway.protocol.internal_token()`（常量 HMAC，可重放）
  不再被 `/internal/context/*` 接受；设备网关自身端点未动（非本批范围）。

### 2.4 API / DB 变更

| 变更 | 内容 |
| --- | --- |
| `POST /internal/context/facts/extract` | 旧 `x-ipx-internal` 常量令牌 → 六元组 HMAC；连接租户=签名租户（原 body 租户） |
| `POST /internal/context/extractions` | 同上 |
| 迁移 `V100__internal_request_nonces.sql` | nonce 防重放登记表（PK=nonce，`seen_at` 索引），Python/Java 双目录逐字一致 |

---

## 3. Batch 2 · Qdrant & Graph Security

### 3.1 向量存储租户硬化（`services/api/vector_store.py`）

| 方法 | 原行为 | 现行为 |
| --- | --- | --- |
| `upsert(tenant, points)` | 不校验 payload | **payload.tenant_id 必须等于写入租户**，否则 `ValueError`（两后端一致） |
| `delete_points(ids)` | 按 id 直删，**可跨租户定向删除**（point id 是确定性 uuid5，可猜测/泄露） | `delete_points(tenant, ids)`：Qdrant 用 `HasIdCondition + tenant_id` 叠加过滤；id 命中他租户点时删不动 |
| `all_point_ids()` | 全集扫描 | `all_point_ids(tenant)` 租户分域 |
| `delete_document` / `search` | 已带租户过滤 | 保持（实测跨租户删除无效） |
| `*_service()`（新增） | — | 显式服务维护通道（漂移对账专用，服务身份），租户代码禁止使用 |

调用点适配：`memory_retrieval.remove_memory` → 租户域内检查；
`ingestion_worker/reconcile`（服务身份 worker）→ `all_point_ids_service` /
`delete_points_service`。

### 3.2 图谱查询租户隔离（`services/api/entity_resolution.py`）

- `multi_hop_neighbors` / `related_entity_names` 的 `entities` join 补
  `e.tenant_id=?`：即使存在引用他租户实体 id 的悬空关系边（RLS 只约束
  `tenant_id` 列，不约束 FK 目标归属），多跳遍历也**不会**输出他租户实体
  （id 与 name 都不泄露）。
- 顺带修复 `related_entity_names(hops>1)` 潜在 bug：seed id 列表参数被
  `database._json_value` 包成 Jsonb 导致 `unnest(?::uuid[])` 报
  `CannotCoerce`；改为逗号串 + `string_to_array` 展开。

---

## 4. 迁移与版本

| 项 | 结果 |
| --- | --- |
| 本批迁移 | `V100__internal_request_nonces.sql`（Python `deployments/postgres/migrations/` + Java `services/identity-java/src/main/resources/db/migration/`，逐字节一致） |
| 与并行会话的编号协调 | 并行会话随后推进 `V101`–`V103` 并维护 `REQUIRED_SCHEMA_VERSION = 103`（≥100），`tests/test_schema_version.py`（最新迁移匹配 + Java 镜像比对）通过 |
| 守卫 | `test_required_schema_version_matches_newest_migration`、`test_java_migration_copies_match_python` ✓ |

---

## 5. 安全测试（`tests/context_security/`，32 用例全绿）

| 文件 | 用例 | 覆盖攻击面 |
| --- | --- | --- |
| `test_memory_tenant_isolation.py` | 3 | 跨租户 facts/summaries/memories 读取（含无 WHERE 裸查询）；跨租户候选决策 |
| `test_qdrant_tenant_filter.py` | 5 | **真实 Qdrant**（`ipx_security_<uuid>` 隔离集合）：跨租户搜索、point id 定向删除、`all_point_ids` 分域、payload 租户伪造写入、跨租户 `delete_document` |
| `test_graph_tenant_isolation.py` | 3 | 同名实体解析隔离、跨租户别名操作、多跳遍历不跨租户（含污染边场景） |
| `test_internal_hmac.py` | 12 | 合法签名放行；Method/Path/Body/签名篡改、缺头、过期时间戳拒绝；旧常量令牌拒绝；签名租户≠body 租户拒绝；签名后改 body 拒绝 |
| `test_nonce_replay.py` | 3 | 原样重发拒绝（replay）；nonce 单次使用；多 nonce 独立 |
| `test_memory_deletion_isolation.py` | 3 | 删除传播只清本租户（向量/候选/记忆行）；他租户 memory_id 清不掉向量；候选拒绝不跨租户 |
| `test_context_access.py` | 3 | `ContextAccess` 来源约束（租户只认令牌上下文、服务身份标记、来源白名单） |

执行命令与真实结果：

```text
python -m pytest tests/context_security/ -q
  → 32 passed（14s，真实 PostgreSQL + 真实 Qdrant @ localhost:6333）

python -m pytest tests/context_security/ tests/test_memory_governance_api.py \
  tests/test_memory_governance.py tests/test_memory_pipeline.py tests/test_memory_retrieval.py \
  tests/test_entity_resolution.py tests/test_reconcile.py tests/test_vector_store.py \
  tests/test_schema_version.py tests/test_llm_extractor.py tests/test_context_facts.py -q
  → 87 passed（记忆域 + 安全 + schema 回归）
```

---

## 6. 全量回归

```text
python -m pytest tests/ -q
  → 1306 collected：1202 passed / 2 skipped / 13 failed / 84 errors
```

失败与错误归属（**无一属于本批次**）：

| 用例 | 归属 |
| --- | --- |
| `test_collaboration_temporal_api` ×6、`test_approval_resume`、`test_device_gateway_db`、`test_learning_loop`、`test_mcp_hub_e2e`、`test_rag_plugin_parity`、`test_skill_engine` | 预存在失败（Phase 2–6 基线12项之列） |
| `test_collaboration_reconcile::test_reconcile_rejects_child_from_another_tenant` | 并行会话 `V099` 新增 FK `fk_agent_runs_agent_tenant` 与该测试旧种子数据冲突（`agent_runs.agent_id` 无对应 `agent_definitions`），跨会话遗留 |
| `tests/test_mcp_http_services.py` ×84 errors | 预存在环境错误（基线同项） |

---

## 7. 遗留问题与备注

1. **`test_collaboration_reconcile` FK 失败**（上表第2行）：需并行会话按
   `agent-team-batch-1` 血缘要求补种子或修测试；与 Context Engine 无关。
2. **同名 `conftest` 遮蔽**：并行会话新增 `tests/agent_runtime/conftest.py`
   后，pytest prepend 模式下 `from conftest import ...` 解析到最后加载的
   同名模块，殃及根 conftest 使用者。本批以新增 `tests/testlib.py`
   （按文件路径加载根 conftest）规避，并把
   `tests/change_review/test_finding_versions.py` 的导入改到 `testlib`。
   建议后续把 `tests/agent_runtime/conftest.py` 的行构造助手移出 conftest
   命名空间（如 `delegation_helpers.py`），根除遮蔽。
3. **`qdrant-client`** 是声明依赖但本地环境缺包，已安装（`>=1.12,<2`）；
   `test_qdrant_tenant_filter.py` 在 Qdrant 不可达时自动 skip，可达时用
   专属隔离集合并回收。
4. **后续批次衔接**：记忆域服务层查询仍以裸 `tenant_id` 字符串为参数，
   全面迁移到 `ContextAccess` 入参、以及 Project ACL（`allowed_projects`）
   过滤属于 Batch 3+ 的治理 API 改造范围。
5. **遗留设备通道**：`device_gateway` 内部端点仍用常量 HMAC（本批仅把
   Context 端点与其脱钩）；如需统一收口建议单开批次。

---

## 8. Batch 3 前置：全量失败归因与 V099 影响确认（2026-12-04）

全量快照：`1306 collected → 1221 passed / 2 skipped / 14 failed / 84 errors`。
14 个失败经逐项单测重放全部稳定复现（非 flaky），逐项归类如下。

### 8.1 失败归类总表

| # | 用例 | 现场（单行） | 归属 | 与 Batch 1/2 关系 |
| --- | --- | --- | --- | --- |
| 1 | `test_approval_resume::test_failed_step_keeps_the_same_shape_on_the_resume_path` | `['uncertain',...] != ['failed',...]` 状态机断言 | 预存在基线（Phase 2–6 既有 12 项） | 无（该文件不导入本批任何模块） |
| 2–7 | `test_collaboration_temporal_api` ×6 | `'_FakeTemporal' object has no attribute 'start_collaboration'` 等，测试替身缺新 API 面 | 预存在基线 | 无 |
| 8 | `test_device_gateway_db::test_a_new_tenant_gets_local_tools...` | 本地工具绑定集合断言 | 预存在基线 | 无 |
| 9 | `test_learning_loop::test_rejected_candidate_does_not_publish` | 候选发布列表非空断言 | 预存在基线 | 无 |
| 10 | `test_mcp_hub_e2e::test_external_mcp_closed_loop` | 「内置 Agent 只读」语义与测试预期不符 | 预存在基线 | 无 |
| 11 | `test_rag_plugin_parity::test_agent_and_knowledge_query_share_the_same_rag_answer` | 回答文本漂移断言 | 预存在基线 | 无 |
| 12 | `test_skill_engine::test_import_is_idempotent_and_export_round_trips` | 技能清单多出 `web-guidance` 条目 | 预存在基线 | 无 |
| 13 | `test_collaboration_reconcile::test_reconcile_rejects_child_from_another_tenant` | `ForeignKeyViolation: fk_agent_runs_agent_tenant` | **并行会话 V099 收紧**（测试种子失效，见 8.2） | 无（不导入本批模块；V099 非本批迁移） |
| 14 | `test_contracts::test_flyway_migrations_are_ordered_and_synced` | `assert 98 == 99`：**V104 版本号重复** | **并行开发编号冲突**（见 8.3） | 无（本批迁移 V100 版本号唯一） |

- 84 errors 全部为 `tests/test_mcp_http_services.py`（12 用例 × 7 语言）：
  `servers` fixture 启动 `examples/mcp/*` 各语言参考服务真实进程，
  本地未构建 `./server`/`server.ts` 等二进制时 `subprocess.Popen` 抛
  `FileNotFoundError` 使整个模块 fixture 报错。**环境/构建依赖问题**，
  基线同项（跳过逻辑在 `language` fixture 里，够不到）。
- 失败数波动（18→13→14）已解释：18 那轮并发于并行会话写入 budget/delegation
  测试期间（瞬态，未复现）；13→14 的增量是 `V104`/`V105` 文件当天落库后
  `test_contracts` 转为确定性失败。
- 归属证明：对全部 13 个失败测试文件检索
  `vector_store|memory_retrieval|entity_resolution|internal_auth|context_access|
  memory_governance|context_facts|ingestion_worker`——**零命中**；失败现场与
  基线记录一致。Batch 1/2 专项（32）+ 记忆域与 schema 回归（55，含守卫）全绿。

### 8.2 V099 外键在最新迁移（V100–V105）下的实际影响（问题 2 确认）

`V099__agent_run_lineage_integrity.sql` 的
`fk_agent_runs_agent_tenant (tenant_id, agent_id) → agent_definitions(tenant_id, id)`
（DEFERRABLE INITIALLY DEFERRED，NULL 免检）在最新库上**生效且未被后续迁移
改动**。影响逐面确认：

| 面 | 结论 |
| --- | --- |
| 运行时插入点 ×4 | 全部先做**租户内** agent 存在性校验再插 `agent_runs`：`routers/delegation._agent_row`（`WHERE id=? AND tenant_id=?`）、`routers/agent.py` 建 run 前查 `agent_definitions ... AND tenant_id=?`、`create_child_run` 经 `resolve_agent_version(db, tenant_id, ...)`、`team.py` supervisor 来自本租户 team 配置 → **无功能性回归**，外键是第二道防线 |
| Agent 删除流 | 旧单列 FK `ON DELETE SET NULL` + 复合 FK 延迟到 COMMIT 免检 NULL 的配合保持有效（迁移注释已论证） |
| 测试面 | 仅 1 个失败：`test_reconcile_rejects_child_from_another_tenant` 的种子在 `_seed_uncertain(child_tenant=...)` 里**直接 SQL 插入跨租户 run**（他租户 tenant_id + 本租户 agent_id）——正是 V099 封堵的缺口 #2。DB 现在把测试原本要在 API 层验证的攻击**在写入层就拒绝**了；测试需改为合法构造（目标租户内用其自身 agent 建 run，再把 `collaboration_task_executions.child_run_id` 指向它） |
| 观察项 | `team.py` supervisor agent 若被硬删（SET NULL 只清 `agent_runs`，不清 team 配置），后续建 run 可能撞外键——由 team 工作流负责防御，本批未动 |

结论：**V099 行为正确且必要；唯一的破坏面是 1 个攻击模拟种子已无法写入**。
（2026-12-04 更新：种子已按合法构造重构，`test_collaboration_reconcile` 7/7 过，
处置记录见 `context-phase7-batch3.md` 第 8 节。）

### 8.3 新发现：V104 版本号重复（问题 1 归因中暴露的并行开发冲突）

```text
V104__change_review_conflicts.sql      （change review 工作流）
V104__delegation_outbox_dispatcher.sql （delegation 工作流）
```

- `test_contracts` 的 `len(set(versions)) == len(versions)` 因此失败；
  `test_java_migration_copies_match_python` 仍通过（两个目录都含这对文件）。
- **实际影响**：`test_schema_version` 通过（`REQUIRED_SCHEMA_VERSION = 105`
  与最新 V105 一致）；但真实 Flyway `validate` 会拒绝重复版本，compose 的
  `db-migrate` 容器在该状态下无法 migrate——测试 harness `_apply_migrations`
  按文件名排序都套用、掩盖了这一点。
- **处置建议**：`V104__delegation_outbox_dispatcher.sql` 重编号为 **V106**
  （V105 已被 change review 占用），Python/Java 两目录同步改名；由持有该
  迁移的工作流执行（需与 dev 库 Flyway history 对账后进行）。

### 8.4 安全验收口径

- 专项安全（`tests/context_security/` 32）+ 记忆域 + schema 守卫全绿；
- 全量 14 失败中 **0 项可归因于 Batch 1/2**，2 项并行开发风险已定性并给出
  处置建议（8.2/8.3），12 项预存在基线不动；
- 84 errors 为参考服务未构建的环境问题，与安全无关。
