# Kafka 事件总线

## 用途

文档处理流水线（上传 → 解析 → 嵌入 → 索引）可以从 RabbitMQ 切到 Kafka，
飞书链路继续使用 RabbitMQ。outbox relay 通过 `IPX_OUTBOX_TRANSPORT` 选择投递方式，
业务代码不需要改动。

## 代码位置

| 文件 | 作用 |
|---|---|
| `services/eventbus/kafka.py` | `KafkaPublisher`、`KafkaConsumer`、主题前缀 |
| `services/eventbus/webhook.py` | Webhook publisher（n8n） |
| `services/eventbus/memory.py` | 单测用记录型总线 |
| `services/outbox_relay/relay.py` | `build_publisher()` 按传输方式选择 |
| `services/api/ingestion_events.py` | 上传事件在配置 Kafka 后直接写 Kafka |
| `services/ingestion_worker/worker.py` | `_run_kafka()` 消费、重试、DLQ |

## 开关

```bash
IPX_KAFKA_BROKERS=kafka:9092        # 非空即启用
IPX_OUTBOX_TRANSPORT=kafka          # outbox relay 使用 Kafka
IPX_INGEST_TOPIC=ipx.document.events
IPX_INGEST_RETRY_TOPIC=ipx.document.retry
IPX_INGEST_DLQ_TOPIC=ipx.document.dlq
IPX_INGEST_GROUP=ipx-ingestion
```

队列名已以 `ipx.` 开头时直接作为主题名；否则自动补前缀。

## 启动

```bash
docker compose -f deployments/compose/compose.yaml --profile core --profile events up -d kafka kafka-init
```

`kafka-init` 创建三个主题（3 分区、单副本）。单节点 KRaft，无 ZooKeeper；
生产环境应改为多 broker 并把副本因子调到 3。

## 语义与降级

- 生产者 `acks=all`，发送后等待 ack 才返回；outbox relay 仍然先投递再标记
  `published_at`，因此崩溃会重放，消费端用 `document_id:version` 幂等。
- 消费端手动提交位点：处理成功后 `commit()`；失败重投到 retry 主题并带
  `x-ipx-retries` 头，超过 `IPX_INGEST_MAX_RETRIES` 进入 DLQ。
- Kafka 没有 RabbitMQ 的 TTL + 死信交换机，重试延迟用指数 `sleep` 近似
  （上限 30 秒）。
- 未设置 `IPX_KAFKA_BROKERS` 时完全不导入 kafka-python，行为与接入前一致。

## 依赖与许可

- `kafka-python`（Apache-2.0），纯 Python，已在 `requirements.txt`。
- Kafka 镜像 `apache/kafka`（Apache-2.0）。单节点仅用于开发/小型部署。

## 验证

```bash
pytest -q tests/test_eventbus.py tests/test_outbox_relay.py
IPX_KAFKA_BROKERS=localhost:9092 pytest -q tests/test_eventbus.py -k roundtrip
```
