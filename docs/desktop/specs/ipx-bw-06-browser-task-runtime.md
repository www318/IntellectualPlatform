# IPX-BW-06：Browser Task Runtime 完整实施任务书

> 本文件保存用户 2026-12-04 的正式指令，作为 BW-06 阶段的验收依据。
> 前置状态：BW-00 至 BW-05 已由用户验收通过并正式冻结，作为稳定基线，禁止重写。

## 0. 验收结论（用户判定）

| 模块 | 判定 |
| --- | --- |
| BW-00 架构审计 | 通过 |
| BW-01 Core / Event Router | 通过（导航竞态已处理） |
| BW-02 URL Security | 通过（双策略及 DNS 预检） |
| BW-03 Persistence | 通过（原子写入、备份、恢复） |
| BW-03 Download | 通过（两种下载模式） |
| BW-04 Snapshot | 通过（导航代际绑定） |
| BW-05 Action Engine | 通过（风险分类和审批） |
| BW-06 Task Runtime | 待实施（先确定任务契约） |
| BW-09 GUI E2E | 待环境 |
| 跨平台验证 | 待环境 |

测试基线：Rust 103 通过、前端 167 通过、Clippy 0 error、生产构建通过。

## 1. 三个必须解决的技术问题（用户指示）

1. **DNS Rebinding**：DNS 预检不是完整 SSRF 防护。受控出站代理（Controlled Egress Proxy）、
   DNS 解析后连接已校验 IP、以及网页内嵌资源（图片/iframe/脚本）的网络出口隔离，
   全部纳入 **BW-08**，不要把 DNS 预检当成完整防护。
2. **Wry 事件没有 navigation_id**：保留现有 navigation_id 与代际启发式；为每次导航记录
   发起时间与目标 URL；无法可靠归属的事件进入 UNKNOWN/待确认状态，不得为了让地址栏
   同步就把不确定事件强行归入当前导航、覆盖可信状态。（本轮已实施：`nav_started_at`
   + `url_confirmed` 标记，见 events.rs）
3. **GUI E2E 不能永久待办**：先建 macOS GUI 测试环境（多 WebView、标签切换位置、窗口
   缩放隐藏、重定向、下载、崩溃、资源释放、Agent 真实反馈），再建 Windows/Linux CI。

## 2. 下一阶段开发顺序

| 阶段 | 工作 | 交付 |
| --- | --- | --- |
| BW-06-01 | Task 数据模型与状态机 | Rust Task Core |
| BW-06-02 | Gateway Tool Contracts | 工具 Schema |
| BW-06-03 | Planner | 任务规划 |
| BW-06-04 | Executor / Scheduler | 步骤执行 |
| BW-06-05 | Pause / Resume / Recovery | 任务恢复 |
| BW-06-06 | 预算和权限 | Task Policy |
| BW-07 | Browser Task UI | 前端任务工作台 |
| BW-08 | 网络出口安全和审计 | Security Layer |
| BW-09 | GUI E2E | 原生交互测试 |
| BW-10 | Release | 正式交付 |

BW-06 未稳定前不要大规模改 UI。

## 3. 必须保留（禁止重写）

Browser Core、Event Router、navigation_id、event_sequence、User/Agent URL Policy、DNS 预检、
原子 JSON Store、下载状态机、Snapshot Generation、Action Hash、Approval Token、Risk Engine、
Actor Audit。

## 4. Task Domain

新增：`task.rs`、`task_state.rs`、`task_step.rs`、`task_repository.rs`、`task_policy.rs`。
实现 Task、Step、Budget、Task Execution Context。

明确区分：**Task 是业务执行单元，Run 是执行追踪单元，Step 是任务中的具体操作**，三者不能混同。
所有任务关联 `root_run_id`，支持 `parent_run_id`。

```rust
pub struct BrowserTask {
    pub id: String,
    pub root_run_id: String,
    pub parent_run_id: Option<String>,
    pub goal: String,
    pub status: BrowserTaskStatus,
    pub max_steps: u32,
    pub current_step: u32,
    pub max_runtime_seconds: u64,
    pub max_tabs: u32,
    pub created_at: i64,
    pub updated_at: i64,
}

pub struct BrowserTaskStep {
    pub id: String,
    pub task_id: String,
    pub sequence: u32,
    pub action: String,
    pub input: serde_json::Value,
    pub output: Option<serde_json::Value>,
    pub status: StepStatus,
    pub snapshot_id: Option<String>,
    pub navigation_id: Option<String>,
}
```

## 5. Tool Contract

在现有 browser_read_page / browser_navigate / browser_click / browser_fill 之外新增：

- browser_task_create
- browser_task_get
- browser_task_list
- browser_task_pause
- browser_task_resume
- browser_task_cancel
- browser_task_approve
- browser_task_get_result

要求：每个工具版本化 JSON Schema；禁止任意动态参数与不受限制执行入口；
所有动作最终通过现有 Action Engine，任务工具不得绕过动作安全引擎。

## 6. Planner

实现：Goal Parsing、Task Planning、Step Dependencies、Expected Results、Risk Estimation、
Budget Estimation、Task Validation。Planner 不直接操作 WebView。

## 7. Executor / Scheduler

实现：Step Scheduling、Action Execution、Snapshot Retrieval、Result Verification、
Retry、Timeout、Cancellation、Pause、Resume。每一步持久化执行状态。

## 8. Recovery

恢复时必须检查（不能只把状态改回 RUNNING）：
1. 原标签是否还存在；2. WebView 是否有效；3. 当前 URL 是否改变；
4. 原 Snapshot 是否过期；5. 是否有未确认结果的动作；6. 是否需要重新审批。
**不确定动作结果时禁止盲目重放。**

## 9. Budget & Policy（初始默认值，后端强制，不能只放 Prompt）

| 参数 | 初始值 |
| --- | --- |
| 单任务最大步骤 | 20 |
| 单任务运行时间 | 600s |
| 单任务最大标签 | 5 |
| 并发浏览器任务 | 3 |
| 页面快照大小 | 256 KB |
| 单步骤重试 | 2 |
| 人工审批等待 | 300s |

另加：最大模型 Token 消耗、最大任务成本、最大下载大小、最大页面读取量、最大连续失败次数。

## 10. UI

Task List、Task Detail、Step Timeline、Current Browser Tab、Snapshot Preview、
Approval Queue、Budget Usage、Pause/Resume/Cancel、Result Viewer。全部连接真实后端数据。

## 11. 测试

Task State Machine / Planner / Executor / Scheduler / Budget / Approval / Recovery /
Duplicate Action / Navigation Change / WebView Crash。
保持 Rust 103、前端 167 不回退。

## 12. 验收

真实任务链路：用户提出目标 → Agent 规划 → 创建 Task → 执行步骤 → 获取 Snapshot →
受控操作 → 验证结果 → 暂停/恢复 → 完成报告。
必须验证任务中断后可恢复，且不会重复执行具有副作用的动作。
完成后更新 `docs/desktop/browser-task-runtime.md`（API 契约、状态机、数据结构、测试报告、已知限制）。
不得将未实现的能力标记为完成。

## 13. 任务状态机

```
CREATED → PLANNING → READY → RUNNING ─┬→ COMPLETED
                ↑                     ├→ FAILED
                │                     ├→ CANCELLED
              PAUSED ←──(resume)──────┤
                │                     └→ WAITING_APPROVAL ──(approve/deny)──→ RUNNING
              RECOVERING ←──(崩溃/中断后检查)
NEEDS_USER_INPUT：需要用户补充信息时挂起
```
