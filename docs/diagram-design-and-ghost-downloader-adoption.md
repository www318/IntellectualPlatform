# IPX 如何借鉴 Diagram Design 与 Ghost Downloader 3

本文结合 IPX 技术借鉴地图中提到的 AI 写代码、Diff 审查、多 Agent 协作、定时任务和手机远程控制问题，分析两个 GitHub 项目能带来的实际价值。

Diagram Design 是让 Agent 按设计规则生成品牌化图表的 Agent Skill；Ghost Downloader 3 是跨平台下载管理器。后者没有 Agent 编排、代码审查或手机远控框架。对 IPX 的价值在于任务队列、长任务状态、断点恢复、CLI/API 与 GUI 协同、插件边界和跨平台产品细节等工程经验。

## 快速判断

| 项目 | 对 IPX 的借鉴级别 | 主要用途 |
| --- | --- | --- |
| [Diagram Design](https://github.com/cathrynlavery/diagram-design) | 直接试用 Skill；架构借鉴 | 将架构、序列、流程、状态、矩阵图变成品牌一致、可独立打开的 HTML/SVG 交付物 |
| [Ghost Downloader 3](https://github.com/XiaoYouChR/Ghost-Downloader-3) | 只借任务管理机制；不要把下载器功能集成进 Agent | 设计有暂停/恢复/等待/查询/进度的长任务控制体验，改善后台 Agent、多 Agent、手机任务控制 |

**优先建议**：先让 Diagram Design 作为 Agent 输出技能，解决架构图和流程图交付质量；再从 Ghost 的 CLI/RPC/持久队列借鉴，把 Agent Run、Coding Task、定时任务和子任务做成统一可查询、可暂停、可恢复的控制体验。

## 一、Diagram Design：借鉴图表生产技能与交付格式

该项目是一套 Agent Skill，可从自然语言选择图表类型，生成自包含 HTML + SVG，覆盖多种图表，并能读取品牌颜色和字体配置；仓库是 MIT 许可证。它适合补足 IPX 文档、工作流和代码交付中的视觉表达，但不应取代运行时架构图的事实校验。

### 可以怎么用于 IPX

1. **把它作为“架构图输出 Skill”接入 Skills 目录**。让用户可以要求生成系统架构、Agent 调用时序、审批状态机、工作流 DAG、项目优先级矩阵或发布路线图。Skill 负责选图类型、整理内容层次、生成独立可预览文件。
2. **用品牌 Profile 固定视觉规则**。先为 IPX 配置字体、色板、背景、线条、节点形状和留白；架构图使用服务层/存储/外部系统颜色约定，风险与状态使用统一颜色。避免每张图都临时生成一套样式。
3. **把图作为正式交付产物**。图表作为 artifact 与 Agent Run、工作流版本或设计文档关联，可预览、下载、版本比较和评论；SVG 保留可缩放与后续编辑能力，HTML 用于交互图或复杂展示。
4. **从已有来源生成，但不能让图替代事实依据**。架构图优先从真实 API、事件 schema、服务代码、工作流定义生成；在图的 metadata 里保存来源文件或对应 Run/Workflow ID，便于追溯。
5. **为图表 Skill 添加输入类型路由**。服务拓扑用架构图，调用先后用时序图，状态变化用状态图，计划排期用甘特图。对 Mermaid 的导入可以作为迁移入口，避免把既有图表锁死在一种语法。

### 接入与验证建议

可以先在本地受信环境安装 Skill 做小范围试用，选择“IPX Agent Run 生命周期”“设备远程控制审批链”“工作流重试状态机”三张图评价可读性。对于 CI 或用户上传的文本输入，需固定 Skill 版本并在隔离环境运行，验证输出只写入目标目录、拒绝任意本地文件读取，并对 HTML 做脚本/外部资源策略检查。

不要把“54 种图表”或自动品牌提取当作质量保证。用 IPX 自己的架构事实检查图中的服务、事件、存储和边；对不支持的图类型允许用户确认替代视图。图表自动生成后仍需要结构校验与人工审阅。

## 二、Ghost Downloader 3：借任务控制面，不借下载器功能

Ghost Downloader 3 的下载领域功能包括多协议下载、任务预览、分块、暂停/继续、进度保留、CLI `probe/add/tasks/task/pause/start/wait`、aria2 兼容 RPC、扩展功能包，以及桌面/浏览器扩展间的接管体验。IPX 不需要其下载协议栈；可迁移的是长任务操作模型：**先预览、再排队、可查询、可暂停/恢复、输出可追踪，GUI 与其他客户端共享同一任务 API**。

### 映射到 IPX 的问题

| Ghost 的设计 | IPX 可以借鉴的体验 | 对应现有 IPX |
| --- | --- | --- |
| `probe` 预览再 `add` 执行 | 运行前展示 Agent、Harness、工作区、权限模式、预算和预估步骤 | Agent 对话/任务中心、Harness Center |
| pause / start / wait | 暂停或恢复可恢复的任务，等待某个 Run 或子任务结束 | Agent Run、Temporal 工作流、审批恢复 |
| tasks / task 查询 | 一个任务列表查看最近状态、进度、错误、结果、费用和交互入口 | Tasks、Agent Board、运行详情 |
| 兼容 RPC API | 桌面、手机、CLI、自动化调用同一任务控制协议 | `/api/...`、设备 Gateway、手机与 IM |
| 浏览器扩展转交桌面端 | 手机/IM 发起任务，桌面接管具体文件与终端操作，任务身份与权限不丢 | pairing、devices、IM、local runtime |
| 传输中调整参数、不中断进度 | 对允许动态更新的 Agent 配置（如预算、后续指令）采用显式控制操作 | Agent Run 控制、事件和检查点 |
| Feature Packs | 以受版本管理的任务能力包扩展工具和连接器 | Skills、MCP、插件运行时 |

### 设计一个统一任务 API

建议不要为每种 UI 另造一套任务状态。以 IPX 现有 `execution_runs`、`run_events` 和 `agent_schedules` 为基础，为统一任务资源补充清晰的动作和状态视图：

```text
POST   /api/tasks/preview
POST   /api/tasks                 # 创建 Agent/Coding/Workflow Run
GET    /api/tasks                 # 按 owner、device、kind、status 筛选
GET    /api/tasks/{id}            # 当前快照、结果、费用、子任务
GET    /api/tasks/{id}/events     # 从 sequence 游标续订
POST   /api/tasks/{id}/pause
POST   /api/tasks/{id}/resume
POST   /api/tasks/{id}/cancel
POST   /api/tasks/{id}/input      # 补充信息/追加指令
POST   /api/tasks/{id}/wait       # CLI 或自动化等待终态
```

这是产品接口草案，不建议在核对现有路由契约前直接照抄。`pause`、`resume`、`cancel` 应根据 Harness 能力明确返回 unsupported、accepted 或当前状态冲突，不能伪装为已成功。每个动作都写审计与持久化事件，客户端靠 `run_id + sequence` 重连。

CLI 可以先做轻量操作入口，例如 `ipx task list`、`ipx task show <id>`、`ipx task wait <id>`、`ipx task cancel <id>`，复用 HTTP API；这样适合 CI、开发者排障和定时任务，不另起执行内核。

### 多 Agent 的任务树

Ghost 的任务模型启发了“一条记录跟住整个工作”：IPX 可以把父 Agent Run、子 Agent、Coding Task、终端会话与审查任务显示成任务树。每个节点有 owner、Harness、工作区/Worktree、父子事件关联、状态、预算和结果摘要。

对代码开发流程，可以组合为：

```text
Coding Task
  ├─ 代码实现 Agent（独立 Worktree）
  ├─ 测试任务（读取同一变更快照）
  ├─ Reviewer Agent（只读、独立上下文）
  └─ 用户 Diff 审查与批准
```

任务树显示关系和进度，不代表多个 Agent 可以同时改同一工作树。写入任务应使用 Worktree 或显式资源锁；Reviewer 只读；父任务取消时子任务停止策略要清楚。定时触发只创建新的 Run，历史任务保留独立记录，防止同一 schedule 并发重复执行。

## 三、对你提到的问题逐项落地

### AI 写代码效果

Diagram Design 不能提高代码正确率。Ghost 的任务状态也不能代替编码循环。应把它们用于呈现和控制完整 Coding Task：预览工作区与计划 → 创建独立 Worktree → 执行修改 → 自动运行检查 → 记录每个文件 Diff → 只读 Reviewer → 用户批准/要求修订 → 提交或导出补丁。评估指标应覆盖验证通过率、返工次数、Diff 可读性、人工接受率和耗时。

### Diff 审查

借鉴 Ghost 的任务详情页，将任务控制与结果审查放在一个可恢复的任务详情中。每个文件 Diff 关联产生它的步骤、Worktree、检查结果和审查结论。用户从手机查看摘要、批准或要求重做；需要逐行读写代码时跳转桌面端，并定位到同一 Run 和 Diff。

### 多 Agent 协作

以父子任务树和可等待的子任务状态代替“只显示 Agent 名称”。每个子 Agent 有明确产物契约：完成后回传摘要、文件、测试和阻塞原因。采用只读 Reviewer 与独立 Worktree 隔离写 Agent。复用 IPX 现有 team orchestration 与 durable checkpoints，不额外嵌入另一套完整 Agent 编排框架。

### 定时任务

IPX 已有 `agent_schedules` 和 autonomy worker。优先借鉴 Ghost 的任务历史和任务查询：每次计划触发都产生独立 Run，保存开始时间、结果、重试、费用与错误，并允许暂停/启用计划。重点核查时区、错过触发、并发策略、幂等键、租户隔离、重试上限和下一次运行时间的展示。

### 手机远程控制

不要试图在手机上复刻整个桌面 IDE。借鉴浏览器扩展到桌面接管时“身份和上下文随任务交接”的设计：手机创建任务、观察摘要、回答追问、审批操作、暂停/继续；桌面执行文件编辑、终端和完整 Diff。跨端统一 `task_id/run_id`、事件游标和设备身份，手机离线后恢复同一任务，而不是重复新建。写文件、命令和 Computer Use 仍通过现有 IPX 审批与设备能力控制。

## 四、推荐架构图

```mermaid
flowchart LR
  desktop[桌面工作台] --> tasks[统一 Task API]
  mobile[手机 / IM] --> tasks
  cli[IPX CLI / CI] --> tasks
  tasks --> runs[Execution Runs 与 Run Events]
  runs --> scheduler[Autonomy / Workflow Scheduler]
  runs --> agents[Native Harness / 外部 Harness]
  agents --> worktree[工作区与 Git Worktree]
  agents --> review[Diff 与验证 / Reviewer]
  runs --> artifacts[Artifacts: SVG / HTML / Diff / 报告]
  skills[Skills: Coding / Diagram Design] --> agents
  skills --> artifacts
  tasks --> devices[Device Gateway / 本地运行时]
  devices --> desktop
```

图中的 Task API 是对现有执行面的统一产品视图，不是建议新增一套与 `execution_runs` 并行的数据库。`agent_schedules` 负责触发；每次触发创建独立 Run。Artifacts 保存图、Diff、验证报告等结果；手机控制使用现有设备与权限链。

## 五、推荐实施顺序

1. **Diagram Design 小范围试用**：固定版本、IPX 品牌 Profile，产出三张架构/流程图；经审核后决定纳入内置 Skill 库还是做受控模板。
2. **统一任务体验**：盘点现有 Task、Run、Workflow、Schedule API 和页面，建立状态/动作能力矩阵；让桌面与手机的列表和详情共用同一事件游标与任务 ID。
3. **修好可恢复控制**：明确各 Harness 的 pause/resume/cancel/wait 能力；对不支持的动作显示实际限制。验证断线后续订、重复命令幂等、审批后续跑和取消传播。
4. **接好编码审查闭环**：Worktree、Diff、验证报告、只读 Review 子任务和人工审查在一个 Task 详情联动。
5. **手机接管交互**：手机聚焦状态、审批、追问、控制和结果摘要；桌面聚焦编码与详细 Diff；通过同一 Run 恢复。
6. **统一 CLI**：为任务列表、查询、等待、取消与计划查询复用现有 HTTP API，提升定时任务与 CI 可用性。

## 许可证与接入边界

Diagram Design 仓库标注 MIT；可按许可条件在 IPX 中试用或复用，并保留许可证与版权声明。Ghost Downloader 3 标注 GPL-3.0。把它作为独立软件研究其架构通常比拷贝代码安全；如果要复用或改编其源码，必须先评估 IPX 的分发方式与 GPL 义务。组件、脚本、模板和图标也应分别检查，因为仓库可能含第三方依赖或素材。

## 实施检查表

- [ ] 图表 Skill 输出品牌一致的 HTML/SVG，保存为可版本化 artifact。
- [ ] 架构图节点与连线可追溯到 IPX 代码、契约或配置来源。
- [ ] 任务预览展示工作区、Harness、权限、预算和预期副作用。
- [ ] 桌面、手机、IM 和 CLI 使用同一 task/run 身份和事件游标。
- [ ] pause/resume/cancel/wait 按真实 Harness 能力执行，未支持时明确告知。
- [ ] 多 Agent 任务树显示父子关系、产物、错误、等待项、费用和取消传播。
- [ ] 写入 Agent 使用独立 Worktree 或资源锁，Reviewer 保持只读。
- [ ] 每次定时触发都有独立 Run、幂等策略和可查看历史。
- [ ] 断网重连不会重复创建任务或重放不确定的副作用调用。
- [ ] GPL-3.0 代码复用在 IPX 分发审查前不进入产品包。

## 参考资料

- Diagram Design 仓库与 Skill 介绍：https://github.com/cathrynlavery/diagram-design
- Diagram Design MIT 许可证：https://github.com/cathrynlavery/diagram-design/blob/main/LICENSE
- Ghost Downloader 3 项目说明：https://github.com/XiaoYouChR/Ghost-Downloader-3
- Ghost Downloader 3 中文 README：https://github.com/XiaoYouChR/Ghost-Downloader-3/blob/main/README_zh.md
- 用户提供的 IPX 技术借鉴地图：`/Users/wjb/.codex/attachments/537bac06-9bbb-4249-a5a0-e4ff739e6e45/已粘贴的文本.txt`
- IPX 定时任务状态展示：`desktop/src/views/internals.ts`
- IPX Autonomy API/Worker：`services/api/routers/autonomy.py`、`services/autonomy/worker.py`
