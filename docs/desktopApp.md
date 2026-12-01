我建议把 **IPX Desktop 作为 IPX 的正式客户端产品来开发，而不是单独做一个 AI 聊天桌面应用**。

结合你之前确定的项目定位、已经建立的 IPX 工程基线，以及 cc-haha 的桌面交互设计，我给你制定一套从工程设计、UI、核心功能、Agent Runtime、企业知识库，到测试、打包和正式发布的完整开发计划。

这份计划以完整交付为目标，不把核心模块留成演示页面或空壳。

> **执行版：[docs/desktop/implementation-plan.md](desktop/implementation-plan.md)**
> 本文是产品愿景，写于仓库现状之前；落地顺序、真实差距与阶段划分以上面那份为准。
> 两者结论不一致时（例如本文 §十二 的目录设计），以执行版为准。

# **IPX Desktop 完整开发计划**

# **IPX Desktop**

Intellectual Platform · Desktop Edition

完整工程交付目标

# **Your AI Operating Workspace**

一个融合企业知识库、多 Agent 协作、Coding Agent、本地自动化和工作流编排的 AI 工作平台。

**Desktop**

跨平台桌面工作空间

**Agent Runtime**

多 Agent 执行与协作

**Knowledge Engine**

知识检索与长期记忆

**Automation**

工作流与自动化执行

开发模式

**Local-first**

Agent 路线

**Hybrid**

产品方向

**Enterprise AI + Coding Agent**

主要平台

**macOS / Windows / Linux**

## **一、整体开发目标**

IPX Desktop 不应该重新实现整个 IPX 后端。

它应该负责：

1. 为用户提供统一的桌面交互入口。
2. 管理 Agent、会话、任务和团队。
3. 管理本地项目、文件、终端和浏览器。
4. 连接 IPX Knowledge Engine。
5. 提供工作流编排和执行监控。
6. 管理 MCP、Skills 和外部工具。
7. 负责权限审批、安全控制和本地设备管理。

**核心原则：Desktop 是交互与执行控制层，IPX Backend 是业务与数据能力层。**

# **二、整体技术架构**

我建议保留你之前确定的 Tauri + Rust 路线，不直接照搬 cc-haha 的 Electron 技术栈。

## **IPX Desktop**

React + TypeScript + Vite

Zustand · TanStack Query · Monaco · xterm.js

Typed IPC / Tauri Commands

**Rust Desktop Host**

Window Manager

File System

Process Manager

Terminal / PTY

Git Integration

Secure Storage

Notification

Updater

REST API / WebSocket / gRPC

**IPX Local Runtime / Backend**

Session Manager

Agent Runtime

Task Scheduler

Tool Registry

Context Engine

Knowledge API

Workflow Engine

Event Gateway

**Infrastructure Layer**

PostgreSQL

Qdrant

RustFS

Redis

Elasticsearch

Kafka / Event Bus

这里有一个重要的工程约束：

你之前的 IPX 已经有工程基线和多个 WP 工作包的代码骨架，但不能把代码存在等同于功能已经实现。此前知识库的文档元数据、版本、ACL 和 Outbox 已有实现基础，而 Parser、Chunker、Embedding 等真实处理链路尚未得到运行验证；Docker、数据库和飞书等外部集成也不能直接视为已通过联调。桌面端必须通过实际 API 契约接入这些模块。

### **技术选型**

| 模块             | 技术                 | 作用          |
| -------------- | ------------------ | ----------- |
| Desktop Host   | Tauri 2            | 跨平台桌面容器     |
| Native Backend | Rust               | 系统能力与本地执行   |
| Frontend       | React + TypeScript | UI          |
| Build          | Vite               | 前端构建        |
| State          | Zustand            | UI 状态       |
| Server State   | TanStack Query     | API 数据管理    |
| Editor         | Monaco Editor      | 代码编辑        |
| Terminal       | xterm.js + PTY     | 终端          |
| Diff           | Monaco Diff Editor | 文件修改审阅      |
| Communication  | REST + WebSocket   | 业务通信        |
| Local Storage  | SQLite             | 桌面本地状态      |
| Secure Storage | OS Keychain        | API Key 和凭据 |

# **三、完整页面开发计划**

这是 IPX Desktop 最重要的部分。

我建议保留你原来的侧边栏信息架构，但把中央工作区升级为类似 cc-haha 的多会话工作台。

## **1. 页面整体结构**

[Onward Agent Workbench — Agent First. Editor Last.](https://images.openai.com/static-rsc-4/SWq5c7G98Z38v9p9h0knnx8lLUUlkMUyY9snES0TDLnTnUPNQqNdK6WLAgrtDlBHSWWHOhgHsffmpbINi5W0-umrmuSFUrvQS2lIChLgA3du4e2XOpSU8fJuNYjzJX_JbDkXX7ZDdYGGF7hoW8wdvQapJKsFTCuxawoTsA6IcCE?purpose=inline)

[onward-agent-workbench.github.io](https://onward-agent-workbench.github.io/?utm_source=chatgpt.com)

```
IPX Desktop
│
├── 01 工作空间 Workspace
│   ├── 工作台 Dashboard
│   ├── AI 对话 Chat
│   ├── 最近会话
│   └── 全局搜索
│
├── 02 Agent Center
│   ├── Agent 列表
│   ├── Agent 配置
│   ├── Agent 团队
│   ├── 多 Agent 协作
│   ├── Agent 运行记录
│   └── Agent 评估
│
├── 03 Knowledge Center
│   ├── 知识库
│   ├── 数据源
│   ├── 文档管理
│   ├── 知识检索
│   ├── Context
│   ├── 长期记忆
│   ├── 知识图谱
│   └── 数据血缘
│
├── 04 Automation Center
│   ├── 工作流
│   ├── 工作流编辑器
│   ├── 定时任务
│   ├── 后台任务
│   └── 执行历史
│
├── 05 Developer Center
│   ├── 本地项目
│   ├── 文件浏览器
│   ├── 代码编辑器
│   ├── Git 管理
│   ├── Terminal
│   ├── Browser
│   └── Diff Review
│
├── 06 Extension Center
│   ├── MCP 市场
│   ├── MCP Server
│   ├── Skills 市场
│   ├── 工具管理
│   └── 模型管理
│
└── 07 System
    ├── 审批中心
    ├── 本地设备
    ├── 运行监控
    ├── 日志
    ├── 用户设置
    └── 系统设置
```

## **2. 页面优先级**

| 页面           | 优先级 | 主要功能           |
| ------------ | --- | -------------- |
| 工作台          | P0  | 项目、任务、Agent 状态 |
| AI 对话        | P0  | 多会话、流式对话       |
| 任务中心         | P0  | 任务生命周期         |
| Agent 管理     | P0  | Agent 创建和配置    |
| 本地工作区        | P0  | 文件、终端、Git      |
| Diff 审查      | P0  | Agent 修改审核     |
| 知识库          | P0  | 文档与检索          |
| Agent Teams  | P1  | 多 Agent 协作     |
| Workflow     | P1  | 可视化工作流         |
| MCP 管理       | P1  | 工具注册和调用        |
| Skills 中心    | P1  | 技能安装与管理        |
| 长期记忆         | P1  | 用户与项目记忆        |
| 知识图谱         | P2  | 实体与关系可视化       |
| Computer Use | P2  | 桌面自动化          |
| 移动端远程控制      | P2  | 远程任务和审批        |

# **四、核心工作台开发**

这是整个 Desktop 最需要精细设计的页面。

我建议使用：

**左侧导航 + 中央多标签工作区 + 右侧上下文面板 + 底部任务栏。**

[Baton: Orchestrate your AI coding agents | Product Hunt](https://images.openai.com/static-rsc-4/P9FM6NxP5tz8dVDS_HiviOav5tUW3AOe01OxaP6sO4Sl6hd6722pH7aEJdJ5rNr9G8WuKCQV0ueen9G-5IU3W-KULGDPEn-5FxWxlv2vBaj_jCX3HGmDAmQfEQlfBuNS7pzWJyN_beJFx6XTeE2P1jBZ6Wn8jliJKW5Fe-96K50?purpose=inline)

[producthunt.com](https://www.producthunt.com/products/baton-2?utm_source=chatgpt.com)

### **主要区域**

| 区域            | 功能                      |
| ------------- | ----------------------- |
| 左侧 Sidebar    | 页面导航、项目、会话              |
| 顶部 Tab Bar    | 多个会话和工作区切换              |
| 中央 Workspace  | 对话、编辑器、浏览器、终端           |
| 右侧 Inspector  | Agent、Context、文件改动、任务状态 |
| 底部 Status Bar | Runtime、Token、任务、连接状态   |

### **中央工作区支持的标签**

```
Workspace Tabs
│
├── Chat
├── Agent Activity
├── Files
├── Diff Review
├── Terminal
├── Browser
├── Workflow
└── Knowledge Search
```

每个标签应该有自己的状态和生命周期，关闭窗口不应意外终止后台任务。

### **核心交互**

- `Cmd/Ctrl + K`：全局命令搜索。
- `Cmd/Ctrl + N`：新建会话。
- `Cmd/Ctrl + Shift + P`：命令面板。
- `Cmd/Ctrl + J`：打开终端。
- `Cmd/Ctrl + B`：切换侧边栏。
- 拖动面板边界调整布局。
- 多个会话并行运行。
- 会话绑定项目和 Git Worktree。
- Agent 改动通过 Diff 审查。
- 文件可以直接加入对话上下文。

# **五、Agent Center 开发计划**

这是 IPX 区别于普通企业知识库的核心能力。

## **1. Agent 管理**

需要支持：

- 创建 Agent。
- 编辑 Agent。
- 设置角色和 System Prompt。
- 配置模型。
- 配置工具权限。
- 配置 MCP Server。
- 配置 Skills。
- 配置上下文来源。
- 配置最大执行轮次。
- 配置超时与重试。
- 启用、禁用和版本管理。

Agent 应该有统一定义：

```
struct AgentDefinition {
    id: String,
    name: String,
    description: String,

    model: ModelConfig,

    system_prompt: String,

    tools: Vec<ToolPermission>,

    skills: Vec<String>,

    memory_scope: MemoryScope,

    max_iterations: u32,
}
```

这是概念结构，最终需要与 IPX Backend 的实际 Agent 契约保持一致。

## **2. 多 Agent 协作**

[Hierarchical Multi-Agent Workflow: Visual Tree-Based Agent Orchestration in Codex App - Deprecations - OpenAI Developer Community](https://images.openai.com/static-rsc-4/NKu8UsgMJPKMnquqWmu6ySrRButkVftvhdndH5Yz-i-UtBdfvjTPOzoUnZDEitLvZg3-8ziJKB_Oalq5PCT0z0T7hfPaBfLyMvqu6CdXMdsINcV3h2kKQCahN6VdQRd4atmbQhXmUlxoMZjpQmhaxUPnp8B2hccmSHgWJNNPIT0?purpose=inline)

[community.openai.com](https://community.openai.com/t/hierarchical-multi-agent-workflow-visual-tree-based-agent-orchestration-in-codex-app/1401395?utm_source=chatgpt.com)

建议第一版实现以下角色：

| Agent           | 职责   |
| --------------- | ---- |
| Planner         | 任务拆解 |
| Researcher      | 资料研究 |
| Developer       | 代码开发 |
| Knowledge Agent | 知识检索 |
| Reviewer        | 结果审查 |
| Tester          | 测试验证 |
| Coordinator     | 团队协调 |

执行流程：

```
用户提交任务
      |
      v
Coordinator
      |
      v
Planner
      |
      +--------+---------+
      |        |         |
      v        v         v
 Research  Developer  Knowledge
      |        |         |
      +--------+---------+
               |
               v
            Reviewer
               |
               v
             Tester
               |
               v
          Result Aggregator
               |
               v
            用户审批
               |
               v
              完成
```

必须实现：

1. 任务依赖管理。
2. 并行执行。
3. Agent 消息通信。
4. Agent 失败恢复。
5. 超时和取消。
6. 任务进度追踪。
7. Token 和成本统计。
8. 运行日志。
9. 结果合并。
10. 人工审批。

注意：Agent Team 不等于同时启动多个模型请求。真正的协作还需要任务协议、共享状态、冲突处理、通信机制和结果验收。

# **六、Developer Center 开发计划**

这部分借鉴 cc-haha 的桌面工作区，但不复制它的代码实现。

[Tempest — A macOS Workspace for AI-Assisted Development](https://images.openai.com/static-rsc-4/VbQCbzdFjswZyyMjpWVKv-3_W1ZL0dqwOKBORWi1_uA9WVTapdSvomPAQ90VfriQ7OUTEgbmKOdQa9mhb5N_vXxVSdCF-OTeoQTbRYkGqGtOovn3I4b3JoVRhjyWixfkUgr8W-x2LaxdPQJZ62uyMhIrfa0hMB5E9D5U8RobJcI?purpose=inline)

[Baton: Orchestrate your AI coding agents | Product Hunt](https://images.openai.com/static-rsc-4/P9FM6NxP5tz8dVDS_HiviOav5tUW3AOe01OxaP6sO4Sl6hd6722pH7aEJdJ5rNr9G8WuKCQV0ueen9G-5IU3W-KULGDPEn-5FxWxlv2vBaj_jCX3HGmDAmQfEQlfBuNS7pzWJyN_beJFx6XTeE2P1jBZ6Wn8jliJKW5Fe-96K50?purpose=inline)

[Use the Agents window (Preview)](https://images.openai.com/static-rsc-4/rV5vO041vHcxPIt3zTdflgNA1-MDTWDTuPzzDytpFk7faZtbWo4pAvGOJYvnGC5a-wIP08HaI-aFDjJxAuzU990455snplALOkEyM1skPEIDfbW3_Jv6_Afqe7COvQRqXUkfIKJuBl-pF8yEosE3t5bDxBqMtJzV_cVGChzoWeA?purpose=inline)

16

### **1. 本地项目管理**

用户可以添加本地项目：

```
Projects
│
├── IPX Backend
├── IPX Desktop
├── IPX Knowledge
└── My Rust Project
```

每个项目保存：

- 项目路径。
- Git 仓库信息。
- 默认分支。
- 项目上下文。
- 项目级 Agent。
- 项目级 MCP。
- 最近使用的会话。

### **2. 文件管理**

实现：

- 文件树。
- 文件搜索。
- 文件预览。
- 文件编辑。
- 文件重命名。
- 文件创建和删除。
- 文件加入上下文。
- 文件变化监听。

### **3. Git 管理**

实现：

- Git Status。
- Branch 管理。
- Commit。
- Diff。
- Stash。
- Worktree。
- Pull / Push。
- 冲突检测。
- 回滚。

尤其重要的是 Git Worktree。

```
Main Repository
      |
      +---- Agent A Worktree
      |
      +---- Agent B Worktree
      |
      +---- Agent C Worktree
```

不同 Agent 可以在独立工作树中修改代码，最后由用户或协调 Agent 审查、合并。

### **4. Terminal**

采用：

- Rust PTY 管理。
- xterm.js 终端渲染。
- 多终端标签。
- 工作目录绑定。
- 进程生命周期管理。
- 终端输出捕获。
- 任务终止。

### **5. Diff Review**

这是必须做好的功能。

Agent 修改文件后：

```
Agent 执行
    |
    v
文件变更检测
    |
    v
Git Diff
    |
    v
Diff Viewer
    |
    +---- 接受
    |
    +---- 拒绝
    |
    +---- 逐行评论
    |
    +---- 全部回滚
```

注意，不能只靠 Git Diff 管理文件安全。还需要保存原始状态、处理未跟踪文件，并防止回滚覆盖用户并发修改。

# **七、Knowledge Center 开发计划**

这是 IPX 的另一个核心竞争力。

桌面端不是简单上传文档，而是需要提供完整的知识接入、检索、溯源和上下文管理。

[AI Internal Knowledge Search by Mohammed TAYOR on Dribbble](https://images.openai.com/static-rsc-4/UQmigjAZukVk01CB-45P5nBMldyJGulBRvGELdEpQ4ygClyyuEInDWrcU3YDosOZdGDFRk9fKZ3izMZz0jNwoBFhxz0grSPkb3JOAzENtbDiqTG06dhKXcue7_UtYPsJ50zPo3G9H9jE2xK3VHMYCu-1rdDU-pv8K6awdFTO_-0?purpose=inline)

[dribbble.com](https://dribbble.com/shots/27379062-AI-Internal-Knowledge-Search?utm_source=chatgpt.com)

### **1. 数据源管理**

支持：

- 本地文件夹。
- PDF。
- Word。
- Excel。
- Markdown。
- TXT。
- 网页 URL。
- GitHub。
- 飞书。
- Notion。
- 数据库。
- API。
- MCP 数据源。

### **2. 自动文档同步**

```
用户选择文件夹
       |
       v
File Watcher
       |
       v
文件变化检测
       |
       +---- 新增
       |
       +---- 修改
       |
       +---- 删除
       |
       v
Ingestion API
       |
       v
Parser
       |
       v
Chunker
       |
       v
Embedding
       |
       v
Vector Database
       |
       v
Knowledge Index
```

需要支持：

- 自动扫描。
- 增量同步。
- 文件去重。
- 文件版本管理。
- 失败重试。
- 同步日志。
- ACL 权限继承。

### **3. RAG 检索**

用户在对话中提出问题：

```
用户提问
   |
   v
Query Understanding
   |
   v
Hybrid Retrieval
   |
   +---- Vector Search
   |
   +---- Full-text Search
   |
   +---- Metadata Filter
   |
   v
Reranker
   |
   v
Context Builder
   |
   v
LLM
   |
   v
Answer + Citations
```

桌面端应该显示：

- 命中了哪些文档。
- 命中了哪些 Chunk。
- 使用了哪些知识来源。
- 文档的更新时间。
- 相关度评分。
- 引用跳转。
- 检索耗时。

### **4. Context 和 Memory**

我建议把 Context 和 Memory 分开设计。

| 模块                   | 作用         |
| -------------------- | ---------- |
| Conversation Context | 当前对话上下文    |
| Project Context      | 当前项目上下文    |
| User Memory          | 用户长期记忆     |
| Agent Memory         | Agent 执行经验 |
| Knowledge Graph      | 实体和关系      |
| Task Memory          | 历史任务经验     |

这样不会把所有历史消息都直接塞进模型上下文。

# **八、Automation Center 开发计划**

[Automation Workflow Builder Dashboard UI UX Design SaaS Platform by Talha Farooqi for loits – UI UX design for SaaS and Enterprise Web & Mobile Apps on Dribbble](https://images.openai.com/static-rsc-4/2g8KbXEM8rbz3JGgsiu04JrZ_iS-zX27dC_r7TeIQhy9og_Zi7A7_vHM8Qx3zI8DnIXWJPqXILU6GKw4jQQ81dejf_kofOEHGJ0aTgVVEcC_lLalA7oQa2Enx6SushWCZUzl6cFkXGi6fY1KyBEcWAX5U5XE5YEN9s_mBcN3UBA?purpose=inline)

[dribbble.com](https://dribbble.com/shots/26897171-Automation-Workflow-Builder-Dashboard-UI-UX-Design-SaaS-Platform?utm_source=chatgpt.com)

工作流设计器建议使用 React Flow 或类似节点画布组件。

### **工作流节点**

| 节点类型           | 功能       |
| -------------- | -------- |
| Trigger        | 触发器      |
| Schedule       | 定时触发     |
| LLM            | 模型调用     |
| Agent          | Agent 执行 |
| Knowledge      | 知识检索     |
| MCP            | 工具调用     |
| HTTP           | HTTP 请求  |
| Condition      | 条件判断     |
| Loop           | 循环       |
| Parallel       | 并行       |
| Human Approval | 人工审批     |
| End            | 结束       |

### **工作流执行**

```
Trigger
   |
   v
Knowledge Search
   |
   v
Agent Planner
   |
   v
Condition
   |
   +--------+
   |        |
   v        v
Agent A   Agent B
   |        |
   +--------+
      |
      v
   Reviewer
      |
      v
Human Approval
      |
      v
     End
```

必须实现工作流版本管理、执行历史、失败重试、超时、断点恢复和幂等处理。

# **九、MCP 和 Skills 开发计划**

## **MCP 管理中心**

[MateClaw：基于 Spring AI Alibaba 的开源多智能体 AI 操作系统（附架构详解） - 技术栈](https://images.openai.com/static-rsc-4/hUPABS8kgKCZdF0yTwprAX6JDZk1pJOGB4NPvr2_vR2082-lCMjYUUtQa8eflg5YkoR1HPaTBj_6VQPiShVaR2Izyt-4SH5vudvfO-V0JIz5Tjavu0M1o49bSdQCwu5bCBgbly8Q4C_wmCGXawHrtHhd7n--43X6UpfhzCxgOvQ?purpose=inline)

[jishuzhan.net](https://jishuzhan.net/article/2043895189379547137?utm_source=chatgpt.com)

支持：

- MCP Server 注册。
- STDIO。
- Streamable HTTP。
- SSE（兼容旧服务）。
- 工具发现。
- 工具调用。
- 工具参数展示。
- 权限配置。
- 连接状态。
- 调用日志。
- 连接失败重试。

MCP 工具不能默认拥有全部权限。

每个工具都应该明确：

```
Tool
├── Name
├── Description
├── Input Schema
├── Output Schema
├── Permissions
├── Timeout
├── Risk Level
└── Audit Log
```

## **Skills 管理中心**

支持：

- Skill 浏览。
- Skill 安装。
- Skill 更新。
- Skill 卸载。
- Skill 版本管理。
- Skill 依赖管理。
- Skill 权限审查。
- 项目级和用户级作用域。

# **十、飞书和外部平台接入**

IPX 的飞书集成应该成为独立的 Channel，而不是桌面端直接处理飞书消息。

```
飞书用户
   |
   v
Feishu Bot
   |
   v
Feishu Adapter
   |
   v
IPX Channel Gateway
   |
   v
Session Manager
   |
   v
Agent Runtime
   |
   +---- Knowledge
   |
   +---- MCP
   |
   +---- Workflow
   |
   v
返回飞书
```

桌面端负责：

- 飞书连接配置。
- Bot 状态。
- 会话映射。
- 群组管理。
- 权限设置。
- 消息记录。
- 操作审计。

后续可以扩展：

- 企业微信。
- 钉钉。
- Slack。
- Telegram。
- WhatsApp。

# **十一、审批与安全中心**

这部分不能等到最后才考虑。

IPX 是一个能够操作本地文件、执行命令、访问外部服务的 Agent 平台，所以安全控制必须贯穿整个项目。

需要实现：

| 安全模块               | 功能     |
| ------------------ | ------ |
| Permission Manager | 权限管理   |
| Approval Center    | 人工审批   |
| Secret Manager     | 密钥管理   |
| Sandbox            | 隔离执行   |
| Audit Log          | 审计记录   |
| Tool Policy        | 工具调用规则 |
| File Protection    | 文件保护   |
| Network Policy     | 网络访问控制 |

权限等级建议：

1. 只读操作。
2. 普通文件操作。
3. 项目范围写入。
4. 外部网络访问。
5. 执行 Shell 命令。
6. 高风险操作。

高风险操作默认要求人工确认。

尤其是删除文件、执行系统命令、访问凭据和向外部系统发送数据。

# **十二、完整工程目录设计**

我建议 IPX Desktop 使用独立目录，不要把桌面 UI 混入后端业务服务。

```
ipx/
│
├── apps/
│   ├── desktop/
│   │   ├── src/
│   │   │   ├── app/
│   │   │   ├── components/
│   │   │   ├── layouts/
│   │   │   ├── pages/
│   │   │   ├── features/
│   │   │   │   ├── workspace/
│   │   │   │   ├── chat/
│   │   │   │   ├── sessions/
│   │   │   │   ├── agents/
│   │   │   │   ├── teams/
│   │   │   │   ├── tasks/
│   │   │   │   ├── knowledge/
│   │   │   │   ├── memory/
│   │   │   │   ├── workflows/
│   │   │   │   ├── mcp/
│   │   │   │   ├── skills/
│   │   │   │   ├── developer/
│   │   │   │   └── approvals/
│   │   │   ├── stores/
│   │   │   ├── hooks/
│   │   │   ├── api/
│   │   │   ├── events/
│   │   │   ├── types/
│   │   │   └── styles/
│   │   │
│   │   ├── src-tauri/
│   │   │   ├── src/
│   │   │   │   ├── commands/
│   │   │   │   ├── services/
│   │   │   │   ├── process/
│   │   │   │   ├── filesystem/
│   │   │   │   ├── terminal/
│   │   │   │   ├── git/
│   │   │   │   ├── security/
│   │   │   │   ├── storage/
│   │   │   │   └── events/
│   │   │   ├── capabilities/
│   │   │   └── tauri.conf.json
│   │   │
│   │   ├── tests/
│   │   └── package.json
│   │
│   └── web/
│
├── crates/
│   ├── ipx-desktop-core/
│   ├── ipx-process/
│   ├── ipx-filesystem/
│   ├── ipx-terminal/
│   ├── ipx-git/
│   ├── ipx-security/
│   ├── ipx-storage/
│   └── ipx-protocol/
│
├── packages/
│   ├── ui/
│   ├── api-client/
│   ├── contracts/
│   ├── event-client/
│   └── shared-types/
│
├── backend/
│   └── 复用现有 IPX Backend
│
├── deploy/
│   ├── docker/
│   ├── compose/
│   └── scripts/
│
├── docs/
│   ├── architecture/
│   ├── api/
│   ├── desktop/
│   ├── security/
│   └── development/
│
└── tests/
    ├── integration/
    ├── e2e/
    ├── security/
    └── performance/
```

这是一份目标目录结构，需要在现有仓库基础上合并，而不是直接创建重复的 Backend。


我的建议是，IPX Desktop 的开发目标最终应该是：

**一个可以在本地操作文件、运行 Agent、组织 Agent 团队、检索企业知识、执行工作流、连接飞书和管理外部工具的统一 AI 桌面操作平台。**

