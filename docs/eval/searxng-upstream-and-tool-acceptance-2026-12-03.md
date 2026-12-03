# SearXNG 子引擎核验与聊天验收（2026-12-03）

## 部署

- 按指定命令重建并强制重建了 `searxng`、`api`、`agent-worker`，容器 healthy，网关可用。
- 配置确认：`baidu`、`bing` 启用；`google`、`duckduckgo` 禁用。
- 注意：`google cse` 是独立于 `google` 的引擎，当前配置没有关闭它，运行中仍然被调用。

## SearXNG 上游直查

`q=FastAPI latest release`：

```text
results: 0
unresponsive: [["baidu", "parsing error"], ["google cse", "timeout"]]
engines: []
```

分引擎直查：

| 引擎 | 结果 | 说明 |
|---|---:|---|
| bing | 0 | 无 unresponsive 记录，但结果为空 |
| baidu | 0 | `parsing error` |

容器内到 Bing、Baidu 的 HTTP 请求均返回 200，说明**外网连通性正常**；失败发生在搜索引擎页面解析/反爬层，而不是网络层。

SearXNG 日志：

- `searx.engines.baidu: JSONDecodeError: Expecting value` —— 百度返回的是 HTML，不是引擎期望的 JSON；
- `searx.engines.google cse: engine timeout` —— Google CSE 仍在启用并超时。

## IPX 指标

在完成 TOOL-3 验收并跑完 30 题后，累计指标（API 进程自 08:00:47 起）：

| 指标 | 数值 |
|---|---|
| `ipx_web_search_provider_requests_total{provider="searxng",status="empty"}` | 25 |
| `ipx_web_search_engine_failures_total{engine="baidu"}` | 25 |
| `ipx_web_search_engine_failures_total{engine="bing"}` | 15 |
| `ipx_web_search_engine_failures_total{engine="googlecse"}` | 25 |
| SearXNG 平均耗时 | 1.97s |
| SearXNG P95（分桶） | 2.5–5s |

- 25 次 SearXNG 请求全部为 `empty`；
- 三个子引擎都有失败计数，`google cse` 证实仍在工作；
- Bing 失败次数少于另外两个，但单独查询时仍然 0 结果。

## 聊天验收

### TOOL-3：没有可信结果时不编造

回答明确说“无法确认 FastAPI 的最新版本号”，说明三次查询结果集为空，并报告 `baidu` 解析错误、`bing` 超时、`google cse` 请求过多。没有给出具体版本号，符合要求。

引擎归因现在有 `ipx_web_search_engine_failures_total` 支撑；具体“超时/请求过多”的原因来自工具返回的 warning，指标本身只记录引擎名。

### TOOL-4：不再复述“无法调用”

回答直接给出“年假 20 天，入职满一年后生效”，附 3 条引用；没有再出现“无法调用外部工具”或解释执行记录的句子。

## 30 题复跑

原始证据：[results-2026-12-03-0809.json](../../evals/chat_quality/results-2026-12-03-0809.json)

| 指标 | 联网引用 0717 | 并发 0741 | 本轮 0809 |
|---|---:|---:|---:|
| 通过 | 29 / 30 | 28 / 30 | 27 / 30 |
| 追问 | 5 / 5 | 5 / 5 | 5 / 5 |
| 项目事实 | 5 / 5 | 5 / 5 | 5 / 5 |
| 知识库 | 5 / 5 | 5 / 5 | 5 / 5 |
| 无工具闲聊 | 5 / 5 | 5 / 5 | 5 / 5 |
| 联网 | 5 / 5 | 5 / 5 | 3 / 5 |
| 工具调用 | 4 / 5 | 3 / 5 | 4 / 5 |
| P50 | 3.02s | 3.18s | 3.14s |
| P95 | 19.96s | 15.62s | **12.43s** |
| 平均 | 4.70s | 4.72s | 4.39s |

自动口径 27/30；按语义口径为 29/30：

- **WEB-2、WEB-3** 被记为 `tool_missing`，因为问题要求 `web_search`，但模型实际用了 `web_research + web_fetch`，两次都成功抓到官方页面并返回 2 条引用，答案正确。这是评估口径过严，不是产品失败。
- **TOOL-3** 仍按“缺少证据”失败，回答正确地拒绝猜测版本号；在当前搜索上游为空的情况下，这是符合证据状况的结果。
- TOOL-4 已通过。

> 首次在 08:00 启动的评估遇到 API 容器重建窗口，KB-3 之后全部 502，结果无效；API 在 08:00:47 启动后未再重启，08:09 的复跑才是有效结果。

## 建议

1. **关闭 `google cse`**：当前只禁用了 `google`，`google cse` 仍在调用并超时；在 `deployments/searxng/settings.yml` 增加 `- name: google cse` + `disabled: true`，或配置其 API Key。
2. **修 Baidu 引擎**：返回 HTML 而非 JSON，属于反爬/页面变更；修解析或暂时禁用。
3. **修 Bing 引擎**：网络可达但 0 结果，且指标显示间歇失败；检查 Bing 引擎参数、区域与反爬页面。
4. **备用通道**：如仍不稳定，在 `.env` 配置已支持的 Tavily、Brave 或 Exa Key。
5. **评估口径**：把“任一联网工具成功且答案有引用”视为通过，避免把 `web_fetch` 误判为 `tool_missing`。

## 附件

- 复跑证据：[results-2026-12-03-0809.json](../../evals/chat_quality/results-2026-12-03-0809.json)
- 并发与指标报告：[web-search-concurrency-and-metrics-2026-12-03.md](web-search-concurrency-and-metrics-2026-12-03.md)
- 运维说明：[web-search-operations.md](web-search-operations.md)
