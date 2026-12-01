# IPX Desktop 落地计划（基于仓库实况）

> **状态（2026-11-30 11:30）：本计划中「桌面端改为 React、直接复用 `web/src`」的路线未采用。**
> 决策是保留 `desktop/src` 的独立六页壳（纯 TS + Vite，无 React），
> 详见 `desktop/README.md`。本文其余部分作为背景与差距分析仍然有效，涉及
> 「复用 web/src / 18 个视图 / shell.tsx」的段落按此前提阅读。

> `docs/desktopApp.md` 是产品愿景，写于仓库现状之前。这份文档是它的执行版：
> 把愿景逐条对到当前代码上，标出哪些已经具备、哪些是真缺口，然后给出能真正
> 收工的阶段划分。
>
> 更新日期：2026-11-30

## 一、先对齐三个前提

**1. 桌面端不是后端的替代品，是前端的第二个宿主。**
`docs/desktopApp.md` §二把 Session Manager、Agent Runtime、Task Scheduler、
Tool Registry、Context Engine、Knowledge API、Workflow Engine、Event Gateway
列在"IPX Local Runtime / Backend"下面，容易读成"桌面端要再实现一遍"。
这些能力全部已经实现在 `services/` 里。桌面端要做的是**交互与执行控制层**，
不是业务与数据能力层——这一条愿景本身是对的，只是清单容易误读。

**2. 计划里的页面结构已经存在，只是不在桌面端。**
§三列出的 7 个分区、18 个视图，在 `web/src/App.tsx:46-71` 已经全部落地。
再写一份桌面端页面，等于把同一套信息架构写两遍。

**3. 真正没做的不是页面，是本机能力与流式。**
逐条比对之后（见第四节），缺口集中在：多会话与流式对话、项目（project）数据模型、
开发者中心（文件 / 编辑器 / Git / 终端 / Diff）、模型管理、日志与监控。

## 二、仓库实况基线（2026-11-30）

### 后端（`services/`）

* 25 个 Python 服务（`agent_runtime` / `api` / `knowledge` 相关 / `team` /
  `workflow_engine` / `connector_hub` / `web_search` / `device_gateway` 等，
  合计约 24.5k 行），1 个 Java 身份服务（唯一签发令牌的地方），2 个 Go 边车
  （`gateway` 反代、`feishu-connector` 事件桥）。
* FastAPI 主应用 `services.api.main:app`，**22 个路由、约 210 个端点**，
  路径是硬编码的 `/api/...`，没有全局 `/api/v1` 前缀（只有 `workflow` 同时挂在
  `/v1/...` 与 `/api/v1/...`）。
* `services/` 下**没有 `NotImplementedError`**，不存在"看起来有其实没实现"的桩。
* 设备网关独立进程：`WS /device/ws`，默认端口 8110，internal 路由要
  `X-IPX-Internal` 头。
* `contracts/` 里只有身份服务的 OpenAPI；主 API 没有提交下来的契约文件，
  规范是运行时生成的 `/openapi.json`。

### Web 工作区（`web/`）

* React 19 + Vite 7，源码约 9.9k 行，零第三方 UI / 状态 / 图表库，
  样式是手写的 `app.css`（约 1960 行）。
* 18 个导航视图，分三组：工作空间（8）、自动化（5）、管理（5）。
* **只有 REST**，没有 SSE、没有 WebSocket、没有 `ReadableStream`——
  流式对话不是前端改动能解决的，需要后端新路由。
* 已实现但**没有被界面用到**的后端能力：`GET /agent/conversations`（会话列表）、
  `DELETE /api/teams/{id}`、`DELETE /api/devices/{id}`。

### 桌面端（`desktop/`）

* Tauri 2.1 + `ipx-local-runtime`（Rust crate，1.6k 行，含协议、工作区边界、
  只读工具、重连退避）。
* 本地工具只有两个：`local_read_file`、`local_list_dir`，**都是只读**，
  越界判定由 `Workspace` 的三道检查（拒绝绝对路径 / 拒绝 `..` / 解析符号链接后
  比对前缀）负责，代码里写明了这是刻意的边界。
* 原生 TS 界面（字符串模板渲染，无框架），登录后调真实 API。
* **原生层此前没有接界面**：`src-tauri` 的 `start_runtime` / `stop_runtime` /
  `run_local_tool` / `runtime_status` / `default_workspace` 五个命令没有任何前端
  调用点，Rust 运行时与设备网关之间是断的。

## 三、原计划与实况的差异（逐条纠正）

| 计划出处 | 计划写法 | 仓库实况 | 处理 |
| --- | --- | --- | --- |
| §二 技术架构 | Desktop = React + TS + Vite，Zustand / TanStack Query / Monaco / xterm | 桌面端是原生 TS；Web 端才是 React，但**没有任何状态或 UI 库** | 桌面端改为 React，**复用 `web/src`**；Zustand/TanStack Query 在真正需要时再加，Monaco/xterm 随开发者中心一起进 |
| §二 架构图 | "IPX Local Runtime / Backend" 下列 8 个子系统 | 这 8 个能力都在 `services/` | 从桌面端职责里删除 |
| §三 页面结构 | 7 分区 18 视图的侧栏信息架构 | `web/src/App.tsx:46-71` 已全部实现 | 桌面端**不再复制**，直接承载共享工作区 |
| §四 核心工作台 | 左侧导航 + 中央多标签 + 右侧 Inspector + 底部 Status Bar | 外壳布局本来就有（`desktop/src/style.css`），但**中央没有标签页**，且右侧 Inspector 没有实现 | 保留外壳；中央标签页列入 Phase 2（多会话工作区） |
| §四 核心交互 | ⌘K / ⌘N / ⌘⇧P / ⌘J / ⌘B | 旧桌面端实现了 ⌘K 与 ⌘B | ⌘K / ⌘⇧P / ⌘B 已接上；⌘N 与 ⌘J 随多会话与终端一起做 |
| §五 Agent 定义 | `struct AgentDefinition { ... }` | 后端 Agent 有真实契约（`/api/agents`、`PUT /api/agents/{id}/tools/{tool_id}`） | 以服务端契约为准，不另立结构 |
| §六 Developer Center | 文件树 / 编辑器 / Git / Terminal / Browser / Diff | **全部缺失**；runtime 只有两个只读工具 | 最大的真实缺口，见 Phase 3 |
| §七 Knowledge Center | 12 类数据源、增量同步、RAG 溯源 | 连接器已实现 filesystem / s3 / webdav / postgres / github / feishu_wiki 六类；RAG 与引用闭环已具备 | 补齐剩余连接器；知识图谱仍是平表（Phase 4） |
| §八 Automation | 12 类节点、React Flow 画布 | 画布是手写 DOM/SVG，不是 React Flow；节点类型远少于 12 类 | 保留手写画布；节点类型随工作流需求补 |
| §十一 安全中心 | 8 个安全模块 | 审批与审计已具备；**没有策略/权限可视化**；runtime 刻意保持只读 | 策略可视化列入 Phase 4；**不因"要写文件"就放开 runtime 边界**（见第六节） |
| §十二 目录设计 | `apps/` + `crates/` + `packages/`（JS）+ `backend/` + `deploy/` | 现有 `packages/` 是 **Python 库命名空间**（`agent_model` / `document_intelligence` 等）；`services/` 是后端；`deployments/` 已是部署目录 | **不采纳**。照抄会造出第二套 `packages/` 与第二个后端，正是计划自己警告的"重复的 Backend" |

## 四、真实差距矩阵

`✔` = 已具备，`◐` = 部分具备，`✘` = 缺失。

| 能力 | 后端 | Web 端 | 桌面端 | 真实缺口 |
| --- | --- | --- | --- | --- |
| 工作台 / 项目 | ✘ | ◐ | ✔ | **没有 project 数据模型与接口**；工作台只有任务与 Agent，没有"项目" |
| AI 对话 · 多会话 | ✔ `GET /agent/conversations` | ✔ 标签页 + 会话列表 | ✔ | 已在本轮接上 |
| AI 对话 · 流式 | ✔ SSE 路由 | ✔ 实时步骤 | ✔ | 已在本轮接上（进度级，非逐 token） |
| Agent 配置 | ◐ | ◐ 只能建，不能改 | ✔ | 缺编辑、模型配置、Agent 级技能绑定 |
| 多 Agent 协作 | ✔ | ✔ 任务图 + Reviewer | ✔ | 缺可视化图与并行度控制 |
| 知识库 / RAG / 引用 | ✔ | ✔ 引用可点可溯源 | ✔ | 基本齐了 |
| 知识图谱 / 数据血缘 | ◐ 只有 facts / entities 平表 | ◐ | ✔ | 实体关系与血缘未建 |
| 工作流 | ◐ | ◐ 手写画布 | ✔ | 节点类型不足，版本/断点/幂等未接界面 |
| 文件 / 编辑器 / Git / 终端 / Diff | ✘ | ✘ 只有 textarea 读写 | ✘ | **Developer Center 整体缺失** |
| MCP / Skills | ✔ | ✔ | ✔ | 基本齐了 |
| 模型管理 | ◐ 只有用量统计 | ✘ | ✔ | 无模型目录、凭据与默认模型 |
| 审批 / 安全 | ◐ | ◐ 审批 + 审计 | ✔ | 缺策略与权限可视化 |
| 日志 / 监控 | ◐ `/metrics` 是 Prometheus 文本，无日志接口 | ◐ 只有 model-usage | ✔ | 无日志查看器与健康面板 |
| 飞书 / 外部平台 | ✔ | ✔ | ◐ | 桌面端只是配置入口，没有会话映射视图 |
| 本地设备（运行时） | ✔ 设备注册与网关 | ✔ 管理界面 | ✘ **原生命令未接界面** | 已在本轮接上 |

## 五、修正后的阶段划分

每一阶段都以"能验收"为准，不留演示页面或空壳。

### ⚠️ 桌面端有两条并行的实现，需要先定一个

仓库里有**两条开发线同时在改 `desktop/`**：一条把桌面端改成 React 并直接承载
`web/src` 的共享工作区（下面 Phase 0 的做法），另一条把它做成独立的原生 TS 应用
（自己的一套 `api.ts` 与 `views/`）。两条路会互相覆盖，谁后写谁生效。

需要先定下来的其实只有一个问题：**桌面端是"共享工作区的第二个宿主"，还是
"独立的一套界面"？**

- 选共享：桌面端不再有业务视图，`web/src` 改一次两端同时生效，桌面端只保留外壳、
  本机能力与快捷键；代价是桌面端受共享工作区的约束。
- 选独立：桌面端自带视图，Web 端与桌面端可以各自演进；代价是同一套信息架构与交互
  要写两遍（§三 的 18 个视图就是 18 份界面），两边很容易漂移。

下面的阶段划分按"共享"写；若最终选独立，把 Phase 0 的外壳部分拆出来重做即可，
后端与 `web/src` 的部分不受影响。

### Phase 0 — 共享工作区 + 外壳 + 运行时接线（本轮完成）

* 桌面端从原生 TS 改为 React，直接承载 `web/src` 的 18 个视图，不再复制界面。
* `web/src/api.ts` 的 base 改为构建期可注入（`VITE_API_BASE` / `IPX_API_ORIGIN`），
  Web 端默认仍是同源 `/api`。
* 共享工作区新增两个 window 事件（`ipx:navigate` / `ipx:toggle-sidebar`），
  外壳据此跳转页面与折叠侧栏，避免两份路由状态。
* 外壳提供标题栏、命令面板（⌘K / ⌘⇧P）、⌘B 折叠、底部状态栏
  （服务可达性、运行时连接、已授予能力、最近一次工具调用）。
* **把 `src-tauri` 的五个命令真正接到界面上**：配置网关 / 租户 / 设备 / 令牌 /
  工作区，启停运行时，展示握手、重连与工具调用事件；令牌可直接向服务端申请
  （`POST /api/devices/{id}/token`），不必手工粘贴。
* 设备令牌存 sessionStorage（关窗即失效），不写日志；落系统钥匙串留到后面。

### Phase 1 — 多会话与流式对话（本轮完成）

* 后端新增 `POST /api/knowledge-bases/{kb_id}/agent/stream`（SSE），事件序列为
  `run → plan → step_started → step_finished → answer → done`，失败时是 `error`。
  现有阻塞接口 `POST /api/knowledge-bases/{kb_id}/agent` 原样保留。
* `execute_agent_run` 增加可选的 `on_event` 回调，`execute_plan` 增加可选的事件
  出口；两者都是可选参数，**阻塞调用方的行为一个字节都没变**。
* 流式端点自己开连接、自己关连接：客户端中途断开不会让 Agent 写进已关闭的连接。
* 前端：会话列表接上 `GET /agent/conversations`，工作区支持多段对话标签页
  （新建 / 切换 / 关闭 / 重新打开历史会话），每段对话各自记住知识库与执行者。
* 运行中的步骤实时显示（待执行 / 执行中 / 完成 / 失败 / 等待审批 + 耗时）。
* 桌面端 ⌘N 开一段新对话；共享工作区新增 `ipx:new-conversation` 事件。
* 用 `fetch` + `ReadableStream` 消费 SSE，而不是 `EventSource`：`EventSource`
  只能发 GET、也带不了 Authorization 头，而这个端点两者都需要。
* 验证：`tests/test_agent_stream.py` 7 项通过，其中两项专门盯"是不是真的在流"：
  一项起真实 uvicorn 进程断言**客户端在运行结束前就收到了事件**；另一项直接断言
  中间件栈里没有 `BaseHTTPMiddleware`（它会缓冲响应体，且是否缓冲与 Starlette
  版本有关，所以盯栈比盯行为可靠）。
* 途中修掉两个会让流式失效的问题：API 的 `@app.middleware("http")`（Starlette 的
  `BaseHTTPMiddleware`）会把响应体读进内存再转发，已改成纯 ASGI 中间件；nginx 边缘
  默认缓冲代理响应，已为流式端点单独开一个 location。
* **逐 token 答案流式**（同阶段补齐）：模型网关新增 `stream()`，`stream_answer()`
  逐段推送答案；Compose 部署里的知识检索走 MCP 服务器，所以 MCP 路径也一并支持：
  MCP 服务器用**挂在请求 id 上**的进度通知推送（MCP 跑在 `stateless_http=True`
  模式，没有可用的会话通知流），客户端 `call_ipx_tool` 改为异步并从请求自己的事件
  流里读取。真实栈实测一次问答收到 78 条 token 级 delta。
* 没有做**答案的逐 token 之外的模型侧改造**：检索、引用与最终答案的语义与阻塞
  路径完全一致，两条路径不会给出不同的答案。

### Phase 2 — 工作台与"项目"

* `project` 需要新数据模型与接口。**表结构由用户手工创建**，本文只给字段口径，
  不写 DDL。
* 项目要能：绑定本地目录与 Git 仓库、关联 Agent 与会话、聚合任务与交付产物。
* 工作台从"任务 + Agent"升级为"项目 + 任务 + Agent 状态"。
* 同时补上 §四里 Agent 配置的缺口：编辑、模型配置、Agent 级技能绑定。

### Phase 3 — 开发者中心（Developer Center）

这是投入最大、也最需要独立设计评审的一块，**因为它要改 runtime 的能力边界**。

* 文件树、搜索、预览、编辑、加入对话上下文。
* 编辑器（Monaco）与 Diff 审阅（含未跟踪文件与回滚保护）。
* Git：status / branch / commit / diff / stash / worktree / 冲突检测。
* Terminal：Rust PTY + xterm.js，多标签、进程生命周期管理。
* Browser：受控嵌入。

### Phase 4 — 平台化补齐

* 模型管理：模型目录、凭据（系统钥匙串）、默认模型、按 Agent 覆盖。
* 安全中心：把 `policy_core` 的判定结果可视化成策略与权限视图。
* 运行监控：日志查看器 + 健康面板（消费已有的 `/metrics`）。
* 知识图谱与数据血缘：从 facts / entities 平表升级到关系视图。

## 六、明确不做的事

* **不再造第二套业务界面。** 桌面端与 Web 端共用 `web/src`；两边真的开始分叉时，
  再把公共部分抽到独立的包（届时命名为 `packages/ipx-ui` 之类，**不要占用
  现有的 `packages/` Python 命名空间**）。
* **不在桌面端实现后端能力。** Agent Runtime、Workflow、Task Scheduler 等留在
  `services/`。
* **不因为"要写文件"就放开 runtime 的只读边界。** `desktop/runtime/src/tools.rs`
  的注释写得很明确：让服务端反过来改用户磁盘，需要的是另一套授权与审计，
  而不是加一个 `write` 分支。Phase 3 动这个边界之前，要先有独立的授权模型与
  审计落库方案，并单独评审。
* **不在代码里写新增表。** 需要的表由用户手工创建。

## 七、验收口径

每个阶段至少要有：

* 前端：`npm run typecheck` 与 `npm run build` 通过（`web/` 与 `desktop/` 都是）。
* Rust：`desktop/runtime` 与 `desktop/src-tauri` 的 `cargo test` 通过。
* 后端：涉及接口变更的，`pytest` 对应用例通过并写进 `docs/progress.md`。
* 桌面端特有：`npm run tauri dev` 实机跑通一次主流程——这一步必须人来做，
  CI 里没有 webview。
