# Context Engine Phase 7 · Batch 4.1 · B4.1-03-01 审计

日期：2026-12-04
范围：Entity Relation Evidence 方案 A 的关系数据、写入/合并/删除及授权投影契约。
结论：本阶段只完成审计；未修改业务代码、测试、数据库迁移或 Schema 版本。

## 1. 当前数据库模型

权威定义位于 `deployments/postgres/migrations/V025__knowledge_graph.sql`，Java Flyway 镜像位于 `services/identity-java/src/main/resources/db/migration/V025__knowledge_graph.sql`。

`entity_relations` **已有稳定 UUID 主键**：`id UUID PRIMARY KEY DEFAULT gen_random_uuid()`。现有逻辑边唯一约束是 `UNIQUE(tenant_id, source_entity_id, target_entity_id, relation)`。表目前还保存 `document_id UUID` 与累加型 `weight`；`(tenant_id, document_id)` 外键引用 `documents(tenant_id,id)`，删除文档时 `ON DELETE CASCADE` 会删除整条关系。

`entities` 已有 `UNIQUE(tenant_id,id)`，可作为租户复合外键目标；但 `entity_relations` **没有** `UNIQUE(tenant_id,id)`。因此方案中的 `FOREIGN KEY(tenant_id, relation_id) REFERENCES entity_relations(tenant_id,id)` 不能直接创建。后续迁移应先为关系表增加该复合唯一约束，再建立 Evidence 外键。关系两端目前分别以单列 FK 引用 `entities(id)`；若要由数据库同时保证关系行的租户与两端实体租户一致，应增加 `(tenant_id, source_entity_id)`、`(tenant_id, target_entity_id)` 复合外键，并引用 `entities(tenant_id,id)`。这需要先检查现存数据并确认约束命名、索引及删除动作，不应改写 V025。

拟新增的 `entity_relation_evidence` 宜使用租户复合外键同时引用关系和文档，并以 `UNIQUE(tenant_id, relation_id, document_id)` 或等价主键防止同一来源重复。建议索引覆盖 `(tenant_id, relation_id)` 和 `(tenant_id, document_id)`；启用并强制 RLS，沿用 `tenant_isolation` 策略并授予 `ipx_app` 所需权限。仓库同时维护 PostgreSQL 迁移和 Java Flyway 镜像；新增迁移必须两边同版本、同语义。当前迁移序列已到 V114（Java 镜像存在 `V114__entity_alias_evidence.sql`），下一号候选为 V115，但本阶段不创建它。

## 2. 关系写入入口

代码检索到的生产关系写入集中在 `services/api/entity_resolution.py::link_fact_relations()`：按 `(tenant, source, target, predicate)` 插入边，冲突时只把 `weight` 加 `0.1`，不更新原 `document_id`。该函数有两个生产调用路径：

1. `services/api/context_facts.py::extract_and_store()`：规则事实抽取成功后写事实证据，并在事实行首次插入时投影边。
2. `services/api/memory_governance.py` 的候选事实批准路径：先写 `fact_evidence`，新事实首次插入时调用同一投影函数。

`entity_relations` 的其余命中是读取（`related_entity_names()`、`multi_hop_neighbors()`）或删除级联描述/测试，没有发现第二处直接 INSERT/UPDATE 写入实现。文档关系 `document_relations` 是 V051 独立模型，由知识库 API 写入，不属于本次实体关系 Evidence 表。

## 3. `extract_and_store()` 的证据语义与缺口

`extract_and_store()` 对每个候选事实执行事实 upsert，再无条件执行 `INSERT INTO fact_evidence ... ON CONFLICT (fact_id, document_id) DO NOTHING`，所以相同事实由另一篇文档再次抽取时，`fact_evidence` 会记录新来源。

但关系投影被 `if inserted:` 包住。已存在事实在第二个文档出现时不会再调用 `link_fact_relations()`；即使调用，现实现的冲突分支也只增加全局权重并保留首个 `document_id`。因此当前关系来源不是事实证据集合的可靠投影：重复来源没有被关系层保存，权重还会成为跨来源/跨 ACL 汇总值。方案 A 应在事实证据成功写入后，按关系键查找或创建 `entity_relations`，并对 `(relation_id, document_id)` 幂等插入 Evidence；不应把同一来源的重复索引计作额外权重。若从事实而非候选独立构建关系，也要明确关系方向、谓词归一化以及空客体/自环策略。

同一文档重建索引前，`extract_and_store()` 会删除只由该文档支持的旧事实；多来源事实保留并追加 Evidence。这种“来源删除只删该来源证据、其余来源继续支撑对象”的语义应在 relation evidence 维护中与事实证据保持一致。当前清理 SQL 删除事实时，关系边只依赖原 `document_id` 的级联，无法表达多来源关系。

## 4. `merge_entities()` 的关系与证据迁移

`services/api/context_facts.py::merge_entities()` 当前会：

- 把 source 引用改为 target（facts 的 subject/object）；
- 合并 `document_entities`；
- 把别名改指 target，并为 source 名称按来源文档写 alias evidence；
- 删除 source entity，执行责任事实协调并提交。

它**没有显式迁移或合并 `entity_relations`**。删除 source 时，V025 的 source/target 实体外键 `ON DELETE CASCADE` 会清除关联边；如果 target 已有相同关系，当前唯一键也没有证据层可供合并。未来加入 Evidence 后，合并事务必须先重映射 source 关联边的端点，再以规范化后的关系唯一键合并碰撞边，将 Evidence 幂等迁移到目标 relation，最后清理 source 边/实体；所有操作应同事务完成。对 source→target 形成自环、重复边、反向边（当前边有向）需要明确策略。不要仅依赖删除实体的级联，否则会丢失仍有效的文档证据。

## 5. 文档删除和多来源生命周期

当前 `entity_relations.document_id` 的复合外键为 `ON DELETE CASCADE`。删除该来源文档会删除整个 relation 行；当前模型没有其他来源字段，无法保留“其余来源仍支持关系”的事实。

方案 A 下应让文档删除级联删除对应的 Evidence 行，而不是 relation 行。文档删除后若 relation 仍有其他 Evidence，关系保留；若最后一条 Evidence 被删除，该关系应从普通用户授权投影中立即不可见，并由事务内清理或可靠对账删除无证据关系。未知来源的历史关系不能伪造 Evidence：需在迁移中单独识别并记录为无证据遗留边，普通用户默认不可见；管理员的兼容查看策略要显式决定，不能把未知来源等同于公开。旧 `document_id` 字段的 FK 若保留，不能继续级联删除整条边；调整约束前需核实 PostgreSQL 最低版本以及 `SET NULL` 列子集对 `tenant_id NOT NULL` 的兼容性。更稳妥的方向是在回填可确认的单个旧来源后停止读取旧字段作为 ACL 依据，再移除旧 FK/字段或将其置空。

`propagate_document_deletion()` 当前说明删除级联会清掉 `entity_relations(document_id)`，本函数主要补齐孤儿 facts 和无 FK 的候选记录；V115 后该说明和清理责任需同步调整。数据库 Evidence 清理由 FK 保证；外部向量/词法索引仍走现有删除流程及漂移对账。

## 6. 授权投影

现有身份与权限复用点：

- `ContextAccess.from_auth()` 从已认证上下文取得 tenant/user/roles；不得接受请求体自报租户或可见文档集合。
- `document_acl.visible_document_ids()` 是普通用户文档 ACL 的唯一判定入口。
- `entity_acl.py` 已提供实体来源文档、实体与别名的可见投影；普通实体按可见来源过滤，ACL 失败时 fail closed。该模块和本轮被审计的一些文件在开始时已是工作区未提交内容，后续修改必须在此基础上增量进行。
- 知识库管理员判断在 `services/api/routers/knowledge.py::_can_manage_documents()` 中通过数据库角色查询；不可只凭请求角色字段提升权限。管理员仍限定在当前 tenant。

目标关系投影应为：普通用户仅看到至少存在一条对其可见 Evidence 的关系；响应中的 Evidence 仅包含该用户可读来源。若展示支持数、权重、排序或分数，只能由可见 Evidence 计算，不能使用全局权重泄漏隐藏来源数量或强弱。关系的起点和终点都须在同一租户且满足实体可见规则；Evidence 的 tenant/document 也须一致。ACL 查询异常时普通用户返回空关系集/拒绝，不得降级成 tenant-only 查询。

管理员可看到当前租户完整关系与来源；仍执行租户过滤、RLS 和复合外键约束，不能跨租户。管理员视图是否包含迁移后无来源的历史关系，需作为显式兼容策略，不可隐式混入普通投影。

多跳遍历必须在每一次递归扩展时验证当前 edge 的可见 Evidence 与端点租户/可见性；隐藏边不得作为通路，即便路径两端节点公开。限制 hops、节点数并做循环去重。当前 `multi_hop_neighbors()` 和 `related_entity_names()` 仅以 tenant 条件遍历 `entity_relations`，未接 Evidence/文档 ACL；需要在后续阶段替换或包在授权查询中，不能先全量遍历再过滤输出。

另外，`document_relations` 的 `/relations`、`/backlinks`、`/graph` 与 `graph_retrieval.neighbor_document_ids()` 是独立的文档图/共享实体检索路径。目前端点对中心文档调用 `_require_document_read()`，但邻接 SQL 本身只加 tenant 条件；`document_graph()` 的实体/邻居查询以及 `graph_retrieval` 的候选查询没有调用 `visible_document_ids()`。该问题不由 entity relation evidence 表自动修复，应在 B4.1-03-03/04 的文档图与检索 ACL 工作中单独处理，并在阶段任务中明确覆盖，避免把“关系证据迁移完成”误认为所有图路径均已安全。

## 7. 约束与实施前置条件

1. 新增关系 Evidence 复合 FK 前，`entity_relations` 需要 `UNIQUE(tenant_id,id)`；两端实体租户一致性最好也由复合 FK 保障。先查错数据，再建约束。
2. Evidence 主键/唯一键应保证同一租户关系同一文档至多一条；所有写入使用幂等 upsert。
3. 迁移回填只把旧 `document_id IS NOT NULL` 的可确认来源迁为 Evidence；旧关系为 NULL 的不补造来源。
4. 需定义权重的语义。推荐把 Evidence 当来源事实，关系权重由当前授权投影即时计算；避免全局 `weight += 0.1` 与权限不一致。若保留缓存权重，必须可从 Evidence 重建且不直接透出全局值。
5. 关系端点重映射、关系碰撞、Evidence 迁移和 source entity 删除需单事务实现，并覆盖重试/并发唯一冲突。
6. Python 与 `services/identity-java/src/main/resources/db/migration/` 的迁移镜像、RLS、GRANT 和 schema 门槛需一起更新；本阶段未更改版本号。

## 8. 基线与工作区保护

本轮开始前发现以下文件已有未提交或未跟踪状态：`services/api/context_facts.py`、`services/api/routers/knowledge.py` 为 modified；`services/api/entity_acl.py`、`services/api/entity_resolution.py` 为 untracked。它们均被视为并行工作区内容，没有回滚或覆盖。

B4.1-03-00 已记录的相邻安全基线命令为：

```text
python -m pytest tests/context_security/test_graph_tenant_isolation.py tests/context_security/test_deletion_consistency.py tests/context_security/test_entity_acl.py tests/test_graph_retrieval.py tests/test_entity_resolution.py tests/test_context_facts.py tests/test_schema_version.py tests/agent_team_observability/ -q
71 passed in 27.93s
```

该结果来自前一阶段，不是本审计阶段重新运行的测试。本轮仅写审计文档，没有运行代码测试，也没有创建 V115。

## 9. 本阶段结论与停止点

方案 A 与现有 UUID relation ID 兼容，不需要给 `entity_relations` 新造主键；需要新增 `UNIQUE(tenant_id,id)` 才能创建租户复合 Evidence 外键。当前写入路径存在“事实 Evidence 多源、关系来源单源且只在首次事实插入投影”的不一致；实体合并不迁移边；来源文档删除会级联删除整条边。后续实施必须围绕 Evidence 的幂等写入、可见投影、合并重映射和只删来源 Evidence 设计。

B4.1-03-01 审计交付到此结束。按任务边界，等待验收后再进入 B4.1-03-02；本轮不创建迁移、不修改 Schema、不进入后续实现阶段。
