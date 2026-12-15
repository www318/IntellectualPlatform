# IPX Desktop 2.0 — Unified AI Workspace

日期：2026-12-15。方案来源：用户在本会话给出的 IPX Desktop 2.0 产品级重构方案（2026-12-15）。

这是项目级方向和验收口径，不是一次性重写指令。执行时保留现有业务路由、数据接口、权限体系、Files Scope、Worktree、审批和恢复安全边界；按阶段推进，每个阶段单独提交可复验的证据。

## 1. 产品目标

把 IPX Desktop 从“有多个业务模块的管理系统”升级为“完整的企业级 AI Agent 操作工作台”，同时具备：

- 企业知识管理、长期记忆与知识图谱；
- 多 Agent 团队协作、任务编排与执行；
- AI 编程与开发工作台；
- 企业权限与安全控制；
- Skills、Tools、MCP、A2A 管理；
- 执行记录、审计、成本与运行监控。

组织核心：**一个统一的工作空间，多个专业工作台，一套统一的执行上下文。**

参考产品只借鉴交互模式：Linear（导航、任务组织、效率）、Cursor（IDE 与 AI 编程工作流）、Obsidian（知识组织与图谱）、VS Code（编辑器、终端、插件）、Figma（多面板工作空间）。

### 五区工作台布局

五个区域不是五个固定页面，而是不同专业工作台复用的布局系统：

| 区域 | 职责 |
|---|---|
| Run Context Bar | 当前项目 / Workspace / Run ID / 执行状态 / 模型 / Token / 成本 |
| Task Navigator | 任务树、Agent 树、依赖 DAG、运行列表 |
| Execution Canvas | 中央工作区：DAG、代码编辑器、知识图谱、Diff、流程画布 |
| Agent Inspector | Agent 信息、上下文、工具调用、权限、状态 |
| Execution Timeline | 事件流、时间线、日志、工具调用、错误、审批、回放 |

面板可调整、隐藏、缩放、重排；按 Agent / IDE / Knowledge / Review / Enterprise 等工作模式切换中央画布。

### 目标导航（六个一级工作区 + Global Settings）

1. **Command Center**：Overview、Agent Runs、Team Runs、Tasks、Execution Timeline、Approvals。
2. **Development**：Projects、Code Workspace、Terminal、Browser、Git / Worktree、Change Review、Test & QA。
3. **Knowledge**：Knowledge Base、Connectors、Knowledge Graph、Memory、Entity Explorer、Data Lineage、Search。
4. **Agent Platform**：Agent Registry、Agent Teams、Skills、Tools、MCP、A2A、Harness、Model Providers。
5. **Enterprise Control**：Organization、Members & Roles、Permissions、Policies、Guard、Audit Logs、Usage & Costs、Integrations。
6. **Automation**：Workflows、Schedules、Triggers、Event Center、Notifications、History。
7. **Global Settings**：账户、主题、快捷键、设备、网络、本地 Runtime 配置。

导航重新组织不意味着重写原有业务路由、数据接口与权限。

## 2. 视觉与设计系统：Aurora Blue + Professional Minimalism

- 主色极光蓝；背景低饱和灰蓝；深色用深海军蓝而非纯黑。
- 减少厚重阴影、渐变、发光和装饰；不用大量紫色/荧光色制造“AI 感”。
- 状态色统一：Success 绿、Warning 橙、Danger 红、Info 蓝。
- 字体 SF Pro / PingFang SC，Mono 为 SF Mono / Menlo；Spacing 以 4px 为倍数；Radius 6 / 8 / 12px。
- 以 `packages/design-tokens` 和生成的 `desktop/src/tokens.css` 为唯一共享 Token 来源。

基线色值（方案建议；落地前需核对现有 tokens）：

```css
:root {
  --ipx-brand: #2786e8;
  --ipx-bg: #f4f7fb;
  --ipx-surface: #ffffff;
  --ipx-surface-2: #f5f8fc;
  --ipx-ink: #17283d;
  --ipx-ink-2: #3b5069;
  --ipx-muted: #71839a;
  --ipx-line: #e1e9f2;
  --ipx-header-h: 56px;
  --ipx-sidebar-w: 248px;
  --ipx-radius-sm: 6px;
  --ipx-radius-md: 8px;
  --ipx-radius-lg: 12px;
}
```

还需要 Typography Scale、Component Tokens、Semantic Tokens、Elevation、Motion、Z-index、Focus Ring、Dark Theme、Density（舒适/紧凑）。

统一组件清单：Button、IconButton、Input、Select、Combobox、Dialog、Drawer、Tabs、DataTable、TreeView、Badge、Tooltip、Popover、CommandPalette、EmptyState、Skeleton、Toast；每页复用统一 `WorkspacePanel`，不要每次重写五区外壳。现有 `herdr-19-ipx-refresh.css` 是过渡视觉层，规则最终要迁到组件与工作台样式模块。

## 3. 核心工作台

### Agent Command Center（最高优先级）

- Run Context；Task Navigator；可缩放/平移/选择/聚焦的 DAG；Agent Inspector；Execution Timeline。
- 前端不自行推断 Agent 状态；从已有 TeamRun / TeamTask / AgentRun / Execution Events 状态机取真值。
- 事件链：Backend Events → Event Transport → Event Normalizer → Run State Store → DAG / Inspector / Navigator / Timeline。
- 支持 SSE/WebSocket、断线重连、事件去重、按 sequence 排序、历史快照恢复、多 Run 切换；避免重试覆盖新状态。
- Run 控制至少覆盖查看、停止、暂停/恢复等实际可用操作；未接入的能力不得伪装为完成。

### Team Workspace

创建团队、成员与父子 Agent、委派策略、并发限制、允许的工具/Skills/模型、任务分配、执行历史、Team 成本。Team Workspace 管配置，Command Center 管正在发生的执行。

### Code Workspace

左 Project Explorer，中 Monaco，下 Terminal，右 AI Assistant；顶部 Git/Branch/Worktree，底部 Problems/Tests/Logs。覆盖多文件、搜索、diff、worktree、Agent 修改可见、审查、测试、Apply/Recover/Commit/Merge，以及 Files Scope/Worktree 的可视化。**任何 UI 都不得绕过 Runtime 的文件安全门禁。**

### Knowledge Workspace

四区：Knowledge Base、Graph Explorer、Memory Explorer、Data Lineage。图谱必须可点选实体，查看来源、关系、文档和历史变化，支持过滤、搜索、路径查询、时间线与证据，不只是画图。

### Change Review Workspace

文件列表、Diff、Finding、Reviewer、Evidence、Conflict、Decision、Validation History、Human Approval。直接消费既有 Decision API / Reviewer / Finding / Evidence，不能另造前端模型。

### Enterprise Control Workspace

企业总览、组织、成员、角色、权限矩阵、Guard、工具策略、集成管理、审计日志、使用分析、成本管理。以数据密度和信息层次为主，不能全做成大卡片。

## 4. 前端架构目标

目标目录（渐进迁移，不一次性搬完）：

```
desktop/src/
  app/{shell,layout,components,state}/
  workspaces/{command-center,development,knowledge,agent-platform,enterprise,automation}/
  runtime/{events,sessions,state}/
  design-system/{tokens,components,themes,styles}/
  shared/{types,hooks,utils,api}/
```

状态分四类：UI State（面板、标签、弹窗、布局）；Server State（API 数据）；Runtime State（可信事件和后端快照驱动的 Agent/Task/Run 状态）；Persistent State（偏好、布局、工作区配置）。不能用用户点击修改 Agent 真实执行状态。

面板系统需支持拖拽调整大小、隐藏、恢复默认、布局预设、最大化、标签页、工作区独立布局、持久化。方案预设：Agent Focus、Agent Monitor、Developer、Knowledge、Review、Compact。

## 5. 页面验收标准

每一页（不是全局 CSS 生效）均需过七项：统一页面标题与操作栏；统一内容宽度/间距/视觉层级；统一按钮、表格、表单和状态组件；Loading / Empty / Error / Success 四态；真实 API 数据与权限；键盘导航、快捷键、无障碍；响应式、浅色/深色主题。

## 6. 实施阶段与优先级

| 优先级 | 阶段 | 交付 |
|---|---|---|
| P0 | 阶段 0：工程审计 | 页面与路由清单、组件依赖分析、CSS 冲突/选择器审计、API 与权限映射、Actions 基线故障分析；技术债清单与任务 DAG |
| P1 | 阶段 1：Design System | Token 统一、Light/Dark、组件库、图标、字体与间距 |
| P2 | 阶段 2–3：Shell + Agent Command Center | TitleBar/Rail/Sidebar/TabBar/StatusBar/Command Palette/面板；五区、DAG、Inspector、Timeline、实时事件、运行控制 |
| P3 | 阶段 4–5：Development + Knowledge | IDE/Terminal/Browser/Git/Worktree/Change Review；Knowledge Base/Memory/Graph/Entity/Evidence/Lineage |
| P4 | 阶段 6–7：Agent Platform + Enterprise + Automation | Agent Registry/Team/Skills/Tools/MCP/A2A/Harness/模型；Guard/Policies/Audit/Cost；Workflow/Trigger/Schedule/Event Center/Notifications |
| P5 | 阶段 8：完整测试与正式交付 | E2E、API 集成、Runtime、macOS 实机、安全、性能、安装包与升级；正式 Release |

**下一步顺序（已确认）：** P0 PR #2 工程验收 → P1 Design System → P2 Command Center → P3 Development/Knowledge → P4 Enterprise/Automation → P5 Release。不要一次性重写全部前端。

## 7. 测试与最终验收

测试层次：Unit、Component、Integration、E2E、Runtime、Security、Performance、Native。

必须跑的用户场景：

- **A 多 Agent 执行**：打开 IPX → Command Center → 选 Project → 选 TeamRun → 看 DAG → 选 Agent → Inspector → 工具调用 → Timeline → 等 QA → 最终结果。
- **B AI 修改代码**：Development → Project → 创建 Worktree → 启动 Agent → 修改 → Diff → 安全校验 → Apply → 测试 → Commit/Merge。
- **C 知识追踪**：Knowledge → 搜索 Entity → 关联节点 → 展开关系 → Evidence → Source → Data Lineage。

macOS M4 Pro 实机验收：Tauri 原生启动、窗口尺寸/布局、浅/深主题、Retina、快捷键、文件系统权限、Terminal PTY、本地 Runtime 通信、长时间运行和内存占用；数百节点 DAG 的渲染与交互性能也必须测试。

最终完成条件：所有业务页面统一视觉/设计系统；工作区可独立切换与恢复布局；DAG 与时间线实时工作；Inspector 展示真实数据；IDE 与 Worktree 安全机制集成；Knowledge Graph 与 Evidence 联动；所有管理页面连接真实 API；Light/Dark、键盘导航、E2E、安全/权限、Actions、macOS 实机均通过；正式 Release 与安装包完成。

## 8. 协同开发约束

角色分工：Architect、Design System、Shell、Agent UI、IDE、Knowledge、Enterprise、QA、Security、Integration。

每个 Agent 使用独立 Worktree、明确 `files_scope`、任务依赖 DAG、独立测试、Reviewer 审核、Integration Agent 统一集成、回归测试、保留未合并分支和审计记录。**不要同时修改 `herdr.css`、`main.tsx` 或全局 Token。**

PR #2 只是视觉改造起点，并非最终交付；正式交付是可运行、可升级的软件，不是设计稿。
