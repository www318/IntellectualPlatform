# Pegasus 桌面端 Skills、MCP 与工具能力中心实现方案

文档日期：2026-12-03  
状态：实施设计，尚未代表功能交付  
适用范围：当前仓库中的 React 19 + Tauri 2 桌面端、Python API/Agent Runtime、Rust 本地运行时。

本文根据当前工作区源码编写，包括尚未提交的本地改动。**“现有”表示发现实现代码，不表示已完成运行验收；“新增/建议”表示待实现设计。** 本次只编写文档，没有修改业务代码、数据库、权限或启动外部服务。协议部分描述本项目的兼容目标，不宣称覆盖全部 MCP 标准能力；正式选型时还需按目标协议版本核对官方规范与 SDK。

## 目录

1. [目标与边界](#1-目标与边界)
2. [现有代码与真实缺口](#2-现有代码与真实缺口)
3. [整体架构](#3-整体架构)
4. [UI 信息架构与公共交互](#4-ui-信息架构与公共交互)
5. [Skills 实现](#5-skills-实现)
6. [MCP 服务实现](#6-mcp-服务实现)
7. [工具目录与执行实现](#7-工具目录与执行实现)
8. [对话集成与运行事件](#8-对话集成与运行事件)
9. [数据模型与迁移](#9-数据模型与迁移)
10. [接口与 Tauri 命令契约](#10-接口与-tauri-命令契约)
11. [权限、凭据与运行边界](#11-权限凭据与运行边界)
12. [文件级开发拆分](#12-文件级开发拆分)
13. [实施阶段与验收](#13-实施阶段与验收)
14. [测试矩阵与发布](#14-测试矩阵与发布)
15. [完整使用示例](#15-完整使用示例)

## 1. 目标与边界

### 1.1 产品目标

用户能够在桌面端完成：添加能力 → 检查可用性 → 为 Agent/会话选择能力 → 发起任务 → 必要时审批 → 查看结果与原因 → 失败后恢复。

三个对象分别解决不同问题：

| 对象 | 定义 | 示例 | 不承担的职责 |
| --- | --- | --- | --- |
| Skill | 有版本、作用域和依赖的任务指导 | 代码审查、整理文档 | 不直接授予权限，不等同于脚本执行 |
| MCP 服务 | 外部能力来源与连接配置 | 远程仓库服务、本地文件服务 | 服务在线不代表所有工具均获授权 |
| Tool | 带输入契约、执行位置和权限的具体操作 | 读取文件、读取 PR、运行测试 | 工具描述不能替代权限判断 |

### 1.2 分期范围

- 第一版：现有云端 Skills、远程 MCP、统一工具目录、对话能力选择、审批与回放。
- 第二版：桌面本地 MCP 子进程管理、设备工具目录发布、断线恢复。
- 第三版：本地 `SKILL.md` 技能包、工作区级绑定、资源预览与更新。
- 暂不纳入：公共付费市场、自动下载执行未知软件、完整 MCP resources/prompts 产品界面、独立离线大模型执行内核。

关闭服务端时，桌面仍可展示缓存和管理本地配置；不把这一点宣传成完整离线 Agent 能力。

## 2. 现有代码与真实缺口

### 2.1 已有基础

| 领域 | 现有实现与证据 | 可直接复用 |
| --- | --- | --- |
| Skills UI | [SkillsPage.tsx](../../desktop/src/app/pages/SkillsPage.tsx) | 列表、编辑、启停、版本、回滚、预览、导入导出、候选处理 |
| Skills API | [skills.py](../../services/api/routers/skills.py) | `/api/skills` 及详情、版本、预览、导入导出接口 |
| Skill 选择 | [agent_runtime/skills.py](../../services/agent_runtime/skills.py) | 按租户、个人、部门、Agent 等范围过滤；词项匹配排序 |
| 上下文装配 | [context_engine/bundle.py](../../services/context_engine/bundle.py) | `_skill_items` 将匹配技能加入上下文，保留匹配原因 |
| MCP UI | [McpPage.tsx](../../desktop/src/app/pages/McpPage.tsx) | 端点登记、探测、同步、工具目录、Agent 绑定 |
| MCP API | [routers/mcp.py](../../services/api/routers/mcp.py) | servers/endpoints/manifest 管理及 MCP 入口 |
| MCP 调用 | [mcp_client.py](../../services/agent_runtime/mcp_client.py)、[mcp_gateway.py](../../services/agent_runtime/mcp_gateway.py) | 发现、调用、地址校验、凭据引用、健康与审计 |
| 工具和审批 | [routers/agent.py](../../services/api/routers/agent.py) | 工具列表、绑定、执行记录、审批决策 |
| 对话 UI | [ChatPanel.tsx](../../desktop/src/app/pages/workspace/ChatPanel.tsx) | SSE、执行过程、审批卡片、历史对话 |
| 运行事件 | [execution_events.py](../../services/api/execution_events.py) | 持久化事件、序列与回放基础 |
| 本机通道 | [protocol.rs](../../desktop/runtime/src/protocol.rs)、[lib.rs](../../desktop/src-tauri/src/lib.rs) | 设备握手、调用、结果、心跳，Tauri 命令入口 |

### 2.2 必须先处理的差异

1. **Skills 默认全局关闭。** `IPX_SKILLS_ENABLED` 默认是 `false`。UI 必须显示服务端真实开关状态；单个技能启用不能被显示为“本次一定加载”。环境变量开关不是现成的用户切换 API。
2. **当前技能主要是提示词片段。** 默认自动选择上限是 2；运行时正文截断上限为 6000 字符；创建接口允许正文最长 20000 字符。应统一预算策略，显示省略原因，避免保存成功但运行时静默丢失关键内容。
3. **显式技能选择尚需契约。** 当前对话请求携带问题、权限、Agent、模型、会话等信息，没有本文设计的技能版本选择字段。
4. **现有导入是结构化技能列表。** `SkillImportRequest` 是 `skills: list[SkillCreateRequest]`，不能直接视为 ZIP/本地 `SKILL.md` 安装支持。
5. **MCP 管理存在两套入口。** `/mcp/servers` 与 `/mcp/endpoints` 使用不同操作语义和字段。先增加统一适配，不能简单拼接列表造成重复来源或误用同步接口。
6. **远程协议兼容不能仅靠请求头推断。** `mcp_client.py` 的 `_post` 明确拒绝非 JSON 响应，即使下面残留 SSE 解析分支。修复并完成协议测试前，不标记为通用 SSE 支持；其他网关路径需分别验证。
7. **管理权限与使用权限不同。** 当前 MCP endpoints 管理及部分工具/审批列表要求管理员。普通用户选择能力需要专门的有效能力视图，不能靠放宽所有管理接口来实现。
8. **设备协议没有现成的完整 MCP 生命周期契约。** 当前主要是 hello/invoke/result/ping/pong；动态目录、目录修订与取消等要版本化补充。
9. **已有事件基础，不能新造另一套执行账本。** 扩展现有 `run_events`、事件映射和客户端 reducer；不要只发 SSE 不落库。

## 3. 整体架构

```text
React 能力中心                        React 工作区对话
  Skills / MCP / Tools                   选择能力、审批、过程卡片
          │                                       │
          └────────────── API client ──────────────┘
                               │
                    Python API + Capability Resolver
                               │
                  Agent Runtime + 既有审批/事件体系
                     ┌─────────┼────────────┐
                     │         │            │
                  内置工具   远程 MCP      设备网关
                                             │ 出站设备连接
                                  Rust 本地 Runtime
                                     ├─ 本地工具
                                     └─ MCP Manager → 本地子进程

React 本机配置操作 → Tauri invoke → Rust MCP Manager
```

职责划分：

- React：展示、输入校验、选择态、错误与恢复入口；不持有外部进程或绕过后端执行。
- API：身份、租户、可见性、配置、有效权限解析、审计。
- Agent Runtime：技能装配、规划、工具选择、审批、调用与结果处理。
- Rust Runtime：本机连接、受控子进程、资源生命周期、本地凭据引用解析。
- 设备网关：设备身份与路由，不信任客户端自报的额外权限。

配置事实源：云端技能和共享远程服务在服务端；本地启动配置在本机；会话限制与执行快照在服务端；React 缓存只能改善交互，不能决定权限。

## 4. UI 信息架构与公共交互

### 4.1 入口与路由

在扩展中心增加“能力中心”入口。保留现有 `skills`、`mcp` 路由，新增 `tools`；可增加一个轻量概览 `capabilities`，第一版也可直接使用三个页内导航标签。

新增路由必须同步修改 `desktop/src/router.ts`、`app/dispatch.ts`、扩展中心入口与路由覆盖测试。不要仅创建页面文件而未注册。

### 4.2 公共布局

```text
能力中心                       当前 Agent ▾    当前工作区 ▾
[Skills] [MCP 服务] [工具]
搜索…                          来源 ▾   状态 ▾   [+ 新建/添加]
┌───────────────────┬────────────────────────────────────┐
│ 列表               │ 选中条目详情                       │
│ 名称、来源、状态    │ 标题、说明、主要操作                │
│                    │ 概览 / 配置 / 依赖或工具 / 历史      │
└───────────────────┴────────────────────────────────────┘
```

- 复用 `tokens.css`、`style.css`、`enterprise.css` 的现有样式与 token；避免新建平行设计系统。
- 宽窗口使用列表/详情两栏；窄窗口切换整页详情并保留返回后的筛选与滚动位置。断点以现有桌面最小窗口实际验证为准。
- Loading：骨架；空列表：说明和创建入口；403：解释所需角色并保留可用只读信息；网络失败：重试且不清空已有数据。
- 健康状态标记观察时间；缓存标记“上次同步”，不能用绿色“在线”替代未知状态。
- 保存、探测、同步、测试分别显示进行中状态；禁用重复提交；对可重放写请求使用幂等键。
- 表单有未保存修改时，在离开前提示；不把管理员配置写入浏览器持久化缓存。
- 图标按钮具备名称、焦点和键盘操作；状态不能只靠颜色；长描述和 JSON 支持展开。

### 4.3 管理和使用分离

普通用户看到自己的可用技能、可用工具、当前任务审批和自身运行记录。管理员另有创建共享服务、授权 Agent、查看全租户记录等入口。按钮隐藏仅用于体验，后端每个写请求仍执行权限校验。

## 5. Skills 实现

### 5.1 用户流程

1. 新建名称、显示标题、描述、指令正文，选择已有合法作用域。
2. 保存草稿，展示校验和上下文预算提示。
3. 添加工具依赖，区分必需与可选。
4. 预览匹配：输入问题、选择 Agent，展示是否命中、原因、缺失依赖。
5. 发布版本，选择“在对话中使用”。
6. 对话显示技能标签；运行后展示实际加载版本和省略/阻塞原因。

当前 `name` 有英数字等命名校验，中文用户标题建议新增 `display_name`，不要直接把中文示例提交给现有 `name` 字段。

### 5.2 详情页

| 区域 | 内容与动作 |
| --- | --- |
| 标题区 | 名称、版本、来源、作用域、草稿/发布/归档、启用状态 |
| 概览 | 适用场景、示例问题、“在对话中使用” |
| 指令 | Markdown 编辑/预览、正文预算、变更说明 |
| 依赖 | 必需/可选工具、当前 Agent 可用性、缺失原因及跳转 |
| 版本 | 版本列表、内容比较、回滚；回滚保留历史，不覆盖旧版本 |
| 使用记录 | 有权限查看的运行、实际版本、结果；复用运行索引 |

### 5.3 选择规则

新增三种会话选择模式：`auto` 自动匹配、`explicit` 仅显式选择、`off` 本轮不加载。第一版采用互斥模式，避免“显式技能是否还叠加自动匹配”不明确。

解析顺序：

```text
全局开关 → 用户/租户可见性 → 作用域 → 发布与启用状态
 → 解析指定版本或自动排名 → 必需工具检查 → 上下文预算
 → 保存实际采用快照 → 装配上下文
```

- 显式选择不可见/不存在/版本冲突：返回明确错误，不静默替换。
- 显式选择缺少必需工具：默认阻止开始该技能任务，提供调整能力或移除技能的操作。
- 自动匹配缺少必需工具：跳过并记录原因；可选依赖缺少只提示。
- 全局关闭：选择器禁用并解释；不允许通过 `explicit` 绕过。
- 运行开始后冻结版本/内容摘要。后续编辑不改变已开始的任务；权限撤销仍须即时生效。
- 当前上下文引擎和规划/回答路径要共同审查：需要指导工具规划的技能必须在规划前可见，不能只影响最后回答。

### 5.4 本地技能包（第三阶段）

建议项目约定如下，目录名称是本项目新增约定，不宣称其他产品原生兼容：

```text
<用户选择的技能目录>/code-review/
  SKILL.md
  references/checklist.md
  assets/example.json
```

```yaml
---
name: code-review
display_name: 代码审查
description: 检查变更中的正确性与测试缺口
version: 1
---
先读取变更，再查看相关上下文，最后按严重程度输出问题。
```

导入先解析并预览文件清单、大小和正文；检查路径穿越、符号链接逃逸、文件数量和总大小；只读取用户选择的目录。导入不得自动执行脚本或安装依赖。脚本能力留待独立的受控执行设计。

工具依赖使用独立的项目元数据或已定义的扩展字段；未知字段明确提示保留/不支持。保存包摘要与资源摘要，防止同版本内容变化无法追踪。

本地正文如果要传给服务端模型，必须让用户知道发送范围；默认按需发送正文和选中参考材料，不上传整个目录。不能只把本机绝对路径交给服务端，也不能接受客户端伪造的“企业技能”。

## 6. MCP 服务实现

### 6.1 服务模型

UI 必须分别展示三种状态：

| 维度 | 示例 |
| --- | --- |
| 配置状态 | 草稿、已保存、停用 |
| 连接状态 | 未连接、连接中、在线、认证失败、故障、未知 |
| 目录状态 | 未发现、同步中、已同步、过期、同步失败 |

执行位置是独立字段：`server` 或 `desktop`。传输是独立字段：例如目标支持的 HTTP 连接或本地 stdio。不要把“远程”和“HTTP”合并成同一个含糊枚举。

### 6.2 添加服务向导

1. **运行位置**：服务器连接远程服务 / 本机启动服务。
2. **配置**：远程地址、凭据引用；或本地可执行文件、参数数组、工作目录、允许的环境变量引用。
3. **连接测试**：显示握手、认证、协议与工具发现的分步结果。
4. **权限与范围**：显示发现的工具、默认风险策略、允许的 Agent 和作用域。
5. **保存**：区分“仅保存”和“保存并启用”。本机测试会启动进程，按钮必须明确写出这一行为。

服务详情包含概览、工具、配置、脱敏日志；“重新连接”“同步工具”“停用”分别对应不同操作。同步工具成功不会自动给新增工具授权。

### 6.3 远程服务实现

第一版新增 `mcp-service-adapter`，把现有 servers/endpoints 返回值转换为统一展示模型，保留后端来源标记。具体探测/同步必须调用对应路径；同一 `server_id` 去重。统一前先完成来源数据审查，不直接删除旧接口。

复用地址允许列表与凭据引用机制。针对每条真实调用路径测试：初始化、会话头、工具发现、发现分页、JSON 响应、SSE 响应、错误与超时。暂未支持的传输应显示“不支持”，不能把失败误判成服务离线。

工具同步在事务中计算 added/changed/removed：新增默认未绑定；删除保留历史并停止新调用；输入 schema 或远程标识变化需要重新检查绑定与待审批请求。原有运行保留工具修订摘要。

### 6.4 本地 MCP Manager（第二阶段）

建议在 `desktop/runtime/src/mcp/` 实现连接管理，Tauri 只做 UI 桥接，避免桌面和无头运行时各写一套。

管理器职责：

- 使用可执行路径和参数数组启动进程，不把配置字符串拼成 shell 命令。
- stdout 用于协议，stderr 用于限量、脱敏诊断日志；检测协议污染。
- 握手完成后发现工具，产生目录修订；仅启动进程不视为已连接。
- 保存 request ID 与等待者映射，隔离并发请求，限制每服务并发和响应大小。
- 管理启动、调用、空闲与停止超时；停止时终止进程树并回收管道。
- 异常退出时有上限地退避重连；用户停用不自动重启。
- 重连后重新发现并比较目录，不能自动重放可能有副作用的调用。
- 日志采用固定容量环形缓冲，避免长期输出耗尽内存。

状态机：

```text
stopped → starting → initializing → ready
                       │             │
                       └→ error ←────┘
ready → stopping → stopped
error → backoff → starting（仅在启用且策略允许时）
```

### 6.5 设备目录发布与路由

新增设备目录上报契约，包含 device ID、local service ID、目录 revision、工具远程名、输入 schema 和内容摘要。服务端依据已认证设备身份校验租户和授权，再登记工具；不能接受客户端自报 tenant 覆盖认证身份。

本地工具路由由服务端保存 `(device_id, local_service_id, remote_name, revision)`。模型只能选择已登记的工具 ID，不能自行传一个任意命令作为服务配置。

调用流程：服务端授权和审批 → 设备调用 → Runtime 再校验本地启用状态/目录修订/工作区范围 → MCP 工具调用 → 结果回传 → 既有运行事件落库。

协议扩展需同步 Python 网关与 Rust，并协商能力位。旧客户端未声明本地 MCP 支持时只保留原有能力。设备离线后停止新派发；中途断线的写调用标记“结果未知”，不自动重复执行。

## 7. 工具目录与执行实现

### 7.1 统一目录

新增 `ToolsPage.tsx`，整合内置、远程 MCP、本地设备和本地 MCP 工具。`/api/tools` 与 `/api/agent/tools` 不能盲目相加：前者是租户登记，后者包含运行时内置目录，需要后端按稳定标识关联去重。

列表字段：显示名称、来源、执行位置、风险、当前有效状态、所属 Agent、最近调用。筛选：名称、来源、位置、风险、状态。列表项展开输入参数和结果示例；不默认倾倒完整 JSON。

### 7.2 有效能力解析器

新增后端 `CapabilityResolver` 服务，并被工具目录、对话、手动测试和实际执行复用。

```text
可用工具 = 可见目录 ∩ 工具启用 ∩ Agent 绑定 ∩ 用户/租户策略
           ∩ 服务/设备状态 ∩ 工作区授权 ∩ 会话限制
```

服务端返回 `available`、`requires_approval`、`unavailable` 和机器可读原因，例如 `device_offline`、`not_bound`、`scope_denied`、`schema_changed`、`credential_missing`。

请求开始时解析快照用于解释；真正调用前重新校验，避免授权撤销后的时间窗口。会话的工具选择只能缩小权限，不能扩大管理员策略或设备授权。

### 7.3 详情与测试

详情标签：说明 / 参数 / 授权 / 调用记录。参数表单从支持的 JSON Schema 子集生成；遇到复杂 `oneOf` 等结构，使用 JSON 编辑器并交给后端完整校验，不生成错误表单。

测试流程：输入参数 → 校验 → 展示目标与影响 → 创建测试 Run → 审批（需要时）→ 执行 → 查看结构化结果和耗时。

测试入口复用正式 dispatcher 和审批。不要创建 `invoke_unchecked` 一类旁路。对写操作显示实际目标和操作内容；重复点击使用幂等键，同一请求只创建一次执行记录。

### 7.4 错误与恢复

| 场景 | UI | 执行策略 |
| --- | --- | --- |
| 参数不符合 schema | 定位字段错误 | 不派发 |
| 认证失效 | 重新配置入口 | 停止调用，不能把原始 token 写入错误 |
| 设备离线 | 显示设备与最后在线时间 | 不回退到另一台设备 |
| 只读调用临时失败 | 显示重试动作 | 仅策略允许时有限重试 |
| 写调用超时/断线 | 结果未知、查看记录/对账 | 不自动重放 |
| 用户取消 | 取消中/已取消/无法确认 | 中止请求不等同于外部动作已撤销 |
| schema 已变化 | 配置需刷新 | 重新校验参数和审批 |

## 8. 对话集成与运行事件

### 8.1 输入区域

保留当前权限、Agent、知识库、模型控件，新增“能力”按钮。弹层显示技能选择、当前可用工具数、不可用原因，以及“打开能力中心”。选择 Skill 后显示可删除标签。

切换 Agent、工作区或设备时刷新有效能力，标记失效选择，不静默换成另一个工具。打开管理页再返回时保留草稿、对话和文件上下文。

### 8.2 新增请求字段（设计）

以下对象合并进现有两条 Agent stream 请求模型；字段默认值保证旧客户端行为不变。

```json
{
  "skill_selection": {
    "mode": "explicit",
    "items": [{"id": "skill-id", "version": 3}]
  },
  "capability_context": {
    "workspace_id": "workspace-id",
    "device_id": "device-id",
    "allowed_tool_ids": ["tool-id"]
  }
}
```

`workspace_id` 必须是经过注册和授权的标识，不能把未验证绝对路径当服务端授权。`allowed_tool_ids` 省略表示不额外限制，空数组表示本轮禁止工具，二者必须明确区分。所有 ID 都按当前认证身份校验。

### 8.3 执行事件

复用 `run_events` 与已有 `tool_call_started/finished` 等映射；以下为新增逻辑事件建议名，落地时同步 schema、映射、持久化允许列表与前端解析：

| 事件 | 用途 | 关键字段 |
| --- | --- | --- |
| `skill_selection_resolved` | 解释技能选择 | requested/selected/skipped、version、digest、reason |
| `capabilities_resolved` | 解释本轮能力 | snapshot ID、可用/受限数量、policy revision |
| 既有工具开始事件 | 展示调用 | tool ID、source、location、execution ID |
| 既有审批状态 | 展示等待 | approval ID、工具修订、脱敏参数摘要 |
| 既有工具结束事件 | 展示结果 | status、elapsed、结果引用、错误分类 |

事件先持久化再广播。前端按 `(run_id, sequence)` 去重与恢复；断线重连从最后序列续读。事件中不存凭据和不必要的完整技能资源。正文流式 delta 与可回放执行事实分开处理。

工具调用卡片显示来源、位置、状态、耗时；参数和结果默认折叠。技能卡片区分“用户选择”“自动匹配”“实际加载”，显示版本和预算省略信息。

## 9. 数据模型与迁移

以下是逻辑设计，字段名与 SQL 应在实现时对照现有 schema 完成增量迁移。

| 实体 | 处理方式 | 新增/补充信息 |
| --- | --- | --- |
| `skill_definitions` | 扩展已有 | display_name、source_kind；作用域遵循已有枚举 |
| 技能版本 | 复用已有版本体系 | 内容摘要、依赖快照；旧版本不覆写 |
| `skill_tool_dependencies` | 建议新增 | tenant、skill/version、tool ID、required、schema constraint |
| 工作区能力绑定 | 建议新增或复用工作区实体关系 | workspace、skill/tool、owner、enabled |
| `mcp_servers` | 扩展已有 | 执行位置、传输、配置修订；本地记录不保存本机密钥 |
| `tool_definitions` | 扩展已有 | 来源类别、device/local service 映射、schema digest、目录 revision |
| `agent_tool_bindings` | 复用 | enabled、requires_approval、修订/并发控制 |
| Run 能力快照 | 优先复用 Run 元数据，必要时新关联表 | 实际技能版本、工具修订、策略 revision、选择原因 |
| 本地 MCP 配置 | 本地受控存储 | executable、args、cwd、env refs、enabled、revision |

示例共享类型（建议加入 UI contract 的独立能力模块）：

```ts
type Availability = "available" | "requires_approval" | "unavailable";
type ExecutionLocation = "server" | "desktop";

interface EffectiveTool {
  id: string;
  name: string;
  sourceKind: "builtin" | "mcp" | "device";
  executionLocation: ExecutionLocation;
  availability: Availability;
  reasons: Array<{ code: string; message: string }>;
  schemaDigest: string;
  revision: number;
}

interface SkillSelection {
  mode: "auto" | "explicit" | "off";
  items: Array<{ id: string; version: number }>;
}
```

不要把示例 camelCase 类型直接当现有 snake_case API 返回值；在统一适配层转换。

迁移要求：

1. 按仓库现有 PostgreSQL/Flyway 机制新增下一个未占用版本；检查部署目录与 Java 镜像迁移目录的一致性，不能占用当前工作区已出现的 V090。
2. 新字段先 nullable/有兼容默认值；回填不猜测历史设备来源和技能版本。
3. 每个共享实体有 tenant 隔离和查询约束；设备 ID、工具 ID 与 tenant 的关系需外键或显式校验。
4. 加 `(tenant_id, source, identity)` 唯一约束，避免目录重复登记。
5. 更新有 revision/ETag 机制；冲突返回 409，UI 提供重新加载和比较。
6. 数据迁移先部署兼容后端，再发布客户端；回退应用时保留新字段，不立即做破坏性删列。

## 10. 接口与 Tauri 命令契约

### 10.1 已有 API（直接复用或扩展）

路径均带 `/api` 前缀；桌面 `client` 已配置前缀，调用时不要重复拼接。

| 方法与路径 | 用途 |
| --- | --- |
| `GET/POST /api/skills` | 列表、新建 |
| `GET/PATCH/DELETE /api/skills/{id}` | 详情、修改、删除 |
| `GET /api/skills/{id}/versions` | 版本列表 |
| `POST /api/skills/{id}/rollback` | 回滚 |
| `POST /api/skills/preview` | 匹配预览 |
| `POST /api/skills/import`、`GET /api/skills/export` | 结构化导入导出 |
| `GET/POST /api/mcp/servers` | 服务登记与列表 |
| `POST /api/mcp/servers/{id}/sync` | 同步服务工具 |
| `GET/POST /api/mcp/endpoints` | 网关端点列表与登记 |
| `POST /api/mcp/endpoints/{id}/probe`、`.../sync` | 探测与同步 |
| `POST /api/mcp/manifests` | 声明式安装配置 |
| `GET /api/tools` | 租户登记工具 |
| `GET /api/agent/tools` | 内置运行时工具说明 |
| `GET /api/agents/{id}/tools` | Agent 绑定 |
| `PUT /api/agents/{id}/tools/{tool_id}` | 更新绑定 |
| `GET /api/tool-executions` | 执行记录；注意现有管理权限 |
| `POST /api/tool-approvals/{id}/decision` | 审批决策 |

### 10.2 建议新增 API

| 方法与路径（待实现） | 权限与行为 |
| --- | --- |
| `POST /api/capabilities/resolve` | 认证用户；校验 Agent、工作区、设备归属；返回有效能力与 revision |
| `GET /api/tools/{id}` | 仅返回当前用户有权查看的工具详情 |
| `POST /api/tools/{id}/test-runs` | 校验与正式执行同源；幂等请求；返回 Run/审批引用 |
| `GET /api/mcp/services` | 统一可见服务视图；区分只读使用者与管理者字段 |
| `POST /api/devices/{id}/tool-catalog` | 经设备身份授权的目录发布；版本/大小/数量校验 |
| `PUT /api/skills/{id}/dependencies` | 与技能修订绑定的依赖更新；权限及并发检查 |

开始实现前检查路由是否已有等价功能，优先扩展而非制造重复 API。详情 `/tools/{id}` 注册应避免拦截已有静态 `/tools/contracts/validate` 等路由。

统一错误结构建议：

```json
{
  "error": {
    "code": "CAPABILITY_UNAVAILABLE",
    "message": "所选设备当前离线",
    "retryable": true,
    "request_id": "request-id",
    "details": {"reason": "device_offline"}
  }
}
```

401 会话失效；403 无权；404 不存在或不可见；409 修订/状态冲突；422 参数或技能选择无效；503 依赖暂不可用。返回内容禁止暴露其他租户实体和凭据。

### 10.3 建议新增 Tauri 命令

| 命令（待实现） | 输入/输出职责 |
| --- | --- |
| `mcp_local_list` | 返回脱敏本地服务状态 |
| `mcp_local_save` | 保存校验后的启动配置和 revision，不自动启动 |
| `mcp_local_start` / `mcp_local_stop` | 明确启动/停止，返回 operation ID |
| `mcp_local_probe` | 握手和工具发现测试；说明是否会启动 |
| `mcp_local_logs` | 按 cursor 返回有上限的脱敏日志 |
| `skill_package_inspect` | 读取已选择目录，返回清单和校验错误 |
| `skill_package_import` | 按检查摘要安装/登记，不执行脚本 |

事件建议为 `mcp:status`、`mcp:catalog`，携带 service ID 和 revision。React 在 effect 清理时解除监听；组件卸载不等于停止用户明确启动的共享服务。应用退出时按明确的运行模式清理进程，不留下意外孤儿进程。

## 11. 权限、凭据与运行边界

### 11.1 最小权限规则

- Agent 自动执行模式仍受租户策略、工具绑定、工作区授权和设备授权约束。
- Skill 正文、MCP 描述和工具结果是外部内容，不能覆盖系统策略、批准自己的调用或任意扩大可见数据。
- 远程服务报告的只读/风险提示仅作为元数据；最终风险由本地/租户策略决定。
- 审批绑定工具 ID、revision、参数摘要和目标；参数或目标变化必须重新审批。
- 停用/撤销立即影响后续调用；已执行外部动作不会因为 UI 取消而自动回滚。

### 11.2 凭据

服务端保留 secret/env 引用；桌面正式环境使用系统凭据存储支持的后端。开发/平台降级行为要显式显示；不能因为当前会话 token 有 localStorage 回退，就把所有 MCP 长期凭据也默认放入 localStorage。

表单保存后返回 `credential_configured` 等布尔状态，不能回显原始 secret。日志、URL、事件、异常、导出配置均需脱敏。子进程只接收配置允许的环境变量，避免继承完整服务进程环境。

### 11.3 工作区与进程

路径校验在 Rust 服务端执行，检查 canonical path 和符号链接逃逸。工作目录不等于沙箱：stdio MCP 子进程以当前用户权限运行，若需要真正隔离必须另加操作系统级机制并单独验收。不能在 UI 上宣称所有本地 MCP 只能访问项目目录。

远程 MCP 地址规则在每次连接/重连时执行，处理允许列表、解析结果和重定向；云端 `localhost` 指的是服务器自身，不是用户电脑。用户本机服务应经本机 Runtime 接入。

## 12. 文件级开发拆分

下面的新文件名是建议，实施前以最新目录和团队约定为准。

| 位置 | 工作内容 |
| --- | --- |
| `desktop/src/app/pages/SkillsPage.tsx` | 保留现有管理流程，增加依赖、真实可用性与“在对话使用” |
| `desktop/src/app/pages/McpPage.tsx` | 聚焦服务连接与状态，抽离工具管理 |
| 新 `desktop/src/app/pages/ToolsPage.tsx` | 统一目录、详情、受控测试 |
| 新 `desktop/src/app/components/capabilities/` | 状态徽标、选择器、来源标签、配置表单 |
| 新 `desktop/src/app/hooks/useCapabilities.ts` | 查询、刷新、取消过期请求、选择失效处理 |
| 新 `desktop/src/app/capabilities-api.ts` | API 适配与类型转换，复用现有 `client` |
| `desktop/src/app/pages/workspace/ChatPanel.tsx` | 能力弹层、请求字段、审批与运行展示 |
| `workspace/chat-stream.ts`、`workspace/process.ts` | 事件解析、去重、恢复与状态归并 |
| `desktop/src/router.ts`、`app/dispatch.ts`、`MorePage.tsx` | 注册工具路由与入口 |
| `packages/ui-contract/src/` | 公共请求、响应、选择与错误契约 |
| 新 `services/agent_runtime/capabilities.py` | 有效能力解析，复用既有授权规则 |
| `services/agent_runtime/skills.py`、`services/context_engine/bundle.py` | 显式/自动/关闭选择、版本、依赖、预算 |
| `services/api/routers/skills.py`、`mcp.py`、`agent.py` | 扩展接口并复用执行路径 |
| `services/api/execution_events.py` 与契约 schema | 新事件持久化和回放映射 |
| 新 `desktop/runtime/src/mcp/` | 本地 MCP 管理、连接、目录与调用 |
| 新 `desktop/src-tauri/src/mcp.rs`、`lib.rs` | UI 桥接命令与注册 |
| `desktop/runtime/src/protocol.rs` 与 Python gateway | 版本化目录上报、调用与取消能力 |
| 现有数据库迁移目录 | 增量 schema、索引、隔离与回填 |

减少组件重复：当前 Skills/MCP 页面各自定义部分 AdminHead/Stats/Tabs。抽公共组件可以随功能修改进行，但先保证样式与行为一致，不把全站重构作为前置条件。

## 13. 实施阶段与验收

### P0：收敛契约与能力事实

工作：盘点已有授权函数、工具身份、servers/endpoints 关联；确定统一状态模型；补协议兼容测试；定义普通用户可用视图；解决技能预算差异。

交付：接口草案、数据迁移草案、可用性解析测试、已支持传输列表。

退出标准：同一工具在管理页、选择器和执行前的权限结论一致；明确全局技能开关和协议限制。

### P1：能力中心与现有服务闭环

工作：重组 Skills/MCP 页，新增 ToolsPage，显示真实状态；保留现有配置 API；接入工具详情与记录。

交付：可用的能力管理界面。

退出标准：普通用户不被管理接口 403 卡住；管理员可以登记远程服务、发现工具并绑定 Agent；缺失凭据、未绑定、离线状态都能解释。

### P2：会话选择、执行与回放

工作：Skill 显式选择、能力解析、运行快照、工具测试 Run、事件卡片、审批与断线恢复。

交付：从选择到执行的完整链路。

退出标准：显式 Skill 版本可在运行详情查到；工具测试和对话执行共享审批；刷新后恢复同一条执行记录；中途撤权阻止下一次调用。

### P3：本地 MCP

工作：Rust Manager、Tauri 命令、设备目录上报、服务端路由、故障恢复。

交付：能启动和管理本机 MCP，并通过授权设备通道提供工具。

退出标准：启动/停止无孤儿进程；重连不重复写调用；设备隔离正确；旧客户端继续可用。

### P4：本地技能包与体验完善

工作：目录检查/导入、资源预览、包摘要、工作区绑定、更新冲突与使用记录。

交付：用户可管理自己的项目技能。

退出标准：导入不执行代码；越界资源被拒绝；实际发给模型的内容可解释；同版本内容变化可检测。

实施顺序优先 P0 → P1 → P2，再进入 P3/P4。无需等待本地 MCP 才让现有远程工具和技能可用。具体人天依赖协议兼容结果、现有授权复用程度和目标操作系统，不在未验证前给出固定承诺。

## 14. 测试矩阵与发布

| 层级 | 必测场景 | 验收证据 |
| --- | --- | --- |
| 技能解析单元 | 开关、作用域、显式版本、依赖缺失、预算、同名不同租户 | 返回结果和原因稳定，无越权 |
| API 权限 | 普通用户/管理员、跨租户 ID、Agent 无权、设备撤销 | 403/404 正确，无敏感字段泄漏 |
| 目录同步 | 新增、删除、schema 更新、重复同步 | 不重复登记，新增工具不自动授权 |
| MCP 契约 | 初始化、分页、JSON/SSE 支持边界、错误、超时 | 与声明的传输兼容矩阵一致 |
| Rust 生命周期 | 启动失败、协议污染、退出、并发、停止、超限 | 无孤儿进程、无泄漏、请求正确归属 |
| 执行与审批 | 参数变更、过期审批、拒绝、撤权、重复点击 | 正式/测试同样受控，副作用不重复 |
| 断线与取消 | SSE 重连、设备断线、写调用超时 | 无重复卡片，未知结果不冒充失败或成功 |
| UI 交互 | 选择保留、切换 Agent、403、空态、键盘、窄窗口 | 页面可操作，状态和原因一致 |
| 本地技能包 | 路径穿越、符号链接、超大包、摘要变化 | 明确拒绝或要求重新确认内容范围 |
| 回归 | 路由覆盖、已有工作区、旧聊天请求、旧设备 | 旧行为保持可用 |

建议验证命令（实现后执行，不代表本次已执行）：

```bash
# 在 desktop/ 下
npm run typecheck
npm run test
npm run build

# 在 desktop/runtime/ 下
cargo test

# 在仓库根目录，新增测试后按实际文件名执行
python -m pytest tests/test_capabilities_api.py tests/test_skill_selection.py
```

端到端测试使用自建测试 MCP fixture 和临时目录，不依赖真实第三方生产账号。至少包含一次完整路径：登记测试服务 → 同步 → 绑定 → 选择技能 → 审批 → 运行 → 刷新回放。

新增运行时能力用特性开关渐进发布。观察连接失败率、发现耗时、工具失败/未知结果、审批等待和重连次数；指标不能含参数正文或 token。回滚先关闭新增入口/能力，保留历史数据和旧协议路径。紧急停用必须阻止后续派发，而不只是隐藏按钮。

## 15. 完整使用示例

### 示例 A：远程 MCP + 代码审查 Skill

1. 管理员登记测试仓库 MCP，配置服务端凭据引用。
2. 探测成功，发现读取 PR 工具；界面显示“未授权给 Agent”。
3. 管理员绑定给代码 Agent；用户的工具目录显示“可用”。
4. 创建 `code-review` Skill，填写审查指令和读取 PR 必需依赖，发布 v1。
5. 用户在对话选中该 Skill，输入 PR 地址。
6. 后端校验可见性和依赖，冻结 v1 摘要，记录实际加载事件。
7. Agent 调用读取 PR 工具；UI 展示来源、位置、状态与结果摘要。
8. 输出审查结果；刷新后还能看到 Skill v1 与同一工具执行记录。

### 示例 B：本机 MCP 连接失败

1. 用户添加本机服务，选择可执行文件及参数。
2. 点击“启动并测试”，进程启动但初始化超时。
3. UI 显示“初始化失败”，保留配置，日志只显示脱敏错误。
4. 工具目录不显示可用工具；依赖此服务的 Skill 显示缺少能力。
5. 用户修正参数后重新测试；成功发现目录后才能授权和执行。

### 示例 C：运行中设备断线

1. 本机写工具已通过审批并开始执行。
2. 设备通道断开，服务端无法确认结果。
3. UI 标记“结果未知”，提供查看记录/对账，而不是直接自动重试。
4. 重连后依据 execution/request ID 查询结果；确认已完成则补记完成事件。
5. 无法确认时继续保持未知；用户决定下一步前展示可能已发生的外部影响。

最终交付判断：用户能清楚回答“用了哪个技能版本、调用了哪个工具、在哪执行、为什么允许或阻止、结果是否确定、失败后怎样恢复”。只有这些问题都能从真实数据得到答案，才算能力中心完成。
