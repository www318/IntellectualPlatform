# IPX 产品设计系统

**版本**：1.1（Web / Desktop 第二轮已实施）
**日期**：2026-11-30
**适用范围**：IPX Web Console、IPX Desktop、后续 Feishu / CLI 前端
**实施规格**：`docs/specs/ipx-product-ia/spec.md`、`docs/specs/ipx-product-ia/tasks.md`
**上位文档**：`docs/project.md`（产品与架构总纲）
**视觉与 Token 参考**：`packages/design-tokens/tokens.css`、`docs/design/DESIGN_SYSTEM.md`

> 本文不是视觉美化方案，而是 IPX 的产品界面组织规则。
> 它回答一个问题：如何让企业 AI 基础设施的复杂度，变成用户可以理解、操作、观察和管理的界面。

---

## 0. 核心判断

1. **IPX 不是普通 AI 工作台，也不是多 Agent 编排工具。**
   它是以企业知识和上下文为基础、以 Agent 为执行主体、以 Guard 和 Eval 为保障的企业 AI 基础设施。

2. **界面不按后端模块分区。**
   12 个子系统是能力划分，不是 12 个侧边栏菜单。导航按用户的工作任务组织，模块能力在任务页面内部出现。

3. **三个平面是产品组织原则，不是三个独立应用。**
   Control Plane、Data Plane、Execution Plane 决定页面归属、权限边界和布局范式；Guard、Eval、Audit、Observability 作为横切能力嵌入每个平面。

4. **界面必须诚实。**
   未实现的能力不伪装成可用功能；部分实现的能力明确标注边界；未来能力只做可验证的设计预览。

5. **专业软件不需要装饰。**
   表格、时间线、树形结构、关系图、Trace、编辑器和日志是主要界面元素；渐变、光晕、装饰图标、无意义统计不承担信息职责。

---

## 1. 产品定位与设计原则

### 1.1 产品定位

| 维度 | 定义 |
|---|---|
| 产品类别 | Enterprise AI Infrastructure |
| 核心资产 | 企业知识、上下文、长期记忆、Agent 能力 |
| 执行主体 | Agent、Agent Team、Workflow |
| 保障体系 | Guard（权限、安全、隔离、审计）、Eval（质量、成本、评估） |
| 用户 | 企业知识工作者、Agent 开发者、平台管理员、安全与合规人员 |
| 界面气质 | Enterprise Engineering Software：专业、克制、精确、可审计 |

### 1.2 设计原则

1. **先表达架构，再表达品牌。**
   页面结构要让用户看出“这是控制面配置”“这是数据面知识”“这是执行面运行”，而不是套用同一种 Dashboard。

2. **按工作任务导航，不按代码模块导航。**
   用户找的是“我要跑一次评估”“我要看这个 Run 为什么失败”，不是“打开 evaluation 模块”。

3. **一个页面只有一个主角。**
   列表页的主角是数据表，详情页的主角是记录，Studio 的主角是编辑器，Observatory 的主角是时间线与 Trace。

4. **状态必须可读。**
   任何后端枚举都必须映射为中文业务文案；任何异步操作都必须有进行中、成功、失败、可重试状态。

5. **能力边界必须可见。**
   `Implemented`、`Partial`、`Planned` 是产品状态，不是开发备注。用户必须能区分“能用”“部分能用”“尚未提供”。

6. **数据密度优先，装饰退后。**
   表格行高、列对齐、数字等宽、时间线缩进、Trace 层级，比卡片圆角和阴影更重要。

7. **Web 负责协作与管理，Desktop 负责本地与深度工作。**
   不在 Web 里伪造本地文件系统能力；不在 Desktop 里重复整套管理后台。

8. **Guard 与 Eval 不是设置页的附属品。**
   权限、审批、评估、成本要出现在执行发生的地方，而不是只藏在“系统设置”。

---

## 2. 架构与界面映射

### 2.1 十二个子系统与用户可见性

| 子系统 | 核心职责 | 是否一级导航 | 界面承载方式 |
|---|---|---|---|
| IPX Portal | Web、Feishu、CLI、开放 API | 否 | 多端外壳；Web 与 Desktop 各自导航 |
| IPX Enterprise | 企业、租户、组织、身份 | 否 | Administration → Organization / Members & Roles |
| IPX Connect | 企业数据接入与同步 | 否 | Intelligence → Connectors |
| IPX Knowledge | 文档理解、知识库、RAG | 否 | Intelligence → Knowledge |
| IPX Context | 长期记忆、知识图谱、数据血缘 | 否 | Intelligence → Context & Memory / Knowledge Graph |
| IPX Agent | Agent Runtime、规划、执行 | 否 | Agents → Agent Registry |
| IPX Team | 多 Agent 协作、任务分配 | 否 | Agents → Agent Teams；Workspace → 协作运行 |
| IPX Skills | 技能管理、经验学习、共享 | 否 | Intelligence → Skills |
| IPX Tools | MCP、A2A、工具执行环境 | 否 | Integrations → MCP Tools / A2A |
| IPX Flow | 工作流、调度、人工审批 | 否 | Orchestration → Workflows / Automations / Approvals |
| IPX Guard | 权限、安全、隔离、审计 | 否 | 横切：内联权限门 + Administration → Policies & Security / Audit Logs |
| IPX Eval | 质量、监控、性能、成本 | 否 | 横切：Observability → Evaluations / Token & Cost；运行详情内嵌评估 |

**结论**：Portal、Enterprise、Guard、Eval 不作为一级导航；它们的能力分布在任务页面中，只在需要集中管理时进入 Administration 或 Observability。

### 2.2 三平面与页面归属

| 平面 | 回答的问题 | 页面 | 主要布局 |
|---|---|---|---|
| Control Plane | 谁可以使用什么能力，如何配置 | Agent Studio、Harness、Model、Skills、MCP、Policies、Members | 表格 + 配置表单 + 版本 Diff |
| Data Plane | 企业知道什么，上下文从哪里来 | Knowledge Studio、Connectors、Memory、Graph | 树 + 文档阅读器 + 关系图 + 摄取时间线 |
| Execution Plane | Agent 如何执行、协作、交付 | Workspace、Projects/Tasks、Workflows、Approvals、Runs & Traces | 队列 + 时间线 + Trace 瀑布 + 日志 |
| 横切：Guard | 这次操作允许吗 | 页面内联权限状态、审批抽屉、策略页 | 状态条 + 禁用动作 + 审批记录 |
| 横切：Eval | 这次执行质量如何 | Run 详情评估页签、Evaluations | 指标表 + 对比 + 样本明细 |
| 横切：Audit | 谁在何时做了什么 | Audit Logs、记录详情 | 事件流 + 过滤 + 导出 |
| 横切：Observability | 系统正在发生什么 | Runs & Traces、Token & Cost、Monitor | 时间线 + Trace + 指标 |

**禁止**：把三个平面做成三套独立应用，或在一级导航放“控制面 / 数据面 / 执行面”切换器。平面是组织原则，不是用户每天点击的按钮。

**实现方式**：侧栏不显示平面切换器；平面仅作为主区 `data-plane` 的版式标记，选择控制 / 数据 / 执行三类页面骨架。横切能力保留在原分组（审批在 Orchestration、审计在 Administration 等），不新增一级入口。

---

## 3. 能力状态与 UI 状态规范

### 3.1 状态定义

| 状态 | 含义 | 界面表现 | 允许的交互 |
|---|---|---|---|
| Implemented | 后端、数据、界面均可用 | 正常页面；无额外标记 | 全部真实操作 |
| Partial | 能力存在但边界明确（如仅 API、仅部分节点、仅部分数据） | 页面标题旁 `Partial` 徽标；边界说明；受限动作标注原因 | 可用的真实操作；不可用项禁用并解释 |
| Planned | 尚未提供 | 不进入主导航；如需预览，使用设计说明页或只读原型 | 不允许提交、保存、执行；不生成假数据 |

### 3.2 状态呈现规则

1. 状态徽标使用文字，不只靠颜色：`已实现` / `部分可用` / `规划中`。
2. `Partial` 页面必须在首屏说明“哪一部分可用、哪一部分不可用”，不能只在按钮上禁用。
3. `Planned` 页面不得出现在日常导航中；如产品需要预告，放在“规划”入口，并明确“不可用”。
4. 演示数据必须带可见标识“演示数据”，且不得写入后端。
5. 不允许用灰色占位卡片伪装成已加载内容；空态必须说明原因和下一步。

### 3.3 当前能力矩阵（以 2026-11-30 工作树为准）

> 说明：`docs/architecture/ipx-architecture-inventory.md` 的快照停在较早迁移版本，已落后于当前代码。以下状态以当前迁移、路由和界面为准。

| 能力 | 证据 | 状态 | 界面现状 |
|---|---|---|---|
| Enterprise：组织、成员、角色 | `V001+`、`organizations`、`roles`、`permissions` | Implemented | Web 系统设置 |
| Knowledge：知识库、文档、检索 | `routers/knowledge.py`、Web 知识库 | Implemented | 文档列表 + 详情 + 检索 |
| Context / Memory | `routers/memory.py`、`routers/context.py`、Web 长期记忆 | Partial | 有记忆视图；统一治理与图谱缺失 |
| Knowledge Graph | 无独立查询/可视化路由 | Planned | 未提供 |
| Agent Registry | `V050`、`routers/agent.py`、Web 数字员工、Desktop Agent 注册表 | Implemented | 列表 + 详情 + 配置 |
| Agent 版本与发布 | `V050`、`V059`、`agent_versions`、`agent_version_releases` | Partial | 版本数据存在；发布工作台未完整呈现 |
| Agent Team | `routers/team.py`、Web Agent 团队、Desktop Agent Team | Implemented | 团队与任务分配 |
| Harness | `V050`、`V053`、`routers/harnesses.py`、`services/agent_runtime/external.py`、Desktop Harness Center | Implemented | native / ipx-jsonl / ACP；外部 Harness 的 `read_only` 直接拒绝 |
| Model Providers / Profiles | `routers/model_providers.py`、`V053` | Implemented | Harness Center 内管理 |
| Tools / MCP | `routers/mcp.py`、Web MCP 市场、Desktop 工具与 MCP | Implemented | 工具注册与绑定 |
| A2A | 无路由与表结构 | Planned | 未提供 |
| Skills | `routers/skills.py`、`skill_definitions`、Web 技能中心 | Implemented | 技能列表与管理 |
| Workflows | `routers/workflow.py`、`workflow_*` 表、Web/Desktop 工作流 | Partial | 支持节点类型有限，需在页面标注 |
| Automations / 调度 | `routers/autonomy.py`、Web 自动化工作台 | Partial | 调度 CRUD、启停、立即运行；worker 心跳未展示 |
| Approvals | `routers/inbox.py`、`tool_approvals`、Web/Desktop 审批中心 | Implemented | 待办、审批、审计卡 |
| Projects / Tasks（工作管理） | `V055`、`routers/projects.py`、`routers/tasks.py`、Web 项目/任务工作台 | Partial | 列表、创建、过滤、负责人、状态与优先级；依赖/分派编辑未提供 |
| Runs / 执行事件 | `routers/runs.py`、`execution_events`、Desktop 任务详情 | Implemented | 运行列表 + 事件游标轮询 |
| Traces / Spans | `V057`、`routers/traces.py`、`traces` / `spans`、Web Trace 页签 | Partial | Trace 列表与 Span 瀑布；并非所有运行时写 Span |
| Token & Cost | `V056`、`V058`、`routers/costs.py`、`cost_entries` / `budgets`、Web 成本工作台 | Partial | 汇总、明细、预算、价格只读；编辑未提供 |
| Evaluations | `routers/evaluation.py`（run / compare）、Web 评估 | Partial | 单次无状态评估；结果不保存、无对比 |
| Experiments / Benchmark / Replay | 无表与路由 | Planned | 未提供 |
| Connectors / 数据源 | `routers/data_sources.py`、Web 数据源 | Implemented | 数据源接入与同步 |
| 外部系统 / OAuth / Feishu | `routers/oauth.py`、`routers/feishu.py`、Web 集成配置 | Partial | 已接入但界面分散 |
| Devices / 本地设备 | `routers/devices.py`、Desktop 本地设备 | Implemented | 网关与设备管理 |
| Policies & Security | 权限、ACL、审批、自主性限制存在；Web 只读盘点 | Partial | 无策略编辑器 |
| Audit Logs | `audit_logs` 表、Web 审计日志 | Partial | 最近 200 条 + 关键词过滤；无导出/保留策略 |
| Templates / Plugins | `V052`、`V054`、`routers/templates.py`、`routers/plugins.py` | Implemented | Web 模板/插件管理 |

**与旧盘点的关键差异**：

- Harness 已从“尚未实现”推进为 `Implemented`：已有 Harness Center、模型供应商/Profile、外部 Harness 适配（ipx-jsonl、ACP）与 Agent→Harness 绑定。
- Unified Trace、Cost Ledger 已从“尚未实现”推进为 `Partial`：`V056` / `V057` / `V058` 已落库并暴露 API，但还没有用户界面，不能算完整产品能力。
- Projects/Tasks 已有 `V055` 与 API，但还没有工作台，属于 `Partial`。
- Replay、Benchmark、Experiments、A2A、Knowledge Graph 仍为 `Planned`。

---

## 4. 信息架构：五个专业工作台

### 4.1 目标导航

一级导航恢复为七组单列侧栏（2026-11-30 回退五工作台实验）；页面版式仍按三平面骨架保留。

```text
IPX
Enterprise AI Infrastructure

01 · Workspace
   总览、AI 对话、项目、任务、协作运行、活动、交付产物

02 · Intelligence
   知识库、上下文与记忆、知识图谱（Planned）、技能中心、每日情报

03 · Agents
   Agent 注册表、Agent 团队、Harness 注册表、Agent 工作区

04 · Orchestration
   工作流、自动化、审批中心

05 · Observability
   运行与 Trace、运行监控、Token 与成本、评估、实验（Planned）

06 · Integrations
   数据源、MCP 工具、A2A（Planned）、外部系统、本地设备

07 · Administration
   系统设置、策略与安全、审计日志、模板管理、插件管理
```

### 4.2 映射到当前界面（能力清单）

下表保留按能力组织的旧映射，用于查询每个视图的实现状态；一级归属以 4.1 为准。

| 目标导航 | 当前界面 | 状态 | 说明 |
|---|---|---|---|
| Workspace → Overview | Web 工作台 / Desktop 工作台 | Implemented | 现状可作为入口，但需从“统计 + 卡片”改为“任务入口 + 最近活动” |
| Workspace → Projects | Web 项目工作台 | Partial | 列表、成员、任务计数与管理员创建；编辑/关联未提供 |
| Workspace → Tasks | Web 任务工作台 | Partial | 创建、过滤、负责人、状态/优先级更新；依赖与分派编辑未提供 |
| Workspace → Activity | Web 活动 | Partial | 聚合收件箱与最近运行；不含文档/成员事件 |
| Intelligence → Knowledge | Web 知识库 | Implemented | 保留，深化为 Knowledge Studio |
| Intelligence → Context & Memory | Web 长期记忆 | Partial | 需补记忆范围、来源、权限、失效策略 |
| Intelligence → Knowledge Graph | 无 | Planned | 数据契约明确后再提供界面 |
| Intelligence → Skills | Web 技能中心 | Implemented | 保留 |
| Agents → Agent Registry | Web 数字员工 / Desktop Agent 注册表 | Implemented | 统一术语与配置结构 |
| Agents → Agent Teams | Web Agent 团队 / Desktop Agent Team | Implemented | 保留 |
| Agents → Harness Registry | Web 只读注册表 / Desktop Harness Center | Partial | Web 只读 + 健康检查；写操作在 Desktop |
| Agents → Execution History | Desktop 运行记录 / Web 运行与 Trace | Partial | 统一运行详情；Trace 仅覆盖写 Span 的运行时 |
| Orchestration → Workflows | Web/Desktop 工作流 | Partial | 页面必须标注支持的节点类型 |
| Orchestration → Automations | Web 自动化 | Partial | 调度 CRUD、启停、立即运行；worker 心跳未展示 |
| Orchestration → Approvals | Web/Desktop 审批中心 | Implemented | 保留 |
| Observability → Runs & Traces | Web 运行与 Trace | Partial | 运行列表、事件、Span 瀑布；无 Replay/Benchmark |
| Observability → Token & Cost | Web Token 与成本 | Partial | 汇总、明细、预算、价格只读 |
| Observability → Evaluations | Web 评估 | Partial | 单次无状态评估；结果不保存、无对比 |
| Observability → Experiments | 无 | Planned | 依赖评估数据积累 |
| Integrations → Connectors | Web 数据源 | Implemented | 保留 |
| Integrations → MCP Tools | Web MCP 市场 / Desktop 工具与 MCP | Implemented | 保留 |
| Integrations → A2A | 无 | Planned | 未提供 |
| Integrations → External Systems | Web 集成配置 / OAuth / Feishu | Partial | 统一外部系统清单与连接状态 |
| Administration → Organization | Web 系统设置 | Implemented | 保留 |
| Administration → Members & Roles | Web 系统设置 | Implemented | 保留 |
| Administration → Policies & Security | Web 策略与安全（只读） | Partial | Guard 能力盘点与入口；无策略编辑器 |
| Administration → Audit Logs | Web 审计日志 | Partial | 最近 200 条 + 关键词过滤；无导出 |
| Administration → System Settings | Web 系统设置 | Implemented | 保留 |

### 4.3 导航规则

1. **一级导航按七组能力域组织，不按子系统或功能模块铺开。**
   页面只归属一个分组，侧栏只保留一个选中态，避免双高亮。
2. **导航项名称用用户任务，不用后端模块名。**
   例如用 `Harness 注册表`，不用 `harness_instances`；用 `运行与 Trace`，不用 `execution_events`。
3. **Planned 项不进入日常导航。**
   如果必须展示，归入所在分组的对应小节，并使用只读设计说明。
4. **当前路由必须有明确选中态。**
   单列侧栏使用左侧指示条 + 文字加粗；不用仅靠颜色。
5. **移动端使用抽屉。**
   Web ≤900px 使用 240px 抽屉，桌面双栏不复制到移动端。
6. **12 个子系统必须有页面归属。**
   在 `navigation.ts` 登记每个视图的子系统；系统设置左导航标注所属子系统，开发期断言校验 34 个视图覆盖全部 12 个子系统。

### 4.4 外壳与页面版式

| 端 | 外壳 | 页面版式 |
|---|---|---|
| Web | 单列 240px 侧栏：品牌区 + 检索 + 5 个工作台分段（34 个页面，段标题带 CTL/DATA/EXEC 平面短码）；收起后整列隐藏，主区左缘留展开页签；≤900px 为 240px 抽屉 | 主区 `data-plane` 决定骨架：控制面左配置/列表 280–360 + 右表单/详情；数据面内容 + 右侧上下文 320–400（Knowledge 为 220/1fr/280 三栏）；执行面队列 + 时间线/详情 1.15:0.85；横切沿用所在页默认。Workspace 首页 310/1fr/290 三栏（我的任务 / 发起任务 / 待办与资源）；Governance 设置页 200px 左侧竖向导航 |
| Desktop | Workspace / Professional 双模式与 224px（≤1040px 192px）侧栏；跨模式只在标题栏切换 | Workspace：工作 / 知识与 Agent；Professional：概览 / Agent / 执行 / 编排 / 集成 / 观测 / 工作台 |

### 4.5 12 子系统归属

| 子系统 | 页面入口 | 平面 | 工作台 |
|---|---|---|---|
| IPX Portal | 总览 | 执行面 | Workspace |
| IPX Enterprise | 系统设置、模板管理 | 控制面 | Governance |
| IPX Connect | 数据源、外部系统 | 数据面 / 控制面 | Knowledge / Governance |
| IPX Knowledge | 知识库 | 数据面 | Knowledge |
| IPX Context | 上下文与记忆、知识图谱（Planned） | 数据面 | Knowledge |
| IPX Agent | AI 对话、交付产物、Agent 注册表、Harness 注册表、运行与 Trace | 执行面 / 控制面 | Workspace / Agent / Execution |
| IPX Team | 项目、任务、协作运行、Agent 团队 | 执行面 | Workspace / Agent |
| IPX Skills | 技能中心 | 控制面 | Agent |
| IPX Tools | MCP 工具、A2A、Agent 工作区、插件管理、本地设备 | 控制面 / 执行面 | Agent / Governance |
| IPX Flow | 工作流、自动化 | 执行面 | Execution |
| IPX Guard | 活动、审批中心、策略与安全、审计日志 | 横切 / 控制面 | Workspace / Execution / Governance |
| IPX Eval | 每日情报、运行监控、Token 与成本、评估、实验 | 横切 | Workspace / Execution |

系统设置页的 6 个 tab 是跨子系统合并入口，左侧导航逐个标注所属子系统（Enterprise / Connect / Guard / Skills / Flow / Team），不再新增一级入口。

---

## 5. 五大专业工作台

### 5.1 Workspace

**用户任务**：开始工作、继续任务、查看交付物。

**布局**：

```text
┌──────────┬──────────────────────────────┬──────────────┐
│ 最近任务 │ 发起任务：目标、范围、执行者   │ 待处理       │
│ 队列      │ 正在执行：运行中任务与状态     │ 知识与能力    │
└──────────┴──────────────────────────────┴──────────────┘
```

- 三栏宽度 310 / 1fr / 290；1280–1439 收为两栏，上下文下沉为双列；≤1180 单栏。
- 最近任务可搜索，保留状态与「查看」动作；发起任务仍是唯一主操作。

- 主角：任务与对话，不是统计数字。
- 首屏应回答“我现在该做什么”，而不是“平台有多少个 Agent”。
- 对话中的每个回答可展开来源与执行记录；来源是证据，不是装饰。
- 不做成全屏卡片流；任务列表是导航，消息是内容，交付物是结果。

**当前状态**：Web 工作台、AI 对话、Desktop 工作台已存在；Projects/Tasks 尚未形成完整工作台。

**禁止**：把所有能力做成首页快捷卡片；用四个统计数字作为首屏主角；把对话页右栏堆满空面板。

### 5.2 Knowledge Studio

**用户任务**：接入知识、理解知识、验证检索质量、维护上下文。

**布局**：

```text
┌──────────────┬──────────────────────────┬──────────────┐
│ 数据源/目录树 │ 文档阅读器 / 检索结果      │ 来源、图谱、   │
│              │ 引用与片段高亮             │ 元数据检查器   │
└──────────────┴──────────────────────────┴──────────────┘
```

- 主角：文档与关系，不是知识库统计卡。
- 检索结果必须显示命中片段、来源文档、权限范围。
- Graph 页面是关系图 + 检查器，不是卡片网格。
- Memory 页面按“事实 / 偏好 / 任务上下文”分组，显示来源、作用域、有效期。
- 文档阅读器支持目录、引用、版本；不做装饰性封面。

**当前状态**：知识库、数据源、长期记忆已存在；Graph 未提供。

### 5.3 Agent Studio

**用户任务**：定义 Agent、绑定 Harness/Model、测试、发布、复用。

**布局**：

```text
┌──────────────┬──────────────────────────┬──────────────┐
│ Agent 列表     │ 定义编辑器：提示词、工具、 │ 测试运行 /     │
│              │ Skills、Harness、Model    │ 版本 Diff      │
└──────────────┴──────────────────────────┴──────────────┘
```

- 主角：定义与测试结果。
- Harness、Model Profile、Skills、MCP 是配置页签，不是独立孤岛。
- 每次保存产生版本；发布使用显式动作与发布记录。
- 未接入的 Harness、不可用的工具必须显示原因，不允许保存为“可用”。
- 运行测试使用真实 Run，并链接到 Execution History。

**当前状态**：Agent 注册表、Harness Center、模型服务、Skills、MCP 已存在；版本发布工作台部分可用。

### 5.4 Execution Observatory

**用户任务**：观察运行、定位失败、分析成本、评估质量、回放实验。

**布局**：

```text
┌──────────────┬──────────────────────────────────────────┐
│ Run 列表       │ Run 详情：时间线 / Trace 瀑布 / 日志 /     │
│ 过滤与状态     │ 成本 / 评估 / 重试                         │
└──────────────┴──────────────────────────────────────────┘
```

- 主角：时间线与 Trace，不是统计卡。
- 列表必须支持状态、Agent、Harness、时间、成本过滤。
- 详情必须显示：输入、步骤、工具调用、模型、Token、成本、错误、重试。
- Trace 视图使用 span 层级 + 时长条；日志与事件按时间对齐。
- Evaluations 是 Run 详情的一个页签，不是孤立 Dashboard；先做单次评估，再做对比。
- Token & Cost 先做明细表与预算状态，再做趋势图。

**当前状态**：Run 列表与执行事件已存在；Trace API/存储存在但无界面；Cost API/存储存在但无界面；Evaluations 仅 API。

**禁止**：在 Trace/Cost 数据契约稳定前做“漂亮但假”的监控大屏；用随机数据填充图表；把所有指标塞进首页。

### 5.5 Governance Center

**用户任务**：管理组织、角色、权限、策略、审批与审计。

**布局**：

```text
┌──────────────┬──────────────────────────┬──────────────┐
│ 策略/角色列表 │ 策略编辑器 / 差异视图      │ 审计事件流     │
└──────────────┴──────────────────────────┴──────────────┘
```

- 主角：策略与审计记录。
- 权限用“主体—资源—动作—条件”表格表达，不用卡片。
- 策略变更必须显示差异、影响范围、审批要求。
- 审计日志按时间倒序，支持主体、资源、动作、结果过滤。
- Guard 的内联表现：被拒绝的动作显示原因与申请入口，而不是静默禁用。

**当前状态**：组织、成员、角色、审批已存在；Policies & Security 与 Audit Logs 尚未形成完整工作台。

---

## 6. Web 与 Desktop 的职责边界

| 维度 | Web Console | Desktop |
|---|---|---|
| 定位 | 企业门户、协作、管理、知识 | 本地深度工作与专业执行 |
| 核心场景 | 浏览、配置、审批、团队协作、知识管理 | 代码/文件/Git/终端/本地设备、命令面板、深度检查 |
| 数据面 | 服务端知识、组织数据 | 本地工作区 + 服务端上下文 |
| 控制面 | Administration、Harness/Model、Policies | 只读或跳转 Web 配置；不重复完整后台 |
| 执行面 | Run 列表、审批、基础监控 | 运行详情、事件流、Trace（后续）、本地执行 |
| 本地能力 | 无文件系统、无终端 | 文件树、编辑器、终端、Git、检查点、浏览器 |
| 响应式 | 390 / 768 / 1024 / 1440 | 1024 / 1200 / 1440；不做移动端 |
| 登录 | Web 会话 | Tauri 本地会话 + 服务端身份 |

**规则**：

1. 需要访问本地文件系统、终端、Git、设备的能力只在 Desktop 提供。
2. 组织、成员、角色、租户、全局策略以 Web 为主；Desktop 只提供跳转与只读状态。
3. 同一个 Run 在两端使用同一套状态文案和数据契约，不各自维护枚举。
4. 共享 Design Tokens 与基础组件语义；不共享布局模板。
5. Desktop 的 Professional 模式是“专业工作台”，不是 Web 管理后台的镜像。

---

## 7. 页面布局与交互规范

### 7.1 页面原型

| 原型 | 用途 | 结构 | 主要元素 |
|---|---|---|---|
| A. Index / Table | 资源列表 | 页头 + 过滤条 + 表格 + 右侧详情（可选） | 列、排序、批量操作、状态 |
| B. Record Detail | 单条记录 | 页头 + 关键事实 + 页签 + 活动 | 状态、所有者、时间、操作 |
| C. Studio | 配置与编辑 | 左导航 + 编辑器 + 检查器 | 表单、版本、测试、Diff |
| D. Observatory | 运行观察 | 列表 + 时间线 + Trace + 日志 | span、耗时、错误、成本 |
| E. Governance | 策略与审计 | 列表 + 编辑器 + 审计流 | 主体、资源、动作、条件 |
| F. Graph | 关系探索 | 画布 + 过滤器 + 检查器 | 节点、边、来源、权限 |
| G. Reader | 文档阅读 | 目录 + 正文 + 引用 | 片段、来源、版本 |
| H. Editor | 本地代码 | 文件树 + 编辑器 + 终端/面板 | 文件、Git、运行 |

### 7.2 布局规则

1. **不要所有页面都用“标题 + 四格统计 + 卡片网格”。**
   统计只在影响决策时出现；列表页优先表格。
2. **一个页面最多一个统计条。**
   全 0 统计不渲染；统计不作为首屏主角，除非该页面的任务就是看指标。
3. **禁止卡片嵌套。**
   需要分组时使用标题、分隔线、表格分组或侧栏。
4. **页头只保留一个标题、一个说明、一个主操作。**
   不加 eyebrow、不加装饰图标、不加无意义面包屑。
5. **表格优先于卡片。**
   资源列表使用列、对齐、排序、过滤、批量操作；行内不使用卡片。
6. **详情页优先事实表。**
   关键字段用定义列表/属性表，不把每个字段做成卡片。
7. **时间线优先于日志堆叠。**
   运行、审批、审计使用时间线；技术细节可展开。
8. **图用于关系，不用于装饰。**
   只有在“关系本身是信息”时使用 Graph。
9. **移动端只保证可用。**
   表格可横向滚动或切换为键值列表；不把七组导航压成图标条。

### 7.3 交互规则

- **导航状态**：选中项使用指示条 + 字重 + `aria-current`，不只靠颜色。
- **过滤状态**：可分享、可返回；URL 保存过滤条件（Web），Desktop 保存本地视图。
- **危险操作**：二次确认，说明影响范围；不可逆操作使用明确动词。
- **异步操作**：按钮进入进行中状态；完成/失败使用同一动词的过去式。
- **错误**：说明发生了什么、影响范围、下一步；不道歉，不模糊。
- **空态**：说明为什么为空、能做什么；区分“无数据”“无权限”“未接入”“规划中”。
- **键盘**：所有操作可键盘完成；焦点可见；Dialog 焦点锁定；Esc 关闭。
- **动效**：只用于状态变化（展开、保存、出现新事件）；尊重 `prefers-reduced-motion`；不做逐卡片入场。

### 7.4 文案与术语

| 术语 | 界面文案 | 说明 |
|---|---|---|
| Agent | Agent | 不翻译为“智能体”除非面向非技术用户 |
| Harness | Harness | 与 Agent 绑定；不叫“执行框架” |
| Run | 运行 | 一次执行实例 |
| Trace | Trace | 调用链；不叫“追踪”作为名词 |
| Task | 任务 | 工作管理中的任务；与 Agent Run 区分 |
| Evaluation | 评估 | 质量评估 |
| Approval | 审批 | 人类确认 |

- 所有状态枚举映射为中文；禁止把 `running`、`waiting_review`、`task_completed` 直接展示。
- 动作名称在流程中保持一致：按钮“发布”→ Toast“已发布”→ 状态“已发布”。
- 不使用“赋能”“一站式”“智能化”等空泛词。

---

## 8. Design Tokens

**唯一源**：`packages/design-tokens/tokens.css`，通过 `scripts/sync_design_tokens.py` 同步到 Web 与 Desktop。本文不复制完整 Token 表，只规定使用规则。

### 8.1 必须遵守

1. 颜色、字体、字号、间距、圆角、阴影、层级只能使用 `--ipx-*` Token。
2. 禁止新增硬编码颜色；历史硬编码应逐步清理。
3. 禁止渐变、Glow、装饰性阴影；只允许浮层阴影 `--ipx-shadow-overlay`。
4. 卡片圆角使用 `--ipx-radius-md`（8px）或更小；禁止 12/16px 大圆角。
5. 间距使用 4 的倍数（4–64）；页面区块间距大于组件内部间距。
6. 数字使用等宽数字（`font-variant-numeric: tabular-nums`），表格右对齐。
7. 正文行宽 < 80 字符；中文正文行高高于英文。
8. 字号阶梯保持克制；如增加展示级字号，只用于页面标题，不用于卡片内文字。

### 8.2 类型与颜色方向

- 字体：当前使用系统 UI 字体栈，保证中文与企业环境一致性；如需品牌字体，先做跨平台验证，不逐页替换。
- 颜色：品牌蓝只用于主操作、链接、选中态；状态色只表达状态；不把品牌色用于装饰。
- 背景：使用中性表面层级；不引入暖色纸张或近黑荧光主题。
- 对比度：正文与背景达到 WCAG AA；状态不能只靠颜色区分。

---

## 9. 组件库规范

### 9.1 现有基础组件

Web：`PageHeader`、`Section`、`Toolbar`、`StatStrip`、`StatusChip`、`EmptyState`、`Skeleton`、`Field`、`Dialog`、`Menu`。
Desktop：`emptyState`、`statusChip`、`fmtTime`、`fmtBytes` 等 `ui.ts` 辅助函数。

这些组件可以复用，但必须遵守本文的页面原型规则；不能因为有了 `StatStrip` 就每页都放统计。

### 9.2 需要新增的组件

| 组件 | 用途 | 约束 |
|---|---|---|
| `CapabilityBadge` | 表示 Implemented / Partial / Planned | 文字 + 中性色；不闪烁、不加图标装饰 |
| `DataTable` | 资源列表 | 固定表头、列优先级、排序、批量、行操作；移动端降级为键值列表 |
| `FilterBar` | 过滤与搜索 | URL/本地状态可恢复；显示已选条件 |
| `Timeline` | 运行、审批、审计 | 时间倒序/正序可切换；事件可展开 |
| `TraceWaterfall` | Trace/Span | 层级缩进、时长条、错误高亮；与日志联动 |
| `Tree` | 文件、知识目录、组织 | 键盘导航；展开状态持久化 |
| `GraphCanvas` | 知识图谱 | 节点/边过滤、检查器；无数据时不显示装饰图 |
| `DocumentReader` | 文档与引用 | 目录、片段高亮、来源跳转 |
| `JsonViewer` | 配置、事件、元数据 | 折叠、复制、搜索；不只读展示大段 JSON |
| `PolicyEditor` | 权限策略 | 主体/资源/动作/条件；变更 Diff |
| `RunInspector` | 运行详情 | 时间线、事件、成本、评估页签 |
| `CommandPalette` | Desktop 快速导航 | 已有；补全命令与最近记录 |

### 9.3 组件禁区

- 渐变按钮、玻璃拟态、发光边框。
- 只有图标没有文字的导航/操作（除非有 `aria-label` 且是通用图标）。
- 装饰性 AI 图标、星芒、轨道动画。
- 卡片内再套卡片。
- 为了“丰富”而添加的统计、图表、标签。
- 未实现功能的可点击按钮。

---

## 10. AI Coding Agent 的设计执行规则

任何 AI Coding Agent 在修改 IPX 界面前，必须按以下顺序执行：

### 10.1 修改前

1. 阅读本文与 `docs/design/DESIGN_SYSTEM.md`、`docs/design/UX_PATTERNS.md`。
2. 在能力矩阵中定位目标功能状态：`Implemented` / `Partial` / `Planned`。
3. 确认页面原型（Index / Detail / Studio / Observatory / Governance / Graph / Reader / Editor）。
4. 确认数据来源与契约；没有契约时先做设计，不写假交互。
5. 确认 Web 还是 Desktop；本地能力不得在 Web 伪造。

### 10.2 修改中

1. 使用 `--ipx-*` Token；不新增硬编码颜色、字号、圆角。
2. 不使用渐变、Glow、静态阴影、装饰图标、eyebrow、箭头文字链接、中点元信息拼接。
3. 一个页面一个主操作；一个页面最多一个统计条。
4. 列表用表格，详情用事实表，运行用时间线/Trace，关系用图。
5. 所有状态映射为中文；原始枚举不得出现在界面。
6. Partial 功能必须显示边界；Planned 功能不得可提交。
7. 保持键盘可达、焦点可见、对比度达标、减少动效。

### 10.3 修改后

1. `typecheck` 与 `build` 通过。
2. 1440 / 1024 / 390（Web）截图检查；Desktop 1024 / 1440。
3. Console error 为 0；无横向溢出；无可见渐变。
4. 更新 `docs/progress.md`；能力状态变化时同步更新本文矩阵。
5. 不把临时验证脚本、截图、测试数据留在仓库。

### 10.4 设计评审问题清单

- 这个页面的主角是什么？一眼能看出来吗？
- 它属于哪个平面？用户知道自己在配置、看数据还是看执行吗？
- 这个能力真的可用吗？不可用的部分有没有说清楚？
- 是否又用了统一的卡片网格？能否改成表格/时间线/树？
- 统计数字是否影响决策？全 0 时是否还占着首屏？
- 状态文案是否全部中文？是否存在原始枚举？
- 是否引入了新的装饰？删掉它信息会丢失吗？

---

## 11. 实施顺序

| 阶段 | 目标 | 前置条件 |
|---|---|---|
| Phase 0 | 批准本文；校正能力矩阵与术语 | 产品/架构确认 |
| Phase 1 | 导航外壳与能力状态体系 | 七组导航、CapabilityBadge、状态文案统一 |
| Phase 2 | Workspace 与 Knowledge Studio | Projects/Tasks 界面、知识工作台布局 |
| Phase 3 | Agent Studio 与 Harness 整合 | Agent 版本/发布界面、Harness 与 Agent 双向链接 |
| Phase 4 | Execution Observatory | Trace/Cost 数据契约与回填完成；先 Run 详情，再 Trace Explorer，再 Cost |
| Phase 5 | Governance Center | 策略编辑、审计流、权限内联状态 |

**非目标**：

- 不把 IPX 拆成三个独立应用。
- 不在数据契约稳定前重写 Trace/Cost 页面。
- 不为 Planned 能力制造可点击的假入口。
- 不追求“看起来像 Linear/Obsidian”；追求“准确表达 IPX 自身架构”。

---

## 附录 A：当前实现证据索引

| 能力 | 代码/迁移 |
|---|---|
| Harness 与 Agent 绑定 | `V050__agent_runtime_binding.sql`、`V053__harness_external_config.sql`、`services/agent_runtime/harness.py`、`services/agent_runtime/external.py` |
| Projects / Tasks | `V055__project_tasks.sql`、`routers/projects.py`、`routers/tasks.py` |
| Cost Ledger | `V056__cost_ledger.sql`、`V058__usage_token_dimensions.sql`、`routers/costs.py` |
| Traces / Spans | `V057__traces_and_spans.sql`、`routers/traces.py` |
| Agent 版本发布 | `V059__agent_version_releases.sql` |
| Runs / 事件 | `routers/runs.py`、`services/api/execution_events.py` |
| Evaluations | `routers/evaluation.py` |
| 当前导航 | `web/src/App.tsx`、`desktop/src/modes.ts` |

## 附录 B：待决策问题

1. Projects/Tasks 与 Agent Run 的边界：工作任务是“人安排的工作”，Run 是“Agent 的一次执行”；两者是否共用详情页？
2. Harness 状态：外部 Harness 已可用，但 `read_only` 被拒绝；产品文案如何表达这个限制？
3. Trace/Cost 的首个用户界面：先做 Run 详情内嵌，还是独立 Observatory？
4. Evaluations 的数据来源与样本管理：谁定义评估集，结果保存在哪里？
5. A2A 与 Knowledge Graph 的数据契约未定，是否先只做架构页？
6. Web 与 Desktop 的配置边界：Desktop 是否允许修改 Harness/Model，还是只读并跳转 Web？

## 附录 C：第二轮实施状态（2026-11-30）

**已落地**：

- Web 导航重组为七组（01 Workspace … 07 Administration），原有 21 个视图全部保留，新增 13 个视图。
- 新增 `CapabilityBadge`、`BoundaryNote`、`Tabs`、`JsonBlock` 与 `web/src/lib/status.ts`；Partial 页面首屏标注边界，Planned 页面无可提交控件。
- 新增专业工作台：
  - Workspace：项目、任务、活动。
  - Agent Studio：Web 只读 Harness 注册表与健康检查（写操作仍在 Desktop）。
  - Orchestration：自动化调度管理。
  - Execution Observatory：运行与 Trace、Token 与成本、单次评估。
  - Governance Center：策略与安全只读盘点、审计日志。
- 规划页：企业知识图谱、A2A、实验；只说明依赖与替代入口。
- Desktop 重组 Workspace / Professional 分组，视图、hash 路由与命令面板未变。

**仍为 Planned（无后端契约）**：

- 企业知识图谱查询与可视化（文档级关系图已在知识库提供）。
- A2A 协议、Experiments / Replay / Benchmark。
- 策略编辑器、ABAC、策略 Diff。
- 价格/预算写入界面、审计导出与保留策略。

**验证**：Web 与 Desktop typecheck/build 通过；真实租户下 34 个导航入口可达；1440/1024/390 无横向溢出；浏览器 console error 0；项目/任务创建与状态更新真实写入并已清理验证数据。
