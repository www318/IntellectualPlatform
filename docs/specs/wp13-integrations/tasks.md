# WP13 实施任务

状态：已完成
规格：[spec.md](spec.md)

## T1 Kafka 事件总线

- [x] 新增 `services/eventbus/{__init__,kafka,webhook,memory}.py`
- [x] `services/outbox_relay/relay.py`：`build_publisher()`、`traceparent` envelope、`main()` 切换
- [x] `services/api/ingestion_events.py`：`build_event_publisher()` 与 `publish_uploaded()` 复用
- [x] `services/ingestion_worker/worker.py`：`_run_kafka()` 分支与重试/DLQ
- [x] `deployments/compose/compose.yaml`：`kafka`、`kafka-init`（profile `events`）与环境透传
- [x] `requirements.txt`：`kafka-python`
- [x] `tests/test_eventbus.py`
- 验证：`pytest -q tests/test_eventbus.py tests/test_outbox_relay.py`

## T2 文档解析

- [x] 新增 `services/api/parsers/{__init__,base,native,mineru,docling}.py`
- [x] `services/api/ingestion.py`：`extract_payload()` 走 `parse_document()`，错误文案保持
- [x] `deployments/compose/compose.yaml`：`mineru`、`docling`（profile `parsing`）与环境
- [x] `tests/test_parsers.py`
- 验证：`pytest -q tests/test_parsers.py tests/test_ingestion_pipeline.py tests/test_file_security.py`

## T3 LiteLLM

- [x] `services/model_gateway/client.py`：`transport` 注入、`FallbackChatClient`、`provider_chain()`
- [x] 新增 `deployments/litellm/config.yaml` 与 compose `litellm`（profile `models`）
- [x] `tests/test_model_gateway_client.py`
- 验证：`pytest -q tests/test_model_gateway_client.py tests/test_model_gateway.py`

## T4 OpenTelemetry

- [x] `services/observability.py`：`span(parent=)`、`trace_headers()`、`extract_context()`
- [x] `hybrid_retrieval.py`、`model_gateway/answer.py`、`agent_runtime/mcp_client.py` 补 span
- [x] ingestion worker / outbox relay 启动 tracing，消费时续接父上下文
- [x] `deployments/observability/otel-collector.yaml`：metrics pipeline
- [x] `tests/test_observability_trace.py`
- 验证：`pytest -q tests/test_observability_trace.py tests/test_retrieval_hybrid.py`

## T5 RAGFlow 外部知识源

- [x] 新增 `services/api/external_sources.py`
- [x] `services/api/main.py` lifespan 调用（失败不阻断）
- [x] `tests/test_external_sources.py`
- 验证：`pytest -q tests/test_external_sources.py`

## T6 n8n Webhook

- [x] 复用 `WebhookPublisher`，outbox 传输选择 `webhook`
- [x] compose `n8n`（profile `automation`）与环境透传
- [x] webhook 用例（并入 `tests/test_eventbus.py`）
- 验证：`pytest -q tests/test_eventbus.py`

## T7 Haystack 检索对照

- [x] 新增 `scripts/retrieval_benchmark.py`
- [x] `tests/test_retrieval_benchmark.py`
- 验证：`pytest -q tests/test_retrieval_benchmark.py`；脚本 `--help`

## T8 最小知识图谱

- [x] 新增 `V025__knowledge_graph.sql` 并同步 Java 副本
- [x] 新增 `services/api/graph_index.py`、`services/api/graph_retrieval.py`
- [x] 接入 `hybrid_retrieval.retrieve()` 与 `ingestion_worker/pipeline.py`
- [x] `tests/test_graph_retrieval.py`
- 验证：`pytest -q tests/test_graph_retrieval.py tests/test_contracts.py`

## T9 文档与全量验证

- [x] `docs/integrations/README.md` + 8 份分项文档
- [x] `docs/progress.md` 增加 WP13 状态表
- [x] `pytest -q`
- [x] `python3 scripts/validate_contracts.py`
- [x] `go test ./...`（gateway、feishu-connector）
- [x] `mvn -B test`（identity-java）
- [x] `docker compose ... config --quiet`
- [x] `git diff --check`
