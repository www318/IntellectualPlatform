# WP13 开源集成说明

所有集成都是「代码接入层 + 可选 Compose profile」：默认不启动、不下载模型，
未配置时平台行为与接入前一致。身份仍由 Java Identity 唯一签发，不接 Keycloak；
数据库仍只有 PostgreSQL。

> 策略更新（2026-11-29）：开源项目调整为**技术研究对象**，优先吸收算法与设计
> 并独立实现，而不是整体部署。原生组件从
> [Document Intelligence](../architecture/document-intelligence.md) 开始，
> 总原则见[开源技术吸收策略](../architecture/open-source-absorption.md)。
> 下表中的 HTTP 服务是过渡后端，最终由 `packages/` 的原生实现替代。

| 能力 | 文档 | Compose profile | 主开关 |
|---|---|---|---|
| 原生文档智能（IR/版面/表格/分块） | [document-intelligence.md](../architecture/document-intelligence.md) | 无（内置） | 代码调用 |
| 企业数据接入（Connector Hub） | [connector-hub.md](../architecture/connector-hub.md) | 无（内置） | `/api/data-sources` |
| Kafka 事件总线 | [kafka.md](kafka.md) | `events` | `IPX_KAFKA_BROKERS` |
| MinerU / Docling 解析 | [document-parsing.md](document-parsing.md) | `parsing` | `IPX_PARSER_MINERU_URL` / `IPX_PARSER_DOCLING_URL` |
| LiteLLM 模型网关 | [litellm.md](litellm.md) | `models` | `IPX_LLM_PROVIDER=litellm` |
| OpenTelemetry | [opentelemetry.md](opentelemetry.md) | `observability` | `IPX_OTEL_ENABLED=true` |
| RAGFlow 知识源 | [ragflow.md](ragflow.md) | 无（远端 MCP） | `IPX_RAGFLOW_ENABLED=true` |
| n8n 自动化 | [n8n.md](n8n.md) | `automation` | `IPX_OUTBOX_TRANSPORT=webhook` |
| Haystack 对照 | [haystack.md](haystack.md) | 无（离线脚本） | `scripts/retrieval_benchmark.py` |
| 知识图谱 | [knowledge-graph.md](knowledge-graph.md) | 无（PostgreSQL） | `IPX_GRAPH_ENABLED` / `IPX_GRAPH_RETRIEVAL_ENABLED` |

## 启用顺序建议

1. 先启用 `IPX_OTEL_ENABLED`，确认 trace 能到达 collector（零业务影响）。
2. 需要更好解析时再加 `parsing`；外部解析失败会自动回退原生解析。
3. 文档量大到 RabbitMQ 单队列成为瓶颈时，再切 `events` 与
   `IPX_OUTBOX_TRANSPORT=kafka`。
4. LiteLLM、RAGFlow、n8n、知识图谱按业务需要单独打开。

## 统一验证

```bash
pytest -q
python3 scripts/validate_contracts.py
go test ./...                      # services/gateway、services/feishu-connector
mvn -B test                        # services/identity-java
docker compose -f deployments/compose/compose.yaml config --quiet
```

## 共同约束

- 新增迁移必须同时存在于 `deployments/postgres/migrations/` 与
  `services/identity-java/src/main/resources/db/migration/`，内容字节一致。
- 外部组件的失败默认降级，不把主链路标记为失败；但配置了却缺依赖时启动即报错
  （例如 `IPX_OUTBOX_TRANSPORT=kafka` 但未设置 `IPX_KAFKA_BROKERS`）。
- 任何凭证只通过环境变量引用，配置文件中只写变量名。
