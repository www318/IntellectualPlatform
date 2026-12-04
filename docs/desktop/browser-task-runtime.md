# IPX Browser Task Runtime（BW-06 / BW-07）

本文记录 Browser Task Runtime 的 API 契约、状态机、数据结构、预算模型、恢复语义、测试报告与已知限制。基线：BW-00 至 BW-05 已冻结，本文所述实现全部位于其上层，未重写任何冻结模块。

代码位置：

| 模块 | 文件 | 职责 |
| --- | --- | --- |
| 任务聚合 | `desktop/src-tauri/src/browser/task.rs` | BrowserTask 字段、唯一状态迁移入口、summary |
| 状态机 | `browser/task_state.rs` | BrowserTaskStatus 迁移表、PendingApproval |
| 步骤模型 | `browser/task_step.rs` | BrowserTaskStep、StepStatus、副作用标记 |
| 仓储 | `browser/task_repository.rs` | 基于 BrowserStore 信封 `tasks` 字段的增删查 |
| 预算 | `browser/task_policy.rs` | TaskBudget / BudgetUsage / 后端强制检查 |
| 计划校验 | `browser/planner.rs` | 计划规范化、依赖检查、风险与运行时间估算 |
| 执行器 | `browser/executor.rs` | 调度循环、步骤执行、重试、超时、恢复 |
| 工具服务 | `browser/task_tools.rs` | 8 个 `browser_task_*` 工具与 UI 命令共用实现 |
| 网关契约 | `deployments/postgres/migrations/V119__desktop_browser_task_tools.sql`、`services/api/database.py` | 工具定义与租户/代理绑定种子 |
| 前端 | `desktop/src/browser.ts`、`BrowserPages.tsx`、`panels.tsx`、`BrowserWorkspace.tsx` | 任务工作台 UI |

## 1. 概念分层：Task / Run / Step

三者严格区分，不能混为一谈：

- **Browser Task**（`bt_*`）：业务执行单元。描述「要完成的一项网页工作任务」，拥有计划、预算、状态。
- **IPX Run**（网关 `runs` 表）：执行追踪单元。任务通过 `root_run_id` 关联发起它的运行，`parent_run_id` 支持委派链；运行审计仍由网关负责，任务状态不描述模型推理。
- **Browser Task Step**（`{task_id}_s{n}`）：任务内的具体操作（navigate/read_page/click/fill/wait/verify），持久化自己的执行状态，崩溃后据此判断可否重放。

Agent Delegation 不在桌面侧建模，只通过 `parent_run_id` 透传。

## 2. 状态机

`BrowserTaskStatus::can_transition_to` 是唯一合法迁移入口（`task.rs::transition`），执行器、命令层、恢复流程都必须经过它。

```
CREATED ──► PLANNING ──► READY ──► RUNNING ──┬──► COMPLETED
                 │            ▲  │           ├──► FAILED
                 ▼            │  ├─► PAUSED ──┤
              (拒绝→FAILED)   │  │            │
        WAITING_APPROVAL ◄────┼──┤            │
              │  审批超时/拒绝 ─┘  │            ▼
              ├───────────────────┴──────► CANCELLED
              ▼
        RECOVERING ──► RUNNING / WAITING_APPROVAL / PAUSED / NEEDS_USER_INPUT / FAILED
        NEEDS_USER_INPUT ──► RUNNING（人工确认后）/ PLANNING（重新规划）
```

关键规则：

- 终态（COMPLETED / FAILED / CANCELLED）之后不接受任何迁移。
- 暂停不是「立即中断」：在途步骤执行完毕后循环在下一个检查点停住。
- WAITING_APPROVAL 有超时（`approval_wait_seconds`，默认 300s），超时任务 FAILED，审批队列不会永久卡住。
- 结果不确定的副作用步骤使任务进入 NEEDS_USER_INPUT，必须人工确认后才能恢复。

## 3. 数据结构（camelCase JSON 序列化）

```rust
pub struct BrowserTask {
    pub id: String,
    pub root_run_id: String,
    pub parent_run_id: Option<String>,
    pub goal: String,
    pub status: BrowserTaskStatus,
    pub max_steps: u32,
    pub current_step: u32,
    pub steps: Vec<BrowserTaskStep>,
    pub budget: TaskBudget,
    pub usage: BudgetUsage,
    pub tab_ids: Vec<String>,
    pub last_snapshot_id / last_navigation_id / last_url: Option<..>,
    pub pending_approval: Option<PendingApproval>,
    pub uncertain_step_id: Option<String>,
    pub created_at / updated_at / started_at / finished_at: i64 时间戳,
    pub result: Option<Value>,
    pub error: Option<String>,
}

pub struct BrowserTaskStep {
    pub id: String, pub task_id: String, pub sequence: u32,
    pub action: String,               // navigate|read_page|click|fill|wait|verify
    pub input: Value, pub output: Option<Value>,
    pub status: StepStatus,           // pending|running|waitingApproval|completed|failed|skipped|uncertain
    pub snapshot_id: Option<String>, pub navigation_id: Option<String>,
    pub attempts: u32,
    pub side_effect: bool,            // navigate/click/fill 为 true，不确定时禁止盲目重放
    pub last_error: Option<String>,
}
```

持久化：任务保存在 BrowserStore 版本化 JSON 信封新增的 `tasks` 字段（`serde(default)`，旧数据可直接加载），沿用 BW-03 的原子写入、备份与校验和机制，无新增落盘通道。

## 4. 工具契约（网关侧，schema 版本 1.0.0）

原有四个动作工具（`browser_read_page` / `browser_navigate` / `browser_click` / `browser_fill`）全部保留。新增 8 个任务工具，完整 JSON Schema 见 `V119__desktop_browser_task_tools.sql`（`services/identity-java` 同步镜像）与 `services/api/database.py` 新租户种子：

| 工具 | 关键参数 | requires_approval | 说明 |
| --- | --- | --- | --- |
| browser_task_create | goal(≤2000B)、root_run_id、parent_run_id?、steps[1..100]、budget? | true | 创建并立即开始执行 |
| browser_task_get | task_id | false | 返回完整任务 |
| browser_task_list | status?、limit(1..100) | false | 返回 summary 列表 + activeCount |
| browser_task_pause | task_id | false | 挂起，在途步骤先完成 |
| browser_task_resume | task_id、accept_uncertain? | false | 恢复前执行完整恢复检查 |
| browser_task_cancel | task_id | false | 未落定步骤标记 skipped |
| browser_task_approve | task_id、decision=approve\|deny | false | 人工决定本身即审批 |
| browser_task_get_result | task_id | false | status/result/error/steps/usage |

约束：

- 所有 schema `additionalProperties:false`，无任意动态参数；步骤动作限定枚举，不存在「无限制执行入口」。
- `steps[].input` 由桌面 planner 二次校验（navigate 需 url、click/fill 需 ref、verify 需 contains、wait 需 1..30000ms），Critical 风险计划整体拒绝。
- 任务工具不直接触碰 WebView：执行器的每一步动作都经 `execute_agent_tool` 走既有 URL 策略、DNS 预检与 Action Engine（快照 generation、Action Hash、Approval Token、Risk Engine、Actor Audit 全部生效）。
- 并发任务上限 3（`MAX_CONCURRENT_TASKS`），超限创建直接拒绝。

### Tauri UI 命令（前端专用，与工具共用 task_tools 实现）

`browser_tasks(status?, limit?)`、`browser_task_detail(taskId)`、`browser_task_pause(taskId)`、`browser_task_resume(taskId, acceptUncertain?)`、`browser_task_cancel(taskId)`、`browser_task_approve(taskId, decision)`。

事件：任务每次状态/步骤变化广播 `browser-task`，payload `{ task: BrowserTask }`（完整任务，camelCase）。

## 5. Planner 分工（如实说明）

LLM 规划发生在网关侧——Agent 本身就是 Planner，桌面端不内嵌模型推理。桌面 `planner.rs` 实现任务书要求的另一半：

- Goal/参数校验（长度、必填）；
- 计划校验与规范化（动作枚举、input 必填项、步骤 ID 分配）；
- 步骤依赖检查（click/fill/verify 之前必须已有步骤产生快照）；
- 风险估算（复用 `risk::estimate_step_risk`，Critical → 整体拒绝）；
- 运行时间估算（每步保守 15s + wait 时长）。

## 6. 执行器 / 调度器

每个运行中的任务对应一个 `tauri::async_runtime` 循环（`TASK_LOOPS` 防重入，claim/release 幂等）：

```
加锁 decide() ──► 释放锁 run_job()（异步）──► 加锁 record_outcome() ──► persist + emit
```

- 轮询间隔 400ms；挂起态（Paused/WaitingApproval/NeedsUserInput）只轮询状态并检查审批超时。
- 单步骤超时 45s；超时后副作用步骤按「结果不确定」处理。
- 重试：仅无副作用步骤失败回到 pending 重试（上限 `max_retries_per_step`）；副作用步骤失败即终态，绝不自动重试。
- 派发后错误分类：`error_means_uncertain` 用已知前置拒绝文案（快照不存在、审批、策略禁止等 15 项）判定「未派发可重试」；其余一律按不确定处理，宁可保守。
- 期望结果校验：步骤可带 `input.expect.contains`，未命中 → 步骤 uncertain + 任务 NEEDS_USER_INPUT。
- navigate 后等待标签停止加载（≤18s），再让后续 read_page 拿稳定快照。
- 审计：task_create / task_cancel / task_approve / task_finish 均写入既有 Actor Audit 通道。

## 7. 预算与权限（后端强制）

`TaskBudget` 默认值即产品初始建议值，创建时可覆盖但被夹紧/拒绝（`validated()`）：

| 参数 | 默认 | 系统上限 |
| --- | --- | --- |
| max_steps | 20 | 100 |
| max_runtime_seconds | 600 | 3600 |
| max_tabs | 5 | 10 |
| max_snapshot_bytes | 256 KB | — |
| max_retries_per_step | 2 | 5 |
| approval_wait_seconds | 300 | 3600 |
| max_consecutive_failures | 3 | — |
| max_page_read_bytes | 4 MB | — |
| max_download_bytes | 64 MB | — |
| max_model_tokens | 200 000 | — |
| max_cost_microusd | 5 000 000 | — |
| 并发任务数（全局） | 3 | 固定 |

执行器在每一步前调用 `check_runtime`（运行时间、读取量、下载量、Token、成本、连续失败），超限 → FAILED。快照超 `max_snapshot_bytes` 的 read_page 步骤直接失败，提示缩小读取范围。

**Token/成本分工**：实际消耗发生在网关侧，网关强制为主；桌面端记录上报值并做二次上限检查。当前桌面端 `usage.modelTokens/costMicrousd` 依赖网关回传，尚无自动回传通道（见已知限制）。

## 8. 恢复语义（BW-06-05）

应用启动时 `BrowserState::new` 调用 `mark_interrupted_for_recovery`：所有非终态任务 → RECOVERING 并启动循环；`apply_recovery` 逐项核对六件事，**不确定动作结果时禁止盲目重放**：

1. **在途步骤**：Running 步骤若带副作用 → uncertain + NEEDS_USER_INPUT（人工确认才继续）；只读步骤安全回到 pending。
2. **审批**：pending_approval 过期 → FAILED；快照失效 → 步骤失败并要求重新审批（NEEDS_USER_INPUT）；仍有效 → 回到 WaitingApproval，令牌保留。
3. **标签/WebView**：标签不存在、webview 已销毁或崩溃 → 清空 tab_ids 与快照引用。
4. **URL**：当前地址与 last_url 不再是同一文档 → 快照引用作废。
5. **快照**：超过 ELEMENT_TTL 或已不在快照表 → 作废。
6. **重规划**：快照失效且下一步是 click/fill/verify → NEEDS_USER_INPUT（元素引用已失效，需要重新 read_page 或重新规划），不会拿着旧 ref 盲点。

`browser_task_resume(accept_uncertain=true)` 表示用户确认接受不确定步骤的结果：该步骤标记 completed（output 注明 confirmedBy=user），**不重放**。

## 9. 任务工作台 UI（BW-07）

浏览器面板新增「任务」视图（`BrowserTasksPage`），全部连接真实后端数据：

- Task List：目标、状态 chip、完成/失败步骤计数；
- Task Detail：goal、状态、Run ID、错误横幅；
- Step Timeline：序号、状态、动作、输入摘要、重试次数、失败原因；
- Approval Queue：等待审批卡片（原因 + 剩余秒数 + 批准/拒绝）；
- Budget Usage：动作执行、页面读取、下载量、Token、成本、运行时间六条用量条（超限红色）；
- Pause / Resume / Cancel：按状态机可用性显示；存在不确定步骤时恢复按钮变为「确认并恢复」；
- Result Viewer：终态任务 result JSON 展示；
- 实时更新：订阅 `browser-task` 事件，列表行与选中详情同步刷新，无需轮询。

## 10. 测试报告

| 项 | 结果 |
| --- | --- |
| Rust 单元测试 | 135 通过（基线 103 → 135，新增 32 项：状态机、预算、planner、执行器、恢复、工具层） |
| 前端测试 | 182 通过（基线 167 → 182，新增任务视图渲染 6 项 + 任务辅助函数 4 项 + 既有回归不回退） |
| Clippy | 0 error |
| cargo fmt | 通过 |
| 生产构建 | `npm run build` + `cargo build --release` 通过 |

覆盖的行为级测试包括：非法状态迁移拒绝、终态不可变、审批超时失败、预算超限终止、Critical 计划整体拒绝、click 缺前置 read_page 拒绝、不确定步骤禁止重放、恢复六项检查、取消跳过未落定步骤、重复启动执行循环幂等。

## 11. 已知限制（未实现的能力，不标记为完成）

1. **DNS Rebinding / 网络出口隔离属 BW-08**：当前 DNS 预检只保护 Agent 顶层导航，预检与实际连接存在时间差；页面内子资源（图片/iframe/脚本）不受顶层策略约束。完整方案（受控出站代理、连接固定到已验证 IP）规划在 BW-08，本文不声称 SSRF 防护已完备。
2. **Token/成本预算已闭环（BW-09-02）**：网关从 `model_usage` / `cost_entries` 实时派生权威用量，
   通过 `browser-task.budget.updated` 事件推送到桌面端（`budget_sync.rs`，按 sequence 去重）；
   `browser_task_budget_snapshot` 提供权威快照供重连补推。事件**不携带 limits**，桌面端无法借
   同步通道抬高预算。网关仍是唯一预算权威。
3. **GUI E2E 待环境**：多 WebView 共存、标签切换后的原生视图位置、窗口缩放/隐藏、WebView 崩溃、关闭标签资源释放等必须真实 GUI 验证，尚未执行。Windows / Linux CI 同样待环境。
4. **Wry 事件无 navigation_id（BW-09-03 已加固）**：仍用地址代际启发式归属迟到事件，但归属结论已显式分为
   `Current` / `Stale` / `Unknown`，**无法归属的事件默认不覆盖可信状态**，并记录迟到丢弃统计、
   导航时间线与一致性告警（`browser_navigation_integrity`）。严格导航身份保证仍受 Wry 限制。
5. **Planner 不做 LLM 推理**：多步计划的生成完全依赖网关侧 Agent；桌面只做校验/规范化/估算（见第 5 节）。
6. **任务工具 schema 版本 1.0.0**：演进时需同步更新 V119 迁移、database.py 种子与桌面 `TASK_TOOL_SCHEMA_VERSION`。
