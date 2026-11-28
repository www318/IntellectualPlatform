# LiteLLM 模型网关

## 用途

平台原本直接调用任意 OpenAI 兼容端点（DeepSeek、Ark、vLLM 等）。接入 LiteLLM
后，多个厂商统一成 `ipx-primary` / `ipx-fallback` 两个别名，密钥与厂商差异
收敛到网关；平台侧仍用同一套 OpenAI 协议，并保留自己的主备降级。

## 代码位置

| 文件 | 作用 |
|---|---|
| `services/model_gateway/client.py` | `provider_chain()`、`FallbackChatClient`、`OpenAIChatClient` |
| `deployments/litellm/config.yaml` | 模型别名、`drop_params`、master key |
| `deployments/compose/compose.yaml` | `litellm` 服务（profile `models`） |

## 开关

```bash
IPX_LLM_PROVIDER=litellm
IPX_LITELLM_BASE_URL=http://litellm:4000/v1
IPX_LITELLM_API_KEY=sk-local-change-me
IPX_LITELLM_MODEL=ipx-primary
IPX_LLM_FALLBACK_MODELS=ipx-fallback   # 逗号分隔，共用 base/key
```

未设置 `IPX_LLM_PROVIDER` 时沿用 `IPX_CHAT_BASE_URL/API_KEY/MODEL`，与接入前一致。

## 启动

```bash
export DEEPSEEK_API_KEY=... OPENAI_API_KEY=...
docker compose -f deployments/compose/compose.yaml --profile core --profile models up -d litellm
```

网关侧变量：`IPX_LITELLM_PRIMARY`、`IPX_LITELLM_PRIMARY_KEY`、
`IPX_LITELLM_FALLBACK`、`IPX_LITELLM_FALLBACK_KEY`、`LITELLM_MASTER_KEY`，
全部通过环境变量注入，配置文件不含凭证。

## 降级链

```text
generate_answer
  └─ FallbackChatClient
       ├─ ipx-primary   (LiteLLM)
       └─ ipx-fallback  (LiteLLM)
            └─ 全部失败 → 摘录式回答（mode=extractive），usage 记 error
```

单模型时 `get_chat_client()` 直接返回 `OpenAIChatClient`，不引入额外一层。
429/5xx 在客户端重试（`IPX_CHAT_MAX_RETRIES`），之后才切备用模型。

## 许可与风险

- LiteLLM（MIT）；镜像 `ghcr.io/berriai/litellm` 版本更新较快，生产环境应固定
  到具体 tag/digest。
- 网关成为新的单点：它宕机时平台会退回摘录回答，不会阻断检索与引用。
- 主备模型可能计费不同，`model_usage` 记录的是实际返回的模型名。

## 验证

```bash
pytest -q tests/test_model_gateway_client.py tests/test_model_gateway.py
```
