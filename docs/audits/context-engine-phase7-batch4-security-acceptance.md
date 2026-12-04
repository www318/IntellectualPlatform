# Context Engine Phase 7 · Batch 4 安全验收

**日期**：2026-12-04
**基线**：工作区迁移最高版本 V111；Python 与 Java 的 V090–V111 文件名成对存在。
**结论**：Batch 3 的主要租户过滤、RAG 文档 ACL、内部请求签名和删除回收机制已有纵深防御；但当前不能判定生产级验收通过。发现当前工作树 API 导入阻断、两处同租户文档 ACL 旁路（实体列表与文档关系图），安全审计写入仍是尽力而为；并发故障和生产服务身份范围未完成运行时验证。当前本机 Qdrant 测试未被 skip，但 CI 没有对应服务门禁。

本记录包含源码、测试和 CI 现状审查，不修改业务实现。工作区原有改动保持不变。

## 1. 基线与验证结果

| 项目 | 结果 | 证据 |
|---|---|---|
| 最新迁移版本 | V111，当前编号无重复 | 扫描 `deployments/postgres/migrations/V*.sql`：104 个迁移文件，最高 V111，无重复版本；V090–V111 的 Java 镜像文件名与 Python 一致 |
| Schema 门槛 | 运行时仍硬编码 `REQUIRED_SCHEMA_VERSION = 111`；测试会与迁移最高版本比对 | `services/api/database.py`；`tests/test_schema_version.py` |
| 迁移契约测试 | 3 项通过 | `IPX_UNIT_ONLY=1 python -m pytest tests/test_schema_version.py -q` → **3 passed** |
| Context 安全专项 | **未通过** | 获准连接隔离测试 PostgreSQL 后运行 `python -m pytest tests/context_security/ -q`：**38 passed、11 failed**；失败均在 API app 导入链遇到 `ImportError: cannot import name 'record_exception' from services.observability`。Qdrant 可达，本机 Qdrant 用例未 skip |
| CI | `pytest -q` 会纳入安全测试目录；CI 未定义 Qdrant 服务 | `.github/workflows/ci.yml` 的 PostgreSQL 服务和全量 pytest；Qdrant 测试在服务不可达时整文件跳过 |

## 2. 发现与风险等级

### P0 · 当前工作区 API 导入链无法启动

本次数据库集成测试中，11 项涉及 API app 或检索模块的测试均因 `ImportError: cannot import name 'record_exception' from services.observability` 失败。工作树新增的 `services/observability/` Python 包会优先于既有 `services/observability.py` 同名模块被解析；包导出 Agent span API，但缺少 `record_exception`、`setup_tracing`、`trace_headers`、`extract_context` 等既有调用方依赖，且 `span` 的参数协议也与现有 OTel 调用不兼容。

**影响**：`services.api.main` 导入路由时就会失败，API 服务无法启动；因此当前安全专项无法完成端到端验收。该目录和相关改动在开始审计时已是未提交工作区内容，本轮没有擅自改写它们。
**建议**：先统一 OTel 与 Agent trace API 的模块边界和公开导出，避免同名模块/包冲突；修复后单独验证 API 启动、现有 tracing 调用、Agent span 调用，再重跑全部安全专项。

### P0 · 实体目录没有按来源文档 ACL 过滤

`GET /api/context/entities` 只按 `tenant_id` 查询 `entities` 和 `entity_aliases`，没有检查实体对应的来源文档是否对当前用户可见（`services/api/routers/context.py:81-112`）。实体从知识文档抽取而来，因此同租户用户可通过该接口枚举仅存在于受限文档中的实体名称和别名。Facts API 已通过 `_visible_facts` 检查所有证据文档（`services/api/context_facts.py:271-293`），两者权限语义不一致。

**影响**：泄露受限文档中出现的人名、客户名、项目名等元数据；虽然不是全文内容，仍属于文档 ACL 旁路。
**建议**：按 `document_entities` / 可读文档集合做实体可见性判定；对多来源实体定义明确规则（至少存在一个可读来源方可显示实体，但不应返回不可读来源的关联信息），并加授权/未授权、无 ACL、多个来源、空来源实体的 API 回归用例。

### P0 · 文档关系图把不可读邻居文档加入响应

`GET /api/documents/{doc_id}/graph` 先校验中心文档可读（`services/api/routers/knowledge.py:522-530`），但后续查询文档关系和共享实体邻居时，仅按租户过滤；邻居查询结果的文件名、版本、状态直接返回，没有对邻居文档执行 ACL 过滤（同文件 `:567-610`）。

**影响**：拥有中心文档读取权的用户，可以看到与其相关但本身无权读取的文档名称及元数据；共享实体图还会暴露实体关系。
**建议**：中心文档可见性和邻居文档可见性分开校验；只将当前用户可读的邻居节点、边放入图响应。增加“可读中心 → 不可读邻居”以及反向链接场景测试。

### P1 · 安全拒绝审计无法保证不丢

`record_security_event()` 说明其语义是“尽力而为”，数据库写入与提交两次失败后会吞掉异常并返回 `None`（`services/api/audit_log.py:57-63, 81-103`）。现有自提交能避免成功写入随请求关闭丢失，伪用户 FK 失败也会降级重试；但数据库不可用、事务/连接损坏、审计表自身故障时拒绝事件仍然会丢。测试只验证正常数据库上的拒绝事件落库。

**影响**：无法满足“拒绝事件不会丢失”的生产审计目标；`_signed_context` 的已验证身份拒绝路径也调用该 best-effort 写入（`services/api/routers/memory_governance.py:95-108`）。纯签名无效/未认证请求不记录是有意的防日志投毒边界，应继续明确排除。
**建议**：先决定审计保证级别。若必须持久化，使用独立可靠通道（事务内 outbox、持久队列或明确的拒绝失败策略），并做写失败注入验收；只靠同一 PostgreSQL 连接无法保证数据库故障时仍持久化。

### P1 · 内部身份白名单没有接口级授权范围

HMAC 覆盖请求方法、路径、body 与身份字段，时间窗和 nonce 也有验证；但 `authorize_service()` 只检查 `agent_id` 是否存在于全局 allowlist（`services/api/internal_auth.py:60-74, 266-273`）。从代码可确认的是“允许的服务名集合”，不能据此确认“每个服务仅能访问被授权的内部端点”。所有挂载 `_signed_context` 的端点共享同一身份判断。

**影响**：某个 allowlisted 服务凭据泄露或服务被攻陷后，现有代码缺少端点级最小权限屏障。生产部署是否由网络策略/独立密钥隔离补足，尚未从仓库配置中证明。
**建议**：建立 service × method/path 的权限矩阵（或按能力拆分签名密钥），并为每条内部路由验证允许服务、禁止服务、跨租户声明与 nonce 重放。

### P1 · 删除一致性采用同步清理加漂移对账，非原子跨存储事务

文档删除先删除对象存储对象，再删除 PostgreSQL 记录；之后同步清理 Qdrant/词法索引，失败只写 `index_cleanup_failed`，最后提交 PostgreSQL（`services/api/routers/knowledge.py:344-372`）。向量对账器能从 PostgreSQL 发现孤儿点并删掉、发现缺失点后重排队（`services/ingestion_worker/reconcile.py:100-120, 173-182`）。这是可恢复设计，但不是跨 PostgreSQL/Qdrant 的原子事务。

**影响**：对账任务未运行/失败期间可能残留索引数据；对象存储删除后若 PostgreSQL 事务失败，会出现数据库记录仍在、对象已删除的反向不一致。当前测试覆盖顺序删除和租户隔离，不覆盖这些故障窗口与并发检索。
**建议**：将删除意图持久化为 outbox/tombstone，再异步幂等清理对象存储、Qdrant、词法索引；检索端在删除状态下立即拒绝返回；对账需有运行告警和积压指标。

## 3. 已有防线（静态审阅确认）

- **租户边界**：`ContextAccess` 强制 UUID 和来源类型；`tenant_of()` 校验过渡期租户字符串；记忆/事实/检索结果有出口租户检查；图谱 SQL 多数显式带租户条件，相关表启用 RLS/FORCE RLS。
- **RAG ACL**：`retrieve(..., user_id=...)` 在返回模型前应用 `filter_visible_hits`，ACL 查询异常返回空结果；Facts 必须有证据且其所有证据文档均可见。
- **内部请求**：HMAC 使用常量时间比较，签名含方法/路径/规范化 body，时间漂移受限，nonce 以唯一约束原子认领；签名租户与声明租户比对；不记录未经认证的坏签名流量。
- **删除隔离**：Qdrant 删除同时要求 tenant_id 与 document_id；Graph 删除依赖来源文档 FK 级联；孤儿事实、候选和索引漂移有清理/对账路径。
- **缓存**：Batch 3 清单中的设备在线、限流、能力缓存按租户键控；全局 guidance 与嵌入模型配置属于非租户数据。

上述为源码审阅结论；由于数据库集成测试未能启动，不代表当前部署数据库、Qdrant 或 Redis 的运行配置已验收。

## 4. 工程债务确认

1. **迁移编号登记/冲突门禁**：当前 V090–V111 没有重复编号；但 `tests/test_schema_version.py` 的版本映射用 dict 收集，重复版本会覆盖其中一个文件，不是可靠的重复检测。补一个显式 duplicate-version 断言，并在 CI 中运行；登记文件/编号分配流程属于并行开发治理。
2. **Schema 契约动态化**：测试动态取最新版本并要求常量相等，但运行时代码仍维护 `REQUIRED_SCHEMA_VERSION = 111`，每次加迁移仍需改代码。应由构建/启动时迁移清单契约生成所需版本，或统一由 Flyway 兼容性元数据驱动；避免简单“接受任意最新版本”导致旧应用运行在不兼容新 schema 上。
3. **图谱边证据模型**：`entity_relations` 的唯一键不含 `document_id`，而 `link_fact_relations()` 对冲突边累加 `weight + 0.1` 并保留单个 `document_id`（`services/api/entity_resolution.py:70-80`；表定义见 `V025__knowledge_graph.sql`）。多文档证据会累计到同一行，删除保留的那篇文档时整条边被级联删除，其他文档证据无法独立计数/保留。建议拆为 edge 主表 + edge_evidence 多对多表，权重从有效证据派生。

## 5. CI 与验收缺口

- `.github/workflows/ci.yml` 当前主 Python job 启动 PostgreSQL 并执行全量 `pytest -q`；这会包含 Context 安全专项，但没有独立安全门禁报告。
- CI 没有 Qdrant service。`test_qdrant_tenant_filter.py` 会在 Qdrant 不可达时跳过，所以 CI 绿色不代表真实 Qdrant 租户隔离通过。
- 未发现 `tests/context_security/` 并发/竞争测试：删除与检索同时发生、ACL 更新与缓存刷新同时发生、Nonce 并发重复认领等场景未覆盖。
- 本机测试首次运行受沙箱网络限制，之后在授权的本机隔离测试 PostgreSQL 下完成了实际执行；结果 **38 passed、11 failed**，失败原因是上述 observability 导入冲突。纯迁移契约测试 **3 passed**。需修复导入冲突后重跑专项，并在 CI 中确保 Qdrant 后端可达且关键用例不被 skip。

## 6. 建议的 Batch 4 执行顺序

1. **先冻结 Batch 3 基线**：当前工作树有大量已修改文件和未跟踪文件，尚未达到可复现的干净基线；保存当前提交/迁移清单，明确哪些变更属于 Batch 3，形成可回滚的基线提交或标签，并记录 CI 结果。本轮没有对既有工作区做 reset、checkout 或清理。
2. 优先修复实体枚举与文档图 ACL 旁路，并分别加负向回归用例。
3. 明确内部服务最小权限矩阵和安全审计持久化 SLA，再实现对应的门禁/可靠写入方案。
4. 对删除设计加入持久化清理任务及可观测对账；针对检索/删除、ACL/缓存、nonce 竞争做故障注入与并发测试。
5. CI 增加专用 `context-security` job，启动 PostgreSQL 与 Qdrant，明确禁止关键安全测试被 skip；Redis 集成测试若依赖 Redis，也在专门 job 启动 Redis。
6. 独立处理迁移编号重复校验、schema 契约动态化和图谱 edge-evidence 重构；每项各自迁移、回填、回滚策略、双写/读切换和验收。

**验收状态：未通过生产级安全验收。** P0 ACL 旁路需要先修；集成测试需在具备隔离数据库与 Qdrant 的环境中完整重跑后，才能对 Batch 4 作最终签收。
