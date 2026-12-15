# IPX Desktop 路由与页面清单

> 由 `desktop/src/modes.ts` 的 `WORKSPACES` 源生成；`view` 是 `router.ts` 的 `ViewName`，`detail` 是只应从入口跳转/命令面板到达的详情页。日期：2026-12-15。

来源声明：`desktop/src/modes.ts:83` 的注释写“56 个路由视图”，但同一文件 `WORKSPACES` 实际声明 59 个唯一 view（47 个菜单项 + 12 个 detail）。本清单以实际定义为真。

## Agent 工作区（12 个 view；菜单 11 + 详情 1）

| Section | 菜单标签 | view | 类型 | 状态 |
|---|---|---|---|---|
| 总览 | Agent 协作看板 | `agent-board` | 菜单 | available |
| 运行与任务 | 任务 | `tasks` | 菜单 | available |
| 运行与任务 | 任务详情 | `task-detail` | detail | available |
| 运行与任务 | 活动 | `activity` | 菜单 | available |
| 运行与任务 | 自动化 | `automations` | 菜单 | available |
| 团队与委派 | Agent 团队 | `teams` | 菜单 | available |
| 团队与委派 | Agent 指挥中心 | `agent-command-center` | 菜单 | available |
| 追踪 | Agent Timeline | `agent-timeline` | 菜单 | available |
| 审批 | 需要你 | `inbox` | 菜单 | available |
| 审批 | 审批中心 | `approvals` | 菜单 | available |
| 审批 | 协作运行 | `collaborations` | 菜单 | available |
| 内部实现 | 多 Agent 实现 | `agent-internals` | 菜单 | available |

## 开发工作区（15 个 view；菜单 5 + 详情 10）

| Section | 菜单标签 | view | 类型 | 状态 |
|---|---|---|---|---|
| 工作区与产物 | 代码工作台 | `workspace` | 菜单 | available |
| 工作区与产物 | 开始使用 | `first-session` | 菜单 | available |
| 工作区与产物 | 项目 | `projects` | 菜单 | available |
| 工作区与产物 | 交付产物 | `artifacts` | 菜单 | available |
| 变更审查 | 变更审查 | `change-reviews` | 菜单 | available |
| 变更审查 | 新建变更审查 | `change-review-new` | detail | available |
| 变更审查 | 审查会话 | `change-review-session` | detail | available |
| 变更审查 | 裁决列表 | `change-review-decisions` | detail | available |
| 变更审查 | 裁决详情 | `change-review-decision` | detail | available |
| 变更审查 | 审查冲突 | `change-review-conflicts` | detail | available |
| 变更审查 | 人工复核 | `change-review-human-review` | detail | available |
| 变更审查 | 受控交付 | `change-review-delivery` | detail | available |
| 变更审查 | Reviewer Trace | `change-review-trace` | detail | available |
| 变更审查 | 审查报告 | `change-review-report` | detail | available |
| 变更审查 | 审查仪表盘 | `change-review-dashboard` | detail | available |

## 知识工作区（8 个 view；菜单 8 + 详情 0）

| Section | 菜单标签 | view | 类型 | 状态 |
|---|---|---|---|---|
| 文档与数据源 | 知识库 | `knowledge` | 菜单 | available |
| 文档与数据源 | 数据源 | `datasources` | 菜单 | available |
| 图谱 | 知识图谱 | `graph` | 菜单 | available |
| 记忆 | 上下文与记忆 | `memory` | 菜单 | available |
| 记忆 | 记忆系统实现 | `memory-internals` | 菜单 | available |
| Agent Lens | Agent Lens | `context-lens` | 菜单 | available |
| 检索与情报 | 每日情报 | `intelligence` | 菜单 | available |
| 检索与情报 | Web 规范 | `web-guidance` | 菜单 | available |

## 集成工作区（14 个 view；菜单 13 + 详情 1）

| Section | 菜单标签 | view | 类型 | 状态 |
|---|---|---|---|---|
| 能力与插件 | 能力中心 | `tools` | 菜单 | available |
| 能力与插件 | 插件管理 | `plugins` | 菜单 | available |
| 能力与插件 | 插件详情 | `plugin-detail` | detail | available |
| 能力与插件 | 插件市场 | `plugin-market` | 菜单 | available |
| MCP 与设备 | 工具与 MCP | `mcp` | 菜单 | available |
| MCP 与设备 | 本地 MCP | `local-mcp` | 菜单 | available |
| MCP 与设备 | 本地设备 | `devices` | 菜单 | available |
| 模型与运行时 | 模型服务 | `models` | 菜单 | available |
| 模型与运行时 | Harness Center | `harnesses` | 菜单 | available |
| 模型与运行时 | Skills | `skills` | 菜单 | available |
| 模型与运行时 | 工作流 | `workflows` | 菜单 | available |
| 外部系统 | A2A | `a2a` | 菜单 | planned |
| 外部系统 | 外部系统 | `integrations` | 菜单 | available |
| 外部系统 | 手机与 IM | `im` | 菜单 | available |

## 企业管理（10 个 view；菜单 10 + 详情 0）

| Section | 菜单标签 | view | 类型 | 状态 |
|---|---|---|---|---|
| 组织与权限 | 企业总览 | `enterprise-overview` | 菜单 | available |
| 组织与权限 | 系统设置 | `settings` | 菜单 | available |
| 组织与权限 | 策略与安全 | `policies` | 菜单 | available |
| 组织与权限 | 模板管理 | `templates` | 菜单 | available |
| 成本与观测 | Token 与成本 | `costs` | 菜单 | available |
| 成本与观测 | 运行监控 | `monitor` | 菜单 | available |
| 成本与观测 | 评估 | `evaluations` | 菜单 | available |
| 审计与实验 | 审计日志 | `audit` | 菜单 | available |
| 审计与实验 | 实验 | `experiments` | 菜单 | planned |
| 全部模块 | 扩展中心 | `more` | 菜单 | available |

说明：这里的“菜单”=`WorkspaceItem.detail !== true`，会出现在左侧工作区导航；“detail”仍可从命令面板、标签或页面按钮进入。`availability=planned` 仅有 A2A 与实验两项。

