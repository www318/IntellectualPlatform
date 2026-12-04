# B3-07-04-00 · Desktop API Client 审计报告

> 审计基线：`10b3663`（B3-07-03 已推送）
> 审计方式：只读扫描 + 调用面核对，未修改代码、未新增接口。
> 范围：`desktop/src`、`packages/ui-contract`、`contracts/openapi`、桌面端测试。
> 结论仅针对 API Client 收敛；业务状态管理、页面数据编排不在本阶段。

## 1. 结论摘要

1. **统一客户端已经存在**：`packages/ui-contract` 的 `createApiClient` 已承担 bearer 注入、401 单次刷新、`ApiError`、JSON/FormData、AbortSignal 与 SSE 帧解析，不需要另造第三套。
2. **旧 `desktop/src/api.ts` 的实际使用面远小于 198 个方法**：真实调用集中在 `api.agentRuns(20)`、`api.me()`、`useWorkspaceReview.ts` 的 8 个模型/变更摘要方法，以及 `im.ts` 使用的 `API_ORIGIN`、`session.token/refreshToken/tenantSlug`。其余方法没有调用方。
3. **只有 2 处绕过统一客户端**：旧 `api.ts` 自身的 `fetch`，以及 `agent-command-center/api.ts` 的裸 `fetch`。后者使用相对路径 `/runs` + `credentials: "include"`，与 `http://localhost:18000/api` 的 bearer 体系不一致，属于现存缺陷。
4. **SSE 全部已经走 `client.stream`**，缺口不在传输，而在每个调用方各自重复游标、去重、重连与终态处理。
5. **契约快照落后**：`contracts/openapi/ipx-api-v1.json` 有 232 条 path，但 `change-reviews`、`capabilities`、`knowledge-graph` 三组均为 0；`scripts/validate_contracts.py` 只校验 `*.yaml`，不会发现 JSON 快照落后。
6. **04-02 不是“替换 198 个方法”**，而是“迁移 11 处真实调用 → 加引用守卫 → 删除旧文件”。这比逐方法迁移风险更低，也更符合现有代码事实。

## 2. 客户端清单

| 入口 | 角色 | 现状 | 结论 |
| --- | --- | --- | --- |
| `packages/ui-contract/src/transport/http.ts` | 共享 HTTP + SSE 传输层 | `request` / `stream` / `setUnauthorizedHandler`；bearer、401 单次刷新、`ApiError`、FormData、AbortSignal、SSE frame parser | 保留为唯一传输层 |
| `desktop/src/app/api.ts` | Desktop 装配层 | `DesktopTokenStorage` + `SessionStore` + `createApiClient({ baseUrl: ${API_ORIGIN}/api })`；另有任务控制面辅助函数 | 保留为 Desktop 唯一 API 入口 |
| `desktop/src/app/capabilities-api.ts` | 能力查询 | 全部 `client.request` | 已收敛 |
| `desktop/src/app/change-reviews-api.ts` | Change Review | 全部 `client.request` / `client.stream` | 已收敛 |
| `desktop/src/app/plugins-api.ts` | 插件管理 | 全部共享 client；含 800ms 任务轮询 | 已收敛 |
| `desktop/src/app/knowledge-graph/api.ts` | 知识图谱 | 全部 `client.request` | 已收敛 |
| `desktop/src/api.ts` | 旧桌面客户端 | 约 198 个方法；自带 `API_ORIGIN`、`BASE`、`session`、SSE、401 刷新 | 迁移 3 处调用后删除 |
| `desktop/src/app/pages/agent-command-center/api.ts` | Agent Command Center | 裸 `fetch`，相对 `/runs`，`credentials: include` | 04-03 迁移 |
| `desktop/src/im.ts` | IM / Tauri 配对 | 引用旧 `API_ORIGIN`、`session` | 04-02 改指向 `app/api` |

## 3. 旧客户端真实调用面

直接引用旧 `desktop/src/api.ts` 的文件只有 4 个：

| 文件 | 引用符号 | 实际用途 | 迁移动作 |
| --- | --- | --- | --- |
| `desktop/src/app/pages/WorkspacePage.tsx:34` | `api` | `:687` 仅调用 `api.agentRuns(20)` | 改为 `client.request<AgentRun[]>("/agent/runs?limit=20")` |
| `desktop/src/app/pages/LocalMcpPage.tsx` | `api` | 仅调用 `api.me()` 获取 `tenant_id` | 改为 `client.request<User>("/auth/me")`，或直接使用 `useAuth().user` |
| `desktop/src/app/pages/workspace/useWorkspaceReview.ts:3` | `api, ApiError` | `modelProfiles`、`list/create/get/deleteChangeDigest`、`analyzeChangeDigestBatch`、`retryChangeReview` 共 8 个方法；`ApiError.status` 用于分类失败 | 改为 `client.request` + `@ipx/ui-contract` 的 `ApiError` |
| `desktop/src/im.ts:8` | `API_ORIGIN, session` | `:82` 基址；`:83-85` 取 access / refresh / tenantSlug | `API_ORIGIN`、`session` 改从 `app/api` 引入；tenantSlug 补 Desktop 级读取函数 |

补充事实：

- `ChatPanel.tsx` 的 `../../api` 解析到 `desktop/src/app/api.ts`，不属于旧客户端。
- 旧 `api.ts` 的 `streamRunEvents` / `streamAgentAnswer` 没有调用方。
- 旧 `api` 对象其余方法没有页面或测试引用。
- 旧 `API_ORIGIN` 在桌面端只剩 `im.ts` 使用。

**迁移判断**：先迁移上述 11 处调用，再用静态守卫确认 `desktop/src/api.ts` 无引用，最后删除整文件。不要在旧对象上继续补方法，也不要保留无调用方的兼容壳。

## 4. 认证、租户与错误处理

| 能力 | 现状 | 缺口 |
| --- | --- | --- |
| bearer 注入 | `http.ts:82-86`，登录/刷新匿名 | 无 |
| 401 刷新 | `http.ts:93-146`，并发请求共享一次刷新 | 无 |
| 登出回调 | `auth.tsx:36-39` 挂载 `setUnauthorizedHandler` | 无 |
| 令牌存储 | `app/api.ts:40-95`，Keychain 优先、localStorage 兜底 | 无 |
| 租户上下文 | 登录 slug 写在 `ipx.desktop.tenant_slug`（`LoginPage.tsx:6,23`）；旧 `session.tenantSlug()` 读取同一键 | 新 `SessionStore` 不持有 slug；`im.ts` 仍依赖旧 session |
| 错误类型 | 共享 `ApiError(message, status)` | `agent-command-center/api.ts` 抛普通 `Error`，丢失 status 与统一文案 |
| 全局错误提示 | 各页面自行 catch 并渲染 | 不在本阶段统一业务状态，只要求错误类型与文案来源一致 |

**租户建议**：不要把 `tenantSlug` 塞进 framework-agnostic 的 `SessionStore`。在 `desktop/src/app/api.ts` 或 `desktop/src/app/auth.tsx` 提供 `readTenantSlug()` / `writeTenantSlug()`，`im.ts` 改用该函数。这样共享契约包仍只负责令牌。

## 5. SSE 现状

| 调用方 | 端点 | 游标 | 去重 | 自动重连 | 终态停止 | 取消 |
| --- | --- | --- | --- | --- | --- | --- |
| `change-reviews-api.ts:1216` + `change-review-events.tsx` | `/change-reviews/sessions/{id}/events` | `after` + `timeout=30` | sequence | 3s | 终态事件 | AbortController |
| `RunDetailPage.tsx:303` | `/runs/{id}/events?after=` | `aggregate_version` | 隐式 | 3s + JSON 补齐 | `done` | AbortController |
| `AgentTimelinePage.tsx:754` | `/runs/{id}/events?after=0` | 本地 sequence | 无 | 无 | `done` 仅置终态 | AbortController |
| `TeamsPage.tsx:308` | `/runs/{id}/events?after=0` | 本地 sequence | 无 | 无 | 无 | AbortController |
| `ChatPanel.tsx:937` | `/agent/chat/stream`、`/knowledge-bases/{id}/agent/stream` | 无（对话流） | 不适用 | 无 | 流关闭收尾 | 新回合取消旧流 |

其他事实：

- 全部活动 SSE 已使用共享 `client.stream`，不存在第二个 SSE 传输实现。
- `ChangeReviewEventProvider`（`change-review-events.tsx:183`）已定义但未挂载；页面直接使用 `useChangeReviewEventStream`。
- 旧 `api.ts` 的两个 SSE 方法已无调用方。
- 共享 `stream` 只负责帧解析、401 与 abort，不负责重连、游标、终态，这是 04-06 要补的基础设施。

## 6. 轮询现状

| 位置 | 周期 | 对象 | 备注 |
| --- | --- | --- | --- |
| `WorkflowsPage.tsx:242` | 1.5s | 工作流运行状态 | 运行详情期间 |
| `ChatPanel.tsx:860` | 2.5s | 待审批工具 | 与 SSE 并存 |
| `CollaborationsPage.tsx:149` | 4s | 协作运行详情 | |
| `AgentCommandCenterPage.tsx:123` | 5s | 根运行列表 | 依赖裸 fetch 模块 |
| `AgentBoardPage.tsx:366` | 20s | Agent 看板 | |
| `plugins-api.ts:105` | 800ms | 插件安装任务 | 已有终态停止测试 |
| `ServiceStatus.tsx:39` | 健康探测 | `/health` | 非业务资源 |
| `PairingDialog.tsx:57` | 倒计时 | 本地 | 非 API |
| `BrowserWorkspace.tsx:318,335` | 下载状态 | Tauri 命令 | 非 HTTP |

轮询统一不在 04-06 强制替换为 SSE；本阶段先收敛请求方式、取消与清理，避免改变业务节奏。

## 7. 特殊协议与边界

- **A2A**：`A2APage.tsx` 是“规划中”占位页，没有任何请求。
- **Browser Task**：`BrowserWorkspace.tsx` 通过 `desktop/src/browser.ts` 的 Tauri `invoke`，不走 HTTP，不纳入 API Client 迁移。
- **Change Review / Knowledge Graph / Capabilities / Plugins**：已全部走共享 client，迁移时只做行为回归。
- **裸 fetch**：全仓生产代码只剩 `agent-command-center/api.ts` 与旧 `api.ts` 内部。

## 8. 契约与测试现状

- `contracts/openapi/ipx-api-v1.json`：232 条 path；`/api/change-reviews`、`/api/capabilities`、`/api/knowledge-graph` 均为 0；`/api/plugins` 2 条、`/api/agent/runs` 8 条。
- `scripts/validate_contracts.py:319` 只 glob `contracts/openapi/*.yaml`，不会校验 JSON 快照。
- `packages/ui-contract/src/transport/http.test.ts`：覆盖 bearer、并发 401、`ApiError`、SSE 401 重试、跨 chunk frame。
- `desktop/src/app/change-reviews-contract.test.ts`：手写样本锁定 Decision List / Detail / Run List 形状；引用的 `tests/test_dump_change_review_contracts.py` 不存在。
- `desktop/src/app/plugins-api.test.ts`：覆盖插件请求与 800ms 轮询终态停止。
- **缺口**：没有统一 HTTP 页面级回归；SSE 只有共享传输的单测，没有针对各页面重连/游标行为的测试。

## 9. 04-01 至 04-07 实施建议

| 子阶段 | 内容 | 关键文件 | 独立验收 |
| --- | --- | --- | --- |
| 04-01 | 固定 Client 契约：补 `timeoutMs`、请求追踪 header 与错误归一化；不新增 endpoint 目录 | `packages/ui-contract/src/transport/http.ts`、`http.test.ts` | 单测覆盖超时、abort、401、错误 |
| 04-02 | 迁移旧 `api.ts` 的 11 处调用；补 `readTenantSlug()`；加“禁止再引用旧客户端”的静态守卫；删除旧文件 | `WorkspacePage.tsx`、`LocalMcpPage.tsx`、`useWorkspaceReview.ts`、`im.ts`、`app/api.ts` | typecheck + Vitest + 构建 + 工作台/LocalMcp/IM GUI |
| 04-03 | `agent-command-center/api.ts` 改用 `client.request`，保留 normalize 函数；修正 `/runs` 基址与 `/agent/runs` 不一致 | `agent-command-center/api.ts` | 路径单测 + 指挥中心 GUI |
| 04-04 | 认证/租户/错误统一：slug 读写集中、错误统一 `ApiError`、禁止页面自造基址 | `app/api.ts`、`auth.tsx`、`app/pages` | 登录、401 登出、错误文案回归 |
| 04-05 | 超时、取消、重试、追踪规范落地；默认不自动重试非幂等写请求 | `http.ts` + 调用点 | 超时/abort/重试单测 |
| 04-06 | 抽共享可续传流适配器（游标、去重、终态、3s 重连、abort），迁移 CR / RunDetail / Timeline / Teams；ChatPanel 保持对话流语义 | 新增 `app/realtime/`、5 个 SSE 调用方 | 假流回归 + 断线续传 GUI |
| 04-07 | 全量迁移与门禁：OpenAPI JSON 补齐/校验、契约测试、HTTP/SSE 回归、GUI | `contracts/openapi`、`scripts/validate_contracts.py`、全量测试 | 第 11 节门禁 |

### 建议提交拆分

1. `04-01 统一 Client 超时/错误/追踪契约`
2. `04-02 退役旧 src/api.ts`
3. `04-03 迁移 Agent Command Center 数据层`
4. `04-04 统一认证、租户与错误`
5. `04-05 统一超时、取消与请求追踪`
6. `04-06 统一可续传 SSE 基础设施`
7. `04-07 契约补齐与全量验收`

每批独立 typecheck + Vitest；涉及页面行为的批次追加生产构建与 GUI。

## 10. 明确不做

- 不新增或修改后端 API 路径、请求/响应语义。
- 不把 A2A、Browser Task、KG、Change Review 的事件表合并。
- 不在本阶段引入 Zustand/Redux/TanStack Query 或重写页面数据编排。
- 不把所有轮询改成 SSE。
- 不保留无调用方的旧 `api.ts` 兼容壳。
- 不改变 `packages/ui-contract` 的 framework-agnostic 定位。

## 11. 最终门禁

- TypeScript 类型检查通过。
- 全量 Vitest 通过（含 `packages/ui-contract`）。
- 生产构建通过。
- API 契约测试通过；OpenAPI JSON 快照与已挂载路由一致。
- HTTP / SSE 回归通过（401、断线续传、终态、abort）。
- GUI 实际请求验收：登录、Workspace 终端最近 Run、LocalMcp 连接、Agent Command Center、Change Review、Knowledge Graph、插件安装。
