# Context Engine Phase 7 · Batch 4.1 · B4.1-03-00 Graph ACL 工程审计

## 结论摘要

**当前 Graph schema 不足以保证一般关系边的逐边、逐跳授权。** `document_entities` 为每个实体/文档对保留来源；`document_relations` 的两个端点本身就是文档；但 `entity_relations` 只存一个可空 `document_id`，且边按租户、源实体、目标实体、谓词唯一，不能完整表达所有支持该边的文档。事实证据可以为事实派生边提供来源候选，但边没有 `fact_id` 关联，不能据此假定所有边均可还原。

实现前需要确认关系证据的权威模型：为边增加独立来源关联，还是明确将可遍历关系限制为有事实证据的投影并在查询时从 `facts/fact_evidence` 推导。来源不明/空来源边应对普通用户 fail closed。此文档只完成审计；未编码、未新增迁移，等待验收后再进入 B4.1-03-01。

## 工作区与审计边界

- 全工作区约有 **304 项**未提交/未跟踪路径。审计涉及文件状态：`services/api/context_facts.py`、`services/api/hybrid_retrieval.py`、`services/api/routers/knowledge.py` 已修改；`services/api/entity_resolution.py`、`services/api/entity_acl.py`、`tests/context_security/` 等为未跟踪；`graph_retrieval.py`、`document_acl.py` 当前无工作区改动。
- 以上修改均视为并行工作区内容。本轮没有改动这些文件；仅新增本审计文档。
- 未执行 Git 清理、重置、切支、提交；未修改迁移、schema、API 或测试代码。

## 1. 图谱数据模型与来源能力

| 表 | 关联/来源 | ACL 含义与缺口 |
|---|---|---|
| `entities` | `tenant_id/id/name/type` | 没有直接来源字段；B4.1-02 的 `entity_acl.py` 可从 `document_entities` 和 `facts/fact_evidence` 找到实体来源。 |
| `document_entities` | 每行关联一个 `tenant_id/document_id/entity_id/weight`；文档 FK 删除级联 | 能表达“此文档提到此实体”的逐文档事实，是共享实体邻居的可授权基础。RLS 只按租户，不执行 Document ACL。 |
| `entity_relations` | `tenant_id/source_entity_id/target_entity_id/relation/document_id?/weight`；`document_id` 可空；唯一键为 `(tenant_id, source, target, relation)` | 只能存一个可空来源文档，无法完整表达多来源边；没有事实 ID/证据关联。冲突写入只增加 weight，现有 `document_id` 不更新。没有来源文档的边仍可存储。 |
| `facts` / `fact_evidence` | 一条事实可有多份证据文档 | 可为事实派生边提供来源候选；但 edge 没有关联 `fact_id`，merge、重复投影或非事实边场景不能可靠地一一反推。 |
| `document_relations` | 每条边有 `source_document_id`、`target_document_id`，两个端点均 FK 到文档并 `ON DELETE CASCADE` | 不需要独立来源文件即可将关系可见性绑定到两个端点；每次读取仍须验证两个文档 ACL。关系 `context` 不带额外来源元数据。 |
| `entity_alias_evidence` | B4.1-02 的 V114，alias 对文档来源 | 有别名证据，但不等于 entity relation 的来源证据，不能用来授权实体关系边。 |

**多来源表达：** `document_entities` 天然逐文档表达同实体提及；`document_relations` 通过边的两个文档端点表达；`entity_relations` 不完整。`extract_and_store()` 会将事实证据写入 `fact_evidence`，首次插入事实时投影实体关系；关系自身仅接收当前 `document_id`，没有存储对应事实 ID，也无独立证据表。实体合并会重指向 facts 和移动 document_entities，但当前 `merge_entities()` 没有显式重建/迁移 `entity_relations` 来源边，需在模型设计时一起确认。

## 2. 完整 API 与检索调用链

### 文档关系图、引用、反向引用

1. `GET /api/documents/{id}/graph` → `document_graph()`。
2. `_require_document_read()` 校验中心文档；普通用户用 `visible_document_ids()`，管理员由数据库 admin 角色检查后绕过文档 ACL，但仍使用 JWT tenant 做所有后续 SQL 的租户条件。
3. 查询 `document_relations` 正向/反向边、当前文档 `document_entities`，再通过共享实体查询邻居文档。
4. 当前没有对邻居文档逐个执行 `visible_document_ids()`；节点列表包含文件名、版本、状态，边列表也保留关联。共享实体节点可以被中心文档本身授权，但隐藏邻居文档及其 `doc → entity` 边没有授权。

`GET /api/documents/{id}/relations` 和 `/backlinks` 也只校验中心文档；查询对端文档的文件名、版本、状态及 relation context，却没有对对端执行 Document ACL。创建关系时会检查两端 ACL，但之后 ACL 可以变更，因此读取时校验仍必需。删除关系时以中心文档为 source 并按 tenant 限制。

### RAG 图扩展

1. `POST /api/knowledge-bases/{kb_id}/query` → `knowledge_answer()` → `KnowledgeRag._retrieve()` → `hybrid_retrieval.retrieve(..., user_id=auth['sub'])`。
2. `_retrieve_hits()` 先执行基于 tenant/knowledge base 的基础检索和 rerank，再调用 `graph_retrieval.expand_hits()`（包括 legacy fallback 路径）。
3. `neighbor_document_ids()` 从 seed 文档的共享实体查询邻居，按共享权重排序并 `LIMIT`；没有 user_id 或可见文档参数。
4. `expand_hits()` 加载所有候选邻居的 chunks，BM25 排序并截取 hit cap；之后 `hybrid_retrieval.retrieve()` 才调用 `filter_visible_hits()`。`KnowledgeRag._retrieve()` 还有一次 ACL 过滤。

最终出口过滤可阻止大部分隐藏文本进入答案，但授权发生在候选扩展和排序之后。隐藏文档可挤占邻居 LIMIT/扩展 hit cap、改变排序和可见候选集合；ACL 尚未在共享实体邻居 SQL 内执行。seed hit 在 expand 阶段也尚未经过最终 ACL 过滤。该过程目前是一跳文档扩展，不存在多跳 document path，但实体关系图另有多跳入口。

### Context Facts 与实体关系

- `context_facts._question_entity_names()` 按用户 Document ACL 收敛实体与别名候选（B4.1-02），之后调用 `entity_resolution.related_entity_names()` 做一跳实体扩展。
- `related_entity_names()` 不接收用户/Graph Access Context，查询 tenant 内 `entity_relations`，一跳路径没有边来源过滤；`hops > 1` 的递归 CTE 每一跳也没有文档/实体 ACL 条件。扩展名称后 `list_facts()` 会再校验 fact 的全部证据文档，但受隐藏边影响的候选仍可改变哪些可见事实被检索。
- `multi_hop_neighbors()` 当前仓库调用点只有测试，尚无直接 HTTP 路由；它仍是可被服务调用的 tenant-scoped helper。递归 CTE 只约束 relation tenant，最终结果再按实体 tenant 过滤；递归中间节点未逐跳验证实体 tenant、用户文档 ACL 或 relation evidence。`hops` 没有函数内上限，只有默认值 2；`limit` 也由调用者传入。
- ingestion 的 `resolve_entity_id()` 是服务端租户内实体消歧，属于可信写入用途；不应把它与用户检索权限混用。Graph 检索应复用现有 `ContextAccess` 身份来源及 B4.1-02 的 Entity ACL/Document ACL，而不是新增一套身份系统。

## 3. 十项审计问题回答

1. **节点是否能追溯来源？** 文档节点自身有 ID；实体通过 `document_entities` 和事实证据可追溯。孤立实体没有来源，普通用户不应因图关系输出它；管理员可在本租户管理完整图。
2. **关系边是否有独立来源？** document relation 的两端是来源边界；entity relation 只有一个可空来源字段，没有独立、完整的证据关系。
3. **多来源关系如何表达？** `document_relations` 各边独立；`entity_relations` 无法完整表达，weight 不是来源证明。`fact_evidence` 可被评估为事实边的来源，但必须建立明确且可验证的 edge↔fact 规则。
4. **document_graph 是否逐邻居 ACL？** 否。中心文档通过；正/反 document relation 邻居、共享实体邻居均未过滤。普通用户可获得对端文件名/版本/状态和边信息。
5. **Graph Retrieval 是否候选期授权？** 否。图邻居扩展在最后 Document ACL filter 前执行；隐藏文档参与候选分组、排序、LIMIT、BM25 选择。
6. **multi-hop 是否每跳 ACL？** 否。`related_entity_names()` 与 `multi_hop_neighbors()` 的递归均无用户身份、可见文档或逐边证据约束。
7. **不可见节点是否影响可观察结果？** 会。共享实体邻居排序/LIMIT、扩展 hit cap、BM25 入选集合会被隐藏数据影响。document_graph 节点/边数量和返回字段可泄漏；缺少统一错误/空结果语义与专门的 timing 测试。
8. **删除与权限撤销是否即时？** 文档删除时 `document_entities`、`document_relations`、带该 `document_id` 的 entity relation、fact evidence 通过 FK 级联；知识删除 API 也做向量/词法清理。单来源删除测试存在，但多来源 edge 不可靠。ACL 修改写入数据库并提交，已观察到没有 Graph ACL 专用缓存；每次查询应重新算 ACL，但当前 relation/graph endpoints 不检查邻居，hybrid graph 扩展也晚于授权。权限撤销因此不会删除数据，但当前图接口未做到立即隐藏所有关系内容。
9. **ingestion 与用户检索边界是否明确？** 实体解析是服务端 ingestion；文档图与 RAG 由用户身份触发。RAG 最终 hits 会过滤，扩展过程不会；事实路径对 facts 有证据 ACL，但 relation expansion 仍 tenant-only。需要把内部 trusted access 与 user access 显式区分。
10. **schema 是否够逐边逐跳授权？** `document_entities` 和文档端点关系够支撑各自来源检查；`entity_relations` 对通用、多来源边不够。建议在进入 B4.1-03-02/04 前确认采用 relation evidence 表/字段，或把边契约收紧为可从事实证据唯一、完整推导；不应将当前单个 `document_id` 当作全部证据。

## 4. 信息泄漏面清单

- 文档邻接 API 未授权对端：label/filename、version、status、relation type/context、节点和边数。
- 图扩展在过滤前执行：隐藏 neighbor 对 score、排序、候选截断、BM25 选择、响应数量与耗时产生影响。
- 多跳关系没有来源约束：受限边/中间实体能参与路径发现；可能扩大问题实体的事实候选集合。
- `document_graph` 的 `LIMIT 30`、中心 entity `LIMIT 40` 在当前查询中按租户或文档读权限执行，不是用户可见邻居集的分页；隐藏数据会改变采样或长度。
- 当前图 API 用统一 `_require_document_read` 处理中心文档（不可见中心 404）；邻居不存在 ACL 分支，未来实现要避免不同错误暴露隐藏邻居是否存在。
- 关系表和实体图表的 RLS 只做 tenant 隔离，不能替代行级 Document ACL。

## 5. 删除、权限撤销与测试基线

- 删除链：`documents` 外键级联 `document_entities`、`document_relations`、`fact_evidence`、V025 `entity_relations.document_id`；应用删除路由另行清理 Qdrant/词法索引。B4.1-02 V114 alias evidence 也按来源文档级联。
- ACL revoke：`replace_document_acl()` 即时提交；未发现 Graph Retrieval ACL 缓存。访问控制需要在每次查询读取当前 ACL，并且在聚合、排序、分页之前应用。
- 已有图测试覆盖：实体抽取、一跳共享实体检索扩展、禁用态、图索引幂等、tenant 多跳污染、文档删除的单 `entity_relations.document_id` 级联。未发现 `/api/documents/{id}/graph`、`/relations`、`/backlinks` 的 API ACL 测试；没有图边多来源、隐藏邻居不占 LIMIT、权限撤销立即隐藏、跨 ACL 多跳攻击或图排序/数量不泄漏测试。
- 只读基线命令：

  ```text
  python -m pytest tests/context_security/test_graph_tenant_isolation.py tests/context_security/test_deletion_consistency.py tests/context_security/test_entity_acl.py tests/test_graph_retrieval.py tests/test_entity_resolution.py tests/test_context_facts.py tests/test_schema_version.py tests/agent_team_observability/ -q
  ```

  实际结果：**71 passed in 27.93s**（串行运行、真实 PostgreSQL 测试 fixture）。本次审计基线未发现测试失败。B4.1-02 上一轮报告另有相关全量回归 **118 passed**。

## 6. 预计文件与 B4.1-03-01 至 B4.1-03-07 顺序

1. **03-01 Graph Authorization Context：**基于已有 `ContextAccess` 构造只读授权投影；tenant 来源可信、管理员由数据库 tenant role 判定、ACL 异常 fail closed。不要把未经验证的 `visible_document_ids` 接受为调用参数。
2. **03-02 Document Graph ACL：**改 `routers/knowledge.py` 的 graph/relations/backlinks；中心与对端文档均授权后再组成 edge/node；SQL 过滤必须在 LIMIT/排序前；管理员全图仍限本租户。
3. **03-03 Graph Retrieval ACL：**改 `graph_retrieval.py` 与 `hybrid_retrieval.py`，将已构造的授权上下文传到 seed 与 neighbor 查询；候选、权重分组、排序和 LIMIT 在授权后执行，不能只依赖末端过滤。
4. **03-04 Multi-hop ACL：**改 `entity_resolution.py` 与 `context_facts.py` 的用户图扩展；递归 CTE 每一跳同时验证端点实体 tenant、边来源证据文档可见，并设定最大 hops/node cap；ingestion resolver 保持服务内部 tenant-only 边界。
5. **03-05 Information Leakage：**对响应节点/边/计数、排序、分页、异常语义做攻击测试；隐藏数据不得影响用户可见的聚合或截断。响应错误保持统一。
6. **03-06 Deletion / ACL Consistency：**验证删除各来源文档、撤销单份来源 ACL、多来源关系证据重算；权限撤销不得删掉其他用户仍有权访问的图信息；检查缓存路径。
7. **03-07 Security Tests & E2E：**新增 document graph / relation API、图检索、entity relation 多跳、信息泄漏、`ipx_app` RLS 和真实 E2E 测试；再跑本报告基线与 schema/API 回归。

预计涉及 `services/api/graph_access.py`（若现有 `ContextAccess` 无法承载授权投影）、`services/api/routers/knowledge.py`、`services/api/graph_retrieval.py`、`services/api/hybrid_retrieval.py`、`services/api/entity_resolution.py`、`services/api/context_facts.py`、`services/api/document_acl.py`（原则上只复用）、安全矩阵测试和 graph ACL 专项测试。

**是否新增迁移：**很可能需要为 `entity_relations` 增加多来源 evidence 表或等价模型；最终决定应在确认关系边来源契约后作出。当前审计未新增迁移。

## 阶段停止条件

B4.1-03-00 只读工程审计已完成。没有实现 Graph ACL，也没有修改业务代码或数据库。等待审阅/验收后再开始 B4.1-03-01。
