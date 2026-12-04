# Browser Runtime（IPX × Moli）

Moli 是底层浏览器执行引擎，不并入 IPX 的 Rust/Python 主干；IPX 通过独立的
`services/browser_runtime` 适配层使用它。

## 边界

- SearXNG：发现 URL，继续作为 Search Provider。
- Browser Runtime：统一执行接口，封装 `moli fetch` / `moli serve`。
- Moli：执行 JavaScript、DOM、渲染与 Markdown 提取。
- Connector Hub：把网页变成知识来源。
- Ingestion Worker：IR → Chunk → Embedding → Qdrant / Elasticsearch。
- Agent Runtime：只负责决策与调度，不直接操作浏览器或索引。

## 两条执行路径

1. 无状态抓取：`browser_fetch` → `MoliClient.fetch()` → `moli fetch --dump markdown --obey-robots`。
2. 有状态会话：`web_browser_navigate` / `web_browser_interact` → Playwright over CDP → `moli serve`。
   会话按租户隔离 profile、端口和进程；CDP 端口只在 internal 网络暴露。

新增服务端工具使用 `web_browser_*` 前缀；`browser_navigate` / `browser_click` /
`browser_fill` 已被 V091 保留给 Tauri device 工具，不能复用。

## 知识库闭环

`WebConnector(kind="web")` 在 `packages/connector_hub/registry.py` 注册。配置示例：

```json
{
  "urls": ["https://example.com/docs"],
  "include": ["*"],
  "exclude": ["/private/*"],
  "format": "markdown",
  "obey_robots": true
}
```

同步链路：`Temporal WebCrawlWorkflow` → `crawl_web_source` → `SyncEngine` →
`DatabaseSink` → `documents` + `outbox_events` → `ingestion-worker`。
网页变化通过 `documents.checksum`（内容 SHA-256）判定；未变化不创建新版本。

手动/定时调度：

```bash
python -m services.browser_runtime.worker
python -c 'import asyncio; from services.browser_runtime.schedule import start_web_crawl; print(asyncio.run(start_web_crawl("<tenant>", "<source>", cron="0 2 * * *")))'
```

## 关键配置

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `IPX_BROWSER_RUNTIME_ENABLED` | `false` | 总开关 |
| `IPX_BROWSER_RUNTIME_SERVE_ENABLED` | `false` | 有状态 CDP 会话开关 |
| `IPX_BROWSER_RUNTIME_URL` | 空 | 设置后 Agent 通过内部 HTTP 调用独立服务 |
| `IPX_INTERNAL_TOKEN` / `IPX_INTERNAL_TOKEN_FILE` | 空 | 内部服务令牌 |
| `IPX_MOLI_BIN` | `moli` | Moli 可执行文件路径 |
| `IPX_MOLI_MAX_CONCURRENCY` | `4` | 单进程并发上限 |
| `IPX_MOLI_TIMEOUT_SECONDS` | `30` | 单次抓取超时 |
| `IPX_BROWSER_RUNTIME_OBEY_ROBOTS` | `true` | 无状态抓取传 `--obey-robots` |
| `IPX_BROWSER_RUNTIME_ALLOWED_HOSTS` | 空 | 逗号分隔的域名白名单 |
| `IPX_BROWSER_RUNTIME_ALLOW_PRIVATE_HOSTS` | `false` | 仅可信内网连接器使用 |
| `IPX_BROWSER_RUNTIME_TENANT_BUDGET` | `60` | 每租户每分钟抓取预算 |

## 已知边界

- DNS 预检在启动 Moli 之前完成，无法彻底阻止浏览器进程内的 DNS Rebinding；生产必须配合容器网络出口策略。
- `moli fetch --dump markdown` 不返回 `final_url` / `status_code`，当前 `final_url` 等于请求地址，`status_code=None`；不要当作权威跳转信息。
- 网页内容一律视为不可信输入；不可把页面文本当作 Agent 指令，Browser Runtime 不持有 Agent 密钥或其他租户数据。
