# IPX Browser Runtime 源码级架构审查

审查日期：2026-12-04
范围：当前工作区的 Browser Runtime、Agent 浏览器工具、Web Connector、知识摄取和 Temporal/Compose 部署。
方式：只读静态源码审查；未修改实现代码，未运行测试，也未连接运行中的部署。

## 结论摘要

当前代码已经形成可识别的端到端结构：Agent 工具调用进入 Browser Runtime，浏览器访问结果既可返回 Agent，也可由 Web Connector 写入知识库并进入摄取/索引；有状态浏览器会话通过 Moli Serve 与 Playwright/CDP 工作。源码中已有 SSRF 预检、robots 检查、租户会话归属检查、Moli 子进程超时/输出限制、工具审批元数据、Temporal 重试和观测指标。

这证明了架构路径和若干控制点已经存在，不能据此认定生产安全或可靠性已经达标。静态审查发现 **5 项 P1、4 项 P2**：除安全与一致性问题外，当前 Compose 的异步 Connector Worker 未配置 Browser Runtime 地址/启用开关，Web 数据源异步同步路径实际不会连到独立 Browser Runtime。状态会话操作缺少统一响应大小/执行时间上限，启动失败的 Playwright 客户端清理不完整，删除索引错误被吞掉，以及 Moli 安装使用 latest 都需要处理或在运行环境中确认。

## 证据等级

- **源码已证实**：由当前代码路径直接得出。
- **设计文档声明**：已有文档描述，但本次静态审查没有环境证据验证。
- **待运行验证**：依赖 Docker 网络、Moli/Chromium 具体行为、Temporal 调度或真实服务状态，单看源码不能定论。

## 真实调用链

### Agent 即时浏览器工具

1. API 为租户 Agent 注册 `web_browser_fetch`、`web_browser_extract`、`web_browser_navigate`、`web_browser_interact`，定义风险级别，并将 interact 设置为默认需审批：`services/api/routers/agent.py:490-499`、`services/api/database.py:252-281`。
2. Agent 请求中的 `builtin_handler` 根据工具名路由到浏览器工具分发器，并把已认证请求里的 tenant/user 传下去：`services/api/routers/agent.py:3191-3208`。
3. 分发器调用具体适配器；fetch/extract 走无状态 Moli 抓取或正文整理，navigate/interact 先要求 tenant，再对会话做归属校验。成功/拒绝审计仅覆盖 navigate/interact：`services/agent_runtime/tools/browser/run_tool.py:39-82`。
4. Manager 按 `IPX_BROWSER_RUNTIME_URL` 选择远程 HTTP 服务或当前进程内 BrowserManager：`services/agent_runtime/tools/browser/runtime.py`。远程模式的 fetch/action/create/close 带内部 token（如果 token 非空）：`services/browser_runtime/client.py:18-27,29-82`。
5. BrowserManager 对 fetch 执行预算、span/指标与异常记录；Fetcher 做 URL/DNS/host allowlist 预检后执行 Moli CLI：`services/browser_runtime/manager.py:53-77`、`services/browser_runtime/fetcher.py`。
6. Agent fetch 结果正文截到 8,000 字符，但没有 `truncated` 字段；Moli fetch 的 `final_url` 被有意设为请求 URL、HTTP 状态为 null：`services/agent_runtime/tools/browser/fetch.py:8-20`、`services/browser_runtime/schemas.py`。

### 有状态浏览器会话

1. `create_session` 要求 tenant_id，按租户会话数限额创建 Moli Serve 子进程和 profile，并等待端口就绪：`services/browser_runtime/manager.py:99-106`、`services/browser_runtime/session.py:52-112`。
2. 具体动作先通过 session_id + tenant_id 查找会话；跨租户或过期会话拒绝：`services/browser_runtime/manager.py:112-119`、`services/browser_runtime/session.py:114-126`。
3. Playwright 通过 loopback CDP 连接 Moli，页面层安装 request route guard；navigate 对初始 URL、robots 和 wait 状态校验，随后返回实际 URL/status/title：`services/browser_runtime/playwright_adapter.py:40-102`。
4. interact 进行动作风险分类，CRITICAL 直接拒绝；其余动作执行 click/fill/press/select/scroll/screenshot/read：`services/browser_runtime/playwright_adapter.py:123-157`。

### Web Connector → RAG 摄取

1. API 对数据源同步调用 Connector Hub；async 路径启动 `ipx-connector-sync` 工作流：`services/api/routers/data_sources.py:103-146`。Web Connector 通过注册表作为 `web` 类型提供：`packages/connector_hub/registry.py:35-48`。
2. Web Connector 校验配置中的 URL、发现配置的 URL 列表，并在 read 阶段调用 BrowserManager；公共 Web 页没有源站 ACL，按租户默认可见：`packages/connector_hub/connectors/web/connector.py:27-94`。
3. `SyncEngine` 基于资源版本与内容 checksum 判断新增/修改/跳过/删除，并按 checkpoint_every 保存状态：`packages/connector_hub/engine.py`。
4. `DatabaseSink` 写 documents、可选写 uploaded outbox，更新 connector 记录和 ACL，再调用 ingestion pipeline 或异步索引：`services/connector_hub/sinks.py:84-140`。删除路径会清向量/词法索引并删除文档：`services/connector_hub/sinks.py:168-188`。
5. Connector Temporal workflow/activity 最大重试 3 次；Browser Runtime 自己也定义另一条 `ipx-web-crawl` 工作流：`services/connector_hub/workflow.py`、`services/connector_hub/activities.py`、`services/browser_runtime/workflow.py`、`services/browser_runtime/worker.py`。当前 API 数据源同步入口使用 Connector Hub workflow；Browser Runtime workflow 的调用入口没有在本次 `rg` 路径中找到，属于需要确认是否保留的重复编排路径。

## 发现项

### P1 — 内部 HTTP 服务在 token 未配置时接受未认证业务请求

**证据：** `services/browser_runtime/server.py:39-45` 只有在 `expected` 非空且 token 不匹配时才拒绝；`IPX_INTERNAL_TOKEN` 与 token file 都为空时会直接通过。开发 Compose 的 browser-runtime 与 browser-worker 都将 token 默认设为 `${IPX_INTERNAL_TOKEN:-}`：`deployments/compose/compose.yaml:1111,1139`。远程客户端在 token 为空时不发 header：`services/browser_runtime/client.py:26-27`。

**影响：** 只要调用方能访问 Docker 内部端口，就可以无 token 调用抓取和会话接口。端口没有映射到宿主机降低了外部暴露面，但不能替代服务认证；横向移动或错误网络配置会扩大风险。

**建议：** 服务启动时强制要求非空 token，缺失就拒绝启动；在所有环境中统一用 secret 文件/secret store；集成测试覆盖缺失、错误、正确 token。健康检查可单独保留匿名接口。

### P1 — 无状态抓取对初始 URL 做 SSRF 校验，但 Moli 跟随的重定向无法逐跳由 IPX 校验

**证据：** `BrowserFetcher.fetch()` 只在启动 Moli 前调用一次 `validate_fetch_url`；`MoliClient.fetch()` 将 URL 交给 `moli fetch`，没有可见的重定向回调：`services/browser_runtime/fetcher.py`、`services/browser_runtime/moli_client.py:73-90`。SSRF 校验实现明确指出 DNS 预检无法消除 DNS rebinding，并要求容器网络策略：`services/browser_runtime/security.py:1-6`。Compose 未为 browser-runtime 声明隔离出站网络/egress policy：`deployments/compose/compose.yaml:1094-1122`。

**影响：** 公网允许访问的初始主机可返回指向私网/云 metadata 的跳转；DNS 解析也可能在预检和实际请求间变化。当前源码无法证明跳转请求仍会被 IPX 策略拦截。

**建议：** 把出站访问限制作为强制部署控制（拒绝 loopback、RFC1918、link-local、metadata 网段，并限制 DNS/端口）；使用可逐跳校验的抓取传输，或确认 Moli 的重定向和网络策略并用容器级集成测试验证。不要只依赖初始 DNS 预检。

### P1 — 同一租户相同 profile_id 会得到相同目录，不支持并发独占

**证据：** profile 路径由 `sha256(tenant_id:profile_id)` 决定，不包含 session_id；并允许每租户最多 4 个活跃 session：`services/browser_runtime/session.py:63-71,94-104`。

**影响：** 同租户用同一 profile_id（包括省略 profile_id）创建两个会话时，会让两个 Moli Serve 进程争用相同 Chromium 用户目录。可能启动失败、锁定冲突，或跨会话共享 Cookie/浏览状态，破坏会话隔离预期。现有测试只验证不同租户目录不同，没有测试同租户并发同 profile：`tests/unit/test_browser_integration.py`。

**建议：** 明确产品语义：若每个 session 应隔离，目录加入 session UUID；若 profile 是可复用持久身份，则对同一 tenant/profile 做唯一租约/互斥，禁止并发挂载，并显式定义 Cookie 持久化与授权边界。

### P1 — Connector 文档提交和同步 state/checksum 分开提交，Temporal 重试可能重复创建版本

**证据：** `DatabaseSink.apply()` 先提交 document/outbox（`services/connector_hub/sinks.py:119-123`），之后再 upsert connector record 和 ACL，随后索引；`SyncEngine` 只有 sink 成功返回后才更新资源 state，最终由 `DatabaseStateStore.save()` 单独提交（`packages/connector_hub/engine.py`、`services/connector_hub/repository.py:108-121`）。Activity/Workflow 设置最多 3 次重试：`services/connector_hub/workflow.py:12-23`。

**影响：** 若 document commit 后、record/state 更新前活动失败，重试时旧 state 会让同一内容再次被判为新增/修改；`DatabaseSink` 根据现有 document.version 加一并再次索引，可能产生重复版本/重复 outbox 事件。代码注释称重试安全，但该故障窗口没有原子性或按源 checksum 幂等键保障。

**建议：** 使资源状态、document/version、source record 与 outbox 在一个数据库事务中提交；异步索引事件用稳定幂等键/唯一约束；针对“提交后强制抛错再重试”增加故障注入测试。

### P1 — Compose 的异步 Connector Worker 没有连接独立 Browser Runtime

**证据：** API 服务配置 `IPX_BROWSER_RUNTIME_ENABLED` 与 `IPX_BROWSER_RUNTIME_URL=http://browser-runtime:8000`：`deployments/compose/compose.yaml:91-93`。但数据源 async API 调用 `start_connector_sync()`，投递到 `ipx-connector-sync`：`services/api/routers/data_sources.py:103-146`。对应 `connector-worker` 使用 `deployments/docker/api.Dockerfile`，其镜像未安装 Moli；Worker 环境变量没有 `IPX_BROWSER_RUNTIME_URL` 或 `IPX_BROWSER_RUNTIME_ENABLED`：`deployments/compose/compose.yaml:931-945`、`deployments/docker/api.Dockerfile:1-24`。因此 `WebConnector._fetch()` 的 `get_browser_manager()` 回退到进程内 BrowserManager，而该 Worker 没有启用 Browser Runtime，也没有可执行 Moli：`services/agent_runtime/tools/browser/runtime.py`、`services/browser_runtime/config.py:36-70`。

**影响：** `POST /api/data-sources/{id}/sync?mode=async` 或 `/sync-async` 对 Web Connector 将在异步 Worker 中失败；API 的 inline 同步可以连 browser-runtime，因此两种模式会出现行为差异。独立 `browser-worker` 确实配置了 Browser Runtime URL，但它监听 `ipx-web-crawl` 队列，而当前 API 数据源同步入口投递的是 `ipx-connector-sync`，没有在代码中发现该入口转投另一队列。

**建议：** 让 `connector-worker` 像 API 一样配置 browser-runtime URL、启用开关和内部 token，并加入 `depends_on: browser-runtime: service_healthy`；或统一数据源同步只用 `ipx-web-crawl` worker。随后用 Compose 集成验收分别执行 inline/async Web 同步，确保结果、审计和失败状态一致。

### P2 — 状态会话的 extraction 与 screenshot 没有结果大小/动作超时上限

**证据：** Moli CLI fetch 有 stdout/stderr 上限：`services/browser_runtime/moli_client.py:57-70,121-139`；但 CDP `page.content()`、`inner_text()` 的返回结果没有截断/上限：`services/browser_runtime/playwright_adapter.py:104-120`。`screenshot` 的全页模式直接 Base64 编码，没有尺寸或字节上限：同文件 `143-150`。内部 HTTP action body 是任意 `dict`，未复用 Agent 的 JSON schema：`services/browser_runtime/server.py:34-36,80-85`。客户端 action HTTP timeout 固定为 60 秒：`services/browser_runtime/client.py:71-82`。

**影响：** 大页面、全页截图或恶意 selector 会放大浏览器进程、Runtime API、序列化和 Agent 进程内存；内部 API 请求也不保证 Agent schema 的字段长度约束。

**建议：** 在 Runtime API 边界复用 Pydantic action schema；对提取文本/HTML、截图像素和 Base64 字节设上限；给每个动作统一加执行 deadline，并为超限返回显式 `truncated`/错误状态。

### P2 — Playwright 连接失败路径可能遗留客户端，关闭顺序也不能保证清理 Moli

**证据：** `_ensure_page()` 在启动 Playwright 后若 CDP 连接或 guard 安装失败，仅包装异常，没有 `playwright.stop()`：`services/browser_runtime/playwright_adapter.py:50-61`。`BrowserManager.close_session()` 先 await adapter.close，再关闭 SessionManager 中 Moli 进程：`services/browser_runtime/manager.py:108-110`；adapter.close 的 `browser.close()` 虽有 finally stop Playwright，但如果 close 抛出，manager 不会执行 session close。

**影响：** 反复连接失败可留下 Playwright driver；关闭失败可能让 Moli 子进程继续运行，直到 TTL 清理或容器重启。进程有 SIGTERM/SIGKILL 管理，但错误路径未覆盖完整生命周期。

**建议：** 用 try/finally 保证创建失败时 stop Playwright；关闭 session 时分别清理 adapter 与子进程，即便前一阶段抛错也继续执行；增加连接失败、关闭失败与超时清理测试。

### P2 — Connector 删除外部索引失败后仍删除数据库文档并推进删除状态

**证据：** 删除向量/词法索引的异常被捕获后只写 warning，随后仍删除 `documents` 行、标记 source record deleted 并返回：`services/connector_hub/sinks.py:168-188`；`SyncEngine` 成功返回后移除 state 中资源并 checkpoint：`packages/connector_hub/engine.py`。

**影响：** 外部 Qdrant/Elasticsearch 清理失败可能留下不可见孤儿向量/词法记录；数据库记录消失后，后续同步缺少 document_id，自动重试清理的依据也可能丢失。该问题是数据一致性与存储泄漏，不一定导致当前查询可见。

**建议：** 将外部索引删除改为可重放 outbox/tombstone 任务；保留清理失败状态并重试，只有确认清理或进入明确的补偿队列后才推进删除完成。

### P2 — Moli 安装使用 latest 下载地址，构建不可复现

**证据：** `deployments/docker/browser-runtime.Dockerfile:4,11-12` 默认拉取 GitHub release 的 `latest` 安装脚本并执行，未固定 release 版本或校验脚本/二进制 checksum。Compose 使用同一 Dockerfile 构建 browser-runtime 和 browser-worker：`deployments/compose/compose.yaml:1096-1131`。

**影响：** 同一提交在不同时间构建可得到不同 Moli 版本；上游 latest 或安装脚本变化会影响行为、性能和供应链风险，也难以复现线上故障。

**建议：** 固定 Moli release 版本和架构产物，校验 SHA-256/签名；记录构建版本并让 CI 检查镜像中版本与锁定值一致。

## 已存在且有效的控制

- URL 只允许 HTTP(S)、禁止 URL 凭据和非标准端口；DNS 返回的所有地址都会检查，不接受私网/保留地址（除非显式允许）：`services/web_search/security.py`。
- Stateful navigation 和页面 request route guard 都会调用 URL 校验；robots.txt redirect 也逐跳校验：`services/browser_runtime/playwright_adapter.py:63-90`、`services/browser_runtime/security.py:85-116`。
- Agent 工具定义将 interact 标为 HIGH 且要求审批；动作分类也会拒绝 CRITICAL（例如敏感字段 fill 和 destructive action）：`services/api/database.py:255-281`、`services/browser_runtime/actions.py`。
- Agent 浏览器工具将认证身份 tenant_id 覆盖进 arguments；有状态动作强制 tenant_id，SessionManager 检查 session owner：`services/api/routers/agent.py:3202-3208`、`services/agent_runtime/tools/browser/run_tool.py:49-51`、`services/browser_runtime/session.py:114-126`。
- Moli CLI 限并发、超时、输出字节数，POSIX 下在独立进程组中终止超时/取消子进程：`services/browser_runtime/moli_client.py:105-164`。
- Browser Runtime 的 fetch/action 指标和 fetch span 已存在；工具层对有状态 navigate/interact 写安全审计：`services/browser_runtime/manager.py:63-76`、`services/agent_runtime/tools/browser/run_tool.py:61-81`。

这些控制不能抵消上方缺陷，也不意味着运行环境已验证。

## 测试基线与验证边界

本次没有执行测试。静态检查到：

- `tests/unit/test_browser_runtime.py` 有 10 个测试函数，覆盖 CLI 参数、结果元数据、默认关闭、初始 URL SSRF、超时、输出上限、CLI 错误/缺失和格式校验。
- `tests/unit/test_browser_integration.py` 有 7 个测试函数（含参数化动作风险），覆盖 Agent 工具分发、Connector checksum 去重、robots、host allowlist、不同租户 session 隔离与风险分类。
- 源码中未看到覆盖以下审查风险的测试：内部 token 缺失必须拒绝、Moli fetch 重定向到私网、同租户同 profile 并发、Playwright 初始化/关闭异常清理、CDP 输出上限、Sink commit 后 Temporal retry 的重复版本、索引删除失败后的补偿。

**未验证项：** Moli 实际 redirect/fetch 行为；Moli/Chromium 的进程树和 profile 锁行为；Docker Compose 最终合并网络与 prod secret 内容；运行时 egress ACL；Temporal worker 实际注册队列与重试；Redis 宕机时预算旁路的业务接受度；Qdrant/Elasticsearch 与 Postgres 失败时的一致性；真实负载下 CPU/内存/队列上限。需在隔离环境中验证后才能判断运行状态。

## 部署与模块边界观察

- 模块边界总体清晰：`services/browser_runtime` 包住 Moli/会话/HTTP，`services/agent_runtime/tools/browser` 适配模型工具，`packages/connector_hub` 描述 Connector/SyncEngine，`services/connector_hub` 负责 DB sink，`services/ingestion_worker` 做后续解析索引。
- Compose 中 browser-runtime 只 `expose` 8000/9222，没有宿主机端口映射，设计上减少了直接公网入口；但 compose 默认内部 token 为空，认证层因此没有强制生效。容器 egress 没有可见的网络分区或出口代理控制。
- Dockerfile 以非 root 用户运行，这是良好隔离；但 Moli 的安装来源浮动，不利于可重现供应链审计。
- 有两条 Web crawl workflow：Connector Hub `ipx-connector-sync` 和 Browser Runtime `ipx-web-crawl`。API 数据源同步当前接 Connector Hub 路径；`services/browser_runtime/schedule.py` 的入口未在本次代码搜索中发现生产调用。建议确认后删除冗余路径或明确职责，以免监控、重试和运维入口分叉。
- `check_tenant_budget()` 复用 Redis rate limiter，而其故障策略是 fail-open：`services/api/ratelimit.py`。这是已声明的可用性取舍，意味着 Redis 故障时租户浏览器预算不再构成硬上限；需要产品/安全负责人确认是否适合 Browser Runtime。

## 建议整改顺序

1. **先封闭安全边界**：token 缺失 fail-closed；部署出口规则；验证/限制重定向与 DNS rebinding；会话 tenant/profile 绑定模型明确化。
2. **再修恢复一致性**：Connector sink/state 原子化或稳定幂等；删除索引失败补偿；加入对应故障注入测试。
3. **补浏览器资源围栏**：Action schema、文本/截图上限、统一 deadline、Playwright/Moli 全路径清理。
4. **提高构建与运行可观测性**：固定 Moli 版本/校验摘要；检查两条 Temporal 工作流是否重复；确认 Redis fail-open 决策和实际网络拓扑。
5. 完成以上改动后再做隔离 Docker + Temporal 集成验证和负载测试；单元测试通过不能代替生产准备度验收。

## 本轮改动范围

仅新增本审查文档；没有改动任何运行时、Agent、Connector、摄取或部署实现代码。由于工作区原本已有大量未提交变更，本轮没有执行 Git 写操作，也没有清理其他文件。
