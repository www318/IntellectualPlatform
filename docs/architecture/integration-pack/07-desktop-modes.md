# 07 · Desktop D01–D03：双工作区与事件流

> 交付日期：2026-11-30。范围：hash 路由、Workspace / Professional 双模式壳、
> 动态侧栏、任务详情接持久化执行事件。Desktop 仍是 Tauri + 原生 TS。

## 1. 落地内容

| 任务 | 实现 | 文件 |
| --- | --- | --- |
| D01 hash 路由 | `#/workspace/...` 与 `#/professional/...`，刷新保持当前页面 | `desktop/src/router.ts` |
| D02 模式与导航 | 顶部 Workspace/Professional 切换；侧栏按模式分组渲染 | `desktop/src/modes.ts`、`index.html`、`main.ts` |
| D03 任务详情事件 | 轮询 `GET /api/runs/{id}/events?after=`，按游标追加，终态停止 | `main.ts`、`views/detail.ts` |

## 2. 路由映射

| Workspace | Professional | 视图 |
| --- | --- | --- |
| `#/workspace/overview` | — | 工作台 |
| `#/workspace/chat` | — | AI 对话 |
| `#/workspace/tasks` | `#/professional/runs` | 任务 / 运行记录 |
| `#/workspace/tasks/:id` | `#/professional/runs/:id` | 同一 `run_id` 的两种详情 |
| `#/workspace/agents` | `#/professional/agents` | 使用 / 配置同一个 Agent |
| `#/workspace/knowledge` | — | 知识库 |
| — | `#/professional/home` | 专业总览（原「更多」） |
| — | `#/professional/harnesses` | Harness Center |
| — | `#/professional/tools` | MCP 市场 |
| — | `#/professional/skills` | Skills |
| — | `#/professional/workflows` | 工作流 |
| — | `#/professional/devices` | 本地设备 |
| — | `#/professional/approvals` | 审批中心 |
| — | `#/professional/monitor` | 运行监控 |
| — | `#/professional/workspace` | 代码工作台 |

实现规则：

- 路由是 hash，因为 Tauri 静态托管没有 history fallback。
- `navigate()` 仍是不带框架的视图切换；路由只是把当前视图写进 URL。
- 从 Workspace 跳到只有 Professional 才有的页面（如 `mcp`）会自动切换模式；
  反向同理。
- 命令面板按「当前模式优先」列出页面，避免同名页面重复。
- 任务详情的 hash 使用真实 `run_id`，刷新后仍能打开同一个 Run。

## 3. 状态保持

已处理：

- 模式切换使用 `paint(reuse=true)`：已渲染的 panel 不重写 DOM。
- 离开 `workspace`（代码工作台）不再销毁 Monaco；切换模式回到该视图时，
  `bootstrapWorkspace(reuse=true)` 不会重新 paint。
- 终端 PTY 本来就独立于视图，模式切换不 `stopAll`。
- 每个模式记住自己的最后视图（`ipx.desktop.mode`）；刷新优先用 hash。
- 退出登录 / 401 时停止事件轮询并清空事件缓存。

仍未处理：

- 在 **同一模式内** 从代码工作台切到任务再返回，仍会重建 Monaco（`paint()`
  需要刷新数据）。未保存缓冲区的持久化是独立任务。
- 没有浏览器前进/后退历史栈；路由用 `replaceState`，避免 hashchange 循环。

## 4. 任务详情事件流

- 打开详情时调用 `api.runEvents(runId, cursor)`，先回放已落库事件，再每 1.5s
  拉取增量；Run 到达 `succeeded/failed/cancelled` 后停止定时器。
- 事件面板显示 `#sequence`、事件类型（去掉 `execution.` 前缀）、时间、工具/步骤/
  耗时，以及 payload 里的状态标签。
- 升级前的旧 Run 没有事件记录时显示「该运行没有事件记录」，不报错。
- 这里用 JSON + 游标轮询，不是 SSE。SSE 端点已可用，但桌面端 EventSource 不能
  携带 Bearer 头；下一步可用 fetch ReadableStream 手动解析 SSE，或在 Tauri 侧代理。
- 事件只追加不重排；若后端返回缺口，界面不会静默跳过（状态由服务端 sequence 保证）。

## 5. 验证

- `npm run typecheck` 通过。
- `npm run build` 通过。
- 路由冒烟：两种模式的每个导航项都做 `routeHash → parseRoute` 往返；
  `#/workspace/tasks/:id` 与 `#/professional/runs/:id` 均解析为 `task-detail`。
- 两种模式的侧栏与顶部切换用静态渲染截图检查（1200px），无溢出。
- 构建产物用无头 Chrome 加载，登录页正常渲染，启动脚本无致命异常。
- 未做真实登录后的 UI 自动化：需要本地租户账号；本轮只验证了构建、路由与静态布局。

## 6. 下一步

1. D05–D08：Harness 配置页、Agent 版本查看、Live Observatory、Trace Explorer。
2. 把 JSON 轮询升级为 fetch-stream SSE，支持 `Last-Event-ID` 与背压。
3. 代码工作台的 dirty buffer 持久化，解决「同模式内切走再回来」丢失未保存内容。
4. 权限守卫：Professional 入口需要 `professional.access` 或等价角色；目前在 UI
   层没有隐藏（后端仍会 403）。
