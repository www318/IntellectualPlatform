# WP13 开源项目集成规格（一次性实现）

> **已被取代（2026-11-29）**：集成策略调整为「吸收算法与设计并原生实现」，
> 本规格保留为历史记录。现行策略见
> [开源技术吸收策略](../../architecture/open-source-absorption.md)，
> 原生实现见 [Document Intelligence](../../architecture/document-intelligence.md)。

更新日期：2026-11-29
状态：已归档

## 1. 目标与约束

把 9 个开源能力接入现有 IPX 平台，全部采用「代码接入层 + 可选 Compose profile」，
不默认拉取大镜像、不引入第二身份源、不引入第二 SQL 方言。

硬约束（沿用既有架构）：

- 身份：Java Identity 是唯一 JWT 签发方；不接 Keycloak；Python 不新增签发路径。
- 数据：PostgreSQL 唯一；迁移同时写入 `deployments/postgres/migrations/` 与
  `services/identity-java/src/main/resources/db/migration/`，字节一致。
- 事件：飞书继续走 RabbitMQ；文档处理流水线新增 Kafka 作为可选总线；
  默认仍是 RabbitMQ，未配置时行为不变。
- 外部组件默认关闭：未设置 URL/开关时所有集成退化为原生实现或 no-op。
- 注释与文档中文，标识符英文；不提交 `.env*`。

## 2. 集成项与实现决策

### 2.1 Kafka 事件总线

文件：

- 新增 `services/eventbus/__init__.py`：导出 `KafkaPublisher`、`KafkaConsumer`、
  `WebhookPublisher`、`InMemoryBus`、`topic_for`。
- 新增 `services/eventbus/kafka.py`
  - `topic_for(queue: str) -> str`：已是 `ipx.` 前缀则原样返回，否则加 `ipx.` 前缀。
  - `class KafkaPublisher`：实现 `publish(queue, body, message_id)`；惰性 `import kafka`
    （kafka-python），`KafkaProducer(bootstrap_servers=...)`，`acks="all"`，
    key=`message_id`，header `content-type=application/json`。未安装依赖时抛
    `RuntimeError` 并给出安装提示。
  - `class KafkaConsumer`：包装 `KafkaConsumer(bootstrap_servers, group_id,
    enable_auto_commit=False, auto_offset_reset="earliest")`；提供 `__iter__`
    返回 `(topic, key, value, attempt)`，`commit()`，`close()`。
- 新增 `services/eventbus/webhook.py`：`WebhookPublisher(url, client=None)`，
  POST JSON，头 `X-IPX-Event-Type`/`X-IPX-Message-Id`；2xx 以下抛异常；`client`
  注入用于测试（`httpx.Client(transport=MockTransport)`）。
- 新增 `services/eventbus/memory.py`：`InMemoryBus`，`publish/subscribe/drain`，
  供单测与本地演示使用。

改动：

- `services/outbox_relay/relay.py`
  - 新增 `build_publisher()`：读 `IPX_OUTBOX_TRANSPORT`（`rabbit` 默认 / `kafka` /
    `webhook`）；`kafka` 用 `KafkaPublisher(IPX_KAFKA_BROKERS)`，`webhook` 用
    `WebhookPublisher(IPX_N8N_WEBHOOK_URL)`；未知值记录警告后回退 Rabbit。
  - `main()` 改用 `build_publisher()`；`build_envelope()` 附加
    `traceparent`（来自 `services.observability.trace_headers()`，未启用时为空串）。
- `services/api/ingestion_events.py`
  - 新增 `build_event_publisher()`：`IPX_KAFKA_BROKERS` 非空时返回 `KafkaPublisher`，
    否则维持现有 pika 发布。
  - `publish_uploaded()` 统一走该 publisher。
- `services/ingestion_worker/worker.py`
  - `main()` 分支：`IPX_KAFKA_BROKERS` 非空 → `_run_kafka()`；否则现有 Rabbit 路径。
  - `_run_kafka()`：主题 `IPX_INGEST_TOPIC`（默认 `ipx.document.events`），消费者组
    `IPX_INGEST_GROUP`（默认 `ipx-ingestion`）；`handle_event` 成功后 `commit()`；
    失败按 `x-ipx-retries` 重投到 `IPX_INGEST_RETRY_TOPIC`，超过
    `IPX_INGEST_MAX_RETRIES` 投 `IPX_INGEST_DLQ_TOPIC` 后提交。幂等仍由
    `claim_job(document_id:version)` 保证。
- `deployments/compose/compose.yaml`
  - 新增 `kafka`（`apache/kafka:3.9.0`，KRaft 单节点，profile `events`）与
    `kafka-init`（建 `ipx.document.events`、`ipx.document.retry`、`ipx.document.dlq`）。
  - `api`、`ingestion-worker`、`outbox-relay` 增加 `IPX_KAFKA_BROKERS` 等变量的
    透传（默认空 = 不启用）。
- `requirements.txt`：新增 `kafka-python>=2.0,<3`（纯 Python，惰性导入）。

验证：`tests/test_eventbus.py` 覆盖 topic 前缀、内存总线、webhook 2xx/非 2xx、
传输选择；Kafka 真连测试在 `IPX_KAFKA_BROKERS` 未设置时 `pytest.skip`。

### 2.2 文档解析（MinerU / Docling）

文件：

- 新增 `services/api/parsers/__init__.py`：导出 `ParsedDocument`、`ParseError`、
  `DocumentParser`、`parse_document`、`active_parser`。
- 新增 `services/api/parsers/base.py`
  - `@dataclass ParsedDocument(text: str, parser: str, metadata: dict)`
  - `class ParseError(ValueError)`
  - `class DocumentParser(Protocol)`：`name`、`supports(media_type, filename)`、
    `parse(payload: bytes, filename: str) -> ParsedDocument`
  - `parse_document(filename, media_type, payload) -> ParsedDocument`：按
    `IPX_PARSER_MODE`（`auto` 默认 / `native`）选择外部解析器；
    `IPX_PARSER_MINERU_URL` / `IPX_PARSER_DOCLING_URL` 非空且 `supports()` 为真时优先；
    外部失败且 `IPX_PARSER_FALLBACK`（默认 true）时回退 native 并记录警告。
- 新增 `services/api/parsers/native.py`：现有 TXT/Markdown/PDF 行为，抛 `ParseError`
  （UTF-8 失败、PDF 失败、无文本）。
- 新增 `services/api/parsers/mineru.py`、`services/api/parsers/docling.py`：
  - 共同基类 `HttpDocumentParser`（放在 `base.py`）：POST
    `{base_url}/parse`，multipart `file`，`timeout=IPX_PARSER_TIMEOUT`（默认 60s）。
  - 响应解析顺序：JSON `text` → `markdown` → `md_content` → `result.text` →
    纯文本 body；均无内容视为失败。
  - `supports`：PDF（`application/pdf` 或 `.pdf`）；Docling 额外支持
    `docx/xlsx/pptx`（当前上传白名单仍限制为 PDF/TXT/MD，预留扩展）。
- `services/api/ingestion.py`：`extract_payload()` 保留空文件/超限/类型/安全校验，
  解析段改为调用 `parse_document()`；把 `ParseError` 映射为 `HTTPException(422, str)`，
  保持现有错误文案。
- `services/ingestion_worker/pipeline.py`：无需改解析入口（已调用 `extract_payload`）；
  仅在 PDF 页范围解析失败时保持现有降级行为。
- `deployments/compose/compose.yaml`：新增 profile `parsing` 的 `mineru`
  （`opendatalab/mineru:latest`）与 `docling`（`ghcr.io/docling-project/docling-serve:latest`），
  并把 `IPX_PARSER_*` 注入 `api`/`ingestion-worker`（默认空 = 原生解析）。

验证：`tests/test_parsers.py` 覆盖原生 PDF/TXT、外部解析器启用后接管、
外部 HTTP 失败回退、`IPX_PARSER_MODE=native` 强制原生、错误文案不变。

### 2.3 LiteLLM 模型网关

文件：

- `services/model_gateway/client.py`
  - `OpenAIChatClient.__init__(..., transport: httpx.BaseTransport | None = None)`，
    请求时 `httpx.Client(timeout=..., transport=self.transport)`。
  - 新增 `class FallbackChatClient`：持有有序 `clients`，逐个尝试，全部失败抛最后错误；
    `model` 取首个模型名。
  - 新增 `provider_chain()`：`IPX_LLM_PROVIDER`（`openai` 默认 / `litellm`）。
    `litellm` 时读取 `IPX_LITELLM_BASE_URL`（默认 `http://litellm:4000/v1`）、
    `IPX_LITELLM_API_KEY`、`IPX_LITELLM_MODEL`；回退兼容 `IPX_CHAT_*`。
    备用模型来自 `IPX_LLM_FALLBACK_MODELS`（逗号分隔），共用 base/key。
  - `get_chat_client()`：单模型返回 `OpenAIChatClient`，多模型返回
    `FallbackChatClient`；`reset_chat_client()` 保留。
- 新增 `deployments/litellm/config.yaml`：`model_list` 从环境变量声明
  `ipx-primary`/`ipx-fallback`，`litellm_settings.drop_params=true`。
- `deployments/compose/compose.yaml`：新增 `litellm`（`ghcr.io/berriai/litellm:main-latest`，
  profile `models`），`api`/`mcp-server` 增加 `IPX_LLM_PROVIDER`、`IPX_LITELLM_*`。

验证：`tests/test_model_gateway_client.py` 用 `httpx.MockTransport` 断言：
主模型 200 成功、主模型 503 时切备用模型、provider=litellm 时请求打到配置 base_url、
全部失败抛错。

### 2.4 OpenTelemetry 补全

文件：

- `services/observability.py`
  - `span(name, attributes, parent=None)` 支持父上下文。
  - 新增 `trace_headers() -> dict[str,str]`：从当前 span context 注入
    `traceparent`；未启用返回 `{}`。
  - 新增 `extract_context(traceparent: str)`：`propagate.extract`，未启用返回 `None`。
- `services/api/hybrid_retrieval.py`：`retrieve()` 包 `span("ipx.retrieval.hybrid")`，
  属性：`ipx.retrieval.mode`、`ipx.candidate_limit`、`ipx.dense_hits`、
  `ipx.lexical_hits`、`ipx.graph_enabled`、`ipx.hit_count`。
- `services/model_gateway/answer.py`：`span("ipx.llm.answer")`，属性：`ipx.model`、
  `ipx.answer_mode`、`ipx.prompt_tokens`、`ipx.completion_tokens`、`ipx.latency_ms`。
- `services/agent_runtime/mcp_client.py`：`call_tool()` 包
  `span("ipx.mcp.tool_call")`，属性：`ipx.mcp.tool`、`ipx.mcp.protocol`、
  `ipx.mcp.endpoint_host`（只取 host，不记录完整 URL）。
- `services/ingestion_worker/worker.py`、`services/outbox_relay/relay.py`：
  `main()` 启动时 `setup_tracing()`；消费事件时用 `extract_context(envelope.traceparent)`
  续接父 trace。
- `deployments/observability/otel-collector.yaml`：新增 `metrics` pipeline
  （`otlp` receiver + `batch` + `debug` exporter），保留现有 traces pipeline。

验证：`tests/test_observability_trace.py` 断言未启用时 `span` 为 no-op、
`trace_headers()` 为空、`extract_context` 返回 None；启用时（monkeypatch 内部标志）
`trace_headers()` 含 `traceparent`。

### 2.5 RAGFlow 外部知识源

文件：

- 新增 `services/api/external_sources.py`
  - `configured_sources() -> list[ExternalSource]`：读 `IPX_RAGFLOW_ENABLED=true`、
    `IPX_RAGFLOW_MCP_URL`、`IPX_RAGFLOW_AUTH_ENV`、`IPX_RAGFLOW_TOOL`（默认 `retrieval`）。
  - `ensure_external_sources(db)`：对 `tenants` 全表幂等 upsert
    `mcp_servers(name='ragflow', endpoint_url=...)` 与一条
    `tool_definitions(name='ragflow__<tool>', transport='mcp', remote_name=<tool>)`，
    输入 schema `{"type":"object","properties":{"query":{"type":"string"}},"required":["query"]}`
    （文档重排/检索类最小契约）。已存在则跳过；异常只记录日志，不阻断启动。
- `services/api/main.py`：`lifespan()` 在 `initialize()` 后调用
  `ensure_external_sources(connect())`，失败不阻断。

验证：`tests/test_external_sources.py` 覆盖默认关闭不写库、开启后创建 1 个 server
与 1 个 tool、重复调用不重复插入、URL 缺失时不创建。

### 2.6 n8n Webhook

- 复用 2.1 的 `WebhookPublisher`；`IPX_OUTBOX_TRANSPORT=webhook` +
  `IPX_N8N_WEBHOOK_URL` 即把 outbox 事件推给 n8n。
- `deployments/compose/compose.yaml`：新增 `n8n`（`docker.n8n.io/n8nio/n8n:latest`，
  profile `automation`），`outbox-relay` 透传 `IPX_OUTBOX_TRANSPORT`、
  `IPX_N8N_WEBHOOK_URL`。
- 验证：包含在 `tests/test_eventbus.py`：请求路径/头/JSON 正确；HTTP 500 抛错。

### 2.7 Haystack 检索对照

- 新增 `scripts/retrieval_benchmark.py`（不引入 haystack 依赖）：
  - `load_dataset(path)` 读 JSONL：`{"question": str, "relevant": [document_id...]}`；
    未提供时用内置 6 条样例。
  - `evaluate(retriever, dataset, k) -> {"recall_at_k", "mrr", "p50_ms"}`。
  - CLI：`--dataset`、`--k`、`--json`；对照 `retrieval.search`（BM25+字符）
    与 `retrieval.bm25_rank`（分块 BM25），输出对比表。
- 文档说明：Haystack 仅作为外部基线的参考实现，正式 A/B 时把其 retriever 结果
  适配为同样 `hits` 结构即可复用该脚本。
- 验证：`tests/test_retrieval_benchmark.py` 用 `importlib` 加载脚本，断言指标计算
  （完美命中 recall=1、MRR=1；无命中为 0）与数据加载。

### 2.8 最小知识图谱（PostgreSQL，一跳邻居）

- 新增 `deployments/postgres/migrations/V025__knowledge_graph.sql` 并同步到 Java：
  - `entities(id, tenant_id, name, entity_type, created_at)`，
    `UNIQUE(tenant_id, name, entity_type)`。
  - `document_entities(tenant_id, document_id, entity_id, weight)`，
    主键 `(document_id, entity_id)`，`ON DELETE CASCADE`。
  - `entity_relations(id, tenant_id, source_entity_id, target_entity_id, relation,
    document_id, weight, created_at)`，`UNIQUE(tenant_id, source_entity_id,
    target_entity_id, relation)`。
  - 三表 RLS（`app.tenant_id` 策略）与 `GRANT ... TO ipx_app`，沿用 V024 模式。
- 新增 `services/api/graph_index.py`
  - `extract_entities(text) -> list[str]`：中文 2–8 字词 + 大写字母/数字型号，
    去重、限频（每文档最多 `IPX_GRAPH_MAX_ENTITIES`，默认 64）。
  - `index_document_entities(db, tenant_id, document_id, content)`：仅
    `IPX_GRAPH_ENABLED=true` 时执行；先删本文档旧关联，再 upsert entities 与关联。
- 新增 `services/api/graph_retrieval.py`
  - `enabled()`：`IPX_GRAPH_RETRIEVAL_ENABLED`（默认 false，独立于落库开关）。
  - `neighbor_document_ids(db, tenant_id, kb_id, document_ids, limit)`：
    共享实体的一跳邻居（排除自身），按共享实体权重排序。
  - `expand_hits(db, tenant_id, kb_id, question, hits, limit)`：对邻居文档用
    `bm25_rank` 取最相关片段，追加到结果尾部，去重并标记
    `retrieval["graph"]=True`；最多追加 `IPX_GRAPH_EXPANSION_HITS`（默认 2）。
  - `services/api/hybrid_retrieval.py`：`retrieve()` 在 rerank 后调用
    `expand_hits()`（开关关闭时零开销）。
  - `services/ingestion_worker/pipeline.py`：索引成功后 best-effort 调用
    `index_document_entities()`，失败只警告。
- 验证：`tests/test_graph_retrieval.py` 覆盖实体抽取去重、共享实体邻居、
  扩展命中带 `graph` 标记、默认关闭不改变结果。

### 2.9 文档

- 新增 `docs/integrations/README.md`（总览与 profile 启停表）。
- 新增 8 份说明：`kafka.md`、`document-parsing.md`、`litellm.md`、
  `opentelemetry.md`、`ragflow.md`、`n8n.md`、`haystack.md`、`knowledge-graph.md`；
  每份包含：用途、开关变量、启用步骤、失败降级、许可证与风险。
- 更新 `docs/progress.md` 顶部：WP13 状态表与本轮验证结果。

## 3. 全量验证

1. `pytest -q`（PostgreSQL 55432；新增用例全部纳入）。
2. `python3 scripts/validate_contracts.py`。
3. `go test ./...`（`services/gateway`、`services/feishu-connector`）。
4. `mvn -B test`（`services/identity-java`）。
5. `docker compose -f deployments/compose/compose.yaml config --quiet`。
6. `git diff --check`。

## 4. 明确不做

- 不接 Keycloak，不改身份签发链。
- 不默认启动 Kafka/MinerU/Docling/LiteLLM/RAGFlow/n8n，不下载模型权重。
- 不引入图数据库，不做多跳推理与实体消歧。
- 不把 Haystack 作为运行时依赖。
- 不提交任何密钥或 `.env*` 文件。

## 5. 批准项

- 上述 9 项按 2.1→2.9 顺序实现，全部合入同一分支，按主题分批提交（若批准提交）。
- 新增 6 个可选 Compose profile：`events`、`parsing`、`models`、`automation`、
  以及既有 `observability` 的指标补全；全部默认不启用。
- 新增 `kafka-python` 运行时依赖（惰性导入，缺失时仅 Kafka 路径报错）。
