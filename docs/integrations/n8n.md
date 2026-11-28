# n8n Webhook 自动化

## 用途

把 outbox 事件推给 n8n（或任何 HTTP 接收端），用于「文档上传后通知协作工具」
「审批完成后建工单」等自动化，不需要为每个场景写消费者。

## 代码位置

| 文件 | 作用 |
|---|---|
| `services/eventbus/webhook.py` | `WebhookPublisher`：JSON POST、超时、状态码校验 |
| `services/outbox_relay/relay.py` | `IPX_OUTBOX_TRANSPORT=webhook` 时选用 |
| `deployments/compose/compose.yaml` | `n8n` 服务（profile `automation`） |

## 开关

```bash
IPX_OUTBOX_TRANSPORT=webhook
IPX_N8N_WEBHOOK_URL=http://n8n:5678/webhook/ipx-events
IPX_N8N_WEBHOOK_TIMEOUT=5
```

请求头：

```text
Content-Type: application/json
X-IPX-Event-Type: ipx.document.uploaded.v1
X-IPX-Message-Id: <outbox event id>
```

消息体就是 outbox envelope（`id/type/occurred_at/tenant_id/trace_id/data`，
启用 tracing 时还有 `traceparent`）。

## 启动

```bash
docker compose -f deployments/compose/compose.yaml --profile core --profile automation up -d n8n
```

在 n8n 中建 Webhook 节点，路径填 `/webhook/ipx-events`，即可在画布中按
`type` 分流。

## 语义与降级

- 只有 2xx 视为成功；非 2xx 抛错，outbox relay 按既有退避策略重试，
  超过预算进入死信（`dead_lettered_at`）。
- 外部系统必须容忍重复投递（同一 `X-IPX-Message-Id`），平台是 at-least-once。
- 未设置 URL 却选择 `webhook` 传输时，relay 启动即报错，不会静默丢事件。

## 许可

n8n 采用 Sustainable Use License（源码可见，内部/非商业用途免费），商用分发
前请确认条款。

## 验证

```bash
pytest -q tests/test_eventbus.py
```
