# KG-13-00 架构基线与契约冻结（审计）

本文档记录 KG-13 编码前对 Memory、Fact Governance、Knowledge Graph、ACL 与
Context Bundle 的**真实**接口审计结果。所有结论均来自当前仓库代码与迁移，
未做任何推测。

## 1. 现有数据模型（真实 DDL 位置）

| 对象 | 迁移 | 关键字段 | 隔离 |
|---|---|---|---|
| `agent_memories` | `V034` + `V069` + `V095` | `id, tenant_id, user_id, agent_id, conversation_id, run_id, kind, content, content_hash, confidence, source, status, expires_at, valid_from, valid_to, tx_from, tx_to, superseded_by` | RLS FORCE，**按 user_id 归属** |
| `memory_candidates` | `V095` | `kind, content, confidence, extractor, model, dedupe_hash, status(pending/approved/rejected), promoted_memory_id` | RLS FORCE |
| `fact_candidates` | `V095` | `subject, predicate, object, valid_from, valid_to, confidence, source_document_id, source_conversation_id, source_run_id, quote, dedupe_hash, status, promoted_fact_id` | RLS FORCE |
| `fact_conflicts` | `V095` | `fact_a_id, fact_b_id, conflict_key, conflict_type(value), status(open/resolved/ignored), resolution('', keep_a, keep_b, keep_both, retracted)` | RLS FORCE |
| `facts` / `fact_evidence` | 早期迁移 + `V095` | `status(active/superseded/retracted/disputed)`，双时态 `tx_from/tx_to` | RLS FORCE |
| `entities` | `V025` + `V116` | `name, entity_type, status(ACTIVE/MERGED/RETIRED), merged_into_id, properties, ontology_version, version` | RLS FORCE，`UNIQUE(tenant_id,id)` |
| `entity_aliases` | `V025` + `V116` | PK `(tenant_id, alias)`，`entity_id, normalized_alias, status(PROPOSED/APPROVED/REJECTED/RETIRED)` | RLS FORCE |
| `entity_relations` | `V025` + `V116` | `status(ACTIVE/SUPERSEDED/RETRACTED), confidence, valid_from/to, tx_from/to, version`，`UNIQUE(tenant_id,id)` | RLS FORCE |
| `entity_relation_evidence` | `V116` | `relation_id, document_id, source_type, source_id, source_version, chunk_id, extraction_run_id, excerpt, page_start/end, confidence, status(ACTIVE/RETRACTED)` | RLS FORCE |
| `kg_governance_audit` | `V116` | `action, target_type, target_id, actor_id, before_json, after_json, reason` | RLS FORCE |
| `kg_entity_merge_events` / `kg_entity_merge_candidates` | `V117` | `action(MERGE/UNDO)`、`status(PENDING/APPROVED/REJECTED)` | RLS FORCE |
| `outbox_events` | `V004` + `V023` | `aggregate_type, aggregate_id, event_type, payload, occurred_at, published_at, next_attempt_at, dead_lettered_at` | RLS FORCE |

结论：

- 已有**双时态**字段（Memory 与 Relation 都有 `valid_*` 与 `tx_*`）。
- 已有**审批门**（`memory_candidates`、`fact_candidates`）与**冲突状态机**（`fact_conflicts`）。
- 已有**审计表**（`kg_governance_audit`）与**可靠事件**（`outbox_events` + relay）。
- **不存在** Promotion 记录表；**不存在** Memory ↔ Entity 的任何关联。

## 2. Memory 如何产生与审核

| 环节 | 位置 |
|---|---|
| 显式写入 API | `services/api/routers/memory.py`（列表 / 创建） |
| 写入主逻辑 | `services/agent_runtime/memory.py::store_memory`（哈希去重、近重复取代、版本链 `superseded_by`、向量索引） |
| Run 后抽取 | `services/agent_runtime/memory.py::_extract_run_memories_task` + 抽取提示词（同文件 `MEMORY_EXTRACTION_PROMPT`） |
| 异步补偿 | `services/ingestion_worker/memory_jobs.py`（消费 `ipx.memory.extraction.requested.v1`，幂等靠内容哈希 / `dedupe_hash`） |
| 候选审批 | `services/api/memory_governance.py::propose_memory_candidate / decide_memory_candidate` |
| 审批 API | `services/api/routers/memory_governance.py`（`/api/context/candidates/memories`） |

抽取只产出 `user / feedback / project / reference` 四类，**不产出企业实体事实**。

## 3. Graph Entity / Relation / Evidence 如何创建

- 实体与文档提及：`services/api/context_facts.py`（`_entity_id`）与 `services/api/graph_index.py`（`index_document_entities`）。
- 关系与证据：`services/api/entity_resolution.py::link_fact_relations`，写入 `entity_relations` 并 upsert `entity_relation_evidence`。
- 合并与撤销：`services/api/entity_governance.py`（`merge_entities`、`undo_merge`），审计写 `kg_governance_audit`。
- 图谱构建任务：`services/knowledge_graph/builder.py` + `worker.py`（`kg_build_jobs` 幂等键）。

## 4. Graph ACL 判断入口

- `services/api/document_acl.py::visible_document_ids / filter_visible_hits`
- `services/api/entity_acl.py::visible_entity_ids / visible_aliases_by_entity / entity_source_document_ids`
- `services/api/graph_acl.py::filter_visible_nodes / filter_visible_edges / visible_evidence / can_read_entity / can_read_relationship / can_read_evidence`
- 查询层统一入口：`services/api/graph_query.py`（全部 `admin` 参数由调用方决定，Agent 工具恒为 `False`）

## 5. Context Bundle 构建与注入顺序

`services/context_engine/bundle.py::build_context` 按固定段落打包并受 token 预算约束：

```
conventions / experience → preferences(长期记忆) → facts(文档事实) → skills → guidance
```

- 记忆注入：`_memory_items`（`load_memories` + 混合排序，`selection` 记录命中理由）。
- 事实注入：`_fact_items`（已过文档 ACL）。
- 图谱摘要：KG-10 在 RAG 插件侧追加 `community_summary` 到事实段。

结论：**唯一注入通道是 `build_context`**，KG-13 不新增第二套 Bundle。

## 6. 审计结论与约束

1. Memory 与 Graph 之间**没有任何身份或来源关联**，这是 KG-13 要补的核心缺口。
2. Memory 权限是“所有者可见”，Graph 权限是“文档 ACL 派生”，两者**必须独立校验**（C7）。
3. 现有审批门、冲突状态机、审计表、Outbox 全部可复用，**不新建平行设施**。
4. `agent_memories` 与 `entity_relation_evidence` 目前缺少 `UNIQUE(tenant_id, id)`，跨租户安全外键需先补唯一索引（见 `kg-13-data-model.md`）。
## 7. KG-13 固定架构原则（后续阶段必须遵守）

1. **Entity Identity ≠ Fact Identity**：两条 Memory 可以关联同一个 Entity，
   但不代表它们描述同一个事实。
2. **Provenance ≠ Evidence**：Provenance 说明信息来自哪里；Evidence 说明信息如何支持某项事实。
3. **Mapping ≠ Promotion**：映射成功不能自动创建企业知识。
4. **Historical Data ≠ Active Knowledge**：历史事实必须保留，但不一定可以进入当前 Context Bundle。

补充实现约束（已在 KG-13-02 落地，后续沿用）：

- 跨租户隔离使用**复合外键**，不只依赖 Python 校验。
- 新建映射默认 `PENDING`，不存在自动建立的可信关系。
- `MERGED` 实体归一到规范实体，同时保留原始引用。
- Memory → Graph 的读取遵循 C7，映射不得扩大任何一侧权限。

## 8. 迁移基线事故与修复（2026-12-04）

开发库历史中 `124 = a2a server tasks`，而本地曾出现 `V124__plugin_versions` 与
`V125__a2a_server_tasks` 的编号冲突，导致 Flyway 校验和失配、V126 无法落盘。
处理方式（详见 `kg-13-data-model.md` 第 4 节）：以数据库历史为准恢复编号，
核对结构一致后对 124 执行一次 `flyway repair`，随后按序应用 V125～V129。
未修改任何迁移的 SQL 语义；未为了 V126 改动 V124/V125 的内容。

## 9. 迁移版本现状

KG-13-02 使用 **V126**（主目录与 identity-java 目录同步）；当前最大版本由其它工作流持续推进，
`REQUIRED_SCHEMA_VERSION` 必须始终等于迁移目录最大版本。
