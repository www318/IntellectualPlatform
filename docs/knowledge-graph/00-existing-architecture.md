# KG-00 · 现有架构审计

- 审计日期：2026-12-04
- 代码基线：`8b3d347`（2026-12-03）
- 审计方式：只读代码与迁移文件盘点，未修改业务代码、Schema 或测试
- 对齐文档：`docs/integrations/knowledge-graph.md`、`docs/progress/context-phase7-batch4-1-*.md`、`docs/audits/context-engine-phase7-batch4-1-security-remediation.md`

## 1. 结论摘要

Context Engine 并不是从零开始，但也不是方案假设的「Phase 2–6 已完成、只差前端」状态：

1. **已有**：文档 IR → 分块 → 向量/BM25 索引；规则 + LLM 事实抽取；基于名称/别名的实体消歧；双时态事实（`facts`）；事实证据（`fact_evidence`）；实体/别名 ACL（B4.1-02）；一跳图扩展检索；Outbox → RabbitMQ → ingestion worker 链路。
2. **只有启发式**：`graph_index.py` 的实体是中文 2–4 字窗口 + 拉丁 token，不做类型化实体抽取；`entity_relations` 由事实投影而来，只有 `weight` 和多来源覆盖问题。
3. **完全没有**：Ontology、图谱构建任务与幂等状态、关系级 Evidence、图谱查询 API、Graph ACL（B4.1-03）、Graph Explorer UI、GraphRAG 多跳。
4. **方案与现状的冲突**：前端技术选型（Cytoscape/React Flow/TanStack/shadcn）与桌面端现有自研设计系统不一致；实体表缺少方案要求的 `description/properties/status/ontology_version/merged_into_id`；关系表缺少 `(tenant_id,id)` 复合唯一约束，无法直接挂关系 Evidence 外键。

因此后续任务必须「扩展」而不是「重写」：保留 `facts/fact_evidence` 作为事实与证据真源，把 `entity_relations` 升级为可治理的关系投影，再补 Ontology、构建任务、查询 API、Graph ACL 与 UI。

## 2. 已有能力矩阵

| 12 阶段 | 现状 | 证据 |
|---|---|---|
| KG-00 审计 | 本文档 | — |
| KG-01 统一契约 | 部分：`facts` 双时态 + `fact_evidence`；实体/关系/别名模型过窄 | V030、V025、V031 |
| KG-02 Ontology | 无 | 迁移中无 ontology 表 |
| KG-03 实体治理 | 部分：名称归一、别名、合并、撤销合并；无候选队列与合并历史表 | `services/context_engine/service.py`、`services/api/context_facts.py` |
| KG-04 Evidence & Provenance | 部分：事实证据、别名证据；关系无独立证据表 | V030、V114 |
| KG-05 增量构建 | 部分：Outbox + ingestion worker；无图谱构建任务表与独立 Worker | `services/outbox_relay/relay.py`、`services/ingestion_worker/worker.py` |
| KG-06 Graph ACL & Audit | 部分：实体/别名 ACL 完成；关系/证据 ACL 与图谱审计未开始 | `services/api/entity_acl.py`、B4.1-03 审计文档 |
| KG-07 Graph Query API | 无 `/api/knowledge-graph/*` 路由 | `services/api/routers/` 无对应模块 |
| KG-08 Graph Explorer UI | 占位页「规划中」 | `desktop/src/app/pages/GraphPage.tsx` |
| KG-09 Ontology/Governance UI | 无 | 同上 |
| KG-10 GraphRAG | 部分：一跳图扩展；无多跳、路径、社区摘要 | `services/api/graph_retrieval.py` |
| KG-11 测试与发布 | 部分：实体 ACL / 租户隔离测试；无图谱查询与构建测试 | `tests/context_security/` |

## 3. 数据模型现状

权威迁移在 `deployments/postgres/migrations/`，Java Flyway 镜像在 `services/identity-java/src/main/resources/db/migration/`；`services/api/database.py` 的 `REQUIRED_SCHEMA_VERSION = 114` 是启动闸门。

### 3.1 `entities`（V025）

```sql
id UUID PK, tenant_id UUID, name VARCHAR(200), entity_type VARCHAR(32) DEFAULT 'term', created_at
UNIQUE(tenant_id, name, entity_type), UNIQUE(tenant_id, id)
FORCE ROW LEVEL SECURITY
```

缺口：无 `description`、`properties`、`status`、`ontology_version`、`version`、`merged_into_id`、`updated_at`；名称仍是业务键的一部分，与「ID 稳定、名称不作为主键」的目标冲突（当前是 ID 主键 + 名称唯一约束，可以接受，但缺少实体状态与本体版本）。

### 3.2 `entity_aliases`（V031）

`(tenant_id, alias)` 主键，`entity_id` 外键，无 `normalized_alias`、`language`、`source`、`confidence`、`status`。别名来源由 V114 `entity_alias_evidence(tenant_id, alias, document_id)` 补充，主键防重，RLS + `ipx_app` 授权齐全。

### 3.3 `entity_relations`（V025）

`id/tenant_id/source_entity_id/target_entity_id/relation/document_id/weight/created_at`，唯一约束 `(tenant_id, source_entity_id, target_entity_id, relation)`。写入入口只有 `services/api/entity_resolution.py::link_fact_relations()`：冲突时仅 `weight + 0.1`，保留首个 `document_id`。

缺口：
- 无 `(tenant_id, id)` 唯一约束，无法建立关系 Evidence 的租户复合外键；
- `document_id ON DELETE CASCADE` 意味着文档删除会直接删整条关系，无法表达「多来源关系中只撤销一个来源」；
- 无 `status`、`valid_from/valid_to`、`superseded_at`、`confidence`；
- 关系证据不存在独立表（B4.1-03-01 审计已给出方案，但未实施）。

### 3.4 `facts` / `fact_evidence`（V030）

`facts` 已是 append-only 双时态：`valid_from/valid_to`（现实时间）+ `tx_from/tx_to`（系统时间），`status IN ('active','superseded','retracted')`，`UNIQUE(tenant_id,id)`。`fact_evidence` 主键 `(fact_id, document_id)`，含 `chunk_index/page_start/page_end/quote`，外键到 `documents(tenant_id,id)` 级联。两表均 FORCE RLS。

这是本方案最重要的可复用资产。KG-01 不应新建第二套时态事实表；应把方案中的 `recorded_at/superseded_at` 映射为现有 `tx_from/tx_to`。

### 3.5 Outbox（V023）

`outbox_events` + `ipx_outbox_claim/mark_published/mark_failed`（SECURITY DEFINER、`SKIP LOCKED`、重试与 dead-letter）。事件 envelope 为 `id/type/occurred_at/tenant_id/trace_id/data`，默认路由仅覆盖 `ipx.document.uploaded.v1`、`ipx.document.deleted.v1`、`ipx.memory.extraction.requested.v1`。

### 3.6 迁移版本风险

`docs/progress/context-phase7-batch4-1-03-02-01-data-integrity.md` 记录：只读预检时运行库最新迁移为 V93，源码为 V114；`entity_relations` 当前 0 行。任何涉及关系/证据的迁移前必须先确认运行库已升级到 V114，并同时更新两套迁移目录与 schema gate。

## 4. 代码模块现状

### 4.1 抽取与消歧

| 模块 | 能力 |
|---|---|
| `packages/fact_extraction/extractor.py` | 规则抽取，仅 `RESPONSIBLE_FOR`、`HOLDS_POSITION` 两类谓词；否定句、泛化主体过滤 |
| `packages/fact_extraction/llm_extractor.py` | LLM 开放域三元组抽取、校验、规则/LLM 候选合并 |
| `services/context_engine/service.py::EntityResolver` | NFKC/空白/大小写归一、后缀剥离、别名合并、merge/redirect；自动合并只做可解释形态归一 |
| `services/api/entity_resolution.py` | `normalize_name()`、`resolve_entity_id()`（原名/别名/规范化名）、`link_fact_relations()`、`related_entity_names()`、`multi_hop_neighbors()` |
| `services/api/context_facts.py` | 事实落库、证据写入、冲突覆盖、实体合并 |
| `services/api/memory_governance.py` | 事实候选 propose/list/approve、Episode 摄入、抽取任务入 outbox |

### 4.2 治理 API

- `services/api/routers/context.py`：`/api/context/entities`、别名登记、实体合并。
- `services/api/routers/memory_governance.py`：事实候选、冲突检测/争议/裁决。
- `services/api/entity_acl.py`：`visible_entity_ids()`、`visible_alias_ids()`、`visible_aliases_by_entity()`，来源为 `document_entities` + `facts/fact_evidence`；ACL 异常 fail-closed。
- `services/api/document_acl.py`：把 Connector Hub 的 `acl_json` 转为可见文档集合，是图谱 ACL 的基础。

### 4.3 检索与图扩展

`services/api/hybrid_retrieval.py::retrieve()`：租户/用户 ACL/文档可见性 → 向量 + BM25 → RRF → rerank → 父上下文 → `expand_hits()` 一跳图扩展。

`services/api/graph_index.py`：`IPX_GRAPH_ENABLED`；中文 2–4 字窗口 + 拉丁 token 抽实体，写 `entities/document_entities`。
`services/api/graph_retrieval.py`：`IPX_GRAPH_RETRIEVAL_ENABLED`；共享实体邻居文档，追加片段并标记 `retrieval.graph=true`。

### 4.4 异步链路

`ingestion_worker/worker.py` 消费 `ipx.document.events`，只处理 `ipx.document.uploaded.v1`，用 `document_id:version` 做幂等 claim。`pipeline.py` 完成后调用 `graph_index.index_document_entities()` 与 `context_facts.extract_and_store()`，再置 `documents.status='indexed'`。文档删除事件当前不触发知识重算。

## 5. API 缺口

不存在 `/api/knowledge-graph/*` 路由。方案 PART I 的 16 个端点在 `services/api/routers/` 中均无实现。现有可复用端点仅是实体列表、别名、合并与事实候选治理。

## 6. 桌面端现状与技术栈冲突

- `desktop/src/app/pages/GraphPage.tsx` 是占位页，明确写「规划中/当前不可用」。
- 注册点：`desktop/src/app/dispatch.ts:92`；导航项：`desktop/src/modes.ts:108`（`availability: "planned"`）。
- API 约定：`desktop/src/api.ts` 统一注入 Bearer token、401 刷新与错误处理；`desktop/src/app/api.ts` 负责 token 存储与客户端装配。
- 现有依赖只有 React 19、Vite、xterm、Monaco、marked、qrcode 等；**没有** Cytoscape、React Flow、TanStack Query/Table、shadcn/ui。项目有自研设计系统（`style.css`、`tokens.css`、`enterprise.css`）与页面类名约定。

**决策**：KG-08 只新增 Cytoscape.js 承担图浏览/布局，页面外壳、筛选器、Inspector、表格继续使用现有设计系统与 React 组件；不引入 shadcn/TanStack，避免第二套 UI 规范。React Flow 仅在 KG-09 Ontology 编辑器确有拖拽建模需求时再评估，不作为前置依赖。

## 7. 测试现状

- `tests/context_security/test_entity_acl.py`：真实 PostgreSQL，覆盖可见实体、多来源、受限别名、分页、合并、ACL 异常、租户隔离与 RLS。
- `tests/context_security/test_graph_tenant_isolation.py`：同名实体解析、跨租户别名、多跳遍历不跨租户。
- 已有 `tests/test_context_facts.py`、`tests/test_entity_resolution.py`、`tests/test_memory_governance_api.py`、`tests/test_graph_retrieval.py`。
- 纯内存测试可用 `IPX_UNIT_ONLY=1 python -m pytest tests/unit -q`；Schema 一致性测试为 `tests/test_schema_version.py`（Python/Java 迁移集合一致、gate 等于最新迁移）。
- 缺口：图谱构建幂等、关系 Evidence、图谱查询 API、GraphRAG 多跳与 E2E 均无测试。

## 8. 与方案的关键修正

| 方案表述 | 审计结论 | 修正 |
|---|---|---|
| 新建议 `kg_entities/kg_relationships` 等表 | 已存在 `entities/entity_relations/facts/fact_evidence` | 不新建重复表；缺失字段用增量迁移补齐，表名沿用现有 |
| `recorded_at/superseded_at` | 已有 `tx_from/tx_to` | 契约层映射，不新增同义列 |
| 关系 Evidence 表 `kg_relationship_evidence` | 无；`entity_relations` 缺 `(tenant_id,id)` 唯一约束 | 先加复合唯一约束，再建 `entity_relation_evidence`；不改写 V025 |
| DOC 删除级联删关系 | 会丢失多来源语义 | 关系改为多来源证据支撑；文档删除只删该来源证据，重新计算关系状态 |
| 前端 shadcn/TanStack/Cytoscape/React Flow | 现有自研设计系统，无这些依赖 | 仅 Cytoscape；其余沿用现有组件与请求方式 |
| 「Context Engine Phase 2–6 已完成」 | 实际到 Phase 7 Batch 4.1-02；B4.1-03 未开始 | 以本文档能力矩阵为准，不宣称 Graph ACL 已完成 |
| 新增 Neo4j/AGE | 现有 PostgreSQL 图存储足够起步 | 第一阶段不引入第二套真源；AGE 仅在性能评估后考虑 |

## 9. 需要修改与新增的模块

**修改**

- `services/api/entity_resolution.py`：关系写入改为按关系键 upsert + 逐来源证据；去掉 `weight` 汇总语义。
- `services/api/context_facts.py`：关系投影与事实证据同步；合并时迁移关系证据与权限。
- `services/api/entity_acl.py`：扩展关系与证据可见性判定。
- `services/api/routers/context.py`：实体详情/关系列表读取接入新 ACL。
- `services/ingestion_worker/pipeline.py`：索引完成后投递图谱构建请求（或由 outbox 订阅）。
- `services/outbox_relay/relay.py`：新增图谱事件路由。
- `desktop/src/app/dispatch.ts`、`desktop/src/modes.ts`：图谱页面从 planned 改为可用。

**新增**

- 迁移 V115+：实体扩展字段、Ontology 表、关系 Evidence、构建任务、治理审计；两套目录同步并更新 schema gate。
- `services/api/knowledge_graph/`：查询服务、ACL、子图/路径、Ontology、治理。
- `services/api/routers/knowledge_graph.py`：PART I 路由。
- `services/knowledge_graph_worker/` 或复用 ingestion worker 队列：增量构建与重建。
- `desktop/src/app/knowledge-graph/`：Graph Explorer、Entity Detail、Evidence、Governance、Ontology、Build Jobs、Audit 页面。
- `tests/knowledge_graph/`：模型、构建、治理、ACL、API、GraphRAG 测试。

## 10. 前置条件与风险

1. **运行库版本**：实测 `ipx-postgres-1` 已到 V114；工作区存在未提交的 V115 `human_review` 迁移（属于另一条 B3-08 工作流），本轮已同步到 Java 镜像并把 KG-01 放在 V116。重启 API 前需先用 Flyway 把 V115/V116 应用到运行库，否则 schema gate 会拒绝启动。
2. **迁移双写**：任何新增迁移必须同时写入 `deployments/postgres/migrations` 与 Java Flyway 镜像，并同步 `REQUIRED_SCHEMA_VERSION`，否则 `tests/test_schema_version.py` 失败。
3. **关系数据为空**：`entity_relations` 当前 0 行，可在不迁移历史数据的前提下调整约束；但必须仍走新迁移，不改历史迁移。
4. **别名历史无来源**：V114 之前别名没有证据，普通用户不可见；图谱前端不能把它们当作可信展示。
5. **ACL fail-closed**：图谱查询必须复用 `visible_document_ids` 与 `visible_entity_ids` 的 fail-closed 语义，不能先取全图再前端隐藏。
6. **导出/静态资源**：`services/api/static/assets/*` 是 Web 管理端构建产物，与桌面端无关，不应作为图谱前端实现位置。

## 11. KG-01 进入条件

满足以下条件后进入统一数据契约：

- [x] 确认运行库迁移版本 ≥ 114（实测 V114）；
- [x] 冻结实体/关系/证据/本体/构建任务的字段命名（复用 `tx_from/tx_to`）；
- [x] 确认 `entity_relations` 增加 `(tenant_id, id)` 唯一约束的迁移方案（V116）；
- [x] 确认关系 Evidence 的删除语义：文档删除只清空关系直接来源，关系是否失效由证据集合重算；
- [ ] 确认前端只新增 Cytoscape.js，页面沿用现有设计系统。
