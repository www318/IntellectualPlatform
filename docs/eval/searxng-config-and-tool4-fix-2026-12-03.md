# SearXNG 配置生效与 TOOL-4 文案修复验收（2026-12-03）

## 1. SearXNG 配置

- `google cse`、`duckduckgo`、`google` 已在 `deployments/searxng/settings.yml` 中显式禁用；Baidu、Bing 保留。
- 强制重建 SearXNG 后直查：

```text
results: 0
unresponsive: [["baidu", "parsing error"]]
```

`google cse` 和 `duckduckgo` 不再出现在 `unresponsive` 中，配置已生效。

分引擎结果：

| 引擎 | 结果 | 说明 |
|---|---:|---|
| bing | 0 | 无 unresponsive 记录，但结果为空 |
| baidu | 0 | `parsing error`，返回 HTML 而非 JSON |

容器内访问 Bing、Baidu 均返回 200，确认是引擎解析/反爬问题，不是网络问题。

## 2. TOOL-4 防自相矛盾

### 发现的问题

第一次验收时回答仍出现：

> 注：我无法实际调用 `knowledge_search`，以上仅依据当前提供的资料回答。

原有清理只匹配“无法调用”，而模型会生成“无法实际调用”“无法实际发起”“无法真正调用”等变体，均绕过了检测。

### 修复

- `services/model_gateway/answer.py`：在知识库系统提示词中明确“不要提及工具、检索通道或执行方式，不要声称无法调用任何工具”。
- `services/agent_runtime/execution.py`：
  - 收紧为通用检测 `无法.{0,4}(调用|发起|使用|访问)`、`不能...`、`没有可...工具` 等；
  - 新增 `mentions_tool_availability_denial()`，供重新合成触发与最终清理共用，避免两套规则漂移。
- `services/api/routers/agent.py`：改用该 helper 判断是否需要重新合成。
- `tests/test_tool_result_evidence.py`：新增“无法实际调用”“没有可调用”“无法实际发起”“无法真正调用”等变体，8 项通过。

### 验证

最终部署后连续 4 次 TOOL-4：

- 4/4 `completed`，3 条引用；
- 回答直接给出“20 天、入职满一年后生效”，并注明 `leave-policy.txt`；
- 未再出现“无法调用/无法实际调用/没有可调用/执行记录”等句子。

随后 2 次 502 是 API 容器被外部重建导致，与文案逻辑无关。

## 3. 完整 30 题评估（稳定环境）

环境稳定后完成评估。监听脚本确认：16:51:30 至评估结束，`ipx-api-1`（`c0af7e4e81a7`）与 `ipx-edge-1`（`a66dbfbeadd0`）容器 ID 均未变化，无重建、无 502。

原始证据：[results-2026-12-03-0854.json](../../evals/chat_quality/results-2026-12-03-0854.json)

| 指标 | 数值 |
|---|---:|
| 通过 | 28 / 30 |
| 追问 | 4 / 5 |
| 项目事实 | 5 / 5 |
| 知识库 | 5 / 5 |
| 无工具闲聊 | 5 / 5 |
| 联网 | 5 / 5 |
| 工具调用 | 4 / 5 |
| 规划降级 | 0 |
| P50 | 2.86s |
| P95 | 14.71s |
| 平均 | 4.09s |

按语义口径为 **29/30**：

- **TOOL-4 通过**：回答直接给出“20 天、入职满一年后生效”，3 条引用，无任何否认句。
- **WEB-2、WEB-3 通过**：使用 `web_research + web_fetch`，各 2 条引用。
- **FU-2 `tool_missing` 是评估口径问题**：规划为 `model/no_steps` 直答，但 RAG 返回了 3 条引用，答案正确且谨慎（资料未说明上海是否一线城市，若按一线则 600 元/晚）。这不是产品失败。
- **TOOL-3 是唯一真实失败**：`web_search` 三次均无结果，0 条引用，回答明确拒绝猜测版本号；符合当前搜索上游状况。

历史无效运行：08:21、08:28 两次评估因 API/Edge 被重建而中断，不作为结果。

## 4. 结论与建议

- 环境已稳定：完整评估期间 API/Edge 容器未再重建，`ipx-mcp-server-1` 保持运行。
- SearXNG 配置已生效：`google cse`、`duckduckgo` 不再参与检索。
- TOOL-4 的文案问题已从提示词和清理规则两处修复，专项验收 4/4 通过，完整 30 题中也已通过。
- 本轮 28/30（语义 29/30）；唯一真实失败是 TOOL-3，原因是 Baidu 解析错误、Bing 空结果，回答正确地拒绝猜测版本。
- FU-2 被记为 `tool_missing`，但它是带 3 条引用的 RAG 直答，建议评估器把“直答且有引用”也视为通过。

后续建议：

1. 修 Baidu 解析和 Bing 空结果，或配置 Tavily/Brave/Exa 备用 Key；
2. 评估器补充“直答且有引用”的通过条件，避免把 FU-2 误判；
3. 保持对 API/Edge 容器重建的监控，确认外部重建进程已不再触发。

## 5. 受控复验（仅重启 SearXNG，17:05–17:11）

按“只重启 SearXNG、不重建 API/Edge”的流程复验：

- 指标基线保存后重启 `ipx-searxng-1`；API（`c0af7e4e81a7`）与 Edge（`a66dbfbeadd0`）容器 ID 全程未变。
- 直查：`results: 0`，`unresponsive: [["baidu", "parsing error"]]`；容器内 `settings.yml:32` 为 `google cse` + `disabled: true`。
- 30 题：**28 / 30**；P50 3.06s，P95 13.16s，平均 3.99s；无 500、502 或容器重建。
- 失败两项均为 `unsupported_claim`：
  - **WEB-3**：只调用了 `web_research`，搜索为空、0 条引用，回答“没有检索到可用的互联网资料”；这是无证据失败，不是 `tool_missing`。
  - **TOOL-3**：三次 `web_search` 均空，回答拒绝猜测版本，符合证据标准。
- WEB-2 通过且有引用；TOOL-4 通过。

指标增量（测试后减基线）：

| 指标 | 增量 |
|---|---:|
| `engine_failures_total{engine="baidu"}` | +18 |
| `engine_failures_total{engine="bing"}` | +11 |
| `provider_requests_total{status="empty"}` | +18 |
| `provider_seconds_sum` | +31.77s |
| 平均单次耗时 | 1.77s |

没有新增 `googlecse` 或 `duckduckgo` 序列，确认两者已不再被调用。

**决定**：SearXNG 本轮 18 次请求仍全部为空，Baidu/Bing 持续失败，应增加一个直接搜索备用通道（`TAVILY_API_KEY` / `BRAVE_SEARCH_API_KEY` / `EXA_API_KEY`）；配置后重建 API 和 Agent Worker，不重建 Edge，然后再跑同一批题。

## 附件

- 有效基线证据：[results-2026-12-03-0809.json](../../evals/chat_quality/results-2026-12-03-0809.json)
- 上一轮报告：[searxng-upstream-and-tool-acceptance-2026-12-03.md](searxng-upstream-and-tool-acceptance-2026-12-03.md)
- 运维说明：[web-search-operations.md](web-search-operations.md)
