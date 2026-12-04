# KG-13 数据模型

原则：**不重写既有表**。KG-13 只新增映射表与必要的唯一索引，其余全部复用。

## 1. 新增对象

### 1.1 `memory_entity_links`（KG-13-02）

Memory 与 Graph Entity 的**映射关系**，不是新的实体表，也不引入第二套企业实体主键。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID PK | 映射记录 |
| `tenant_id` | UUID NOT NULL | 租户（RLS 依据） |
| `memory_id` | UUID NOT NULL | `agent_memories.id` |
| `entity_id` | UUID NOT NULL | `entities.id`（规范实体） |
| `link_type` | VARCHAR(16) | `EXACT / ALIAS / SEMANTIC / CONTEXTUAL / MANUAL` |
| `confidence` | NUMERIC(5,4) | **映射匹配程度**，不代表事实真实性 |
| `status` | VARCHAR(16) | `PENDING / CONFIRMED / REJECTED / SUPERSEDED / REVOKED` |
| `match_basis` | VARCHAR(32) | `name / alias / ontology / semantic / context / manual` |
| `matched_value` | VARCHAR(200) | 命中的名称或别名原文 |
| `evidence_ref` | UUID NULL | `entity_relation_evidence.id`（真实证据表，不新建证据主键） |
| `created_by` | UUID NULL | 创建者 |
| `created_at` / `updated_at` | TIMESTAMPTZ | 审计时间 |
| `superseded_by` | UUID NULL | 替代映射（历史链） |

约束：

- `FOREIGN KEY (tenant_id, memory_id) REFERENCES agent_memories(tenant_id, id) ON DELETE CASCADE`
- `FOREIGN KEY (tenant_id, entity_id) REFERENCES entities(tenant_id, id) ON DELETE CASCADE`
- `FOREIGN KEY (tenant_id, evidence_ref) REFERENCES entity_relation_evidence(tenant_id, id) ON DELETE SET NULL (evidence_ref)`
- 复合外键即**跨租户写入拒绝**的数据库级保证；服务层再校验一次。
- 状态约束用 `CHECK`，历史不可覆盖：撤销/拒绝只改 `status`，不删行。

索引：

```sql
-- 有效映射唯一（PENDING 与 CONFIRMED 都算“有效”，避免重复请求产生多条待确认映射）
CREATE UNIQUE INDEX idx_memory_entity_links_active
    ON memory_entity_links (tenant_id, memory_id, entity_id)
    WHERE status IN ('PENDING', 'CONFIRMED');

CREATE INDEX idx_memory_entity_links_memory ON memory_entity_links (tenant_id, memory_id, status);
CREATE INDEX idx_memory_entity_links_entity ON memory_entity_links (tenant_id, entity_id, status);
CREATE INDEX idx_memory_entity_links_status ON memory_entity_links (tenant_id, status, created_at DESC);
```

RLS：`ENABLE` + `FORCE`，策略与其它表一致（`app.tenant_id`），并 `GRANT SELECT, INSERT, UPDATE, DELETE ... TO ipx_app`。

### 1.2 既有表上的**增量**索引（不改变语义）

```sql
CREATE UNIQUE INDEX uq_agent_memories_tenant_id ON agent_memories (tenant_id, id);
CREATE UNIQUE INDEX uq_relation_evidence_tenant_id ON entity_relation_evidence (tenant_id, id);
```

原因：跨租户安全外键必须引用 `(tenant_id, id)` 唯一键。`entities`、`entity_relations`
已有 `UNIQUE(tenant_id, id)`，无需补充。

## 2. 复用对象（不修改）

| 对象 | KG-13 中的角色 |
|---|---|
| `agent_memories` | 原始记忆，语义与所有权不变 |
| `memory_candidates` | 记忆抽取审批入口 |
| `fact_candidates` | 记忆晋升为企业事实的**唯一**审批门 |
| `fact_conflicts` | 冲突治理（`keep_a / keep_b / keep_both / retracted`） |
| `entities` / `entity_aliases` | 规范实体身份与别名 |
| `entity_relations` / `entity_relation_evidence` | 企业关系与证据 |
| `kg_governance_audit` | 映射与晋升的审计（复用，不新建审计表） |
| `outbox_events` + relay | 可靠事件（复用，不新建 Outbox） |

## 3. 明确不新增

- 不新增实体表、不新增证据表、不新增审计表、不新增 Outbox 表。
- 不在 `agent_memories` 上新增 `source_document_id` 等企业字段。
- 不新增 `graph_memory_bundle` 之类的第二套上下文结构。

## 4. 迁移版本与基线事故

审计时最大版本为 V123。实施期间发生了一次**编号冲突**，已按“数据库历史为准”修复：

| 版本 | 修复前 | 修复后 |
|---|---|---|
| V124 | `plugin_versions`（从未执行） | `a2a_server_tasks`（开发库已应用，结构核对一致） |
| V125 | `a2a_server_tasks`（与已应用的 V124 重复） | `plugin_versions`（现为待执行的新迁移） |
| V126 | `memory_entity_links` | `memory_entity_links`（不变） |

修复依据：开发库 `flyway_schema_history` 中 `124 = a2a server tasks`；数据库中
`a2a_tasks / a2a_task_events / a2a_request_nonces / a2a_published_cards`、
`a2a_organizations.bridge_user_id`、全部索引、RLS 与授权均与该迁移一致；
`plugin_versions` 表与 `plugins.state/runtime_kind` 列在库中不存在，说明它从未执行。
因此把编号恢复到与历史一致，并对 124 执行一次 `flyway repair`（仅更新校验和）。
**没有修改任何迁移的 SQL 语义，也没有为了让 V126 通过而改动 V124/V125 内容。**

约束：编号在**最终落盘前**必须再次核对；`REQUIRED_SCHEMA_VERSION` 必须等于迁移目录最大版本；
主目录与 `services/identity-java/src/main/resources/db/migration/` 必须逐文件一致。

## 5. KG-13-03 新增对象（`memory_provenance`，迁移 `V130__memory_provenance.sql`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID PK | 来源记录 |
| `tenant_id` | UUID NOT NULL | 租户 |
| `memory_id` | UUID NOT NULL | `agent_memories.id` |
| `source_type` | VARCHAR(24) | `MEMORY / CONVERSATION / RUN / DOCUMENT / GRAPH_EVIDENCE` |
| `source_id` | UUID NOT NULL | 来源对象 id（多态，服务层校验归属） |
| `source_version` | INTEGER NULL | 来源版本（文档版本等） |
| `relation_type` | VARCHAR(24) | `EXTRACTED_FROM / SUPPORTED_BY / DERIVED_FROM / REVIEWED_BY` |
| `extraction_method` | VARCHAR(24) | `rules / llm / manual / import` |
| `extraction_run_id` | UUID NULL | 抽取 Run |
| `excerpt` | TEXT | 原始摘录或安全摘要（仅在调用者有权访问来源时返回） |
| `status` | VARCHAR(16) | `ACTIVE / REVOKED / SUPERSEDED` |
| `created_by` / `created_at` / `updated_at` / `superseded_by` | — | 审计与历史链 |

约束：

- `FOREIGN KEY (tenant_id, memory_id) REFERENCES agent_memories(tenant_id, id) ON DELETE CASCADE`
- `source_id` 为多态引用，**不建外键**；服务层按 `source_type` 校验对象存在与租户归属。
- 有效来源唯一：`(tenant_id, memory_id, source_type, source_id) WHERE status='ACTIVE'`
- 来源版本更新不覆盖历史：旧行置 `SUPERSEDED` 并写 `superseded_by`，新行另起。
- RLS `ENABLE + FORCE`；写操作审计复用 `kg_governance_audit`。
