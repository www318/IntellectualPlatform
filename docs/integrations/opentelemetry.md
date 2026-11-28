# OpenTelemetry

## 用途

补齐 API、摄取 Worker、outbox relay 的 trace 传播，并为检索、LLM 与 MCP 调用
增加带业务属性的 span。默认关闭；未启用时所有调用是零开销 no-op。

## 代码位置

| 文件 | span / 能力 |
|---|---|
| `services/observability.py` | `setup_tracing`、`span(parent=)`、`trace_headers()`、`extract_context()` |
| `services/api/routers/common.py` | `ipx.knowledge.answer`（已有，补充命中数） |
| `services/api/hybrid_retrieval.py` | `ipx.retrieval.hybrid`：模式、候选数、稠密/词法命中数 |
| `services/model_gateway/answer.py` | `ipx.llm.answer`：模型、模式、token、延迟 |
| `services/agent_runtime/mcp_client.py` | `ipx.mcp.tool_call`：工具名、协议、endpoint host |
| `services/ingestion_worker/worker.py` | `ipx.ingestion.event`，从 `traceparent` 续接父上下文 |
| `services/outbox_relay/relay.py` | envelope 注入 `traceparent` |
| `deployments/observability/otel-collector.yaml` | traces + metrics 两条管道 |

## 开关

```bash
IPX_OTEL_ENABLED=true
IPX_OTEL_ENDPOINT=http://otel-collector:4318/v1/traces
IPX_OTEL_SERVICE_NAME=ipx-api       # worker 各自设置不同 service.name
```

## 启动

```bash
docker compose -f deployments/compose/compose.yaml --profile core --profile observability up -d otel-collector prometheus
```

collector 当前用 `debug` exporter，span 出现在容器日志中；生产环境把 exporter
换成 `otlphttp`（Tempo/Jaeger/APM）即可，不需要改应用代码。

## 传播

- HTTP：FastAPI 与 httpx 自动注入/提取 `traceparent`。
- 消息：outbox relay 把当前上下文写进 envelope 的 `traceparent`；摄取 Worker
  用 `extract_context()` 恢复父上下文，`document.uploaded` 的异步处理仍在同一条 trace 下。

## 降级

- 未安装 SDK 或 `IPX_OTEL_ENABLED=false`：`span()` 直接 yield `None`，
  `trace_headers()` 返回 `{}`，消息格式不变。
- collector 不可用：SDK 批量导出失败只影响追踪，不影响业务请求。

## 验证

```bash
pytest -q tests/test_observability_trace.py tests/test_retrieval_hybrid.py
```
