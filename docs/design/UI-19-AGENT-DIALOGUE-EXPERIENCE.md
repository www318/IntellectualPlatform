# UI-19 — Agent 对话体验升级

> 基线：`main` @ `ed91a3b`（UI-18 Development Workspace）。
> 本文记录工作区 AI 对话的现状审计、本轮升级范围、真实数据契约、验收结果与
> 受限项。浏览器截图只用于视觉验收，夹具不代表真实运行数据。

## 1. 编号说明

`UI-17-AGENT-CENTER-EXPERIENCE.md` 曾把对话体验顺延为 **UI-20**。本轮按产品
路线图直接以 **UI-19** 表示对话体验，Change Review 及其后阶段顺延：

| 原建议 | 实际编号 | 主题 |
| --- | --- | --- |
| UI-17 | UI-17 | Agent 指挥中心体验升级（已交付） |
| UI-18 | UI-18 | Development Workspace（已交付） |
| UI-19 | **UI-19** | Agent 对话体验（本轮） |
| UI-18 | UI-20 | Change Review 可视化审查 |
| UI-20 | UI-21 | 跨工作台联动 |
| UI-21 | UI-22 | 产品级视觉验收 |

## 2. 审计结论（UI-19-00）

对话不是空白页，已有能力全部复用，没有重写：

| 能力 | 现有实现 |
| --- | --- |
| 流式回答、停止、追问、审批内联决策 | `ChatPanel` + `client.stream` + `applyEvent` |
| 执行过程时间线（计划来源、工具、子 Agent、状态、时长） | `process.ts` + `chat/ProcessTimeline.tsx` |
| 上下文账单、逐项回执、调用快照、发送前预览 | `context/ContextPanel.tsx` + `process.ts` |
| 附件：文件、编辑器缓冲区、选区、终端输出、Git Diff | `useChatContext` + `chat-stream.ts` |
| 技能、权限模式、Agent、知识库、模型选择 | `capabilities-api` + `chat/ComposerSelect` + `chat/ModelPicker` |
| 历史会话、会话大纲、消息定位、编辑/重发/删除 | `ChatPanel` |
| Markdown、代码高亮、复制、引用 | `MarkdownBody` + `markdown-render` |
| 空状态、历史读取错误、审批读取错误 | `chat-intro` / `ws-chat-history-state` / `ws-chat-approval-error` |

审计发现的缺口与处理：

| 缺口 | 处理 |
| --- | --- |
| 工具返回的回执只保留错误，成功步骤看不到结果摘要 | 运行事件透传 `result_summary` 与 `attempts`，步骤内可展开「查看回执」 |
| `publish_artifact` 成功后只有一个步骤名，看不到产物信息 | 解析真实回执为产物卡片（名称、文件、版本、体积、类型），并可跳转产物库 |
| 步骤详情缺失时无法区分「没有结果」与「没记录」 | 只有事件真的带上字段才展示；缺失时保持普通步骤行 |
| 每条回答看不到当时使用的权限模式 | 助手轮记录发送时的权限模式，在过程页脚显示 |
| 运行中的回答无法直接跳到任务详情 | 流式期间显示 Run 胶囊，完成后保留「运行 xxxxxxxx」链接 |
| 流在 `done/error` 之前关闭会被当成「已完成」 | 有 `run_id` 时进入「同步中」并按运行记录核对；没有 `run_id` 才标记连接中断 |
| 网络中断后只能整轮重发 | 失败轮次增加「同步结果」，按现有 Run 拉取真实结果 |
| 已完成的回答会随新 token 重渲染（长会话卡顿） | `MarkdownBody`、`ProcessTimeline` 按输入记忆，未变化的轮次不重渲染 |
| 空状态只有泛泛介绍 | 增加真实工作区、分支、知识库上下文 |
| 对话日志缺少语义角色 | 会话区补 `role="log"`、`aria-label`、`aria-busy` |

明确未做：

- 不重写后端 API、不新增任务状态机、不新增顶级工作台；
- 不引入图编辑或虚拟列表框架；
- 不把 `tool_result_summary` 的原始 JSON 直接铺在对话正文里；
- 不展示成本：运行事件只有 token，没有单轮成本字段；
- 不伪造产物下载直链：产物详情页目前没有路由参数。

## 3. 真实数据契约

| 字段 | 来源 | 缺失时的表现 |
| --- | --- | --- |
| 工具结果摘要 / 重试次数 | 实时 `step_finished` 的 `result_summary` / `attempts`；持久化 `execution.step.*` 的 `attributes.result_summary` / `attempts` | 不显示「查看回执」 |
| 产物名称、文件、版本、体积、类型 | `publish_artifact` 回执 JSON 的 `name` / `filename` / `version` / `size_bytes` / `media_type` | 回执不是合法 JSON 或字段缺失时退回普通回执 |
| 计划来源 | `planner` 事件：`mode` / `reason` / `model` / `candidates` | 「规则规划」或服务端给出的原因 |
| 计划步骤 | `plan` / `replan` 事件的 `steps[].tool` / `agent_name` / `description` | 只有步骤 id 时显示工具名 |
| 耗时 | 步骤 `duration_ms`；轮次从发送到终态的时间 | 不显示 |
| Token / 模型 | `usage` 事件的 `prompt_tokens` / `completion_tokens` / `model` | 不显示 |
| 权限模式 | 发送时选择器状态（`default` / `auto` / `read_only`） | 历史会话不显示，因为会话记录没有该字段 |
| Run 标识 | `run` 事件 / `done` 的 `run_id` | 不显示 Run 胶囊与链接 |
| 工作区、分支、知识库 | `WorkspacePage` 的 `workspaceName` / `gitBranch`；知识库选择 | 空状态缺少对应项时不显示 |

约束：

- 流式结束但未收到 `done` / `error`：
  - 有 `run_id` → 标记「同步中」，轮询 `/agent/runs/{id}` 与事件，不谎称完成；
  - 无 `run_id` → 明确提示「无法确认后台是否继续」，并提供重新生成；
- 连接中断后的失败轮次，`同步结果` 只读取运行记录，不重发问题；
- 运行超过同步窗口（约 90 秒）仍为 `running` 时，显示「运行仍在继续」，不补造答案；
- 浏览器验收脚本通过 `page.route` 返回固定 SSE 夹具，登录仍走本机后端。

## 4. 实施清单

| 子任务 | 内容 | 状态 |
| --- | --- | --- |
| UI-19-00 | 审计对话现状、数据契约、复用面 | 完成 |
| UI-19-01 | 步骤回执：摘要、重试次数、展开/收起 | 完成 |
| UI-19-02 | 产物卡片：真实回执解析、产物库跳转 | 完成 |
| UI-19-03 | 运行信息：权限模式、Run 胶囊、耗时与 Token | 完成 |
| UI-19-04 | 断线诚实收尾：同步中、同步结果、无法确认提示 | 完成 |
| UI-19-05 | 空状态上下文与会话语义角色 | 完成 |
| UI-19-06 | 长会话重渲染优化（Markdown / 时间线记忆） | 完成 |
| UI-19-07 | 类型检查、全量单测、构建、多尺寸明暗截图 | 完成 |
| UI-19-08 | Tauri 实机像素级验收与真实多 Agent 对话验证 | **BLOCKED**（见第 6 节） |

## 5. 修改文件

- `desktop/src/types.ts`
- `desktop/src/app/pages/workspace/chat-stream.ts`
- `desktop/src/app/pages/workspace/ChatPanel.tsx`
- `desktop/src/app/pages/workspace/process.ts`
- `desktop/src/app/pages/workspace/process.test.ts`
- `desktop/src/app/pages/workspace/chat/ProcessTimeline.tsx`
- `desktop/src/app/pages/workspace/MarkdownBody.tsx`
- `desktop/src/herdr.css`
- `desktop/src/style.css`

未纳入提交：`.screenshots/`（本地验收脚本与截图）、
`docs/engineering/mad-02-00-contract-audit.md`、`docs/engineering/multi-agent-dev-audit.md`。

## 6. 验证结果

### 6.1 静态与测试

| 项目 | 结果 |
| --- | --- |
| `npm run typecheck` | 通过 |
| `npm test -- --run` | 55 个文件 / 380 个用例全部通过 |
| `npm run build` | 通过（仅 Vite 既有 chunk 体积提示） |

新增覆盖：

- 实时 `step_finished` 的 `result_summary` / `attempts` 会进入步骤；
- 持久化 `execution.step.succeeded` 的嵌套 `attributes.result_summary` 能还原；
- 无回执事件不会凭空生成摘要；
- `publish_artifact` 合法回执解析为产物；截断 JSON、非产物工具、未完成状态返回 `null`。

### 6.2 浏览器验收（Chromium via Playwright）

截图目录：`.screenshots/ui19-chat/`

| 截图 | 场景 | 结果 |
| --- | --- | --- |
| `01-1440-light-empty.png` | 1440×900 亮色空状态 | 工作区 / 分支 / 知识库上下文正常，无横向溢出 |
| `02-1440-light-complete.png` | 完成态 + 展开回执与产物 | 3 步 / 文件工具 3 / 产物 1；产物卡片 5.0 KB、v1 |
| `03-1440-dark-complete.png` | 1440×900 暗色 | 时间线、回执行、产物卡片对比度正常 |
| `04-1280-light-complete.png` | 1280×800 | 对话 796px，无溢出 |
| `05-1024-light-complete.png` | 1024×768 | 对话 660px，执行过程可滚动，无溢出 |
| `06-1440-light-history.png` | 打开历史会话 | 恢复 2 步执行过程、3200+640 Token 与产物卡片（v2 / 4.0 KB） |
| `07-1440-light-reconnect.png` | 流中断（有 run_id 无 done） | 状态为「同步中」，保留部分正文，不假完成 |

补充测量：

- 七组场景 `overflow=false`，无 console error / pageerror；
- 完成态页脚显示 `doubao-pro · 自动路由 · 权限 · 默认审批 · 8400 + 1260 tokens`；
- 产物卡片按钮「打开产物库」可点击（本脚本不实际跳转，避免离开验收页）。

### 6.3 Tauri 运行时

本轮未执行 Tauri 窗口内像素级截图与真实多 Agent 对话，原因见第 7 节。
`http://localhost:1420` 开发服务器与 `http://localhost:18000` API 在本轮验收中可用。

## 7. 受限与 BLOCKED

| 项目 | 状态 | 原因 |
| --- | --- | --- |
| Tauri 实机像素级验收 | **BLOCKED** | 自动化环境无法对 WebView 窗口做像素级截图与交互断言；本轮以 Chromium + 固定 SSE 夹具完成视觉与交互验收 |
| 真实多 Agent 对话运行验证 | **BLOCKED** | 本轮未构造真实的多 Agent 委派对话并核对回执与产物；需在实机环境用真实模型与工具跑一轮 |
| 产物详情深链 | 不实现 | `artifacts` 路由不携带 id，产物页只支持页内选择；跳转到产物库后需手动定位 |
| 单轮成本 | 不实现 | 对话运行事件只有 token，没有成本字段；按 Run 归集的成本需要额外账本查询 |
| 历史会话的工具回执 | 已补齐最近 8 个 Run 的过程、Token、账单与产物；更早的 Run 只在正文与引用中保留 |
| 超长会话虚拟化 | 不实现 | 本轮用记忆化解决未变化轮次的重渲染；未引入虚拟列表，避免超出体验升级范围 |
| 1024px 同时展开长回执 | 可滚动 | 执行过程有内部滚动区域，展开多个长回执时需要滚动查看 |

## 8. 后续建议

1. 为 `artifacts` 增加 `#/app/artifacts/:id` 路由，产物卡片才能直达详情。
2. 历史回执目前固定补齐最近 8 个 Run；可改为按需加载或可配置上限。
3. 若后端在运行事件中提供成本字段，再在过程页脚展示单轮成本。
4. 产品级视觉验收阶段补 Tauri 实机截图、真实多 Agent 对话与产物下载的端到端记录。

## 9. 复核（2026-12-05，UI-19 范围）

复核基线：`main` @ `e571878`（UI-16 复核修复已合入）。

### 发现与修复

| 问题 | 证据 | 修复 |
| --- | --- | --- |
| 打开历史会话只补最后一个 Run 的账单，执行过程、Token 与产物全部缺失 | `loadConversation` 只取 `lastRun` 的 `context.bill` / `snapshot` | 批量取最近 8 个 Run 的事件，重建 `process`、`usage`、账单与产物卡片 |
| 快速切换历史会话时，较慢的旧响应可能覆盖新会话 | `loadConversation` 无请求序号；消息 id 都是 `h0…`，跨会话会误匹配 | 增加 `conversationRequestRef` 序号守卫；新对话同时使在途读取失效 |
| 会话读取期间点击「重新生成」，旧 Run 的回执可能贴到新轮次 | 回执按 turn id 回写，重新生成可能复用同一 id | 回写前校验 `turn.runId` 与回执来源一致 |

### 验证

- `npm run typecheck` 通过；
- 全量单测 55 个文件 / 382 个用例通过；
- `npm run build` 通过；
- 浏览器验收新增历史会话场景：恢复「已完成 · 2 步 · 文件工具 2 · 产物 1」、
  3200+640 tokens、产物「历史审查摘要 v2 · 4.0 KB」；六组既有场景无回归，
  全部 `overflow=false`、无 console error。

### 仍然受限

- 历史回执固定最近 8 个 Run，更早的运行不批量回放；
- 产物仍只能跳到产物库，无法直达单个产物；
- Tauri 实机与真实多 Agent 对话验收仍为 **BLOCKED**。
