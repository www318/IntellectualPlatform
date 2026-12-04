# Context Engine Phase 7 · Batch 4.1 · B4.1-02

## Entity / Alias ACL 安全修复交付

状态：**完成**。本轮只完成 Entity / Alias ACL；Graph ACL（B4.1-03）及 Security Audit Reliability（B4.1-04）未开始。

## 审计结论

`entities` 没有独立来源列，但来源可以从 `document_entities` 和 `facts` / `fact_evidence` 关联中确定。`entity_aliases` 只有租户、alias 字符串和目标 entity，既没有来源文档，也无法从历史数据重建来源。只在实体列表增加 ACL 会继续泄漏受限别名，因此本轮增加了别名证据关系。

## 数据模型与迁移

新增 V114 `entity_alias_evidence(tenant_id, alias, document_id)`，并同步 Java Flyway 镜像。主键阻止重复证据；外键保证 alias 与文档删除时证据级联清理；RLS + FORCE RLS 与 `ipx_app` grant 保持租户隔离。`REQUIRED_SCHEMA_VERSION` 更新为 114。

旧别名没有可靠来源，迁移不伪造 backfill。普通用户无法看到无证据别名；租户管理员仍能治理本租户的既有数据。管理员可通过别名 API 提供 `source_document_id`，为新增或已有别名追加证据。未提供来源的 alias 保持无证据。

## 授权规则

1. 普通用户实体需至少有一份 Document ACL 可见来源；来源包括图谱 `document_entities` 和事实 subject/object 对应的 `fact_evidence`。
2. 普通用户 alias 需至少有一份可见的 `entity_alias_evidence` 文档；无证据、仅由受限文档支持的 alias 不显示，也不能用于实体搜索。
3. 实体搜索、别名搜索、排序与 LIMIT 都在授权实体集合上执行。API 不返回未授权实体总数或聚合属性。
4. 租户管理员可查看本租户实体和无来源旧 alias；所有查询仍带 `tenant_id`。管理员权限不跨租户。
5. ACL 查询异常按 fail-closed 处理，普通用户实体集合为空；别名 ACL 异常时别名集合为空。
6. 合并实体身份时来源证据不合并权限；source name alias 继承 source 实体的来源文档，原 alias evidence 保持与其原文档的关联。
7. 内部 `resolve_entity_id()` 仅供签名/可信 ingestion 路径在租户内消歧；面向用户的问题事实检索会先按用户 ACL 限制候选 entity 与 alias。

## 修改文件

- `services/api/entity_acl.py`：来源采集、entity IDs / alias IDs 授权与 fail-closed 处理。
- `services/api/routers/context.py`：实体列表与搜索使用授权投影；别名创建可声明来源文档。
- `services/api/routers/models.py`、`services/api/routers/memory_governance.py`：别名来源参数及 alias suggestion 接受接口。
- `services/api/context_facts.py`：alias provenance 写入、合并时保留来源、问题检索的 entity/alias 候选 ACL。
- `deployments/postgres/migrations/V114__entity_alias_evidence.sql` 和 `services/identity-java/src/main/resources/db/migration/V114__entity_alias_evidence.sql`：新增证据表、租户 RLS、索引和授权。
- `services/api/database.py`：schema gate 114。
- `tests/context_security/test_entity_acl.py`：真实 PostgreSQL 实体、别名、分页、合并、异常、租户隔离和 RLS 验收。
- `tests/context_security/test_security_regression_matrix.py`：将证据表纳入记忆域 RLS 配置矩阵。
- `docs/progress/context-phase7-batch4-1-02-audit.md`：追加审计、实现和验证记录。

## 安全测试矩阵

已覆盖：可见实体；同一实体公开/受限多来源；仅受限来源实体；受限 alias 搜索；无来源实体；不可见实体不占 LIMIT；ACL 服务异常；alias API 来源登记；跨租户文档引用拒绝；合并后受限 alias/source name 不泄露；fact evidence 作为 entity 来源；`ipx_app` 角色读取 alias evidence 时 RLS 跨租户隔离。

## 测试实际结果

| 验证 | 结果 |
|---|---|
| `IPX_UNIT_ONLY=1 python -m pytest tests/test_schema_version.py -q` | 3 passed；Python/Java 迁移文件集一致，schema gate 等于最新迁移 |
| 串行 PostgreSQL 回归：`tests/context_security/`、`tests/observability/`、`tests/agent_team_observability/`、`tests/test_schema_version.py`、`tests/test_context_facts.py`、`tests/test_entity_resolution.py`、`tests/test_memory_governance_api.py` | 118 passed |
| Python `compileall` | 通过 |
| `git diff --check`（本轮涉及文件） | 通过 |

最后对 UUID ID 过滤做 fail-closed 规范化后，真实 PostgreSQL 针对性复验 `tests/context_security/test_entity_acl.py tests/test_context_facts.py tests/test_entity_resolution.py tests/test_schema_version.py`：**23 passed**。

完整命令与阶段时间线见 [Context Engine Phase 7 Batch 4.1 安全复验记录](../audits/context-engine-phase7-batch4-1-security-remediation.md)。

## 尚未解决

- 历史 alias 没有来源证据，普通用户不能看到，需管理员重新关联可信来源；不做推测性回填。
- 当前 entity 响应只返回名称/类型，没有聚合属性。未来若加入实体属性或统计，需为字段保存来源证据，并在 SQL 授权后再计算。
- Graph 多跳关系的逐边/逐跳 ACL 属于 B4.1-03，本轮没有覆盖。
- 安全拒绝事件备用持久化属于 B4.1-04，本轮没有覆盖。
