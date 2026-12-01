# IPX Agent Board & Timeline · M2 验证清单

> 对应规格：`spec.md`；任务：`tasks.md`

## 代码与集成

- [x] `router.ts` 注册 `agent-board`、`agent-timeline`，深链可解析
- [x] `index.html` 增加两个 `.view` 容器
- [x] `main.ts` 的 `PANEL`、`panelHtml`、`navigate`、`refreshCurrentView`、`tabMeta`、`TAB_FALLBACK_LABELS` 全部接入
- [x] `modes.ts` 增加导航入口与图标
- [x] Control 预设改为 `["agent-board", "agent-timeline", "tasks"]`
- [x] 退出登录/切换账号时停止轮询并清空 Board/Timeline 数据
- [x] 只读约束：新增代码仅调用 `agentRuns`、`run`、`runEvents`、`toolApprovals`、`toolExecutions`、`costs` 等 GET 接口

## 功能

- [x] Board 三列分组：Needs You / Working / Done
- [x] 待审批运行卡片展示审批工具与“去审批”入口
- [x] 无法关联运行的待审批项降级为独立审批卡
- [x] 卡片展示 Agent、知识库、模型、步骤、耗时、成本与当前活动
- [x] Board 卡片跳转 Timeline、任务详情、审批中心
- [x] Timeline 运行选择器、指标、当前活动、事件时间线、步骤表、失败原因、答案摘要
- [x] Token 按 `execution.usage.reported` 汇总；成本按 `agent_run_id` 汇总
- [x] Board 10 秒、Timeline 8 秒轮询，离开视图即停止
- [x] 空数据、请求失败、无成本、事件缺失均有降级展示
- [x] 布局导出/导入兼容新视图（沿用 `isViewName` + `normalizeLayout`）

## 自动化验证

- [x] `npm run typecheck`
- [x] `npx vite build --logLevel warn`
- [x] `agent-shared.ts` 纯函数冒烟（分组、审批关联、成本、Token、事件名）
- [x] `agent-board.ts` / `agent-timeline.ts` 渲染冒烟（正常数据与空态）

## 待环境联调

- [ ] 使用真实账号登录后的人工冒烟（需要运行后端与有效会话）
