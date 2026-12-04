# Context Engine Phase 7 · Batch 4.1 · B4.1-02 工程审计

## 范围与基线

- 本阶段审计实体、别名、事实证据及其 HTTP 入口，只处理 Entity / Alias ACL。
- 审计时工作树包含大量并行修改；`services/api/routers/context.py`、`services/api/context_facts.py`、`services/api/document_acl.py` 等均有既有改动。实施仅对本阶段所需代码做局部修改，不做清理、重置、切支或提交。
- 最新已存在迁移为 V113；历史迁移不修改。只有别名来源无法从当前 schema 表达时才新增迁移。

## 数据模型

- `entities(tenant_id,id,name,entity_type)`：实体身份和展示名称按租户唯一，没有来源字段。
- `document_entities(tenant_id,document_id,entity_id,weight)`：实体与源文档的关联；文档删除级联清理关联。
- `facts` + `fact_evidence(tenant_id,fact_id,document_id,quote,...)`：事实分别关联实体和证据文档；同一实体可从多个事实证据文档建立来源。
- `entity_aliases(tenant_id,alias,entity_id)`：别名仅有租户、字符串和目标实体，没有独立来源文档，也没有别名证据关系。实体合并会迁移别名，但旧代码无法追溯别名原始文档。
- `entity_relations` 的来源与逐跳权限属于 B4.1-03，本轮不修改。

## 当前授权链与风险

- `visible_document_ids()` 是现有 Document ACL 入口，显式 `document_acl` 优先，其次 connector ACL；无来源记录的人工文档仍按现有租户可见规则处理。
- `GET /api/context/entities` 过去只按 `tenant_id` 查询，并在 ACL 前执行 `LIMIT`；实体名称、类型和关联别名均可泄露，隐藏实体还会挤占分页位置。
- `POST /api/context/entities/{id}/aliases`、merge 与 alias suggestion 写入均由 `require_admin` 保护并带 tenant 条件。`GET .../alias-suggestions` 也是管理员治理接口；不能因此跨租户。
- `resolve_entity_id()` 与别名发现函数用于服务端文档抽取/治理，不是普通用户直接查询 API；普通用户的实体搜索和别名投影必须在 API 层做来源授权。面向问题的事实检索还会校验事实证据 ACL；本阶段会同步收紧该路径里的别名候选读取。
- 实体列表当前没有 `total` 字段或聚合属性；仍须保证排序、搜索、LIMIT 只作用于授权实体，且任何未来统计均以相同授权集合为基数。

## 合并与来源

- `merge_entities()` 将 source 的 `document_entities` 搬到 target，将 facts 重新指向 target，迁移既有别名并把 source 名称登记为 target 别名。
- 事实证据本身仍按 `document_id` 保存，但实体合并后 source name 的别名当前没有来源可追溯。新增 alias evidence 后，已有别名证据随 alias 字符串保留；自动生成的 source-name 别名将以 source 实体原有文档作为来源。合并只合并实体身份，不合并 Document ACL。

## 测试基线与预计修改

- 测试使用仓库 `tests/conftest.py` 的真实 PostgreSQL fixture；已有 `tests/test_context_facts.py`、`tests/test_memory_governance_api.py` 覆盖事实、实体、别名管理路径，但没有 Entity/Alias 文档 ACL 矩阵。
- 预计新增 `services/api/entity_acl.py`、V114 双迁移镜像、真实 PostgreSQL 的 `tests/context_security/test_entity_acl.py`；局部修改 context API、别名请求模型、事实检索别名候选以及 schema gate。
- 测试将覆盖可见/不可见来源、同实体多来源、别名来源、隐藏别名搜索、ACL 故障 fail-closed、无证据实体、分页、跨租户、管理员租户边界和合并来源继承。

## 审计结论

当前 `entity_aliases` 无法证明别名来自哪份文档，因此不添加来源表就无法满足别名级 ACL。需要新增 `entity_alias_evidence`，并且不为旧别名伪造来源。实体来源则复用 `document_entities` 与 `fact_evidence`，不另建重复实体 ACL 系统。
