# 联网搜索并发与供应商指标

## 并发与预算

`web_research` 对查询改写出的多条 query 并发搜索，再并发抓取排序后的网页。两阶段共用一个 semaphore，默认同时运行 4 个 query 或抓取任务；单个 query 内，Gateway 仍会并发调用已配置的供应商。共享 research deadline 和每个 provider/fetch 的超时仍然生效，失败页面只记录为失败，不阻塞其它页面。

可通过 `IPX_WEB_SEARCH_CONCURRENCY` 配置并发数，范围为 1–8，默认 4。变量已接入 `.env.example` 和 Compose 的 API / Agent Worker 服务。并发提高会增加同时发出的上游请求，建议先用 2–4 做线上观察。

当前仓库的 SearXNG 引擎配置启用 Baidu 与 Bing，关闭 Google、Google CSE 与 DuckDuckGo。部署时 SearXNG 挂载 `deployments/searxng/settings.yml`；修改此文件后需重建或重启 SearXNG 容器才能生效。

## Prometheus 指标

API `/metrics` 暴露：

- `ipx_web_search_provider_requests_total{provider,status}`：供应商请求计数；`status` 为 `success`、`empty`、`timeout` 或 `error`。
- `ipx_web_search_provider_seconds{provider}`：供应商请求耗时直方图。
- `ipx_web_search_engine_failures_total{provider,engine}`：元搜索供应商（如 SearXNG）返回的子引擎不可用计数。

标签不包含 query、URL、租户或用户数据。指标是进程内统计，Prometheus 应抓取所有 API 副本。

SearXNG 的 `provider=status="empty"` 表示整个 SearXNG 请求没有合并出结果；`engine_failures_total` 可进一步显示响应中报告了哪些子引擎故障。子引擎未报告故障但无结果时，仍应按真实空结果处理。

按供应商查看最近 5 分钟空结果率：

```promql
sum by (provider) (rate(ipx_web_search_provider_requests_total{status="empty"}[5m]))
/
clamp_min(sum by (provider) (rate(ipx_web_search_provider_requests_total{status=~"success|empty|timeout|error"}[5m])), 1e-9)
```

按供应商查看最近 5 分钟超时率：

```promql
sum by (provider) (rate(ipx_web_search_provider_requests_total{status="timeout"}[5m]))
/
clamp_min(sum by (provider) (rate(ipx_web_search_provider_requests_total{status=~"success|empty|timeout|error"}[5m])), 1e-9)
```

查看供应商 P95 延迟：

```promql
histogram_quantile(0.95, sum by (provider, le) (rate(ipx_web_search_provider_seconds_bucket[5m])))
```

`empty` 表示供应商请求成功但没有结果；`timeout` 与 `error` 分开统计。空结果不能单独证明供应商故障：也可能是 query、地区或该主题覆盖不足，需和 timeout/error、其它供应商结果及人工抽样一起判断。

## 验收建议

部署后用同一评估集跑 3 次，记录 `web_research` 总耗时 P50/P95，以及每个 provider 的空结果率、超时率和 P95 延迟。重点确认并发后引用数量和来源质量没有下降；TOOL-3 的无结果应继续返回明确限制，不能由模型补写版本号。

评估口径：一般联网问答允许 `web_search`、`web_research` 或 `web_fetch` 中任一工具成功，但仍必须返回引用；用户明确要求“只调用某个工具”时，继续严格检查指定工具是否执行。
