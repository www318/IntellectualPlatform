# IPX Context Engine Phase 7 · Batch 3

**范围**：P0×3（Context Retrieval Security / Document ACL Integration /
Internal API Authorization）+ P1×3（Cache Isolation / Deletion Consistency /
Security Audit Events）+ P2（Security Regression Suite），全量实现。
**约束**：真实 PostgreSQL、真实 Qdrant、跨租户攻击测试、不动无关业务模块、
与并行会话的迁移编号冲突按既定政策修复。

---

## 1. P0 · Context Retrieval Security（检索路径统一租户过滤）

**契约**（`services/api/context_access.py`）：

- `tenant_of(access | str)`：所有检索入口统一规范化——接受 `ContextAccess`
  或过渡期租户字符串，非 UUID / 空值直接 `ContextAccessError`；
- `ensure_tenant_rows(rows, access)`：出口 fail-closed 校验——结果行若混入
  他租户 `tenant_id` 立即失败（即使某处 SQL 忘写过滤，跨租户行也到不了调用方）。

**接入点**（入口 `tenant_of` + 出口 `ensure_tenant_rows`）：

| 模块 | 函数 |
| --- | --- |
| `services/agent_runtime/memory.py` | `load_memories`（SELECT 增列 `tenant_id`，出口校验） |
| `services/api/context_facts.py` | `list_facts` |
| `services/api/hybrid_retrieval.py` | `retrieve` |
| `services/api/chunk_store.py` | `load_chunks`、`active_documents`（SELECT 增列 `tenant_id`） |
| `services/api/memory_retrieval.py` | `index_memory`、`remove_memory` |

**测试**：`tests/context_security/test_retrieval_acl_unification.py`
（5 用例：规范化/拒绝垃圾租户、fail-closed 混行检测、用户维度隔离、SQL 注入式租户拒绝）。

---

## 2. P0 · Document ACL Integration（记忆/事实/文档权限一致）

事实可见性原则（V030 既有）全面落地为「三面一致」：

| 面 | 行为 | 状态 |
| --- | --- | --- |
| 事实（`list_facts` → `_visible_facts`） | 可见性 = 证据文档 ACL 并集，任一证据不可见整条不返回 | 既有，补回归 |
| 文档检索（`retrieve`） | **内置** `filter_visible_hits`（`user_id` 非空即过滤，fail-closed）；`mcp_server`/`rag_knowledge` 两调用方传入 `user_id` | 本批收口 |
| 文档 API（`_require_document_read`） | 不可见文档 404（不暴露存在性）+ 安全审计 | 补审计 |

调用方忘过滤不再可能泄露：`retrieve(..., user_id=...)` 单入口收口，显式二次过滤保留为纵深防御。

**测试**：同文件 `test_list_facts_respects_evidence_document_acl`（ACL 文档事实对
未授权同租户用户不可见、无 ACL 文档保持租户内可见）、
`test_retrieve_filters_by_document_acl_even_if_caller_forgets`。

---

## 3. P0 · Internal API Authorization（服务/租户/资源三层分离）

验证顺序升级为六步（`services/api/internal_auth.py`）：
签名→时间戳→nonce→**服务身份**→租户授权→设 PG 上下文执行。

- **服务身份白名单**：签名里的 `agent_id` 必须在
  `DEFAULT_SERVICE_ALLOWLIST`（`IPX_INTERNAL_SERVICE_ALLOWLIST` 可覆盖）内，
  未注册服务名 → `403 unknown_service`。共享密钥泄露也不能自称任意服务。
- **身份链保留**：`ContextAccess.service(..., service_name=)` 把签名服务名记入
  `user_id`（`svc:` 前缀），审计可区分「哪个服务在操作」。
- **三层分离矩阵**（测试钉死）：匿名→治理面 401/403；普通用户→治理面 403；
  管理员→200；内部面拒绝无签名与「仅 Bearer」请求；合法服务签名→202。

**测试**：`test_internal_hmac.py::test_unregistered_service_identity_is_rejected`
+ `test_security_regression_matrix.py::test_authz_matrix_...`。

---

## 4. P1 · Cache Isolation（Redis / 进程缓存租户隔离）

盘点结论与边界钉死（`tests/context_security/test_cache_isolation.py`）：

| 缓存 | Key 结构 | 判定 |
| --- | --- | --- |
| 设备在位（`device_gateway/presence.py`） | `ipx:devgw:{tenant}:{device}` | 租户隔离 ✓（行为测试） |
| 限流（`api/ratelimit.py`） | `ipx:rl:{tenant}:{ip}:{window}` | 租户预算独立 ✓（行为测试：耗尽互不影响） |
| 设备能力（`api/capabilities.py`） | dict 按 `tenant_id` 键控 | 租户隔离 ✓（代码审计） |
| Guidance 语料（`guidance/corpus.py`） | `release_id`（全局） | **平台全局内容**（表无 tenant 列，导入后不可变）——目录断言钉死，防止日后把租户数据塞进全局缓存 |
| 嵌入配置缓存（`api/embeddings.py`） | 模型名 | 无租户数据 ✓ |
| 熔断状态（`api/circuit_breaker.py`） | `ipx:circuit:{endpoint}` | 基础设施状态，跨租户共享（设计如此） |

---

## 5. P1 · Deletion Consistency（PostgreSQL / Qdrant / 图谱删除一致）

新增 `context_facts.propagate_document_deletion(db, tenant_id, document_id)`，
接入 `knowledge.delete_document`：

| 清理面 | 处理 |
| --- | --- |
| `fact_evidence` / `document_chunks` / `entity_relations(document_id)` | FK 级联（既有） |
| `fact_candidates.source_document_id`（无 FK） | 来源文档消失 → pending 候选归档为 rejected（本批补齐） |
| 失去全部证据的 `facts` 孤儿行 | 删除（多证据事实保留，本批补齐） |
| Qdrant / 词法索引 | 同步清理；失败不阻断删除但写入审计 `index_cleanup_failed`，由漂移对账兜底 |
| 记忆删除 | Phase 5 `propagate_memory_deletion` 既有（向量+候选），本批回归钉死 |

**测试**：`test_deletion_consistency.py`（文档删除后事实/候选/图谱/向量四面一致、
双证据事实存活、propagate 幂等计数）。

---

## 6. P1 · Security Audit Events（拒绝/跨越/管理操作可追溯）

`services/api/audit_log.py::record_security_event`——落在 `audit_logs`
（`action='security.*'`，`details.outcome ∈ {allowed, denied}`，`details.actor`），
**自提交**（拒绝路径无后续业务提交）+ **降级保证**（actor 非本库用户撞
`(tenant_id, actor_user_id)` FK 时回滚重试为纯 `details.actor` 记录，事件不丢）。

| 钩子 | 触发 |
| --- | --- |
| `common.require_admin` | 非管理员访问管理面 → `security.admin_access_denied` |
| `knowledge._require_document_read` | 受限文档读取尝试 → `security.document_read_denied`（对外仍 404） |
| `memory_governance._signed_context` | 签名已验真后的拒绝（replay/unknown_service/tenant_mismatch）→ `security.internal_*`；纯签名失败不记（防未认证流量日志投毒） |
| 治理操作 | 既有 `audit()` 记 approve/reject/dispute/resolve/alias + 删除一致性计数 |

**测试**：`test_security_audit_events.py`（管理员拒绝、内部重放、文档 ACL 拒绝三类事件落库与 actor 追溯）。

---

## 7. P2 · Security Regression Suite（持续安全回归）

`tests/context_security/` 成为可持续回归套件（49 用例）：

| 文件 | 用例 | 覆盖 |
| --- | --- | --- |
| `test_security_regression_matrix.py` | 3 | ① RLS 配置矩阵（11 张记忆域表 RLS+FORCE+策略）② RLS 行为矩阵（运行时角色裸查询跨租户不可见）③ 鉴权矩阵（匿名/用户/管理员/服务身份分离） |
| `test_memory_tenant_isolation.py` | 3 | 跨租户 facts/summaries/memories、候选决策 |
| `test_qdrant_tenant_filter.py` | 5 | 真实 Qdrant：搜索/定向删除/分域/伪造写入/跨租户删除 |
| `test_graph_tenant_isolation.py` | 3 | 同名实体、别名、多跳污染边 |
| `test_internal_hmac.py` | 13 | 六元组篡改/冒充/白名单/过期/重放签名 |
| `test_nonce_replay.py` | 3 | 防重放 |
| `test_memory_deletion_isolation.py` | 3 | 删除传播隔离 |
| `test_context_access.py` | 3 | ContextAccess 来源约束 |
| `test_retrieval_acl_unification.py` | 5 | P0 检索统一 + ACL 集成 |
| `test_deletion_consistency.py` | 2 | P1 删除一致 |
| `test_security_audit_events.py` | 3 | P1 安全审计 |
| `test_cache_isolation.py` | 3 | P1 缓存隔离 |

CI 入口（`pyproject.toml` 注册 `security` marker）：

```text
python -m pytest tests/context_security/ -q -m security   # 标记子集
python -m pytest tests/context_security/ -q               # 完整安全回归（49 用例）
```

---

## 8. 并行开发冲突处置（本轮 3 起）

| 冲突 | 处置 | 结果 |
| --- | --- | --- |
| `agent_runs` FK 攻击模拟种子（V099） | 测试种子合法化重构：子 run 以目标租户自身 agent 落库，攻击面收敛为 `child_run_id` 跨租户指针（被测校验点不变） | `test_collaboration_reconcile` 7/7 过 |
| V108 撞号（`change_review_context_snapshot` vs `server_browser_tools`） | 后到者重编号 **V109**（Python/Java 双目录），`REQUIRED_SCHEMA_VERSION=109`，change_review 两处硬编码断言同步 | `test_contracts`/`test_schema_version` 全过 |
| 我方 `retrieve(user_id=)` 破坏 rag 测试桩 | 测试桩补 `**kwargs`（`test_rag_plugin_parity`） | 修复 |

另：`test_memory_retrieval` 的假租户 `"t1"` 改为 UUID——检索契约收紧
（`tenant_of` 校验 UUID）的测试侧适配，非行为回归。

---

## 9. 回归结果

**安全专项**：`tests/context_security/` **49 passed**（真实 PostgreSQL + 真实
Qdrant 隔离集合）。

**全量**：`1376 passed / 2 skipped / 13 failed / 84 errors`：

| 归属 | 数量 | 明细 |
| --- | --- | --- |
| 预存在基线（Phase 2–6） | 12 | approval_resume、collaboration_temporal ×6、device_gateway_db、learning_loop、mcp_hub_e2e、rag_plugin_parity（答案文本漂移，失败模式未变）、skill_engine |
| 并行会话新增 flaky | 1 | `agent_team_reliability::test_lease_expiry_allows_reclaim`（单跑通过，全量负载下 lease 时序不稳；非本批模块） |
| 环境 | 84 errors | `test_mcp_http_services` ×7 语言参考服务未构建（基线同项） |

**本批零回归**：全量失败面与 Batch 3 改动模块零交集（逐文件导入检索 + 现场比对）；
记忆域 + 检索 + 文档 ACL + 图 + 契约 + schema 相关测试（117 用例）全绿。

---

## 10. 遗留问题

1. **迁移编号仍靠人协调**：并行工作流继续撞号（V104、V108 两起）。建议各工作流
   启用「提交前查 `ls migrations | tail`」或引入集中式编号登记；Batch 3 未新建
   迁移（安全审计复用 `audit_logs`），下一个需要迁移的批次请重新对表。
2. **`change_review` 的 schema 契约测试硬编码常量**（`== 109`）——每次迁移都断，
   建议改为 `== max(migration versions)` 动态断言（属该工作流自改）。
3. **`audit_logs` 的 user 同步触发器**要求 actor 必须是本库用户；伪造身份的事件
   以 `details.actor` 记录（已在 `record_security_event` 降级兜底）。跨库/服务
   身份如果需要可索引的 actor 列，考虑给触发器加 NULL 容忍。
4. **图谱边的多文档权重累计**与 `document_id` 单列语义（文档删除会带走累计边）
   是既有 schema 限制，删除一致性测试已钉住当前语义；如需精确按证据清理需
   多对多边表（后续治理批次）。
5. **P1 Cache Isolation** 的 Redis 侧行为测试依赖 fake client（环境未配
   `IPX_REDIS_URL`）；有真实 Redis 的集成环境可补 e2e。
