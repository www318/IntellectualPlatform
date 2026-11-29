# IPX 开发进度

更新日期：2026-11-29

## 全量回归与缺陷修复（2026-11-29）

对运行中的 Compose 做了一次完整回归，并修掉四个真实缺陷：

| 缺陷 | 影响 | 修复 |
|---|---|---|
| `QueryRequest` 只接受字符串 | Temporal 恢复/队列执行把 `agent_runs` 的 UUID 列直接传入，排队 Agent 运行必定失败 | 模型层统一把 UUID 转成字符串（`routers/models.py`） |
| 飞书审批结果回复抢跑 | 审批表态后、工具结果落库前就回复并标记已通知；`result_json` 默认 `{}`，真实结果永久丢失 | V029 让结果函数暴露 `execution_status`，仅 `completed`/`failed` 才投递 |
| 审批执行失败会卡死 | 工具报错后事务已中止，失败状态写不进去，执行永远停在 `running` | 异常分支先 `rollback()` 再写失败状态 |
| planner 自造 `knowledge_base_id` | 模型可能给出 `"default"` 等占位值，审批通过后才在活动中失败 | 内置 `knowledge_search` 的知识库由接口强制覆盖，不再 `setdefault` |

回归结果：`pytest` **367 passed, 2 skipped**；Go 两个模块、Maven 13 个用例、
契约、Compose config、前端构建通过；七语言 MCP 14/14；Identity、Agent
Temporal、DAG 三个 smoke 通过；真实 Compose E2E 10 次查询 / 3 并发 / 0 错误、
`answer.mode=llm`；Feishu → Agent → 两人审批 → 回复链路 **21/21** 通过。

另外发现一次环境漂移：identity 容器是旧镜像/旧环境（缺 `IPX_INTERNAL_HMAC_SECRET`、
旧 SecurityConfig），会让内部换票和飞书链路 401。已按当前代码重建 identity、
api 与各 Worker；排障时先确认容器镜像与代码同版本。

### 容量基线（1k 文档，真实 Compose）

`scripts/capacity_smoke.py`（`make capacity-smoke`）在 API 容器内跑完整链路：
filesystem Connector → 摄取 → Qdrant/ES → 纯检索 → 端到端问答。

第一轮（同步内联索引、ES 每篇 `refresh=wait_for`）只有 0.98 篇/秒，并暴露了
同步超时与刷新开销两个问题。改为 outbox 派发 + ES 自动刷新后复测：

| 指标 | 结果 |
|---|---|
| 同步 | 1000 篇 **3.96s**（只写文档与 outbox，不再等索引） |
| 摄取 | 1000 篇 / **155s**，**6.44 篇/秒**，0 失败；1000 chunks |
| 索引增量 | Qdrant +1000、Elasticsearch +1000（租户级精确计数） |
| 纯检索（30 次 / 5 并发） | p50 148ms、p95 693ms、p99 695ms，0 空结果 |
| 端到端问答（30 次 / 5 并发） | p50 0.97s、p95 1.38s、p99 2.87s，全部 200 |

结论与风险：

- 吞吐提升约 6.6 倍，主要来自去掉 ES 逐篇 `refresh=wait_for`（单次约 1.2s）；
  改为 ES 默认 1 秒自动刷新后，检索可见性最多延迟 1 秒，对异步摄取可接受。
- 剩余瓶颈是逐篇 embedding（bge-m3 / Ollama 约 100ms/篇，单进程串行）；
  批量 embedding 仍可再提升，但不是当前主要矛盾。
- 查询延迟主要由 LLM 决定（p50 0.97s），检索本身 p50 148ms，混合检索不是瓶颈。
- 容量脚本按租户精确统计并清理 Qdrant/ES 残留；长任务查询前会重新登录，
  避免 access token 过期被误判为接口故障。

### 批量同步改为 outbox 派发（2026-11-29）

容量测试暴露出同步接口是内联索引：1k 篇的 `/sync` 是一个约 17 分钟的 HTTP
请求，edge 的 120s 读超时会在百篇量级断开。现已改为事务性 outbox 派发：

- `IPX_CONNECTOR_INGEST=dispatch` 成为 Compose 默认；Sink 与文档行同一事务写入
  `outbox_events`，relay 投递 `document.uploaded.v1`，ingestion-worker 异步索引；
- 1 篇同步耗时从约 3s 降到 **10ms**；200 篇同步 **0.45s**、全部索引 35s
  （5.7 篇/秒，0 失败），outbox 待投递与死信均为 0；
- `inline` 保留给没有独立 Worker 的单进程开发，`off` 仍供测试使用；
- E2E 冒烟改为同步后轮询文档状态直到 `indexed`，覆盖新的异步路径。

### Context Engine 第一切片：时序事实（2026-11-29）

- V030 `facts`（append-only，valid/tx 双时间）与 `fact_evidence`（文档、页码、
  引文），RLS 与双份迁移同步。
- `packages/context_engine` 规则抽取：`负责/主管/分管` → `RESPONSIBLE_FOR`，
  `担任/出任/任` → `HOLDS_POSITION`；时间取同句日期，无日期回退文档时间。
- 取代按谓词语义：`RESPONSIBLE_FOR` 以对象为函数依赖（换负责人也关闭旧事实），
  `HOLDS_POSITION` 以主体为函数依赖；旧事实只写 `valid_to` / `tx_to`。
- API：`GET /api/context/facts?entity=&predicate=&as_of=`、
  `GET /api/context/entities`；事实可见 = 全部证据文档对当前用户可见。
- V031 `entity_aliases`：别名解析到同一实体；`POST /api/context/entities/{id}/aliases`
  登记别名，`POST /api/context/entities/{id}/merge` 合并实体（事实改指向、别名迁移、
  同一对象只保留最新负责人）。
- 检索注入：`IPX_CONTEXT_FACTS_RETRIEVAL=true` 时把问题实体的当前事实与被取代的
  历史事实一起交给模型（“此前：…，已被取代”），避免模型把新旧文档当成冲突；
  API 问答、MCP `knowledge_search`、Agent 内置检索共用同一入口。
- `IPX_CONTEXT_FACTS` 控制抽取，默认关闭，本地 `.env` 已开启。
- 实跑：张三（2025-01）→ 李四（2026-03）两份文档，当前只返回李四，
  `as_of=2025-06-01` 返回张三；问答给出“李四负责、此前张三已被取代”的时间线；
  别名“IPX”能命中“IPX 项目”；收紧新文档 ACL 后事实立即不可见。

验证：`pytest` **377 passed, 2 skipped**；`scripts/smoke_context_facts.py` 与
Agent Temporal 冒烟通过。修复了 MCP 镜像缺 `COPY packages` 的部署缺陷。

边界：只有规则抽取与手工别名，没有自动同义词挖掘/实体消歧、无 LLM 抽取；
合并后只对 `RESPONSIBLE_FOR` 做冲突收敛，职位类事实需人工核对；
重索引只清理仅由该文档支撑的旧事实。

### 规则抽取 golden 评测与 LLM 抽取决策（2026-11-29）

`evaluation/context_facts/golden.json`（`make context-eval`）覆盖基本负责关系、
职位有效期、换人、协助边界、否定、泛化噪声、ISO 日期与两个已知缺口：

| 指标 | 结果 |
|---|---|
| 必需用例 | **7/7 通过** |
| 精确率 | **1.0**（5/5） |
| 召回率 | **0.714**（5/7） |
| 禁止命中 | **0** |

评测发现并修复两个规则缺陷：`担任` 被贪婪主语吞掉“担”；否定词检查看了匹配起点
而不是谓词位置。已知缺口是“李四接替张三，负责…”与“张三于 2025 年加入公司，负责…”，
需要共指/事件理解，规则版标记为 required=false。

决策：**暂不引入 LLM 抽取**。规则版在当前集合上零误报，足以作为默认；LLM 抽取
会提高召回，但引入成本与幻觉，需在真实语料召回率低于 0.6 或业务明确要求处理指代时
再开启，并复用同一 golden 集作为发布门禁。评测已纳入 `pytest`（必需用例 + 禁止项
+ 精确率），后续规则改动必须先过 `make context-eval`。

## 架构收口（2026-11-29）

按架构评审的 P0–P2 建议完成第一批：

- **P0 文档校正**：`overview.md` 更新到 V028；重写 `agent-runtime.md`，
  删除 SQLite 测试适配与“只有确定性规划器”等过期描述。
- **P1 Document Intelligence 接入**：`IPX_DOCUMENT_IR=off|auto|native`；
  PDF 走 `analyze_pdf`，文本走 `analyze_text`；V028 保存 `documents.ir_json`、
  `document_chunks.chunk_kind/parent_chunk_index`；parent 不写向量，
  child 写 Qdrant/ES；检索回填 `parent_text`。
- **P1 ACL 统一**：V028 `document_acl`；Connector 同步双写该表；人工上传可
  通过 `GET/PUT /api/documents/{id}/acl` 设置；检索优先读显式 ACL，
  无记录时回退旧的 `data_source_records.acl_json`。
- **P2 连接器异步**：`IPX_CONNECTOR_SYNC_MODE=inline|async`；`?mode=async`
  提交 Temporal 并返回 202。
- **P2 事件平面**：新增 `IPX_OUTBOX_TRANSPORT=split`，文档/连接器事件走
  Kafka，飞书/审批留在 RabbitMQ；默认仍为 Rabbit。
- **P2 可观测性**：新增 outbox 死信、Feishu 死信、连接器同步耗时/失败指标，
  并补 Prometheus 告警。

本轮新增/更新用例：`test_document_intelligence`、`test_ingestion_pipeline`、
`test_document_acl`、`test_data_sources`、`test_eventbus`。
全量验证：**362 passed, 2 skipped**；契约、Compose config、`compileall`、
`git diff --check` 通过。

真实 Compose 冒烟：`scripts/e2e_smoke.py` 打通
`edge → API → filesystem Connector → 摄取 → Qdrant → 查询/引用/ACL`。
最新一轮在 `IPX_DOCUMENT_IR=native`、bge-m3（1024 维）、Elasticsearch 词法、
DeepSeek 真实回答下通过：同步 1 篇 3.4s，`answer.mode=llm` 且引用 1 条；
10 次查询 / 3 并发 / 0 错误，p50≈0.89s、p95≈1.58s；`--fault-qdrant` 停
Qdrant 后仍由 Elasticsearch 词法返回引用，恢复后健康。过程中修掉两个缺陷：
ES 词法按列表位置而非 `chunk_index` 建索引（IR 子块从 1 开始时命中被丢弃）、
Compose 给 `IPX_LITELLM_BASE_URL` 设默认值导致聊天误走不存在的 LiteLLM。
详见 [E2E 冒烟](engineering/e2e-smoke.md)。

## Connector Hub Phase 1（2026-11-29）

按「吸收算法与设计、原生实现」的策略，完成企业数据接入第一批：

- 源码研究：Onyx（MIT，`ee/` 除外）、Airbyte Python CDK（MIT）、
  Meltano/Singer SDK（Apache-2.0）、rclone（MIT），并记录 Nango（Elastic 2.0）
  与 Debezium（Apache-2.0）的边界，见
  [研究报告](research/connector-projects-study.md)。
- 新增原生 Connector Hub SDK（`packages/connector_hub`）：Connector/Sink/State
  协议、增量同步引擎、检查点、删除检测、ACL、注册表，以及本地目录、S3
  （RustFS/MinIO）、GitHub 仓库、飞书 Wiki、WebDAV 与 PostgreSQL 查询连接器。
- 新增 V026：`data_sources`、`data_source_sync_runs`、`data_source_records`
  （RLS + 迁移双份同步），并接入 `services/connector_hub` 与
  `DatabaseSink`（文本/PDF → documents → 可选内联索引）。
- 新增 V027：`oauth_connections`。OAuth 2.0/PKCE 授权、state HMAC 签名、
  token Fernet 加密与自动刷新；GitHub 连接器可直接使用
  `oauth_connection_id` 而不是长期 Token。
- 飞书 Wiki 支持可选协作者权限同步（user/group 映射，未映射时 fail closed）。
- 新增管理 API：`/api/data-sources` 的 CRUD、立即同步、Temporal 异步同步、
  运行历史、已同步对象列表（管理员、租户隔离、审计），以及管理页
  `/data-sources`（含 OAuth 入口）；`/api/oauth/connections` 与公开回调
  `/api/oauth/callback`。
- 新增 Temporal 工作流/Worker（`ipx-connector-sync`）与
  `scripts/schedule_connector_sync.py --cron` 周期调度。
- 新增文档级 ACL：数据源 `acl_json` 在检索结果进入 LLM 前过滤（user / 角色 /
  部门），覆盖知识库问答、MCP 工具与内置检索。
- 新增 Kafka 变更事件 `ipx.connector.document.changed.v1` 与消费示例
  `scripts/connector_event_consumer.py`。
- 新增可选 Debezium `cdc` Compose profile（默认不注册 connector）。
- 设计文档：[Connector Hub](architecture/connector-hub.md)。

本轮验证：`pytest -q tests/test_connector_hub.py tests/test_data_sources.py
tests/test_document_acl.py tests/test_oauth.py tests/test_connector_event_consumer.py`
→ **35 passed**。已知边界：Debezium 仅提供可选 profile 与说明，未自动注册
connector；飞书权限同步需要在应用中开通 Drive 协作者读取权限；数据库连接器
为轮询而非日志 CDC。

## 开源技术吸收：Document Intelligence Phase 1（2026-11-29）

集成策略从「部署开源项目」调整为「吸收算法与设计并原生实现」，见
[吸收策略](architecture/open-source-absorption.md)。第一批交付：

- 完成 MinerU 源码研究（commit `097de7f`）：分级 effort、原生文本表格优先、
  规范化、阅读顺序、标题层级与许可证边界，见
  [研究报告](research/mineru-source-study.md)。MinerU 实际是 Apache-2.0 +
  附加条款，不是 AGPL，已修正旧文档。
- 新增 IPX 原生 Document Intelligence（`packages/document_intelligence`）：
  `IPXDocumentIR`、pypdf 文本层、标题/段落/页眉页脚、XY-cut 阅读顺序、
  文本层表格、规范文本与 Markdown、结构感知父子块、可选 Tesseract OCR、
  PDF 检查脚本 `scripts/document_ir.py`。
- 设计文档：[Document Intelligence](architecture/document-intelligence.md)，
  包含 Phase 2 接入既有摄取链路、V026 IR/父子块持久化与回滚方案。

本轮验证：`pytest -q tests/test_document_intelligence.py` → **11 passed**。
尚未接入生产摄取链路，默认行为不变。

## WP13 开源集成（2026-11-29）

九项集成全部采用「代码接入层 + 可选 Compose profile」，默认关闭；身份仍由
Java Identity 唯一签发，数据库仍只有 PostgreSQL。逐项说明见
[集成文档总览](integrations/README.md)。

| 集成 | 落地内容 | 主开关 | profile |
|---|---|---|---|
| Kafka | `services/eventbus`、outbox/摄取 Worker 双传输、V025 之前的迁移无改动 | `IPX_KAFKA_BROKERS` | `events` |
| MinerU / Docling | `services/api/parsers`，外部 HTTP 解析，失败回退原生 | `IPX_PARSER_MINERU_URL` / `IPX_PARSER_DOCLING_URL` | `parsing` |
| LiteLLM | `provider_chain()` + `FallbackChatClient`，主备模型 | `IPX_LLM_PROVIDER=litellm` | `models` |
| OpenTelemetry | 检索/LLM/MCP span、消息 `traceparent` 续接、metrics 管道 | `IPX_OTEL_ENABLED` | `observability` |
| RAGFlow | 启动期按租户幂等登记 MCP server + 检索工具 | `IPX_RAGFLOW_ENABLED` | 远端 |
| n8n | `WebhookPublisher`，outbox 事件推送 | `IPX_OUTBOX_TRANSPORT=webhook` | `automation` |
| Haystack | `scripts/retrieval_benchmark.py` 离线 A/B（不引入运行时依赖） | 脚本参数 | 无 |
| 知识图谱 | V025 三表 + 实体抽取 + 一跳邻居扩展 | `IPX_GRAPH_ENABLED` / `IPX_GRAPH_RETRIEVAL_ENABLED` | 无 |

本轮验证：

| 检查 | 结果 |
|---|---|
| `pytest -q` | **310 passed, 2 skipped**（跳过项为需要真实 Kafka broker 的往返用例与既有可选用例） |
| `python3 scripts/validate_contracts.py` | 通过（3 Schema、23 个控制器操作、protobuf） |
| `go test ./...`（gateway、feishu-connector） | 通过 |
| `mvn -B -q test`（identity-java） | 通过 |
| `docker compose ... config --quiet` | 通过 |
| `git diff --check` | 通过 |

边界：Kafka、MinerU、Docling、LiteLLM、RAGFlow、n8n 只完成代码与编排接入，
未在本机实际拉取镜像或联调（缺镜像/凭据）；知识图谱只做一跳共享实体扩展，
不做实体消歧与多跳推理。

## 文档版本对比（2026-11-29）

「这份文档有什么变化」从「无法判断」变成真实能力。版本本来就存在（同名文件重新
上传即新增一行 `documents`，旧版本的 chunk 按 `document_id` 保留），缺的只是读取与
比较。

- `services/api/document_diff.py`：以 chunk 为单元的差异内核（纯函数）。句级 diff
  更细，但无法把一句变化映射回可点击的引用；chunk 自带页码与索引。比较前先剔除
  页眉/水印：跨片段重复出现的短行按「两版合并后的出现次数」判定，保证两侧用同一
  组噪声，不会因 chunk 数量不同而出现伪差异。
- `services/api/document_versions.py`：版本链、按版本取 chunk、缺省版本（缺
  `to_version` 取最新，缺 `from_version` 取前一版，即「最近一次改动」），以及
  `resolve_target`——没有 `document_id` 时按文件名定位，再退化为「知识库内唯一有
  多版本的文件」。
- `GET /api/documents/{id}/versions` 与
  `GET /api/documents/{id}/versions/{from}/diff/{to}`，走 `_require_document_read`
  的 ACL，跨租户一律 404。
- 内置工具 `compare_versions`（`transport=builtin`），随快照/审计同源返回
  `answer`、`citations`、`changes`。V041 为存量租户补工具定义并绑定默认知识助手，
  新租户由 `seed_agent_platform` 直接创建；两处 schema 与描述必须逐字一致。
- 规划器修正：`deterministic_plan` 原来在「没有任何词法匹配」时选第一个工具，绑定
  新工具后会按名称排序劫持所有普通问答。现在兜底优先选择声明了 `question/query`
  入参的工具；并且**没有必填参数的工具需要至少两个词面 token 才算匹配**（中文按字
  分词，"差旅报销"与"修订差异"共用一个"差"字不足以选中对比工具），这类工具也不再
  被当作"可派生"而提到计划首位。

本轮验证：

| 检查 | 结果 |
|---|---|
| `pytest -q` | **536 passed, 2 skipped** |
| `tests/test_document_versions.py` | 9 passed（差异内核、去水印、API、工具定位） |
| 两份 V041 迁移 | 内容一致 |

边界：只做 API 与 Agent 工具，文档详情页暂无版本对比入口；表格被拉平的问题需
`IPX_DOCUMENT_IR=on` 重建索引后才会改善，本次未改动摄取链路。

## IPX Team 协作 API：数据库 / Temporal 双引擎（2026-11-29）

协作（`/api/collaborations`）现在有两种执行引擎，HTTP 契约完全相同，由
`IPX_COLLABORATION_ENGINE` 选择（默认 `database`）：

- 请求体、任务图校验、能力匹配与响应装配收敛到
  `services/api/routers/collaboration_models.py` 一处，两条路由只共享、不复制；
- Temporal 版（`collaboration_temporal.py`）在 HTTP 层只启动工作流、发信号、查状态，
  从不写 `collaboration_runs`；列表读工作流 Activity 维护的读模型，多副本下没有第二写入者；
- 信号尾部固定为 `command_id, actor`：前者用于回查「被接受还是被拒绝」，后者进审计；
  业务拒绝仍是 400/404/409，非法任务图 422，尚未处理的命令返回 `accepted=true` 而不是报错；
- 响应结构对齐：两种模式都返回 `version`、`ready_tasks`、`terminal`，推进类接口都在
  `result` 里给出与领域对象一致的载荷；
- 审计唯一写入路径 `services/api/audit_log.py`：数据库模式在请求事务里写，Temporal 模式
  与快照在同一个 Activity 事务里写；事件 ID 由租户+资源+业务键确定性派生，
  Activity 重试不会产生重复行；
- Compose 新增 `collaboration-worker`（`services.team.worker`，队列 `ipx-collaboration`，
  profile `workflow`），api 服务补齐引擎与队列两个环境变量。

本轮验证：

| 检查 | 结果 |
|---|---|
| `pytest -q` | **527 passed, 2 skipped** |
| `pytest -q tests/test_collaboration_api.py tests/test_collaboration_temporal_api.py tests/test_collaboration_audit.py` | **20 passed** |
| 默认模式下 `services.team.client` 是否被 API 导入 | 否（Temporal SDK 不进默认 HTTP 进程） |
| `compose.yaml` 解析与 `collaboration-worker` 命令 | 通过 |

边界：Temporal 路径用替身客户端验证了 HTTP 语义与审计，未连接真实 Temporal Server
联调；`cancel` 仍只有工作流信号，没有对外端点。

## 当日核对（2026-11-29 · 本节为最新状态）

### 1. 身份：Java Identity 是唯一种子方

- Python `/api/auth/register|login` 改为薄代理：请求转给 identity，响应映射回
  `access_token` / `tenant_slug` / snake_case `user`；`services/api/security.py` 只剩验签。
- 自签 HS256（`issue_token`）、`hash_password`、`verify_password` 已从生产代码删除；
  注册时 Java 写租户、用户与 admin 角色，Python 只补 `agent_definitions` 默认数据。
- 新增 `POST /api/v1/internal/tokens`：服务方用 `IPX_INTERNAL_HMAC_SECRET` 对
  `timestamp.tenantId.userId` 签名换取短期用户票；飞书 worker 与审批 smoke 脚本改用此路径，
  不再持有任何签发密钥。契约 `contracts/openapi/identity-v1.yaml` 已同步（23 个操作）。
- 测试侧 `tests/conftest.py` 提供与 Java 同形的 `issue_token` 和 `register_account`，
  避免测试再造一套签发逻辑。

### 2. 数据：PostgreSQL 是唯一后端

- 删除 SQLite 运行分支：`sqlite3`、`PRAGMA`、`initialize()` 建表、`DB_PATH`、
  `INSERT OR IGNORE` 正则翻译全部移除；`IPX_DATABASE_URL` 未配置时直接报错启动。
- `initialize()` 改为校验 `flyway_schema_history` 版本 ≥ V028，schema 只由 Flyway 维护。
- 查询仍写 `?` 占位符，但只保留一个 `_to_pyformat` 适配函数；JSONB 参数改为按类型
  （`dict`/`list` → `Jsonb`）适配，uuid 列按文本加载，避免 `UUID` 对象流入 JSON 响应。
- 所有 `is_postgres()` 分支删除：飞书 scope/卡片查询统一走 SECURITY DEFINER 函数，
  reconcile/outbox-relay 不再接受 `postgres=` 参数。
- 测试改为真库：`IPX_TEST_DATABASE_URL`（默认 `postgresql://...:55432/ipx_test`），
  `conftest` 自动建库、执行 V001–V024、每个用例前 TRUNCATE；CI 增加 `postgres:17` service。
- `scripts/migrate_sqlite_to_postgres.py` 删除（已无 SQLite 数据源）。

### 3. 本轮验证

| 检查 | 结果 |
|---|---|
| `python3 -m pytest -q` | 269 passed（PostgreSQL，含 RLS 用例） |
| `python3 scripts/validate_contracts.py` | 通过，23 个控制器操作与契约一致 |
| `go test ./...`（gateway、feishu-connector） | 通过 |
| `mvn -B test`（identity-java） | 通过（新增内部 HMAC 校验单测） |

## 历史记录（2026-11-28 及以前）

以下章节按时间倒序保留各阶段实施记录；其中出现的"业务数据仍写 SQLite"
"PostgreSQL 未启用"等描述是**历史状态**，不再代表当前代码。

## 当日最终核对（2026-11-28）

本节记录**当前代码与实跑环境**的真实状态。以下章节按时间倒序保留了各阶段的实施记录；
其中出现的"业务数据仍写 SQLite""PostgreSQL 未启用"等描述是**历史状态**，不再代表当前代码。

### 1. 数据后端：PostgreSQL 已是唯一业务库

- `/api/health/ready` 实测返回 `{"status":"ready","backend":"postgresql"}`。
- Compose 中全部 Python 服务（`api`、`mcp-server`、`feishu-worker`、`ingestion-worker`、
  `outbox-relay`、`reconcile`、`approval-worker`、`agent-worker`、`workflow-worker`）
  的默认 DSN 都是 PostgreSQL；
  `IPX_DATABASE_URL` 一旦设置，SQLite 分支即被禁用，SQLite 只作为单元测试后端。
- Flyway 在本地 PostgreSQL 已迁移到 **V024**（API 启动硬性要求 V023 以上）。

### 2. 远端 MCP 工具 + 两人审批：端到端实测通过

链路：注册远端 MCP Server → 发现两个工具 → Agent 绑定 → 提问 → 两步计划 →
高风险工具暂停 → 另一管理员审批 → Worker 执行 → run 完成。

```text
1) plan: crm_customer_lookup(completed) -> crm_customer_report(waiting_approval)
2) decision: decision_accepted
3) run: completed
   answer: 客户 C-10086 等级 VIP，经营分析报告已生成
   execution: report completed {'level': 'VIP', 'customer_id': 'C-10086'}
```

关键点：第二步的 `level` **不是模型编的**，而是第一步 `crm_customer_lookup` 输出的
`structuredContent.level` 按字段名回填；模型幻觉出的 `level: "A"` 在计划阶段即被丢弃。

### 3. 本轮修复的缺陷

| 缺陷 | 影响 | 修复位置 |
|---|---|---|
| JSON Schema 只校验类型，不校验 `enum`/`pattern`/数值边界 | 非法参数直接发往远端，run 以远端错误失败 | `agent_runtime/remote_mcp.py` |
| 跨步骤取值只查 MCP 结果顶层 | `structuredContent` 里的字段永远取不到，依赖交接形同虚设 | `agent_runtime/orchestrator.py` |
| 占位符只认 `{{step.field}}`，且解析失败时保留原文 | `{step1.data.level}` 被当作字面量发给远端 | `orchestrator.py` |
| LLM 计划未经 schema 复核就执行 | 幻觉参数/缺失必填参数导致运行失败 | `agent_runtime/planner.py` |
| `make_executor(...)` 传入 `secret` 函数而非密钥 | 远端调用必抛 `AttributeError`，被幂等层掩盖为 UNCERTAIN | `api/routers/agent.py` |
| `RemoteMcpClient` 发送裸 token | bearer 模式服务端一律拒绝（`missing bearer token`） | `remote_mcp.py` |
| 审批活动把结果 JSON 直接当答案 | 用户看到原始 MCP 信封 | `approval_workflow/activities.py` |
| 飞书多轮测试未隔离数据库 | 测试读进程继承的旧 SQLite 而失败 | `tests/test_feishu_connector.py` |

### 4. 本轮验证

| 检查 | 结果 |
|---|---|
| `pytest -q` | **270 passed** |
| `validate_contracts.py` | 3 JSON Schema + OpenAPI + protobuf 通过 |
| `/api/health/ready` | `backend: postgresql` |
| 远端 MCP 审批闭环 | 通过（见上） |
| 七语言 MCP 一致性 | 本轮未重跑；既有记录 9/9（`make test-mcp-examples`） |
| Java Identity / Go Gateway | 本轮未重跑 |

### 5. 仍未完成（不要视为已交付）

1. **真实飞书应用联调**：卡片回调、群绑定与真实消息回复只有 stub 级验证，缺应用凭据与公网回调。
2. **文档解析面**：仅 TXT/Markdown/可提取文本 PDF；扫描件 OCR、Office、表格结构化未实现。
3. **Web 端**：已迁到 React + TypeScript 工程（`web/`），但功能面仍与旧页面等价；
   Workflow Studio 是 JSON 编辑器而非拖拽画布，审批与 MCP 工具管理仍只有 API。
4. **DAG 工作流**：只调度内置数据节点，不支持任意代码/MCP 工具；补偿是状态标记，不回滚外部副作用。
5. **生产验证证据**：缺压测、SLO、备份恢复演练；K8s 清单仅覆盖 namespace/secret/api/edge/jobs。

### 6. Web 工作区迁到 React + TypeScript（2026-11-29）

- 新增 `web/`：Vite 7 + React 19 + TypeScript，构建产物输出到 `services/api/static`，
  API 继续托管 `/` 与 `/static/*`，无新增部署单元。`make web` 构建，`make web-dev` 热更新。
- 组件拆分：`AuthPanel`（注册/登录）、`Workspace`（知识库列表/创建/筛选）、
  `KnowledgeBaseDetail`（上传/下载/删除/问答轨迹/引用）、`AdminWorkspace`（组织/审计/Workflow Studio）。
- 上传仍是三步直传：`presign` → 浏览器 `PUT` 到 RustFS → `complete`，校验 SHA-256 落在服务端。
- 视觉层重做为统一的 `web/src/app.css` 设计系统（深色侧栏 + 渐变品牌块、卡片阴影与悬停抬升、
  `focus-visible` 焦点环、文档状态徽章、对话气泡与引用卡、概览指标条、骨架与空状态、移动端断点）；
  旧 `services/api/static/styles.css` 单行样式已被 Vite 产物取代。

本次同时修掉三个"重新部署就会踩"的环境缺陷：

| 缺陷 | 症状 | 修复 |
|---|---|---|
| `api.Dockerfile` 未 `COPY packages` | 重建镜像后容器启动即 `ModuleNotFoundError: packages` | 补 `COPY packages ./packages` |
| `tests/conftest.py` 改写共享集群的 `ipx_app` 密码 | 跑一次 `pytest`，所有运行中的服务立刻 `password authentication failed` | 改用 `SET ROLE` 的 `runtime_connection()`，不再触碰角色密码 |
| PostgreSQL init 脚本不更新已存在角色的密码 | 改过 `POSTGRES_PASSWORD` 后 `ipx_app` 永久不匹配 | init 脚本追加幂等 `ALTER ROLE ... PASSWORD` |

验证：`pytest` 353 passed / 2 skipped（连上 PostgreSQL 测试库后，之前被跳过的集成用例已全部执行；
`test_connector_hub` 在全量首跑时偶发失败一次，复跑不复现，属既有测试隔离问题，待单独处理）；
`/api/health/ready` 200；
`/` 返回 Vite 产物；组织、审计、工作流、知识库、文档、工具、飞书映射等端点在 edge 上逐个探活 200；
工作流 DAG 实跑 `SUCCEEDED`（`sum = 17.0`）。

## 边缘代理与 DeepSeek 接入（2026-11-28）

- **nginx 边缘代理**（`deployments/nginx/nginx.conf`，Compose 服务 `edge`）：API 不再
  绑定宿主端口，只 `expose`，由 nginx 统一发布 `${IPX_API_PORT}`。上游 keepalive、
  `proxy_next_upstream` 故障转移、`X-IPX-Upstream` 响应头标注实际副本。
  实跑 3 副本各 10/10/10 均匀轮询；`make scale-api N=3` 一键扩容并 reload。
- **DeepSeek 接入**：`.env` 的 `DEEPSEEK_*` 凭据映射到 `IPX_CHAT_*`，模型
  `deepseek-flash`，`IPX_PLANNER_MODE=auto`。实测一次 Agent 运行：planner 300→201
  tokens（2.1s），answer 120→11 tokens，`model_usage` 分别记为 `planner` 与 `answer`。
- **MCP 服务补模型配置**：`knowledge_search` 由 MCP 服务执行，缺 `IPX_CHAT_*` 时
  回答会退回摘录；已补齐，复跑返回 LLM 答案「员工年假为每年十五天 [1]」。

## 五个交付缺口收口（2026-11-28）

1. **数据路径统一**：Python API 与全部 Worker 的 Compose DSN 已是 PostgreSQL，
   `IPX_DATABASE_URL` 一旦设置 SQLite 分支即禁用；SQLite 只作为测试后端。
   实测 `/api/health/ready` 返回 `backend: postgresql`。
2. **Outbox 投递器**（新增 `services/outbox_relay`，Flyway V023）：租约领取 →
   RabbitMQ publisher confirm → 回写 `published_at`；失败指数退避，超预算写
   `dead_lettered_at`。实测单条事件投递成功；双副本并发下 10 条事件恰好投递
   10 次、队列计数 11（含先前 1 条），无重复。
3. **检索主链路**：hybrid 检索已用 Qdrant 稠密召回 + BM25/ES 词法召回 + RRF 融合
   + rerank，Qdrant 集合 `ipx_chunks_1024` 实存 26 个向量点，链路已在主路径上。
4. **LLM 规划器**（新增 `services/model_gateway/planner.py`）：把绑定工具的
   Function Calling Schema 交给模型，输出结构化计划；步骤按注册工具白名单过滤，
   失败/不可解析时回退确定性规划器。`IPX_PLANNER_MODE=auto|llm|deterministic`。
5. **生产化**：`/api/model-usage` 租户级 Token 报表（`planner`/`answer` 均记账）；
   可选 OpenTelemetry（`IPX_OTEL_ENABLED`，未安装 SDK 时零开销降级）；
   Redis 共享熔断状态（实测跨进程可见）；网关补齐 6 组 Go 测试；
   API 第二副本实跑并与第一副本共享 PostgreSQL 数据。

验证：`pytest` 225 passed；`go test ./...`（gateway）通过；Flyway 迁移至 V023。

## PDF 页码引用（本地实装）

- Flyway V021 为文档片段增加真实 PDF 页范围；摄取时用原文件逐页提取，并且只在重解析文本与已存文本完全一致时写入页码。
- PDF 按页切分，避免单个检索片段跨页；API、Web 引用和飞书来源显示页码。现有飞书政策 PDF 已重建为 23 个片段，23 个均有页码，跨页片段为 0；Qdrant 中的对应向量点为 23 个。
- 扫描件 OCR、表格结构化解析以及无页码来源的推断仍未实现；不会虚构页码。

## 数据库统一（本地运行路径已切换）

- 业务服务的 Compose 默认 DSN 已统一为 PostgreSQL；Flyway V020 已应用，正式租户和飞书测试 PDF 已从 SQLite 导入，旧库与备份保留。
- PostgreSQL API 的登录、知识检索、Agent 执行及 RLS 双租户隔离已实测。飞书 Worker 已在新库下读取绑定会话；切换后的真人消息回复仍待验证。
- 详细迁移、检查和剩余限制见 [数据库统一实施记录](engineering/database-consolidation.md)。本页后续旧阶段描述是当时的历史状态。

## 2026-11-28 Web Workflow Studio 接入

- 管理员 Web 界面现可通过 Bearer API 创建工作流、发布不可变版本、启动 Temporal 执行、查看运行历史及节点输入输出状态。编辑器采用 JSON 定义与本地 JSON 检查；尚非拖拽式可视化节点编辑器。
- 新增租户隔离的工作流列表和运行历史 API。运行创建者可查看自己的运行，租户管理员可查看同租户运行。
- 验证：工作流相关测试 5/5、JavaScript 语法、Python 编译检查、契约验证通过。全量 pytest 遇到 sandbox 禁止 localhost socket bind：41 passed、84 skipped、4 个 socket 测试 setup errors、1 个依赖本地端口的测试失败；本轮 Docker daemon 同样不可访问，无法进行浏览器/容器视觉验收。
- 未解决的架构缺口：Python API 和 Temporal Workflow Worker 仍使用 SQLite；Java Identity/Flyway 使用 PostgreSQL。此次没有实现统一 PostgreSQL/RLS repository，也不代表生产验收完成。

## WP11.11 DAG Workflow Engine

- 已实现租户工作流创建、不可变版本发布、启动和运行查询 API；编译器验证节点、依赖、循环、重试/超时及条件来源。当前只注册安全内置数据节点，不运行任意用户代码或 MCP 工具。
- Temporal `ipx-dag-workflows` 队列负责并行层调度和 Activity 重试；节点输出与状态写入 SQLite，成功结果可在 Activity 重投时复用。失败节点完成重试后，按逆序调用已成功节点声明的补偿动作。
- PostgreSQL Flyway V016 已实际执行；本地 PostgreSQL 到版本 016。Compose `workflow-worker` 启动正常。
- 实测 DAG：CRM=10 和 ERP=7 并行，SUM=17，条件分支写出 `approved`；API 查询状态为 `SUCCEEDED`。测试脚本：`scripts/smoke_workflow_dag.py`。
- 验证：Python 130/130，Maven、OpenAPI/Event/Proto 契约、Compose 配置检查通过。失败+逆序补偿由本地 Activity 单测验证。
- 边界：节点/定义/Run 运行时存储仍走 SQLite，V016 PostgreSQL 表已迁移但尚未作为 Python Repository 使用；补偿目前是受限的 `mark_compensated` 数据节点状态动作，不回滚外部系统副作用。并行分支同时失败时只报告首个错误，其他已成功分支会按定义补偿。

本页后半部分保留各阶段当时的验收记录；最新实测结果见下节，早期的“Docker 不可用”记录已被本次容器验证取代。

## WP11.10 状态（阶段记录）

Temporal `ipx-agent-runs` 队列、独立 Agent Worker、单轮 Planner 检查点、工具调用幂等记录和飞书回复去重已接入当前 Python 执行路径。Flyway V015 已在本地 PostgreSQL 17 实际迁移；Python 业务执行仍写 SQLite。Worker 停机期间提交的任务在重启后完成，完整 Python 测试 126/126 通过；七语言 MCP 一致性测试各 14/14 通过。远端写操作的业务幂等、执行中崩溃的人工核对、PostgreSQL 业务路径统一、DAG/Saga 尚未完成。详见 [WP11.10 实测记录](wp11-10-agent-recovery.md)。

## WP11.4 / WP11.5 / WP11.6 集成验证记录

本轮把 IPX 从「固定三个内置工具的 Agent 平台」推进为「可扩展的跨语言企业工具生态」。

### 1. 安全加固：内部 MCP 签名绑定身份链（已修复）

- **修复前的缺陷**：内部 MCP 的 HMAC 规范串只覆盖 `timestamp|nonce|method|path|body`，
  租户与用户身份以**未签名**请求头传输，而服务端直接信任它们写入认证主体并做租户作用域。
  后果是持有共享密钥的一方可以声明任意租户，`knowledge_search` 的租户隔离失效。
  已用仓库真实代码复现（改写 `X-IPX-Tenant-ID` 后签名原样通过）。
- **修复**：签名规范串升级为 `ipx-mcp-context-v1`，覆盖
  `tenant_id / user_id / agent_id / approval_id / timestamp / nonce / method / path / body`。
  服务端只接受新版本，并新增 `_assert_signed_agent`——工具参数里的 `agent_id`
  必须等于签名里的 Agent，堵住「参数冒充 Agent」的旁路。
- **回归证据**：正常调用通过；签名后篡改租户头 → `-32001`；缺签名版本头 → `-32001`；
  缺少版本头 → `-32001`。详见 [WP11.6 实施记录](wp11-6-remote-mcp-access.md)。

### 2. 七语言 MCP 参考工程（全部 9/9 通过）

`examples/mcp/` 下新增 Python / TypeScript / Go / Rust / Java / C / C++ 七个参考工程，
共同实现 [IPX MCP Tool Protocol v1](../examples/mcp/spec/mcp-tool-protocol-v1.md)：
JSON-RPC 2.0 over Streamable HTTP + `ipx-mcp-context-v1` 签名 + 同一个 `crm_customer_lookup` 工具。
协议规范含统一错误码（`-32001` ~ `-32005` 为 IPX 扩展）。

```text
python       PASS 9/9      go            PASS 9/9      c   PASS 9/9
typescript   PASS 9/9      rust          PASS 9/9      cpp PASS 9/9
java         PASS 9/9
```

一致性测试 `scripts/test_mcp_consistency.py`（`make test-mcp-examples`）对每种语言
跑同一组 9 项断言，其中两项是安全断言：签名后篡改租户头、缺少签名版本头，均必须返回 `-32001`。
详见 [WP11.5 实施记录](wp11-5-multilanguage-mcp-sdk.md)。

### 3. 企业工具注册中心与 MCP Gateway

- **Flyway V013**：新增 `mcp_servers` / `tool_definitions` / `agent_tool_bindings` /
  `tool_executions` / `tool_approvals`，全部开启 RLS 租户隔离。
- **Flyway V014**：为 `mcp_servers` 增加健康状态、熔断截止时间、协议版本、发现工具等字段。
- **Java Tool Registry API**：`POST /api/v1/tools` 动态注册工具（Schema 校验、Endpoint 白名单校验、
  版本管理）、`PUT /api/v1/agents/{agentId}/tools/{toolId}` 绑定、`GET /api/v1/mcp-endpoints` 端点健康查询。
- **Python MCP Gateway**：注册 → 探活（`initialize` + `tools/list`）→ 同步工具 →
  熔断管理（连续失败 3 次熔断 60 秒）→ 参数按 Schema 校验 → 代理调用 → 审计记录**实际工具版本**。
- **动态工具选择**：按 Agent 绑定动态生成 Function Calling Schema，
  提供可注入的 planner 接口与确定性选择器（词法打分），远程工具调用已接入 Agent 运行链路。
- 详见 [WP11.4 实施记录](wp11-4-tool-registry.md)。

### 4. 实跑发现并修复：RLS 之前根本没生效

V013/V014 已在**真实 PostgreSQL 16** 上执行验证（本地实例，不依赖 Docker）。
实跑暴露了两个只有真跑才会出现的问题：

- **应用连的是超级用户，RLS 被整体绕过。** 官方 postgres 镜像把 `POSTGRES_USER`
  创建为超级用户，而超级用户绕过行级安全。而本项目把 RLS 当作租户隔离的**唯一**保证。
  实测：超级用户下租户 A 与 B 各自都能看到全部工具；改用普通角色后隔离才生效，
  跨租户 INSERT 被正确拒绝。已新增 `deployments/postgres/init/01-create-app-role.sh`
  创建 `NOSUPERUSER` 的 `ipx_app` 角色，Identity 服务改用该角色连接。
- **读方法缺少事务边界，RLS 会过滤掉全部行。** `TenantContext.set()` 用的是
  事务局部的 `set_config(..., true)`，设置与查询不在同一事务时策略取不到租户值。
  此前被超级用户完全掩盖。已为 `ToolRegistryService` 的读方法补
  `@Transactional(readOnly=true)`。

详见 [WP11.4 实施记录](wp11-4-tool-registry.md)。

### 5. 本轮实测

| 检查 | 结果 |
|---|---|
| `pytest -q` | **30/30 通过**（含 Gateway 端到端：真实启动参考 MCP Server） |
| `make test-mcp-examples` | **7/7 语言通过**，每种 9 项断言 |
| `mvn -o test`（identity-java） | **8/8 通过**（3 既有 + 5 新增 `EndpointValidatorTest`） |
| `python3 scripts/validate_contracts.py` | 通过 |
| **PostgreSQL 16 实跑 V001–V005、V013、V014** | **全部成功**，RLS 与复合外键验证通过 |
| RLS 跨租户隔离（普通角色） | 读隔离正确，跨租户写入被拒 |
| `cargo build --release`（Rust 参考工程） | 通过 |
| `go build`（Go 参考工程） | 通过 |
| `cc` / `c++ -std=c++20`（C / C++ 参考工程） | 通过 |
| `docker compose config --quiet` | 通过 |

**本轮未验证**：Docker daemon 仍不可达，因此 Compose 全栈未实启，
`01-create-app-role.sh` 只在本地 PostgreSQL 验证过；端点探活为按需触发，
尚未接入 60 秒周期调度；OpenTelemetry 分布式追踪未接入；熔断状态在多副本部署下
需 Redis 或数据库锁统一。

### 6. 仍然存在的最大集成缺口

Java/PostgreSQL 身份与工具注册中心，与 Python/SQLite 业务运行时仍是两条数据路径。
本轮新增的 MCP Gateway、工具版本与健康状态同时存在于两侧，
**生产部署前必须合并**，否则两侧注册的工具集合会不一致。

## 历史集成验证（2026-11-28 早于 WP11.4）

- 本地 Compose `core` + `workflow` 已启动；Flyway 在真实 PostgreSQL 中迁移成功，Java Identity、Python API、Temporal、审批 Worker、MCP Server、RabbitMQ、RustFS、Go Feishu Connector 均达到启动状态。
- Java Identity 修复 refresh session 写入 `Instant` 时 PostgreSQL JDBC 无法推断类型的错误，改用 `Timestamp`；Maven 测试通过。HTTP 双租户实测完成注册、登录、知识库创建，租户 A 越权登记租户 B 文档返回 404。复测脚本：`scripts/smoke_identity_postgres.py`。
- Temporal 审批链路完成 HIGH 风险 `knowledge_search` 的创建、等待、审批 Signal、参数快照执行及审计；等待时重启审批 Worker 后仍能完成。复测脚本：`services/approval_workflow/smoke.py`。
- 修复 Feishu worker 在 RabbitMQ 上声明默认 exchange 导致循环崩溃的问题；Go Connector 单元测试通过。Python 全量测试 15/15，Compose 配置检查通过。
- MCP Server 同步改为保留历史工具与绑定；Schema 或描述变化时创建新版本并迁移绑定，远端移除的工具禁用。Python 全量测试现为 16/16。尚未用多语言远端 MCP Server 做端到端验收。
- **未解决的集成边界**：Java/PostgreSQL 身份库与 Python/SQLite 业务及飞书映射仍是两条数据路径；未用真实飞书应用完成卡片发送和回调；外部写操作 MCP 的多语言端到端执行、工具版本发布/回滚策略尚未验收。不能将当前状态称为整个 IPX 项目完成。

## 阶段交付快照（早期，已被顶部的当日核对取代）

项目已从空目录建立为 Git 管理的 Monorepo，并实现第一条可运行的知识问答闭环原型。

| 模块 | 状态 | 已完成内容 |
|---|---|---|
| Phase 0 工程基础 | 已完成基础版 | Git、目录约定、配置样例、Python 项目配置、Makefile、Docker Compose |
| Phase 1 身份基础 | MVP 版 | 企业租户注册、登录、密码哈希、签名访问令牌、租户数据范围 |
| Phase 1 组织与权限 | 基础版 | 租户管理员角色、组织记录与管理员审计日志 |
| Phase 2 知识管理 | MVP 版 | 知识库管理、文档管理及版本记录 |
| Phase 3 文档处理 | 初版 | UTF-8 TXT/Markdown 与可提取文本的 PDF 上传、解析、分块 |
| Phase 4 检索 | 初版 | BM25 + 字符相似度本地检索，返回引用及分项评分 |
| Phase 5 RAG | 原型 | 检索片段拼接式回答；尚未接入 LLM、向量库或重排器 |
| Web 工作区 | MVP 版 | 中文注册/登录、知识库管理、上传文档、问答与引用展示 |
| Engineering Baseline | 初版 | 服务边界、协议、数据隔离原则与发布门禁 |
| WP02 Identity | 基础联调完成 | SQL 基线、RLS、Go 网关、Java Identity；真实 PostgreSQL 中双租户 HTTP 隔离实测通过 |
| WP03 Identity | 基础联调完成 | Spring Security、租户注册/登录、BCrypt、HS256 JWT、refresh rotation、重放撤销、logout、me；PostgreSQL 注册/登录/隔离 HTTP 实测通过 |
| WP04 Organization | 第一轮 | 多租户组织、部门层级/递归树、部门成员角色与审计接口；管理能力继续完善中 |
| WP05 Knowledge | 第一轮 | Java 知识库/成员 ACL/文档元数据登记与 outbox；真实 PostgreSQL 验证待执行 |
| WP06 Object Storage | 第一轮 | RustFS S3 适配、预签名上传/下载、文档对象校验与清理；容器联调待执行 |
| WP07 Hybrid Retrieval | 未落地到当前代码 | 当前仓库检索仍为本地 BM25 + 字符重合；Qdrant/Elasticsearch、Java HMAC Retrieval 调用未发现实现 |
| WP08 Agent Runtime | 第一轮 | 持久化同步 Agent Run/会话/步骤、只读工具白名单、MCP JSON-RPC 搜索入口；LLM/LangGraph/异步恢复待实现 |
| WP09 MCP Tool Platform | 第一轮可运行骨架 | 官方 Python MCP SDK Streamable HTTP 服务、HMAC 身份边界、工具绑定/审批/审计 API 与外部 MCP 目录同步；SQLite 开发存储，Java/PostgreSQL 正式管理面待接入 |
| WP10 Feishu Connector | 第一轮 | Go webhook、Python worker、Java 绑定管理接口和 Flyway V005；Java 绑定库尚未接入 worker，真实飞书联调待完成 |
| WP11 Temporal/人工审批 | 本地闭环已实测 | 官方 Python SDK 的等待/Signal Workflow、独立 Worker、审批 Activity；Compose 中的 MCP 高风险工具创建审批，Signal 后按快照执行，仍使用 Python/SQLite 身份数据 |
| WP11.2 风险门禁 | 本地闭环已实测 | HIGH/CRITICAL 执行前拦截、租户/用户/Agent/工具/参数审批快照、MCP 服务端拒绝、Temporal 执行；外部写工具和一次性 grant 尚未实测 |
| WP11.3 飞书审批卡片 | 本地链路 | 指定审批人、脱敏卡片、Go 验签回调、点击者映射与审批 API；Java/PostgreSQL 身份源及 Temporal 恢复执行未接通 |

### 2026-11-28 持续实现

- 新增受限工具注册表与可追踪的知识检索 Agent 调用链：计划、工具调用和引用会随响应返回。
- 新增 Agent 工具目录 API 与知识库 Agent API。
- 增加非 root 用户运行的 API Docker 镜像，并将 API 纳入 Compose，可持久化 SQLite 开发数据。
- Web 问答界面改为调用 Agent 接口，展示步骤轨迹、答案和文档引用。
- 检索排序升级为 BM25 与字符相似度融合，并返回分项评分。
- 增加租户管理员角色、组织查询/创建与管理员审计日志接口。
- 同名文档上传形成保留式版本，记录版本号、状态和 SHA-256 校验和。
- Engineering Baseline：新增服务职责图、身份 ER 模型、PostgreSQL RLS 迁移、Identity protobuf/OpenAPI 与文档上传事件契约。
- WP02：新增 Go Gateway HTTP 代理入口，包含 identity/knowledge 路由、health endpoint、请求体大小上限和上游错误处理。
- Go Gateway `go test ./...` 编译通过（当前无 Go 测试用例）。
- WP02 未完成：Java Spring Boot Identity Service、JWT/OAuth2、Repository、PostgreSQL 集成与跨租户安全测试。
- Agent 在早期提交中是确定性单工具策略；WP08 第一轮已增加 MCP JSON-RPC、持久化对话与单步运行检查点，但尚无 LLM 规划器、多步流程和跨请求恢复。

### WP01 工程基线补齐

- 新增 `scripts/doctor.sh`、`scripts/validate_contracts.py`、开发依赖清单和 `.env.example`。
- Compose 增加 `core` profile 与 Flyway migration runner。
- 增加 GitHub Actions：契约验证、Python 编译/pytest、Go 编译、Compose 配置校验。
- 添加 3 份文档事件 JSON Schema。契约检查覆盖 3 JSON Schema、OpenAPI 3.1 YAML、protobuf 语法头。
- 本机验证：契约验证通过、Python 编译通过、Go 编译通过、Compose config 通过、pytest 通过。
- 环境限制：Docker daemon 当前不可达，Flyway 实际连库迁移尚未验证；Java 当前是可构建的 Spring Boot/Flyway 启动骨架，尚无身份业务 API。
- 增加 C17 缓冲区核心、C++20 cosine similarity、Rust RRF 检索核及单元测试；Clang 与 Rust 测试已在本机运行通过。
- 新增 Maven/Spring Boot Identity 构建骨架并接入 Flyway classpath migration；CI 增加 Java、Rust、C/C++ 构建任务。
- 增加 protoc Go/Python gRPC 生成脚本；CI 安装 protoc 与 Go 插件后生成代码。
- Docker Compose 为 Qdrant、Elasticsearch、MinIO 增加健康检查。

### WP03 Identity 第一轮（当前提交）

- Java Identity Service 实现企业注册、按 tenant slug 登录、JWT Access Token、哈希存储 Refresh Token、轮换、重放后撤销 token family、登出、当前用户/角色/权限。
- 增加 V2 refresh session 与 login attempt Flyway migration，Spring Security stateless JWT filter chain，BCrypt cost 12。
- Go Gateway 保留 `/api/...` 原始路径并代理到 Identity/Knowledge 上游；Compose 增加 Java Identity、Gateway，并等待 Flyway/健康检查。
- Maven Security/JWT 单测 2/2 通过；Go 编译、Compose config 通过。
- 未完成/未验证：Java 用户 CRUD、动态 RBAC/ABAC、限流锁定、密钥轮换/JWKS、双租户 PostgreSQL E2E；Docker daemon 不可达，迁移未实跑。

### WP04 Organization 第一轮

- 新增组织查询/创建、部门创建、Recursive CTE 部门树、部门成员添加/移除及 owner/manager/member 角色。
- JWT permissions claim 映射为 Spring authorities，组织与部门写操作同事务记录审计。
- V3 migration 增加部门父级约束与树索引，并升级已有部门成员表。
- Maven 测试覆盖 JWT 权限声明映射；真实 PostgreSQL 双租户隔离测试仍待 Docker 环境验证。

### WP05 Knowledge 第一轮

- V4 migration 建立 knowledge base、成员 ACL、document、document version、ingestion job、outbox 表及 tenant RLS。
- Java API 支持知识库创建/受权列表/成员授权、文档对象元数据登记；版本、摄取任务与上传事件在同一事务落库。
- `objectKey` 要求以 tenant UUID 为前缀；尚未实现 MinIO 预签名上传、对象存在性/病毒校验、解析和索引消费者。
- Maven 3 个 Java 单测通过；真实 PostgreSQL migration/RLS 和双租户 HTTP 测试未执行。

### WP06 Object Storage：RustFS（当前工作区）

- 已将 Compose 对象存储服务从 MinIO 替换为官方 `rustfs/rustfs`，启用 S3 API/Console、健康检查及数据/日志 named volumes；API 容器等待 RustFS healthy。
- Python API 新增 boto3 S3 adapter，区分浏览器可访问 public endpoint 与容器 internal endpoint，配置 path-style SigV4 和 bucket CORS。
- Web 新增签名上传流程：服务端生成 tenant-scoped object key 和限时 PUT URL，浏览器直传；complete 接口核对对象长度、SHA-256 metadata 与服务端重算 checksum 后解析入库。增加限时下载链接。
- 文档行记录 object key；单文档和知识库删除都先清理对应对象。历史 SQLite 数据库通过启动时的列升级兼容。
- 上传仍由 API 同步解析并写 SQLite；杀毒扫描、RabbitMQ 消费者、Office/OCR 解析、Qdrant/Elasticsearch 索引仍未实现。跨数据库与对象存储删除不具备分布式事务保证，后续应加入删除 outbox/补偿任务。
- 验证：`pytest -q` 3/3 通过；Python API 编译/导入通过；`docker compose ... config --quiet` 与 `git diff --check` 通过。Docker daemon socket 当前拒绝连接，因此尚无 RustFS 容器实启、S3 上传/下载实测或 UI 端到端验证。

### WP08 Agent Runtime：第一轮（当前工作区）

- SQLite 新增 agent conversations、runs、run steps、messages 持久化表；升级路径为既有数据库增加消息顺序字段，保留用户/租户/知识库归属。
- Agent API 现持久化同步运行步骤、工具结果、状态、会话消息和引用；新增运行详情与对话查询 API，查询范围同时受 tenant/user 约束。Web 在知识库会话内续接 conversation id 并展示历史问答。
- Tool Registry 增加 JSON Schema 基础参数检查、allowlist 和 `requires_approval` 执行门控。当前实际注册的 `knowledge_search` 是只读工具。
- 新增受 Bearer Token 保护的 MCP Streamable HTTP JSON-RPC POST endpoint：initialize、ping、tools/list、tools/call；验证 MCP Origin，只执行当前租户知识库搜索。当前 endpoint 返回 JSON，不提供 SSE 或 GET 推送。
- 验证：新增 Agent/MCP 测试后 `pytest -q` 7/7 通过；契约、Python compile、Go build、Compose config 通过。Docker 服务未实启。
- 未完成：LangGraph 编排、LLM tool planner、跨请求运行恢复/后台队列、可操作审批 API、外部业务写入工具、长期语义记忆，以及 Java Identity 到独立 Retrieval API 的签名调用链。不能将此阶段描述为完整企业 Agent 平台。

### WP09 MCP Tool Platform：第一轮

- 新增独立 `services/mcp_server`，使用官方 Python MCP SDK 暴露 Streamable HTTP `/mcp`，工具包含 `knowledge_search`、`list_agent_tools`、`get_agent_run`；父 Starlette lifespan 管理 SDK session manager。
- 内部服务只接受带时间戳、nonce、tenant/user 和原始请求体 HMAC 签名的请求；nonce 写入 SQLite 防重放，校验 Host 与可配置 Origin 白名单。tenant/user 不从 MCP tool 参数获取。
- API 提供租户工具/Agent/远端 MCP Server 注册与绑定、JSON Schema 校验、工具调用审计和审批记录；要求审批的调用先创建待审批项，并要求不同管理员批准/拒绝。远端 MCP 工具发现使用 MCP initialize/tools/list，并限制 endpoint 主机及仅引用环境变量中的 token。
- Agent 可在配置 `IPX_MCP_SERVER_URL` 后通过 MCP HTTP 调用知识工具；未配置则保持本地工具路径。
- 当前控制面与 MCP 数据服务仍是同一 Python API/SQLite schema；此前报告中提及的 Java `ToolRegistryController`、PostgreSQL V8 migration 并未出现在本仓库，不能作为已交付内容。
- 验证：官方 MCP SDK 真实握手、初始化、工具列表和授权知识搜索测试；Origin 拒绝测试。更完整结果见本轮验证记录。

### WP10 Feishu Connector：第一轮

详细实施与集成边界见 [WP10 飞书集成实施记录](wp10-feishu-integration.md)。Java `FeishuBindingController` 和 PostgreSQL V005 已加入工程；worker 当前仍读 SQLite 映射，Java 绑定表及 PostgreSQL Inbox/Outbox 尚未接入事件处理链路。

- 新增 Go webhook 服务，处理 URL challenge、验证 token / SHA-256 签名、AES-256-CBC 解密、时间窗口、2 MiB 请求上限；事件通过 RabbitMQ 持久队列发布并等待 publisher confirm 后才返回成功。
- 新增 Python worker：按 Feishu `open_id` 映射 IPX 用户；私聊只使用用户默认知识库，群聊必须存在同租户的 `chat_id` 显式绑定；把用户/租户身份签发为本地访问令牌后调用 Agent API，并通过 Feishu 消息 API 回复文字答案和来源文件名。
- 消费端按事件 ID 记录处理状态和租约，重复事件幂等确认；可重试失败经延迟队列重投，超过次数进入 DLQ。API 增加 Feishu 用户映射及群聊绑定的管理接口。
- 不包含交互卡片审批、Feishu 用户自动身份联合/SCIM、群组同步、长任务消息更新，也没有外部 MCP Server 的完整凭证保险库。需要配置飞书应用并向飞书提供 HTTPS 回调地址才能做真实联调。
- 数据仍落在开发用共享 SQLite 卷，生产部署前必须先将身份映射、幂等表、工具目录与审计迁移到 PostgreSQL，并加密存储外部密钥。

### WP11 Temporal 工作流：本地审批闭环

- 新增官方 Temporal Python SDK `ApprovalWorkflow`、独立 Worker、开发用 CLI，以及 Compose Temporal Server、独立 PostgreSQL 和 UI（`workflow` profile）。Workflow 使用 `wait_condition` 等待 Signal，超时返回 `EXPIRED`，Signal 需匹配启动时固定的参数 SHA-256 摘要。现有工具审批 API 同时保存参数摘要，决策时拒绝被篡改的参数快照。
- `/api/mcp` 已在 Compose 的 Temporal 模式下启动审批工作流；决策 Signal 由 API 发送，独立 Activity 读取原参数快照、复核工具绑定并执行。已用真实 Temporal Server、API 和 Worker 完成一次 HIGH 风险知识检索审批。Java 审批 API 尚未接入该链路；飞书卡片仍走 Python/SQLite 身份数据。
- Flyway 已在真实 PostgreSQL 容器执行完成；业务数据仍未迁移到该库。重启恢复需单独验证。详见 [WP11 实施记录](wp11-temporal-approvals.md)。

### WP11.2 工具风险门禁：第一轮

详见 [WP11.2 风险与审批门禁](wp11-2-risk-approval-gate.md)。新增高风险工具强制审批、完整操作快照摘要和 MCP 服务端拒绝逻辑。审批后经 Temporal 恢复高风险 MCP 调用仍未实现，不应视为端到端闭环。

### WP11.3 飞书审批卡片：本地链路

详见 [WP11.3 实施状态](wp11-3-feishu-approval-cards.md)。Go Connector 与 Python worker 已处理卡片发送和回调，指定审批人及参数快照由 Python API 验证。Java/PostgreSQL 与 Python/SQLite 双路径仍是重大集成缺口。
- 验证：Go webhook 签名/解密/challenge 单测，Python MCP/Feishu API 与身份范围测试，Compose 静态解析。容器实启及真实 Feishu/RabbitMQ/PostgreSQL 联调受当前 Docker daemon 不可用和缺少应用凭据影响。

## 当时的技术边界（早期）

- API 与首版业务模块使用 Python/FastAPI；当前数据适配器是 SQLite，方便零依赖本地启动。
- Compose 已定义 PostgreSQL、Redis、Qdrant、Elasticsearch（可选 profile）、RustFS、RabbitMQ；Python API 当前接入 RustFS，但主要业务元数据仍使用 SQLite。
- BM25 + 字符重合仍是词项检索，不是向量语义检索；Compose 容器仍未接入应用数据路径。
- “问答”是可解释的检索摘录，不调用大模型。前端明确显示来源片段，避免将原型误认为已具备生成式推理能力。
- 当前登录令牌为自实现 HMAC 签名令牌，适合本地 MVP，不是 OAuth2/OIDC 企业认证实现。

## 当时的下一阶段建议（大部分已完成，见顶部）

1. 把现有 API、Agent、MCP、Feishu 身份映射和幂等记录迁移到 PostgreSQL，并将 Java Identity/JWT 作为唯一身份签发方。
2. 运行 Compose 全栈，实测 Flyway、RustFS、RabbitMQ、MCP 握手、跨租户拒绝及 Feishu webhook -> worker -> Agent -> 回复。
3. 配置真实 Feishu 应用和 HTTPS 回调，补充审批交互卡片及事件订阅验收。
4. 将文档摄取改为可恢复 RabbitMQ 任务并增加病毒扫描、Office/OCR 解析与失败重试。
5. 接入 Embedding + Qdrant 与 Elasticsearch，实现真正混合检索；当前检索不是向量检索。
6. 接入可配置模型网关、LangGraph/持久工作流、完整外部 MCP sandbox 与生产级密钥管理。

## 如何运行

见 [本地开发指南](development/local-setup.md)。本轮的运行检查、不能验证的依赖以及交付边界已记录在本页与本地开发指南中；当前交付状态以源码和配置为准。
