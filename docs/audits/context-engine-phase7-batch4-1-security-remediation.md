# Context Engine Phase 7 · Batch 4.1 安全修复与复验

> 状态：**B4.1-00、B4.1-01、B4.1-02 完成。B4.1-03 至 B4.1-05 尚未开始。**
> 本文按阶段追加证据；不代表整体修复或生产验收已经通过。

## B4.1-00 · 工程现状审计

### 基线与实施纪律

- 审计时工作区已有大量并行未提交改动。本阶段涉及文件的状态：`services/api/audit_log.py`、`services/api/routers/context.py`、`services/api/routers/knowledge.py` 为已修改文件；`services/api/entity_resolution.py`、`services/observability/`、`tests/context_security/` 为未跟踪内容；`services/observability.py`、`services/api/document_acl.py`、`services/api/graph_retrieval.py` 当前没有工作区改动。
- 未执行 Git 清理、重置、切分支或提交；未修改任何业务代码或历史迁移。
- 当前未提交基线并非干净工作树。此状态不适合仅凭 `git diff` 区分所有并行会话的来源，后续变更须只针对任务涉及代码，并在每次编辑前核对具体文件状态。

### Observability 导入链

- 仓库同时存在 `services/observability.py`（OpenTelemetry API）和 `services/observability/__init__.py`（Agent trace API）。Python 实际解析 `services.observability` 到包目录中的 `__init__.py`，同名 `.py` 模块不再作为该导入名的入口。
- 原 OTel 模块提供 `span(name, attributes, parent)`、`record_exception`、`setup_tracing`、`trace_headers`、`extract_context`。当前 Agent 包提供 `span(db, ctx, ...)`、`record_span` 等，但 `__all__` 没有导出前述兼容 API；两种 `span` 也有不同的调用签名。
- 复现命令：

  ```text
  python -c 'import services.api.main'
  ```

  实际结果：`ImportError: cannot import name 'record_exception' from services.observability (.../services/observability/__init__.py)`。导入链经过 `services.api.routers.agent` / `services.api.hybrid_retrieval`，因此当前 API app 无法完成导入。

### 实体、别名与图遍历入口

| 入口 | 当前授权/过滤 | 审计结论 |
|---|---|---|
| `GET /api/context/entities` (`services/api/routers/context.py::list_entities`) | 仅 `tenant_id`；实体 SQL 的 `LIMIT` 在权限判断前执行；别名按实体 ID 批量返回 | 用户可读入口未复用 `visible_document_ids`，实体属性和别名均未按来源文档 ACL 过滤；受限来源可能影响返回内容与条数 |
| `POST /api/context/entities/{id}/aliases`、`POST /api/context/entities/{id}/merge` | `require_admin` + tenant-scoped 数据操作 | 仅管理员可写；不是普通用户实体读取入口。后续仍需确认合并统计/审计信息没有扩展暴露范围 |
| `GET /api/context/entities/alias-suggestions` 及接受建议入口 | `require_admin` | 管理员入口；候选生成只按租户扫描实体，本身没有逐来源 ACL，须保持管理员权限假设明确 |
| `GET /api/documents/{id}/graph` (`services/api/routers/knowledge.py::document_graph`) | 校验中心文档 ACL | 起点受保护；引用关系邻居和共享实体邻居仅按租户查询，未校验邻居文档 ACL，且返回文件名、版本、状态和边 |
| `graph_retrieval.neighbor_document_ids` → `expand_hits` | tenant + knowledge base 过滤；没有 user ACL 参数 | 由 hybrid retrieval 最外层最终 `filter_visible_hits` 收口后才返回，但图扩展本身不是逐跳授权。必须避免候选集合/统计/评分或错误路径把不可见来源暴露到调用方 |
| `entity_resolution.related_entity_names` | tenant-scoped | 当前由 `context_facts._names_for_question` 调用；事实输出会再经 `_visible_facts` 按证据 ACL 过滤 |
| `entity_resolution.multi_hop_neighbors` | tenant-scoped；函数本身没有用户 ACL | 当前检索到的仓库调用点只有定义，没有 API 路由直接调用；作为潜在扩展入口应明确为服务内部 API，或增加逐跳 ACL 参数 |

`Document ACL` 的统一实现位于 `services/api/document_acl.py::visible_document_ids`。实体与图接口尚未调用它。事实读取已通过 `context_facts._visible_facts` 要求事实所有证据文档对当前用户可见。

### 安全拒绝事件持久化路径

- `services/api/audit_log.py::record_security_event` 写入 `audit_logs`，支持 `dedupe_key`，尽可能自提交；actor 外键失败时回滚后改为只写 `details.actor` 重试。
- 它捕获所有写入/提交异常，重试失败后返回 `None`；当前没有独立持久队列、文件 spool、outbox 或其他数据库故障备用通道。调用点（`require_admin`、`_require_document_read`、`memory_governance._signed_context`）均未传 `dedupe_key`，因此拒绝事件默认不具备重试幂等键。
- `_signed_context` 在数据库连接上先认领 nonce 并提交，再做 service/tenant 授权；授权拒绝时调用同连接写审计。拒绝本身仍会抛 403，但审计数据库不可用时不会持久记录。未通过签名或时间戳验证的请求不写事件是当前有意的防日志投毒策略。
- `require_admin` 在抛出 403 前调用安全审计；审计故障不会使其放行，但会丢失拒绝记录。document ACL 拒绝同理。

### 已有测试失败基线

上一轮 `python -m pytest tests/context_security/ -q` 在隔离测试 PostgreSQL 可用时结果为 **38 passed、11 failed**。11 项逐条如下：

1. `test_deletion_consistency.py::test_document_deletion_is_consistent_across_pg_graph_and_vectors`
2. `test_internal_hmac.py::test_signed_internal_call_succeeds_and_unsigned_is_403`
3. `test_internal_hmac.py::test_legacy_constant_token_is_rejected`
4. `test_internal_hmac.py::test_signature_tenant_and_body_tenant_mismatch_is_403`
5. `test_internal_hmac.py::test_body_tamper_after_signing_is_403`
6. `test_nonce_replay.py::test_identical_signed_request_is_rejected_on_resend`
7. `test_retrieval_acl_unification.py::test_retrieve_filters_by_document_acl_even_if_caller_forgets`
8. `test_security_audit_events.py::test_admin_denial_is_audited`
9. `test_security_audit_events.py::test_internal_replay_attempt_is_audited`
10. `test_security_audit_events.py::test_document_acl_denial_is_audited_but_still_404`
11. `test_security_regression_matrix.py::test_authz_matrix_service_tenant_and_admin_are_separated`

失败归属：上述 11 项都在导入 `services.api.main`（或其导入的 hybrid retrieval）时因 `services.observability` 包缺少 `record_exception` 发生 `ImportError`；没有进入对应 API/ACL/HMAC/删除断言。因此这是当前工作树的统一导入阻断，不是 11 个独立断言失败，也不能据此宣称这些行为已回归通过。上一轮剩余 38 项通过；本阶段尚未重跑测试。

## 阶段门

B4.1-00 已完成，本阶段仅新增该审计记录。按任务书在此停止；未开始 Observability、Entity ACL、Graph ACL、安全审计可靠性修复，也未运行新的集成测试。待阶段验收后再进入 B4.1-01。

## B4.1-01 · Observability 修复

### 根因与修改

- 原因是同名文件 `services/observability.py` 与包 `services/observability/` 共存，Python 选择包目录，导致 OTel API 被遮蔽。
- 将原 OTel 实现迁入 `services/observability/otel/tracing.py`，通过 `services/observability/otel/__init__.py` 导出；删除冲突的 `services/observability.py` 文件。
- Agent Trace 实现从包根迁至 `services/observability/agent/__init__.py`。包根 `services/observability/__init__.py` 保留原 OTel 公共 API：`span`、`record_exception`、`setup_tracing`、`trace_headers`、`extract_context`；并继续导出 `AgentTraceContext`、`new_trace_context`、`ensure_trace`、`record_span`、`update_span_status`、`SPAN_TYPES`。
- 两种 span 保持独立：包根 `span` 是原 OTel span；Agent 数据库持久化 span 位于 `services.observability.agent.span`，包根兼容别名为 `agent_span`。没有把不同调用签名揉成一个函数。
- 更新 Agent Trace 测试的 span 导入，改用显式 Agent 命名空间；新增 `tests/observability/test_import_compatibility.py`，覆盖 API 主模块导入、旧 OTel 导出/属性/异常记录、Agent 与 OTel span 区分、禁用态传播辅助函数。
- 本阶段没有修改数据库 schema 或迁移；没有触碰 Entity ACL、Graph ACL、安全审计实现。

### 文件清单

- 删除：`services/observability.py`（其实现迁入 OTel 子包）。
- 新增：`services/observability/otel/tracing.py`、`services/observability/otel/__init__.py`、`services/observability/agent/__init__.py`、`tests/observability/test_import_compatibility.py`。
- 修改：`services/observability/__init__.py`、`tests/agent_team_observability/test_trace_context.py`、`tests/agent_team_observability/test_parent_child_tracing.py`、`tests/agent_team_observability/test_metrics_incident_tenant.py`。

### 验证结果

| 验证 | 命令 | 结果 |
|---|---|---|
| API 导入 | `python -c 'import services.api.main'` | 通过，输出 `api import ok` |
| OTel/兼容接口单元测试 | `IPX_UNIT_ONLY=1 python -m pytest tests/observability/ -q` | **4 passed** |
| Agent Trace 集成回归 | `python -m pytest tests/agent_team_observability/ -q` | **37 passed**，连接隔离测试 PostgreSQL；traces/spans 持久化行为通过 |
| 顶层兼容导出与命名空间 | 导入五个历史 OTel API、`record_span`、`agent_span` 并断言 span 对象分离 | 通过 |

### 阶段结论

B4.1-01 已完成：API 导入阻断已修复，原 OTel 导入路径兼容，Agent Trace 持久化测试通过。B4.1-02 至 B4.1-05 未开始；11 个历史 Context 安全失败尚未在本阶段逐项重跑。按阶段门在此停止，等待验收后再进入 Entity / Alias ACL 修复。

## B4.1-02 · Entity / Alias ACL 安全修复

### 根因与数据模型结论

- `entities` 本身没有来源列。来源可由 `document_entities`（图谱索引）以及 `facts` 与 `fact_evidence` 的 subject/object 关联确定。实体 API 只返回名称、类型，不返回聚合属性；普通用户必须至少有一份可见来源文档，且租户条件始终保留。
- `entity_aliases` 原表没有来源文档，无法证明旧别名来自哪份文档。新增 V114 `entity_alias_evidence`，按 `(tenant_id, alias, document_id)` 记录证据；没有来源证据的旧别名不向普通用户展示，也不为历史数据伪造来源。租户管理员仍可在其租户范围内查看/治理这些旧记录。
- 通过 Entity/Alias API 添加别名时可提供 `source_document_id`。不提供来源的别名仅在管理员视图可见；管理员重新提交既有别名并提供来源文档即可补充证据。证据关联到的源文档删除后由 FK 级联清理。
- 实体合并先读取 source 实体原始来源文档，再迁移实体关系、事实和别名；自动生成的 source-name alias 继承 source 原有文档证据，既有 alias evidence 仍通过 alias 键保留。合并没有合并 Document ACL。

### 授权实现与 API 行为

- 新增 `services/api/entity_acl.py`，复用 `visible_document_ids()`；实体来源由图谱关联和事实证据两路合并。任何 ACL 计算异常都返回空授权集合（fail closed）。
- `GET /api/context/entities` 先生成授权实体 ID 集合，再在 SQL 中做名称搜索、排序和 LIMIT；不可见实体不会占据分页位置。别名搜索与响应只使用有可见来源证据的别名，因此受限 alias 不能反向命中实体。接口没有 total/聚合统计。
- 管理员读取权限仍以数据库中的本租户 admin role 为准，并始终附带 `tenant_id`；不信任 JWT 中的 admin 字符串来扩大租户范围。
- `/api/context/entities/alias-suggestions` 和别名/合并写入仍由管理员治理保护；建议读取只能发生在其 tenant 内。内部 `resolve_entity_id()` 保持服务端 ingestion 用途，可读取租户内所有 alias；普通用户面向问题的事实检索候选改为按授权实体和可见别名过滤。
- 没有新增单独的 Entity ACL 规则、拒绝旁路或不必要的审计日志。实体列表是授权后的空/部分投影，并非显式拒绝；管理操作的拒绝继续复用 `require_admin()` 的安全审计。

### 修改文件

- 新增：`services/api/entity_acl.py`、`tests/context_security/test_entity_acl.py`、Python 与 Java 镜像迁移 `V114__entity_alias_evidence.sql`、`docs/progress/context-phase7-batch4-1-02-audit.md`、`docs/progress/context-phase7-batch4-1-02.md`。
- 修改：`services/api/routers/context.py`、`services/api/routers/models.py`、`services/api/routers/memory_governance.py`、`services/api/context_facts.py`、`services/api/database.py`（schema 门槛 114）、`tests/context_security/test_security_regression_matrix.py`（将新表纳入 RLS 配置矩阵）。
- 未修改任何历史迁移；未触碰 Graph ACL 和 Security Audit Reliability。

### 验证

- `IPX_UNIT_ONLY=1 python -m pytest tests/test_schema_version.py -q`：**3 passed**，包括最新迁移版本与 Java 镜像一致性。
- 串行真实 PostgreSQL 回归：
  `python -m pytest tests/context_security/ tests/observability/ tests/agent_team_observability/ tests/test_schema_version.py tests/test_context_facts.py tests/test_entity_resolution.py tests/test_memory_governance_api.py -q`
  结果：**118 passed**（包括本阶段 Entity/Alias ACL、安全矩阵、`ipx_app` 的新表 RLS、旧的 Context Security、Observability 和相关事实/治理 API 测试）。此前 11 个因 Observability 导入中断的 Context Security 测试在本次组合回归中均已进入并通过断言。
- Python 编译检查与 `git diff --check`：通过。
- 真实 PostgreSQL 首轮发现实体规范名搜索被错误地限制为别名命中；修正为在授权集合中分别匹配规范名和可见别名后，组合回归通过。
- 最后将实体 ID 参数规范化为 UUID（非法 ID fail-closed），并完成针对性复验：`python -m pytest tests/context_security/test_entity_acl.py tests/test_context_facts.py tests/test_entity_resolution.py tests/test_schema_version.py -q`：**23 passed**。

### 剩余风险与阶段边界

- 旧别名来源无法从历史 schema 恢复，所以普通用户默认看不到；需要管理员提供可信 `source_document_id` 重新登记来源。此行为是 fail-closed 的有意迁移边界。
- 实体来源目前为“至少一条来源文档可见即可展示实体身份”；别名也以“至少一个 alias evidence 文档可见”为准。当前实体响应不含汇总属性；若将来增加由多文档聚合的属性，必须为属性单独保存来源并按同一规则过滤。
- `entity_resolution` 的内部 ingestion 消歧按租户使用全量 alias，这是服务端抽取语义；它不提供用户可调用的查询响应。图关系检索仍需在 B4.1-03 完成逐跳 Document ACL。
- 本阶段未执行全仓测试、未执行任何 Git 写操作，也未进入 B4.1-03。

### 阶段结论

B4.1-02 Entity / Alias ACL 已完成。真实 PostgreSQL 专项与相关回归全绿，迁移镜像和 schema gate 一致；按阶段门在此停止，不开始 B4.1-03。
