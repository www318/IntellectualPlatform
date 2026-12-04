# Context Engine Phase 7 · Batch 4.1 · B4.1-03-02-01 数据完整性预检

日期：2026-12-04（Asia/Shanghai）
范围：为 Entity Relation Evidence / V115 做只读数据库完整性预检。
执行边界：只查询现有项目 PostgreSQL；所有 SQL 均在 `BEGIN READ ONLY` 事务中执行并 `ROLLBACK`。未启动、停止或修改容器；未写入数据库；未创建 V115。

## 结论

检查到的项目运行数据库为 `ipx`，PostgreSQL `17.12`。运行库 `flyway_schema_history` 最新成功版本为 **V93**，没有失败迁移记录；V114 成功记录为 0。当前工作区已有迁移源码至 V114。因此运行库落后源码 21 个迁移版本，不能把当前 DB 直接当作 V114 基线继续执行 V115。应先单独确认并按既有流程将环境迁移至当前源码版本，再复核版本和数据状态。

运行库 `entity_relations` 表当前 **0 行**。本次数据完整性计数均为 0：跨租户关系端点、缺失起点实体、缺失终点实体、无效来源文档、自环关系、重复逻辑关系、`document_id IS NULL` 关系。由于关系表为空，这些结果代表当前实例无待迁移关系数据；不代表其他环境的数据状况。

## 当前运行库约束与索引

实际读取到：

- `id UUID NOT NULL` 主键；`tenant_id`、两个实体端点均非空；`document_id` 可空；`weight` 非空。
- 约束包括 UUID 主键、tenant 外键、起点/终点单列实体外键（`ON DELETE CASCADE`）、`(tenant_id, document_id)` 文档复合外键（`ON DELETE CASCADE`）、逻辑关系唯一约束和正权重检查。
- `entity_relations` 已启用并强制 RLS；现有 `tenant_isolation` policy 对 `USING` 与 `WITH CHECK` 都按 `app.tenant_id` 限制。
- 现有索引为主键、逻辑关系唯一索引、按 tenant/source 和 tenant/target 的普通索引。缺少 `UNIQUE(tenant_id,id)`；关系端点也未由复合 FK 强制 tenant 一致。
- `entity_relation_evidence` 当前不存在。

这些结构与 V025 的源定义一致。仍须为未来迁移增加关系复合唯一约束，并评估为端点建立租户复合外键；在非空数据环境要先做反例检查并处理索引/约束，再执行约束创建。

## 检查项目与结果

| 检查 | 结果 |
|---|---:|
| `entity_relations` 总行数 | 0 |
| 起点或终点与关系租户不一致 | 0 |
| 起点实体不存在 | 0 |
| 终点实体不存在 | 0 |
| 非空 `document_id` 无法匹配同租户文档 | 0 |
| 自环关系 | 0 |
| 逻辑键重复（tenant/source/target/relation） | 0 |
| 空 `document_id` 的遗留关系 | 0 |
| Flyway 失败迁移记录 | 0 |
| 运行库 V114 成功记录 | 0 |

执行的只读异常查询逻辑为：

```sql
SELECT count(*) FROM entity_relations r
JOIN entities s ON s.id = r.source_entity_id
JOIN entities t ON t.id = r.target_entity_id
WHERE r.tenant_id <> s.tenant_id OR r.tenant_id <> t.tenant_id;

SELECT count(*) FROM entity_relations r
LEFT JOIN entities s ON s.id = r.source_entity_id
WHERE s.id IS NULL;

SELECT count(*) FROM entity_relations r
LEFT JOIN entities t ON t.id = r.target_entity_id
WHERE t.id IS NULL;

SELECT count(*) FROM entity_relations r
LEFT JOIN documents d ON d.id = r.document_id AND d.tenant_id = r.tenant_id
WHERE r.document_id IS NOT NULL AND d.id IS NULL;

SELECT count(*) FROM entity_relations
WHERE source_entity_id = target_entity_id;

SELECT count(*) FROM (
  SELECT tenant_id, source_entity_id, target_entity_id, relation
  FROM entity_relations
  GROUP BY 1, 2, 3, 4
  HAVING count(*) > 1
) duplicates;
```

另只读检查了 `flyway_schema_history` 最高成功版本、失败记录数、V114 成功记录，表列定义、约束定义、索引、RLS 标志与 policy，以及 Evidence 表是否存在。

## 对 V115 的影响

1. 当前实例没有关系行需要回填，因此该实例上的 V115 历史 Evidence 回填量为 0；仍必须保留迁移回填逻辑，因为其他环境可能有数据。
2. 当前实例没有 `document_id IS NULL` 关系，但其他环境可能有；不得为其伪造来源。它们应从普通用户 Evidence 投影中排除，并由明确的管理员兼容策略处理。
3. 旧来源 FK 当前为 `ON DELETE CASCADE`，即使本实例暂时无关系数据，未来迁移仍须消除“删单个来源就级联删整条关系”的行为。
4. 当前运行库为 V93，先前阶段引用的 V114 是源码迁移序列，不是这个运行库已达到的版本。应用 V115 前必须先使数据库完成 V94–V114 迁移，并确认 Flyway 与 schema 门槛一致；本阶段不代为升级。
5. 本次查询使用运行中的项目 Postgres 服务，通过容器内 `psql` 执行只读事务；事务正常回滚。没有读取或输出任何凭据。

## 停止点

B4.1-03-02-01 只读数据预检完成。没有修改业务代码、迁移、数据或容器。按阶段边界，等待验收后再继续；下一步应先解决“运行库 V93 与源码 V114 不一致”的环境基线，再复核当前 schema，随后才进入 V115 设计与迁移。
