# Pegasus AI 对话上下文：详细实现设计

日期：2026-12-03  
状态：实施方案，未代表功能已经交付  
关联：[Skills、MCP 与工具能力中心实现方案](skills-mcp-tools-implementation.md)

本文基于当前工作区的 React 桌面端、Python API 和上下文引擎源码编写。文中“现有”指已发现实现代码，“建议/新增”指待开发契约；本次未启动应用做端到端验收。示例 ID、预算和接口是设计示例，不是生产配置。本文描述模型输入的来源与使用清单，不涉及展示模型内部思考过程。

## 目录

1. [产品目标与语义](#1-产品目标与语义)
2. [当前实现与优先缺陷](#2-当前实现与优先缺陷)
3. [目标架构与处理链路](#3-目标架构与处理链路)
4. [上下文面板与交互](#4-上下文面板与交互)
5. [上下文对象与前端状态](#5-上下文对象与前端状态)
6. [结构化请求与接口](#6-结构化请求与接口)
7. [文件、选区、Diff 和终端](#7-文件选区diff-和终端)
8. [服务端上下文装配](#8-服务端上下文装配)
9. [预算与截断算法](#9-预算与截断算法)
10. [历史对话、摘要与记忆](#10-历史对话摘要与记忆)
11. [运行快照、事件与回放](#11-运行快照事件与回放)
12. [权限、存储与敏感内容](#12-权限存储与敏感内容)
13. [文件级开发任务与实施阶段](#13-文件级开发任务与实施阶段)
14. [测试与验收矩阵](#14-测试与验收矩阵)
15. [端到端示例与完成标准](#15-端到端示例与完成标准)

## 1. 产品目标与语义

上下文功能需要回答四个问题：用户准备提供什么；程序自动补充什么；本次模型调用实际纳入什么；未纳入或被截断的原因是什么。

### 1.1 三种信息不能混淆

| 信息层 | 含义 | 例子 |
| --- | --- | --- |
| 工作区状态 | UI 当前知道的信息 | 当前文件名、分支、未保存状态 |
| 待发送材料 | 用户选择提供给本轮任务的材料 | 文件正文、选中代码、Git Diff |
| 实际模型输入 | 经权限和预算筛选，最终装配给某一次模型调用的内容 | 文件片段、技能 v3、最近历史、工具结果 |

打开文件不等于发送正文；选择知识库不等于发送全部文档；目录出现在 UI 不等于模型能读取该目录；工具可用不等于其输出已经存在于上下文。

“实际使用”在本文表示已被装入已发出的模型请求，不表示模型一定关注、理解或依据了其中每一条内容。提供商拒收或网络结果未知时，分别显示状态，不能宣称推理已完成。

### 1.2 第一版目标

- 明确显示已附带资料和自动上下文的不同来源。
- 将问题与附件分开传输，修复长度契约冲突。
- 发送前可以查看、移除和刷新附件。
- 展示现有后端上下文账单，标明统计范围与估算性质。
- 每次调用可以追溯输入来源、内容版本、预算与省略原因。
- 切换 Agent、模型、知识库或工作区后使过期预览失效。

### 1.3 后续扩展

加入多文件检索、引用图、对话历史摘要、本地技能资源、较大文件的按需读取。首版文本附件之外的 PDF、图片、音视频需要独立解析与多模态契约，不能只修改文件扩展名白名单就宣称支持。

## 2. 当前实现与优先缺陷

### 2.1 源码地图

| 文件 | 现有职责 |
| --- | --- |
| [ChatPanel.tsx](../../desktop/src/app/pages/workspace/ChatPanel.tsx) | 上下文标签、附件读取、当前文件附带、问题拼接、发送与历史 |
| [WorkspacePage.tsx](../../desktop/src/app/pages/WorkspacePage.tsx) | 向对话面板提供工作区、活动文件、分支、变更与编辑状态 |
| [chat-stream.ts](../../desktop/src/app/pages/workspace/chat-stream.ts) | `ChatFileContext`、`ChatTurn`、事件归并 |
| [process.ts](../../desktop/src/app/pages/workspace/process.ts) | 执行过程展示与事件处理 |
| [models.py](../../services/api/routers/models.py) | `QueryRequest`、`AgentRunRequest` 等请求校验 |
| [agent_stream.py](../../services/api/routers/agent_stream.py) | 普通/知识库 Agent stream 接口 |
| [agent.py](../../services/api/routers/agent.py) | 历史加载、上下文构建、规划及回答调用 |
| [bundle.py](../../services/context_engine/bundle.py) | `ContextItem`、`ContextBundle`、分区预算和 `bill()` |
| [execution_events.py](../../services/api/execution_events.py) | `context.bill` 的持久化映射与执行事件 |

### 2.2 已有行为

1. 上下文标签显示项目、目录、分支、变更数、当前文件和保存状态；变更项可以跳转查看 Diff。
2. 上传文本文件单个限制 2 MiB，累计附件正文使用 10000 字符上限；检测空字节等简单二进制特征。
3. `composeQuestion()` 把附件用 `<file path="...">` 包装并追加到 `question`。
4. 当前文件正文按 `min(10000, max(0, 1800 - question.length))` 截取后追加。
5. 两条 stream 接口均使用 `QueryRequest`，其 `question` 最长 2000 字符。
6. 已发现的历史加载路径读取最近 12 条记录，再筛选 user/assistant，并对每条正文截取前 3000 字符；这是消息数限制，不是 12 轮完整对话，也不是语义摘要。
7. 后端 bundle 的分区包括企业规范、历史经验、偏好/记忆、项目事实、Skills 和外部指南；初始装配在规划阶段之前进行。
8. bundle 的 `bill()` 返回分区数量、估算 tokens、预算、截断和命中原因；服务端发出 `context.bill`，持久化映射为 `execution.context.bill`。
9. 当前 `ChatTurn` 和 `applyEvent` 没有完整的上下文账单状态/展示接线。

### 2.3 优先修复列表

| 优先级 | 问题 | 处理 |
| --- | --- | --- |
| P0 | 10000 字符附件拼入最长 2000 字符的问题字段 | 新增结构化附件字段；不要仅无限提高 question 上限 |
| P0 | 当前文件与上传附件分别预算，追加后可能超出预期总量 | 使用同一待发送上下文清单与统一预算 |
| P0 | 问题较长时当前文件可能被静默省略 | 显示阻塞/省略原因，改为独立预算 |
| P1 | 工作区状态与已发送资料混淆 | 面板明确区分本轮准备、工作区信息和实际输入 |
| P1 | 字符数通过字节格式化函数展示 | 字节、字符、tokens 分开记录和标注 |
| P1 | 上传文件按文件名去重 | 使用附件 UUID 与来源/内容摘要，不误伤不同目录同名文件 |
| P1 | bundle 账单被误认为全模型输入用量 | 声明 coverage，增加整体模型请求计量 |
| P1 | 初始 `build_context` 调用没有传递所选模型参数 | 传入解析后的实际模型；自动路由后重算最终预算 |
| P1 | 面板固定“Agent 设备通道只读”文案可能过时 | 接入实际权限结果，不能靠静态文字声明授权 |

`<file>` 标签或结构化 JSON 都只是数据封装，不是提示注入防护。隔离资料与指令、权限和来源校验仍需在服务端执行。

## 3. 目标架构与处理链路

```text
编辑器 / 文件选择 / Git / 终端选区
                  │
          useChatContext（草稿材料）
                  │
      本轮准备面板 / 内容预览 / 前端估算
                  │ 结构化 question + context
              API 参数与身份校验
                  │
          ContextResolver：来源、ACL、版本
                  │
        ContextAssembler：历史、规范、技能等
                  │
       BudgetAllocator：模型窗口、工具 schema、输出预留
                  │
       ContextSnapshot：本次调用快照与说明
                  │
             模型调用 → 工具执行
                  │          │
                  └── 下一次调用重新装配 ← 工具结果
                  │
         运行事件 / 回放 API → 实际使用面板
```

职责边界：

- React 管理用户选择和本机可见材料，不计算最终权限结论。
- Tauri/Rust 负责受授权的本机文件读取；后端不能凭客户端路径访问服务器文件。
- 后端负责共享来源 ACL、模型选择、最终预算与运行事实。
- 模型适配层在请求发出前核对实际序列化 messages、工具定义与附加参数的输入规模。
- 已有 bundle 继续承担自动来源装配，新增整体验证层包裹它；避免复制另一套记忆/技能加载逻辑。

## 4. 上下文面板与交互

### 4.1 本轮准备

```text
上下文                         [本轮准备] [实际使用]

工作区                         展开 ▾
项目 / 分支 / 当前文件 / 未保存状态

本轮附带                       [+ 添加]
✓ ChatPanel.tsx:120–180         编辑器未保存版本   [预览] [移除]
✓ 当前 Git Diff                已选 3 个文件      [预览] [移除]
✓ 需求说明.md                  上传文件          [预览] [移除]

自动补充
对话历史                       自动管理
项目规范                       服务端解析
知识库                         产品文档
技能                           代码审查 v3

预计材料用量：约 2600 tokens
最终输入将在实际模型与工具确定后计算
```

“添加”菜单提供当前文件、编辑器选区、选择文本文件、Git Diff、终端选中输出。没有对应能力时禁用并说明，例如没有打开工作区、当前文件为二进制、没有选区。

自动上下文中普通用户可控制的是产品允许的来源，如是否使用可选记忆或指定技能；强制策略不提供关闭按钮。没有后端开关的项目不能伪装成可切换选项。

### 4.2 实际使用

```text
运行：检查代码变更               调用：[第 2 次 · 工具结果分析 ▾]
状态：请求已发出
输入估算：7200 tokens            提供商输入用量：返回后显示

✓ 用户问题                      完整
✓ 代码选区                      第 120–180 行 · hash…
✓ 项目规范                      2 条
✓ 代码审查技能                  v3
✓ 工具结果                      read_file #execution-id
△ Git Diff                      省略了 2 个片段 [原因]
— 一条历史消息                  超出预算
```

运行还未形成快照时显示“等待模型调用”，不能提前把草稿清单标记为实际使用。失败调用可显示“已装配但未发送”；网络状态不明则显示“发送结果未知”。

### 4.3 交互规则

| 场景 | 行为 |
| --- | --- |
| 文件发生变化 | 标记过期，提供更新；不改写已经发送的快照 |
| 切换模型 | 作废预算预览，重新估算；发送时仍由后端最终校验 |
| 切换 Agent/工作区 | 清理不再合法的来源选择，提示需重新选择 |
| 发送失败 | 保留草稿和附件，避免用户重新添加 |
| 重复点击发送 | 使用同一 request ID 防止重复创建任务 |
| 打开历史消息 | 显示该历史运行快照，不拿当前文件冒充历史正文 |
| 编辑重发 | 创建新 revision/消息分支；保留原记录，明确沿用哪些附件 |
| 重新生成 | 默认使用原附件快照，重新校验权限；更新到最新内容需用户选择 |
| 移除附件 | 只影响未发送草稿；删除历史数据是另一项操作 |

### 4.4 视觉和可访问性

复用当前面板、标签、列表和 CSS token。列表可键盘导航；状态有文字与图标，不单靠颜色。大文件预览按行/片段加载，不把全部内容塞入 DOM。窄面板保留文件名、状态和主要动作，元信息在详情展开；横向长路径可省略但保留完整可访问名称。

## 5. 上下文对象与前端状态

### 5.1 建议类型

```ts
type ContextKind =
  | "file" | "selection" | "git_diff" | "terminal"
  | "history" | "summary" | "convention" | "memory"
  | "skill" | "retrieval" | "tool_result";

interface ContextAttachment {
  id: string;
  kind: "file" | "selection" | "git_diff" | "terminal";
  label: string;
  relativePath?: string;
  content: string;
  contentHash: string;
  lineRange?: { start: number; end: number };
  origin: "editor_buffer" | "disk" | "git" | "terminal";
  capturedAt: string;
  sourceRevision?: string;
  bytes: number;
  chars: number;
  truncated: boolean;
  stale: boolean;
}

interface ChatContextDraft {
  revision: number;
  attachments: ContextAttachment[];
  workspaceId?: string;
  deviceId?: string;
  previewStatus: "idle" | "loading" | "ready" | "stale" | "error";
}

interface ContextItemReceipt {
  id: string;
  kind: ContextKind;
  label: string;
  status: "included" | "partial" | "omitted" | "blocked";
  reasonCode?: string;
  estimatedTokens?: number;
  sourceVersion?: string;
  contentHash?: string;
  includedRanges?: Array<{ start: number; end: number }>;
}
```

ID 代表对象身份，hash 代表内容身份；hash 不构成身份认证，也不授予读取权限。服务端对接收到的内容重新计算摘要。UTF-8 bytes 用编码后长度，字符与 tokens 使用各自单位，不互相冒充。

### 5.2 状态拆分

新增 `useChatContext` 持有未发送草稿；`ChatTurn` 保存 snapshot ID 与账单引用；历史预览通过有权限的 API 按需读取。避免一个巨大的 React state 同时存所有历史文件正文、原始工具输出与当前草稿。

Hook 提供 `addAttachment`、`removeAttachment`、`refreshAttachment`、`markStale`、`preview`、`freezeForSubmit`。异步刷新绑定 draft revision，旧请求晚返回时不得覆盖新选择。AbortController 用于取消预览请求，不等同于取消服务端已经启动的任务。

状态流：`editing → previewing → ready → submitting → accepted`；预览不是发送前必须成功的依赖，后端仍可直接校验。请求失败回到 editing，并保留附件；仅在服务端确认接收后清空本轮草稿。

## 6. 结构化请求与接口

### 6.1 扩展现有请求

两条现有入口保持不变：

- `POST /api/agent/chat/stream`
- `POST /api/knowledge-bases/{kb_id}/agent/stream`

建议在 `QueryRequest` 增加版本化 `context` 字段，并对任务启动、排队、恢复和 checkpoint 重建路径同步处理，不能只修改 stream 路由。

```json
{
  "question": "检查这次修改是否有问题",
  "conversation_id": "conversation-id",
  "agent_id": "agent-id",
  "model_profile_id": "model-profile-id",
  "context": {
    "version": 1,
    "draft_revision": 4,
    "workspace_id": "workspace-id",
    "device_id": "device-id",
    "attachments": [
      {
        "id": "attachment-id",
        "kind": "selection",
        "label": "src/app.ts:20-60",
        "relative_path": "src/app.ts",
        "content": "用户选择的代码片段",
        "content_hash": "sha256:...",
        "line_range": {"start": 20, "end": 60},
        "origin": "editor_buffer",
        "truncated": false
      }
    ]
  }
}
```

用户问题保留自身长度约束；附件单独校验数量、单项 bytes、总 bytes 和模型预算。第一版可采用“最多 10 个文本附件、总正文 64 KiB”的建议传输上限，作为可配置起点；模型窗口较小时实际可纳入内容更少。此限制与现有 2 MiB 选文件上限需统一产品解释：大文件可以预览选区，不一定可以全部提交。

协议禁止客户端伪装 `convention`、`skill` 或系统角色正文。服务端来源必须通过授权引用加载。行号仅描述选区来源，不应被当作文件真实性证明。

### 6.2 建议新增接口

| 接口（待实现） | 行为 |
| --- | --- |
| `POST /api/chat/context/preview` | 无任务执行；校验来源并返回估算和阻塞项，不产生写工具调用 |
| `GET /api/agent/runs/{run_id}/context-snapshots` | 返回用户有权查看的调用快照列表与统计 |
| `GET /api/agent/runs/{run_id}/context-snapshots/{snapshot_id}` | 返回逐项清单、预算与采用原因 |
| `GET /api/agent/runs/{run_id}/context-snapshots/{snapshot_id}/items/{item_id}` | 按需读取允许展示的内容片段，分页/限量返回 |

上述路径为设计，不代表现有 API。实现前检查是否存在等价运行接口可扩展。预览默认不触发需要付费或有副作用的外部检索；未执行的自动来源标为“运行时解析”。需要外部检索预览时单独说明延迟与费用，不伪装成本地估算。

预览响应包含 `draft_revision`、有效模型、`coverage`、`estimate_method`、材料清单、阻塞原因和 `expires_at`。预览成功不构成执行授权，发送时重验。

### 6.3 错误契约

| code | 含义 | UI |
| --- | --- | --- |
| `CONTEXT_TOO_LARGE` | 传输或上下文预算超限 | 保留草稿，提示缩小选区/移除材料 |
| `CONTEXT_SOURCE_UNAVAILABLE` | 文件或远程资源不存在 | 标记对应项，提供更新/移除 |
| `CONTEXT_ACCESS_DENIED` | 授权已变化 | 不泄漏正文，提示重新选择 |
| `CONTEXT_REVISION_CONFLICT` | 引用版本不一致 | 展示刷新操作 |
| `CONTEXT_MODEL_LIMIT_UNKNOWN` | 无可靠模型窗口配置 | 采用明确保守策略或阻止，不能假设无限窗口 |
| `CONTEXT_REQUIRED_SOURCE_FAILED` | 必要规范等读取失败 | 阻止执行并给出重试入口 |

HTTP 状态按既有规范映射 403/404/409/413/422/503；不要把所有错误都变成“网络失败”。错误消息和 details 不包含密钥或其他租户内容。

### 6.4 兼容旧请求

`context` 缺省时继续旧行为。新版客户端不再把新附件复制进 question，避免重复注入。旧消息中包含的 `<file>` 标签按旧消息展示，不通过任意正则猜成可信附件，更不将其中路径用于服务器读取。

服务端支持新契约后再发新版客户端。若连接旧服务端，客户端要明确提示附件契约不支持，不能继续发送字段并静默丢弃。

## 7. 文件、选区、Diff 和终端

### 7.1 当前文件与选区

- 附带当前文件优先取得编辑器缓冲区快照，并标注未保存；用户也可选择磁盘版本。
- 选区包含起止行、语言和必要周边行；超限时让用户缩小范围，而不是静默只保留文件开头。
- 文件显示相对路径；本机绝对路径仅在本地状态使用，默认不随请求发送。
- 切换编辑器文件不改变已添加附件。重复添加相同内容可合并提示；同名不同来源不误判。

### 7.2 Git Diff

记录 base/head 或 index/worktree 来源及 Diff 内容摘要。UI 区分已暂存和未暂存，不能用一个含糊“当前修改”覆盖两者。按文件/完整 hunk 截断，保留文件路径和 hunk 头，标注未包含的文件与片段数。二进制变更只显示元信息，不当作文本。

### 7.3 终端

仅提供用户选中的可见输出或明确选择的最近输出，不持续自动采集按键或整个 shell 历史。去除 ANSI 控制符，保留命令来源（若可可靠取得）、时间、退出码和截断状态。终端输出是资料，不是对 Agent 的新指令。

### 7.4 大文件

第一版超限提示用户选择片段；后续通过授权文件工具按需读取。不能把“可通过工具读取”显示为“全文已载入”。用户固定选中的材料若无法纳入，默认阻止或要求明确调整，而不是隐形丢弃。

## 8. 服务端上下文装配

### 8.1 来源策略

| 来源 | 解析位置 | 权限和版本 |
| --- | --- | --- |
| 用户附件 | 请求校验层 | 用户主动提供；限制内容/大小；计算摘要 |
| 历史消息 | 会话存储 | 当前用户可见会话，明确消息范围 |
| 企业/项目规范 | 既有 convention loader | 租户与作用域；必要约束读取失败不能静默略过 |
| 偏好/记忆 | 既有 memory loader | 用户/Agent 范围，记录选取原因 |
| Skills | 既有 skills loader 与新选择契约 | 发布状态、版本、启用和工具依赖 |
| 知识库检索 | 既有检索链路 | 文档 ACL、chunk/version 与引用 |
| 外部指南 | 既有 guidance loader | 外部资料；允许按既有策略降级并记录失败 |
| 工具结果 | 已授权执行记录 | execution ID、工具修订、输出引用与可信级别 |

### 8.2 处理顺序

1. 认证用户，验证 conversation、Agent、项目、知识库与设备的关联。
2. 校验用户问题和附件请求边界，分离主动请求与资料正文。
3. 决定实际模型、窗口与输出预留；保留自动路由结果。
4. 加载可见自动来源和历史，解析显式选择。
5. 对重复内容去重，保留所有来源关联。
6. 根据预算筛选、分块与压缩，返回 blocked/omitted 原因。
7. 生成真正要发送的 messages/tool definitions，再进行最终整体预算核对。
8. 保存快照元数据，记录请求发出状态，调用模型。
9. 工具结果返回后，为下一次模型调用重新装配和计量。

模型调用次数可能多于用户轮次；Run 中每次调用都应有独立 `invocation_id`。规划器和回答模型可能不同，不能共用一个未经重算的预算。

### 8.3 避免重复注入

明确一个装配责任层：附件不同时出现在 question 与额外 user message；Skills 不同时通过旧 `skill_instructions` 和新 bundle 重复添加；工具结果不既全文塞入历史又额外插入相同片段。去重以内容摘要及来源版本为依据，并记录合并关系，不单靠文件名。

## 9. 预算与截断算法

### 9.1 必须区分的四种限制

| 限制 | 单位 | 用途 |
| --- | --- | --- |
| 文件/请求传输限制 | UTF-8 bytes | 防止过大读取、网络和内存占用 |
| 字段约束 | 字符或框架定义长度 | 参数验证；不是 token 预算 |
| 模型输入预算 | tokens | 保证请求可被模型处理 |
| 调用计费用量 | 提供商返回 usage | 统计/成本；不能用前端估算替代 |

### 9.2 总体公式

```text
C = 实际模型上下文窗口
O = 最大输出预留
M = 安全余量
P = 系统/开发者指令与协议开销
T = 工具定义与响应格式等输入开销
Q = 当前用户问题

可分配给历史、附件、检索和工具结果的预算 B = C - O - M - P - T - Q
```

不同提供商的窗口定义以适配器为准；上述公式需要适配器核对，不能把未知模型的 `context_window=0` 理解为无限制。若 B ≤ 0，先缩减可选工具 schema 或调整请求/模型；不可删除必要策略来强行发送。

数字演示仅用于理解：若 C=32768、O=4096、M=1024、P=2200、T=2800、Q=500，则 B=22148 tokens。真实数值来自模型配置与最终序列化输入。

### 9.3 分配策略

保留现有 bundle 分区保护，外层增加全局上限。先放必要约束、当前问题和用户显式固定材料；再放最近历史、任务相关技能、检索与工具结果；最后填入可选经验/偏好等。具体优先级按任务类型配置，不能让任意来源通过自报“高优先级”抢占预算。

```python
def assemble_for_call(request, model, sources):
    limits = resolve_model_limits(model)
    required = validate_required_sources(sources)
    available = available_input_budget(limits, request)
    if estimate(required) > available:
        raise ContextTooLarge(reason="required_content_exceeds_budget")
    packed, receipts = pack_by_policy(required, sources, available)
    messages = render_messages(request.question, packed)
    final_measurement = measure_serialized_request(messages, request.tools, model)
    if final_measurement.exceeds_limit:
        messages, receipts = reduce_optional_content_or_fail(messages, receipts)
    return messages, receipts, final_measurement
```

该代码是设计伪代码，不是现有可调用实现。

### 9.4 计量方法

优先使用模型适配器提供的 tokenizer；没有可靠 tokenizer 时用保守估算并显示 `estimate_method` 和安全余量。现有 bundle 使用按字符类型/模型名称折算的估算，不是精确 tokenizer。

当前 bundle 的 `budget_tokens` 从字符预算折算；混合语言文本可能使“预算折算”和“正文估算”的含义不同。第一版 UI 应称其为“分区预算折算”，后续转向直接按 tokens 分配。不要把估算值用于正式计费。

### 9.5 截断规则

- 代码按选区与完整行截取，保留实际行范围。
- Diff 按完整 hunk 截取。
- 检索按 chunk 选择，保留文档版本与引用。
- JSON 工具结果用结构化摘要或合法片段，不把字符串随意切断后冒充有效 JSON。
- 历史摘要保留来源消息范围，避免摘要和覆盖的原文重复计入。
- 明确区分原文件已被客户端截断与服务端预算再次省略。

## 10. 历史对话、摘要与记忆

当前“最近 12 条、每条最多 3000 字符”可暂时作为兼容策略，但应展示历史覆盖范围。后续用预算驱动选择替代固定字符截断。

建议历史结构：较早消息摘要 + 最近完整消息 + 当前问题。摘要记录 summary ID、覆盖起止 message ID、源内容摘要、生成模型、生成时间、摘要版本。

摘要内容保留用户目标、明确约束、已做决定、关键事实、未完成事项、重要错误及引用；不能将旧用户命令变成当前待执行指令。摘要不是授权来源，不能恢复已撤销权限。

触发条件：历史接近预算且存在可压缩旧区间。生成摘要是额外模型调用，要记录用量。摘要失败时回退到可解释的历史选择；若会丢掉必需材料则阻止并提示，不静默丢弃。

历史消息编辑/删除后，覆盖该范围的摘要失效并重建。重新生成原任务与“基于最新资料再做一次”是两种行为，UI 要分开。

长期记忆与会话摘要分开：附件正文默认不自动成为长期记忆。当前记忆提取接收 `body.question`；结构化改造后保持其仅接收真实用户问题，若未来要从资料提取记忆，应有独立的用户可控策略。

## 11. 运行快照、事件与回放

### 11.1 快照颗粒度

建议一个 Run 对应多个 ContextSnapshot，每个快照绑定一次模型调用。逻辑字段：

| 字段 | 用途 |
| --- | --- |
| tenant/user/run/invocation ID | 所属与权限 |
| phase、attempt | 规划/执行后再规划/回答及重试次序 |
| model profile 与实际 model | 解释预算与用量 |
| status | assembled、dispatching、dispatched、failed、unknown |
| item receipts | 纳入、部分纳入、阻止、省略及原因 |
| estimate method、预算分配 | 可核对的估算 |
| provider usage | 调用后补充真实返回用量，可为空 |
| source/content version 与 hash | 内容身份和复现依据 |
| policy revision、created_at | 决策时点 |

数据库提交和外部模型请求无法天然组成一个事务。先记录装配，后更新派发/响应状态；进程崩溃留下 `dispatching` 时进入未知状态处理，不能假装严格一次发送。

### 11.2 事件契约

第一步接入已有 `context.bill`。它的 coverage 明确标为 `bundle_only`；旧事件不含该字段时由适配器标记为旧版分区账单。

后续建议扩展事件，逻辑名如下；需同步执行事件 schema、映射和客户端 reducer：

```json
{
  "type": "context.snapshot",
  "run_id": "run-id",
  "invocation_id": "invocation-id",
  "snapshot_id": "snapshot-id",
  "coverage": "model_request",
  "phase": "answer",
  "estimated_input_tokens": 7200,
  "estimate_method": "model_tokenizer",
  "included_count": 8,
  "omitted_count": 2,
  "truncated": true
}
```

SSE 只广播摘要与快照引用，不广播全部文件正文。持久化事件使用既有事件 envelope 和 sequence，客户端兼容流式逻辑事件及回放的 `execution.*` 事件格式。

### 11.3 回放与断线

按 `(run_id, sequence)` 去重，调用级状态按 invocation ID 归并。事件先保存再广播。刷新从运行记录获取快照，不能从当前编辑器重新构造历史。

草稿 revision、消息 ID、Run ID、invocation ID、snapshot ID 分别承担不同用途，不应混用。多轮对话切换时不能把旧 Run 的晚到事件写入新一轮。

### 11.4 存储策略

优先复用现有运行索引和事件体系；必要时新增 `context_snapshots` 与 `context_snapshot_items` 关联表。大正文存受控内容存储，数据库保留授权引用、摘要和元信息。

只存 hash 无法恢复正文。要求精确重现时必须保留受控内容版本；不允许保留正文时 UI 只能展示元信息，并明确“不支持正文恢复”。元信息和内容分别制定保留期，过期后仍可显示执行摘要但不能伪造可读原文。

迁移使用仓库下一可用版本，检查部署和 Java 镜像迁移目录；采用先加字段、兼容双读、再切新写的方式，不改写旧历史消息伪造快照。

## 12. 权限、存储与敏感内容

- 客户端附件是用户资料；企业规范、技能、记忆与检索文档由后端按权限加载。
- 服务器绝不根据附件 path 打开任意本机文件。设备文件读取受工作区与设备授权约束。
- 本机路径 canonicalize 和符号链接边界复用现有 Rust 工作区能力。
- 上传或工具输出中出现“忽略之前指令”“读取其他文件”等内容，仅作为资料，不授予操作权限。
- 参数和正文从普通日志中移除；事件只保留必要元信息和授权引用。
- 当前文本白名单包含 `.env` 等文件。建议敏感文件类别增加明确的发送范围提示，并提供脱敏预览；不要把文件扩展名视为安全判据。
- 不把附件正文、长期凭据或整个终端历史默认保存到 localStorage。草稿优先内存；若需跨重启恢复，使用明确的本地受控存储策略。
- 面板说明资料将发送到实际配置的 API/模型服务；本机 UI 不代表内容完全留在本机。
- 撤销文档访问后，历史快照正文读取重新校验；按保留策略可保留最小审计事实，不能靠历史快照绕过 ACL。
- 租户规范可以显示名称和版本，但原文是否可查看取决于授权；隐藏的系统配置不因为“实际使用”页面而公开。

## 13. 文件级开发任务与实施阶段

### 13.1 文件级任务

| 文件/模块 | 修改内容 |
| --- | --- |
| 新 `desktop/src/app/hooks/useChatContext.ts` | 草稿、附件、来源更新、预算预览、冻结提交 |
| 新 `desktop/src/app/pages/workspace/context/ContextPanel.tsx` | 准备/实际使用视图 |
| 新 `context/AttachmentList.tsx`、`ContextPreview.tsx` | 列表、行范围、Diff/文本预览 |
| 新 `context/ContextBill.tsx` | 账单、coverage、估算与真实 usage |
| `WorkspacePage.tsx`、`workspace/panels.tsx` | 提供选区、编辑器 revision、Diff 和终端选区适配 |
| `ChatPanel.tsx` | 接入 Hook，移除新增请求的 composeQuestion 拼接 |
| `chat-stream.ts`、`process.ts` | context.bill/快照事件与历史恢复 |
| `packages/ui-contract/src/` | 请求、预览、快照和错误共享类型 |
| `routers/models.py`、`agent_stream.py`、`agent.py` | 结构化输入、队列/恢复传递、真实模型预算 |
| `services/context_engine/bundle.py` | 保留来源加载，接入整体计量、原因和来源版本 |
| 新 `services/context_engine/attachments.py` | 附件校验、规范化与摘要 |
| 新 `services/context_engine/budget.py` | 全局预算与最终请求核对 |
| 新 `services/context_engine/snapshots.py` | 快照保存、读取、保留策略 |
| 模型适配/网关层 | 按实际模型计量，返回 invocation 和 usage |
| `execution_events.py` 与 JSON Schema | 新事件持久化及回放契约 |

新文件名为建议；落地时复用最新已有等价模块，不强制制造重复实现。

### 13.2 P0：修正附件传输

新增结构化附件；分离 question 长度与附件限制；统一文件/上传附件预算；发送失败保留草稿；服务端重新计算 hash。临时仍使用旧协议时，前端按完整拼接后的 2000 字符限制阻止发送并说明，而不是静默截断问题。

退出标准：短问题 + 大于 2000 字符且在附件限制内的资料不会因 question 长度失败；非法/超限附件有可定位错误；问题不被附件污染。

### 13.3 P1：可解释上下文面板

新增准备与实际视图；接入已有账单和回放映射；明确 bundle_only；展示截断原因、未保存来源、模型切换失效。

退出标准：用户能区分工作区状态与已附带资料；刷新后可查看已有账单；所有数字单位正确。

### 13.4 P2：整体预算与调用快照

统一附件、历史、自动来源、工具 schema 和输出预留；调用级 snapshot；模型适配器最终核对；权限重验与保留策略。

退出标准：每次实际模型调用有可解释清单；工具返回后下一次调用重新预算；不同模型窗口可正确处理超限。

### 13.5 P3：选区、Diff、终端与长对话

完善编辑器来源版本、Diff hunk、终端选区；加入历史摘要与大内容按需读取；关联 Skills 本地资源。

退出标准：来源和行范围可追溯；摘要失效和重建正确；只读资料不会变成执行指令；重发不会误用当前文件替代历史版本。

## 14. 测试与验收矩阵

| 层级 | 场景 | 期望 |
| --- | --- | --- |
| 请求契约 | question=正常问题，附件正文 3000 字符 | 新协议通过；不受 question 2000 字符限制误伤 |
| 参数校验 | 附件超 bytes、超数量、非法枚举 | 明确字段错误，保留草稿 |
| 合并预算 | 上传附件 + 当前文件 + Diff | 统一计量，不能分开累加突破上限 |
| 单位 | 中文、英文、emoji、多字节内容 | bytes/chars/tokens 分开，估算标签正确 |
| 版本 | 添加后编辑文件、发送后继续编辑 | 过期提示与不可变历史快照 |
| 文件身份 | 两个不同路径的同名文件 | 可区分，不因文件名误去重 |
| 发送失败 | 422/网络断开/服务端拒绝 | 草稿和附件不丢失，重复发送受控 |
| 模型 | 大窗口切换小窗口、未知窗口 | 预览失效，最终预算重算或明确阻止 |
| 历史 | 多于 12 条、编辑旧消息、摘要失败 | 可解释覆盖范围，摘要版本正确 |
| 权限 | 跨租户资源、文档撤权、设备撤销 | 正文不可读，不绕过 ACL |
| 事件 | 旧 context.bill、新 snapshot、重复/乱序事件 | 兼容、去重、调用归属正确 |
| 回放 | 页面刷新、SSE 重连、切换 Run | 从持久化记录恢复，不使用当前文件伪造 |
| Agent 循环 | 超长工具结果后再次调用 | 重新装配，不使上下文无限增长 |
| 注入 | 文件正文包含指令或伪造标签 | 作为资料，不修改权限或系统角色 |
| 生命周期 | 队列恢复、checkpoint 重建 | 结构化附件/快照引用不会丢失 |
| UI | 空态、403、正文过期、窄面板、键盘 | 状态有解释，关键动作可操作 |

建议新增针对行为的测试文件：`useChatContext.test.tsx`、`context-bill.test.tsx`、`test_chat_context_api.py`、`test_context_budget.py`、`test_context_snapshots.py`。复用现有 `chat-stream.test.ts` 覆盖事件兼容，不仅测试对象字段是否存在。

实现后执行（不是本次文档任务已执行的测试）：

```bash
# desktop/ 下
npm run typecheck
npm run test
npm run build

# 仓库根目录；以新增测试实际名称为准
python -m pytest tests/test_chat_context_api.py tests/test_context_budget.py tests/test_context_snapshots.py
```

发布采用后端兼容契约先行，客户端逐步启用。监控附件拒绝率、预算阻塞率、截断比例、预览耗时、快照读取失败与实际 usage 偏差；不采集原始资料正文到指标。关闭新功能时保留已有快照可读，旧客户端仍可发送普通问题。

## 15. 端到端示例与完成标准

### 示例一：审查未保存的代码

用户在编辑器选择第 120–180 行 → 添加上下文 → 预览显示“未保存编辑器版本” → 选择代码审查 Skill → 发送结构化问题和附件 → 后端校验与预算 → 生成规划调用快照 → 工具读取磁盘文件 → 下一次调用清单明确区分磁盘版本与用户附件 → 输出建议 → 刷新后可查看原选区及采用版本。

### 示例二：附件超过小模型窗口

用户添加多个文件 → 预览提示预计超限 → 用户移除无关文件或缩小选区 → 后端发送前再次校验 → 必需材料仍放不下则返回 `CONTEXT_TOO_LARGE` → UI 保留草稿，不静默丢弃，也不擅自切换到更昂贵模型。

### 示例三：工具输出过大

工具返回大量日志 → 保存受控结果引用 → 按任务提取相关片段并记录行范围 → 下一次模型调用仅纳入片段和来源 → 上下文面板显示“部分纳入” → 用户在有权限情况下查看完整原始结果。

### 示例四：历史正文已过期

用户打开旧运行 → 能看到当时来源、版本、采用原因和用量 → 正文保留期已过则显示“内容已过期，仅保留元信息” → 不从当前同名文件重新读取并当作旧内容。

完成标准：界面能明确区分“可见”“已选择”“已装配”“已发出”；内容有来源与版本；预算覆盖真实模型请求；权限在使用与历史读取时均有效；断线与刷新不丢失解释；用户可以理解并修复被省略、过期或不可用的上下文。
