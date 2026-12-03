# Pegasus 桌面 Agent 借鉴 cc-haha 的实施指南

本文将 cc-haha 的公开架构说明映射到 Pegasus 当前代码，帮助按现有 Rust 本地运行时、Tauri 桌面壳、IPX Gateway 与 Harness 逐步实现可靠的桌面 Agent。目标是复用有价值的工程方法，不照搬 Electron、Claude 专属接口或未经验证的能力宣传。

## 建议结论

优先借鉴四项：Computer Use 的观察与结果核验、工具副作用和资源调度、可追踪的恢复状态、分层上下文与按需工具发现。Pegasus 已有桌面控制、审计审批、运行事件、工具计划、记忆与上下文预算，因此实施重点应放在统一语义和补足薄弱边界。

## 现有基础与代码入口

| 能力 | Pegasus 入口 | 实施起点 |
| --- | --- | --- |
| 桌面操作 | `desktop/runtime/src/computer_use.rs` | 统一观察快照、目标身份、动作结果回执和重试规则 |
| 工具计划与并行 | `services/agent_runtime/orchestrator.py` | 明确只读/写入/桌面等语义，限制并发并按资源冲突排队 |
| 持久化与不确定调用 | `services/agent_runtime/durable.py` | 延续 STARTED/UNCERTAIN 机制，避免副作用调用自动重放 |
| 工具权限 | `services/agent_runtime/execution.py`、`approval_gate.py` | 执行前审批，保留已有权限与审计策略 |
| 可恢复事件 | `services/api/execution_events.py`、`desktop/src/process.ts` | 将重试、等待核验、取消与恢复写入统一时间线 |
| 上下文预算 | `services/context_engine/bundle.py` | 保留来源与省略统计，补 token 估算、来源解释和缓存边界 |
| Harness 扩展 | `services/agent_runtime/harness.py`、`external.py` | 对外暴露协议与真实能力交集，避免虚报 resume/approval/sandbox |

Pegasus 已有工作区边界、命令与文件审批、桌面操作会话锁、设备审计、执行事件持久化、运行检查点和记忆新鲜度提示。实现新功能前先扩展这些既有契约。

## 一、Computer Use 的执行与核验

### 借鉴点

cc-haha 把界面操作当作有状态操作：先观察，依据观察结果定位目标，再执行，最后重新观察确认结果。界面变化、句柄过期、目标歧义、操作超时和部分投递都有不同处理方式。动作已发送不等于目标状态已经改变。目标变化后应重新观察，不能盲目重放点击或输入。

### 建议契约

桌面观察应产生一个短期快照标识，以及窗口/进程身份。若底层平台可以提供控件标识与快照版本，应把它们作为动作参数；若平台只能用角色、标题或坐标，则把目标歧义和坐标模式写入回执。动作结果至少区分：

- `not_dispatched`：已确认没有动作投递，可以由策略决定是否重试。
- `dispatched_unverified`：动作可能已投递，但尚未确认界面结果。停止自动重试，先重新观察。
- `verified`：后续观察到预期状态。
- `rejected_stale_target` / `rejected_ambiguous_target`：目标已失效或不能唯一定位，需要新快照或用户选择。

将 Computer Use 的一次完整动作视为互斥资源。一个桌面会话内的 Agent 与子 Agent 共用队列；会话被取消时停止等待队列的新动作，并记录正在执行动作的最终可知状态。用户审批应针对具体动作与目标，继续沿用 IPX 审批中心和设备授权。

### 验收场景

1. 读取控件树，点击唯一匹配的按钮，重新观察并确认目标页面状态。
2. 用旧快照引用执行动作，期望返回 stale 并要求重新观察。
3. 模拟动作超时但底层可能已投递，确认调用不会被自动重放。
4. 两个 Agent 同时请求输入，确认动作按会话顺序执行且序列不交错。

## 二、按操作语义并行工具

cc-haha 的工具定义不只含名称和 JSON 参数，还包含副作用、并发安全、危险程度、参数验证、权限、生命周期钩子与结果预算。Pegasus 的计划编排已支持依赖层并行、超时和有限重试，可将调度改为基于宿主维护的工具策略。

### 建议的工具策略字段

每个工具登记 `effect`（read/write/desktop/external）、`resources`（workspace/file/path/device/session 等）、`retry_policy`、`idempotent`、`max_result_bytes` 和 `approval_policy`。这些字段必须由可信工具注册表或服务端能力决定，不能由模型计划参数自行声明。

| 操作 | 并发建议 | 自动重试建议 |
| --- | --- | --- |
| 读取不同文件、检索、只读网页抓取 | 可并行，受任务并发上限约束 | 仅在确定未产生副作用时有限重试 |
| 写入同一工作区或同一文件 | 按资源串行或加锁 | 先核对写入回执与当前内容 |
| 修改不同文件 | 资源独立时可并行；同一仓库写入仍需评估 Git 与构建冲突 | 只重试明确拒绝且未写入的操作 |
| Computer Use | 同一桌面会话串行 | 投递状态未知时先观察，禁止自动重放 |
| MCP 外部操作、发送/提交类操作 | 依据远端幂等键和资源策略 | 默认不重试结果未知的写操作 |

未知工具应采用保守策略：独占调度、单次尝试、经过现有权限门。并发队列要设全局上限，取消任务时取消尚未启动的工作，并等待或明确标记仍无法取消的远端调用。

## 三、故障恢复与运行时间线

cc-haha 展示出不同故障应进入不同恢复路径的做法。Pegasus 已有持久化 execution events 和 step 时间线；建议把恢复动作也定义为事件，使 SSE 断线后可从事件存储重建界面。

建议为每个 step 增加 `recovery` 事件，至少包含 `reason`、`attempt`、`next_attempt`、`delay_ms`、`detail` 和 `requires_observation`。事件不存凭证或完整敏感工具参数。用户能看到的状态包括：等待审批、等待补充信息、只读工具重试中、正在重新观察、操作结果未知、上下文整理中、模型降级中和用户取消。

恢复策略要按失败类型分类：参数错误和拒绝不重试；只读网络瞬时错误可退避重试；写操作超时进入 uncertain 并核验；上下文超限先裁剪低优先级工具结果或摘要历史，再重试一次；取消必须传播到并发任务与子进程。每类恢复都设置次数和总时限。

## 四、上下文、工具发现与记忆

### 上下文预算

Pegasus 的 `ContextBundle` 已按来源分配字符预算并报告省略项。保留来源分区，增加按所选模型 tokenizer 估算的 token 量、静态/动态提示词段缓存，以及每轮命中原因。缓存只用于身份和权限一致的内容；用户、租户、工作区、模型或工具权限改变时重新计算对应部分。

在运行详情中给出简短上下文账单：来源、估算 token、预算、是否截断以及命中理由。企业规范、ACL 保护的文档事实、个人偏好和外部指南需继续保留独立信任与权限语义。

### 延迟加载工具

当绑定 MCP 工具数量变大时，第一轮只给模型工具名称、简述和搜索提示。模型请求工具目录搜索后，再注入命中工具的完整 schema；执行时仍由服务端验证参数、授权、风险和租户绑定。保持常用核心工具常驻，给延迟工具池设数量和 token 上限，并记录命中依据。

### 记忆

记忆召回应解释为什么选中，提供更新时间和陈旧提示。自动提取只写可复用、低敏且有明确来源的候选；先使用已有置信度、TTL、敏感信息过滤和用户/Agent/租户隔离。共享团队记忆与个人偏好分开维护，加入用户查看、纠正和删除入口。记忆来自模型总结时不应覆盖用户显式提供的偏好。

## 五、建议分阶段实施

### 阶段 A：安全与状态语义

1. 统一 Computer Use 动作回执与目标失效错误。
2. 将 uncertain 写操作接入现有 durable execution ledger，禁止自动重放。
3. 将桌面会话互斥、取消和等待队列纳入同一会话标识。
4. 定义并持久化恢复事件，桌面时间线支持重建。

### 阶段 B：计划调度

1. 在可信工具注册表加入副作用、幂等、资源和结果预算元数据。
2. 使用资源冲突调度器替换无条件同层并发。
3. 只对可安全重放的操作启用有限退避；记录每次重试。
4. 为工具失败、取消和结果未知补足运行级最终状态。

### 阶段 C：成本与扩展

1. 加入模型对应的 token 估算和上下文账单。
2. 工具池增大时上线 Tool Search/延迟 schema。
3. 逐步完善记忆命中解释、编辑和治理体验。
4. 若接入新 Harness，按运行时与远端握手能力的交集发布功能；以 ACP 为例，逐项确认 session、permission、cancel、resume 的真实支持。

## 架构图

```mermaid
flowchart LR
  user[用户] --> desktop[Tauri 桌面界面]
  desktop --> api[IPX API 与 Agent Runs]
  api --> harness[Harness 适配层]
  harness --> native[Native Agent Runtime]
  harness --> external[外部 Harness / ACP]
  native --> planner[计划与资源调度]
  planner --> policy[权限与审批门]
  policy --> tools[本地工具与 MCP]
  tools --> device[本地设备 Gateway]
  device --> computer[Computer Use Runtime]
  computer --> target[桌面应用 / 工作区]
  native --> context[ContextBundle 与记忆]
  api --> events[持久化执行事件]
  events --> desktop
  planner --> ledger[检查点与幂等调用账本]
  policy --> audit[审批与审计记录]
```

图中描述目标职责边界与当前已有组件的组合；虚线扩展和能力覆盖应在各 Harness 的能力探测与实测完成后再实现。

## 关键设计约束

- 桌面 UI 是状态展示与用户确认入口；授权和执行策略必须由可信运行时/服务端再次校验。
- 工具调用参数、模型输出和项目文件内容均是不可信输入。不得用项目文本覆盖系统策略。
- 网络丢包、进程退出或工具超时后，副作用结果可能未知；持久化调用账本优先于自动重试。
- 运行事件只记录足够的说明元数据；token、密钥、剪贴板内容、屏幕全文和完整敏感参数不得进入普通日志。
- Harness 能力应由本地 adapter 实现能力与远端协商能力求交集，不从产品名称或静态配置推断。
- 所有并发与恢复策略均需在计划层和实际执行器权限层双重校验。

## 实施检查表

- [x] 重复点击/输入在结果未知时不会自动发生第二次。
- [x] 失效或歧义的界面目标需要重新观察或用户选择。
- [x] 同桌面会话的并发 Agent 操作互斥且可取消排队项。
- [x] 只读工具可有限并行；同资源写操作按顺序执行。
- [x] 每次重试、暂停、恢复和取消都能从持久事件流重建。
- [x] 权限拒绝、审批等待、结果未知和用户取消不会被错误记成普通瞬时故障。
- [x] 上下文预算和工具 schema 加载有可观察上限。
- [x] 用户可查看记忆来源与新鲜度，租户和用户边界保持有效。
- [ ] Windows、macOS、Linux 的 Computer Use 能力分别实测，不以编译通过代替平台验证。

## 参考资料

- cc-haha 架构总览：https://cchaha.ai/internals/
- cc-haha Agent 框架：https://cchaha.ai/internals/agent-framework
- cc-haha Computer Use：https://cchaha.ai/internals/computer-use
- cc-haha 记忆系统实现：https://cchaha.ai/internals/memory-internals
- Pegasus 桌面本地运行时：`docs/desktop-local-runtime.md`
- Pegasus 持久化执行事件：`services/api/execution_events.py`
- Pegasus Agent 编排与恢复：`services/agent_runtime/orchestrator.py`、`services/agent_runtime/durable.py`
```
