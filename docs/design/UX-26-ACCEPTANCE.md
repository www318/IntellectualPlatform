# UX-26 Agent Command Center — 生产实现与验收记录

- 分支：`codex/e2e-04b-desktop-orchestration`
- 设计基线：`267738b`（`docs/design/ux-26-agent-command-center.html`）
- 范围：Phase 2–8 生产实现；不合并 `main`，不修改后端业务状态机。

## 实现摘要

| 区域 | 实现 |
| --- | --- |
| Run Context Bar | 当前 Team Run / Agent Run、真实状态、运行中/完成/失败计数、Token、时长、取消与布局动作 |
| Task Navigator | Team Run 列表、Team Board 任务（含 worktree）或执行节点、筛选、SSE 连接状态 |
| Execution Canvas | 复用 `AgentTreeCanvas` 与 `layoutTree`，新增重置视图、聚焦模式、折叠子树、定位与键盘导航 |
| Agent Inspector | 概览 / 事件 / 执行 / 上下文 / 结果五页签；运行详情、步骤、文件访问审计、能力快照 |
| Execution Timeline | 真实起止时间的并行泳道 + 事件流；工具、审批、错误、委派标记；选中联动 |
| 布局 | 导航/详情可拖拽、折叠并持久化；时间线高度可拖拽并持久化 |

数据只来自真实 API：`/agent/runs/{id}`、`/agent/runs/{id}/events`、`/cost-entries`、`/agent/runs/{id}/files-scope-audit`、`/team-runs/{id}/board`。缺失字段统一显示「未提供」，不使用演示值冒充运行结果。

## 数据契约改动

- `GET /api/team-runs` 新增只读查询参数 `supervisor_run_id`，用于指挥中心按根运行精确反查 Team Run。
- 前端仍会校验 `board.run.supervisor_run_id` 与当前根运行一致；旧服务端忽略未知参数时不会把其他团队看板套到当前任务。
- 未修改 Agent Team、Run、Trace 或审批状态机。

## 验证结果

| 项目 | 结果 |
| --- | --- |
| `npm run typecheck` | 通过 |
| `npx vitest run` | 57 文件 / 401 测试通过 |
| `npm run build` | 通过 |
| `pytest tests/test_team_api.py -q` | 3 通过（含新增 `supervisor_run_id` 过滤断言） |
| 1440×900 明/暗 | 通过（生产 CSS 渲染检查） |
| 1024×800 暗色 | 通过（窄窗口纵向布局） |
| 1440×900 设计基线对照 | 通过 |

视觉截图位于 `docs/design/ux-26/`：

- `prototype-1440-dark.png`：已验收的高保真原型。
- `production-1440-dark.png` / `production-1440-light.png` / `production-1024-dark.png`：生产 CSS 与组件结构渲染；截图中数据为**明确标记的演示数据**，仅用于布局与主题验收。
- 截图通过无头 Chrome 渲染，不等同于 Tauri 实机验收。

## 已知限制

- **BLOCKED**：未在 Tauri GUI 中连接真实登录态、模型与在线设备执行多 Agent Run，因此未宣称完成实机验收。
- Memory 快照目前没有按运行返回的 API，Inspector 显示「未提供」。
- `AgentNode` 没有角色字段，节点展示 Agent 名称、层级、状态、任务、耗时、子数与审批/错误，不伪造角色。
- 1024px 以下沿用纵向整页滚动；时间线默认 260px，可在 170–360px 之间拖拽。
- 生产截图使用隔离的视觉夹具页面，未提交夹具源码；正式运行时所有数值来自真实接口。

## 样式收敛

本次在 `enterprise.css` 中替换 ACC 专用规则，而不是继续追加末尾覆盖；已移除旧的四区卡片式选择器（`acc-nav-item`、`acc-node-meta`、`acc-header-actions` 等）。UX-30 仍应对全站 CSS 做一次去重与 token 收敛。
