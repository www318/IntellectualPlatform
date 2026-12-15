# 架构与实施路线

> 2026-11-30 增补：[架构整合包 v1](integration-pack/README.md)。它把
> "Workspace + Professional Workbench" 的产品修订映射到本仓库的真实代码、
> 数据库和契约，并给出 P0–P4 任务顺序。本文档继续描述**当前**运行架构；
> 目标形态与缺口以整合包为准。

## 产品边界

IPX 的目标是企业知识与智能体平台。采用单仓库组织代码，按业务边界演进为服务，避免在业务闭环验证前部署过多独立进程。

## 当前运行链路

```text
浏览器 / Gateway / Java Identity ── PostgreSQL（唯一业务数据源，RLS，Flyway V156）
                       │
                       ├── FastAPI API / MCP / Agent / Workflow / Feishu workers
                       ├── outbox-relay  ── RabbitMQ（事务性发件箱投递）
                       └── Qdrant / Elasticsearch / RustFS / Redis / Temporal

所有 Python 服务、Worker 与测试都只使用 PostgreSQL：`IPX_DATABASE_URL` 是唯一
数据源，未配置时服务直接启动失败，不再有 SQLite 兜底。Schema 由 Flyway 迁移
（V001–V156）维护，运行时不做任何建表或 ALTER。

## 当前实现状态（2026-11-29）

- 身份：Java Identity 唯一签发 JWT；Python 只验签与代理；服务间用
  `IPX_INTERNAL_HMAC_SECRET` 换短期票。
- 数据：PostgreSQL + RLS + Flyway V156；迁移同时存在于
  `deployments/postgres/migrations` 与 Java `resources/db/migration`。
- 摄取：`api → outbox/document.uploaded → ingestion-worker`，支持 PDF 页码、
  混合检索索引、可选外部解析（MinerU/Docling）与原生 Document Intelligence
  （`IPX_DOCUMENT_IR`）。
- 连接器：`packages/connector_hub` + `services/connector_hub`，支持
  filesystem/S3/GitHub/Feishu Wiki/WebDAV/PostgreSQL，增量检查点、删除检测、
  ACL、OAuth、Temporal 同步与 Kafka 变更事件。
- 检索：Qdrant 稠密 + Elasticsearch/BM25 词法 + RRF + rerank；可选知识图谱
  一跳扩展；数据源文档在进入 LLM 前做 ACL 过滤。
- 模型：Model Gateway 统一出口，支持 OpenAI 兼容端点、LiteLLM 路由与主备
  Fallback，`model_usage` 按租户记账。
- Context：V030 `facts`/`fact_evidence` + V031 `entity_aliases`，保存双时间事实、
  证据与别名；规则抽取负责人/职位与有效时间，`as_of` 查询历史事实，
  事实可见性继承证据文档 ACL（`IPX_CONTEXT_FACTS*`）。
- 工作流：Temporal 承载审批、Agent 恢复与 DAG 工作流；`workflow` profile
  独立启动。
- 可选组件：Kafka、Debezium、MinerU/Docling、LiteLLM、n8n、Prometheus/OTel
  均通过 Compose profile 启用，默认关闭。
```

### 事件投递归属

写入方只在业务事务内 `INSERT` 到 `outbox_events` / `feishu_outbox_events`，
不直接发布消息。`services/outbox_relay` 是唯一投递方：先用 SECURITY DEFINER
函数租约领取（`ipx_outbox_claim`），拿到 broker confirm 后才回写 `published_at`，
失败按指数退避重试，超过预算写入 `dead_lettered_at`。因此多副本安全，投递语义为
至少一次，由消费方幂等键去重。

### 模型调用归属

`services/model_gateway` 统一出口：答案生成（`answer`）、多步规划（`planner`）
与后续 rerank/embedding 均经 `record_usage` 记账到租户级 `model_usage`。
`IPX_PLANNER_MODE=auto` 时，配置了 `IPX_CHAT_*` 就用 LLM 规划，否则回退确定性规划器。

## 目标领域边界

| 领域 | 主要职责 | 目标技术方向 |
|---|---|---|
| Web | 知识工作区、管理台、Agent Studio | React + TypeScript |
| Gateway / Identity | API 入口、租户、认证授权 | Go Gateway、Java 企业核心 |
| Knowledge | 知识库、文档元数据、版本和连接器 | Java / PostgreSQL |
| Document Pipeline | 解析、分块、Embedding | Python、RabbitMQ、RustFS |
| Retrieval | 向量、全文、融合排序 | Qdrant、Elasticsearch，后续评估 Rust |
| Agent Runtime | 规划、工具调用、记忆与检查点 | Python |
| Integration / Workflow | MCP、飞书、审批和长流程 | 独立演进 |
| Engines | 底层数据结构与高性能搜索实验 | C、C++ |

## 存储扩展评估（P3）

当前单 PostgreSQL 主库足够支撑开发与中小规模部署；连接器与文档量上来后按
以下顺序评估，而不是先拆库：

1. **连接管理**：API/Worker 前置 PgBouncer，限制每个进程连接数；
2. **读副本**：报表、审计查询、`/api/model-usage` 走只读副本；
3. **分区/归档**：`audit_logs`、`model_usage`、`outbox_events`、
   `document_chunks` 按时间或哈希分区，历史数据归档到对象存储；
4. **索引治理**：`document_chunks` 只保留检索必需列，IR 放 `documents.ir_json`
   并考虑大对象单独存储；
5. **派生索引独立扩展**：Qdrant/Elasticsearch 分片与副本按检索 QPS 扩容，
   通过 reconcile 保证与 PostgreSQL 的最终一致；
6. **备份/恢复演练**：PITR + 对象存储版本化，定期做恢复演练；
7. **最后才考虑分库**：按租户分库会破坏跨租户统计与 RLS 简单性，只有单库
   写入/存储确实成为瓶颈时才评估。

## 演进原则

1. 保持 API 契约稳定，再把单体边界拆成服务。
2. 每种语言在对应模块形成真实职责后再引入，不用空壳服务制造维护成本。
3. 文件对象存储、消息队列、向量检索和全文检索通过适配层接入。
4. 所有业务查询必须从认证上下文带出 tenant_id，并由 PostgreSQL RLS 再次隔离。
5. RustFS、Qdrant、Elasticsearch、Redis、消息系统和 Temporal 各自保存对象、派生索引、缓存、事件和工作流历史；不承担 IPX 业务数据库职责。
