//! BW-06-04/05：任务执行器 / 调度器 / 恢复。
//!
//! 每个任务对应一个 `tauri::async_runtime` 循环：加锁读取任务状态 → 决定
//! 下一步 → 释放锁执行异步动作 → 再加锁持久化结果。所有页面动作都通过
//! `execute_agent_tool` 走既有的 URL 策略、DNS 预检与 Action Engine，
//! 执行器本身没有任何绕过安全层的通道。
//!
//! 暂停 / 恢复 / 取消 / 审批只改任务状态并广播事件，循环在每个检查点轮询
//! 状态，因此不需要额外的线程信令，也不会出现「改了状态但没人看」的悬空。

use std::sync::Mutex;
use std::time::Duration;

use serde_json::{json, Value};
use tauri::{AppHandle, Emitter};

use super::actions;
use super::commands::execute_agent_tool_with_provider;
use super::core::{BrowserManager, BrowserState};
use super::risk;
use super::snapshot::ELEMENT_TTL_MS;
use super::store::{new_id, now_ms, AuditEntry};
use super::task::BrowserTask;
use super::task_policy::{check_runtime, BudgetCheck};
use super::task_repository;
use super::task_state::{BrowserTaskStatus, PendingApproval};
use super::task_step::StepStatus;
use super::url_policy::same_document;

/// 已启动执行循环的任务 ID，防止同一任务被并发跑两份。
static TASK_LOOPS: Mutex<Vec<String>> = Mutex::new(Vec::new());

/// 单步骤等待上限（毫秒）。超时后副作用步骤按「结果不确定」处理。
const STEP_TIMEOUT_MS: u64 = 45_000;
/// 轮询间隔。
const POLL_MS: u64 = 400;

/// 查询某任务是否已有执行循环在跑（供 UI 与排障；start 内部用 claim 幂等保护）。
#[allow(dead_code)]
pub fn is_running(task_id: &str) -> bool {
    TASK_LOOPS
        .lock()
        .map(|loops| loops.iter().any(|id| id == task_id))
        .unwrap_or(false)
}

fn claim(task_id: &str) -> bool {
    TASK_LOOPS
        .lock()
        .map(|mut loops| {
            if loops.iter().any(|id| id == task_id) {
                false
            } else {
                loops.push(task_id.to_string());
                true
            }
        })
        .unwrap_or(false)
}

fn release(task_id: &str) {
    if let Ok(mut loops) = TASK_LOOPS.lock() {
        loops.retain(|id| id != task_id);
    }
}

/// 启动任务执行循环；同一任务重复调用是幂等的。
pub fn start(state: BrowserState, task_id: String) {
    if !claim(&task_id) {
        return;
    }
    tauri::async_runtime::spawn(async move {
        let app = state.manager.lock().map(|manager| manager.app.clone()).ok();
        let Some(app) = app else {
            release(&task_id);
            return;
        };
        run_loop(state, app, task_id).await;
    });
}

enum Decision {
    Stop,
    Sleep,
    Run(Job),
}

struct Job {
    sequence: u32,
    action: String,
    input: Value,
    tab_id: Option<String>,
    snapshot_id: Option<String>,
    approval_id: Option<String>,
    /// BRT-04：任务绑定的后端，页面动作据此派发（运行中不变）。
    provider: String,
}

/// 任务状态落盘并广播。调用方必须先结束对 `manager.store` 的借用。
fn flush(manager: &mut BrowserManager, task_id: &str) {
    let payload = task_repository::get(&manager.store, task_id).map(|task| json!({ "task": task }));
    manager.persist();
    if let Some(payload) = payload {
        let _ = manager.app.emit("browser-task", payload);
    }
}

async fn run_loop(state: BrowserState, app: AppHandle, task_id: String) {
    loop {
        let decision = {
            match state.manager.lock() {
                Ok(mut manager) => decide(&mut manager, &task_id),
                Err(_) => break,
            }
        };
        match decision {
            Decision::Stop => break,
            Decision::Sleep => {
                tokio::time::sleep(Duration::from_millis(POLL_MS)).await;
            }
            Decision::Run(job) => {
                let outcome = run_job(&state, &app, &job).await;
                if let Ok(mut manager) = state.manager.lock() {
                    record_outcome(&mut manager, &task_id, &job, outcome);
                }
            }
        }
    }
    // BRT-08：Chrome 后端任务终态后采集并发布证据（旁路语义，失败不影响任务）。
    let terminal = state.manager.lock().ok().and_then(|manager| {
        task_repository::get(&manager.store, &task_id)
            .filter(|task| {
                matches!(
                    task.status,
                    BrowserTaskStatus::Completed | BrowserTaskStatus::Failed
                )
            })
            .cloned()
    });
    if let Some(task) = terminal {
        let app_for_evidence = app.clone();
        let state_for_evidence = state.clone();
        tauri::async_runtime::spawn(async move {
            super::evidence::publish_for_task(&app_for_evidence, &state_for_evidence, &task).await;
        });
    }
    release(&task_id);
}

/// 在持锁状态下推进状态机；返回本轮要执行的步骤。
fn decide(manager: &mut BrowserManager, task_id: &str) -> Decision {
    if task_repository::get(&manager.store, task_id).is_none() {
        return Decision::Stop;
    }
    let status = manager
        .store
        .tasks
        .iter()
        .find(|task| task.id == task_id)
        .map(|task| task.status)
        .unwrap();
    match status {
        BrowserTaskStatus::Paused
        | BrowserTaskStatus::WaitingApproval
        | BrowserTaskStatus::NeedsUserInput => {
            // 挂起态也要检查审批超时，否则审批队列会永久卡住。
            check_approval_timeout(manager, task_id);
            Decision::Sleep
        }
        BrowserTaskStatus::Recovering => {
            apply_recovery(manager, task_id);
            Decision::Sleep
        }
        BrowserTaskStatus::Created | BrowserTaskStatus::Planning | BrowserTaskStatus::Ready => {
            // 创建流程会直接推进到 Running；这里出现说明状态被外部改写，保守挂起。
            Decision::Sleep
        }
        BrowserTaskStatus::Completed | BrowserTaskStatus::Failed | BrowserTaskStatus::Cancelled => {
            Decision::Stop
        }
        BrowserTaskStatus::Running => decide_running(manager, task_id),
    }
}

fn decide_running(manager: &mut BrowserManager, task_id: &str) -> Decision {
    // 第一步：只读快照任务状态，计算本轮动作，避免与后续可变借用冲突。
    let plan = {
        let task = match task_repository::get(&manager.store, task_id) {
            Some(task) => task,
            None => return Decision::Stop,
        };
        let now = now_ms();
        let started = task.started_at.unwrap_or(task.created_at);
        if let BudgetCheck::Exceeded(message) =
            check_runtime(&task.budget, &task.usage, started, now)
        {
            Some(RunningPlan::BudgetExceeded(message))
        } else if let Some(step) = task
            .steps
            .iter()
            .find(|step| step.status == StepStatus::WaitingApproval)
        {
            let pending = task.pending_approval.clone();
            let tab_id = task.tab_ids.first().cloned();
            let snapshot_id = task.last_snapshot_id.clone();
            Some(RunningPlan::AwaitingStep {
                sequence: step.sequence,
                action: step.action.clone(),
                input: step.input.clone(),
                tab_id,
                snapshot_id,
                pending,
                provider: task.provider.clone(),
            })
        } else if let Some(step) = task.next_pending_step() {
            Some(RunningPlan::NextStep {
                sequence: step.sequence,
                action: step.action.clone(),
                input: step.input.clone(),
                tab_id: task.tab_ids.first().cloned(),
                snapshot_id: task.last_snapshot_id.clone(),
                max_tabs: task.budget.max_tabs,
                has_tabs: !task.tab_ids.is_empty(),
                provider: task.provider.clone(),
            })
        } else {
            let settled = task.all_steps_settled();
            let failed = task
                .steps
                .iter()
                .any(|step| matches!(step.status, StepStatus::Failed | StepStatus::Uncertain));
            Some(RunningPlan::Settled { settled, failed })
        }
    };

    match plan {
        None => Decision::Stop,
        Some(RunningPlan::BudgetExceeded(message)) => {
            finish(manager, task_id, BrowserTaskStatus::Failed, Some(message));
            Decision::Stop
        }
        Some(RunningPlan::Settled { settled, failed }) => {
            if !settled {
                return Decision::Sleep;
            }
            let status = if failed {
                BrowserTaskStatus::Failed
            } else {
                BrowserTaskStatus::Completed
            };
            finish(manager, task_id, status, None);
            Decision::Stop
        }
        Some(RunningPlan::AwaitingStep {
            sequence,
            action,
            input,
            tab_id,
            snapshot_id,
            pending,
            provider,
        }) => {
            let Some(pending) = pending else {
                return Decision::Sleep;
            };
            if pending.step_id != format!("{task_id}_s{sequence}") || pending.approval_id.is_none()
            {
                return Decision::Sleep;
            }
            let approval_id = pending.approval_id.clone().unwrap();
            {
                let task = task_repository::get_mut(&mut manager.store, task_id).unwrap();
                if let Some(step) = task.step_mut(sequence) {
                    step.begin_attempt();
                }
                task.current_step = sequence;
                task.usage.action_executions += 1;
                task.touch();
            }
            flush(manager, task_id);
            Decision::Run(Job {
                sequence,
                action,
                input,
                tab_id,
                snapshot_id,
                approval_id: Some(approval_id),
                provider,
            })
        }
        Some(RunningPlan::NextStep {
            sequence,
            action,
            mut input,
            tab_id,
            snapshot_id,
            max_tabs,
            has_tabs,
            provider,
        }) => {
            // 副作用步骤先做只读预检（元素、风险、审批），预检不通过不会触达页面。
            if matches!(action.as_str(), "click" | "fill") {
                match precheck_action(manager, task_id, sequence, &action, &mut input) {
                    Precheck::Proceed => {}
                    Precheck::AwaitApproval => return Decision::Sleep,
                    Precheck::Reject(message) => {
                        fail_step(manager, task_id, sequence, &message);
                        return Decision::Sleep;
                    }
                }
            }
            // read_page 是快照的生产步骤，不能反过来要求已有快照
            // （BW-11 的 macOS GUI E2E 未执行任务链路，该缺陷由 BRT-02 真实验证暴露）。
            if matches!(action.as_str(), "click" | "fill" | "verify") && snapshot_id.is_none() {
                fail_step(
                    manager,
                    task_id,
                    sequence,
                    "任务还没有可用快照，请先安排 read_page 步骤",
                );
                return Decision::Sleep;
            }
            if action == "navigate" && !has_tabs && max_tabs == 0 {
                fail_step(manager, task_id, sequence, "任务标签数预算为 0");
                return Decision::Sleep;
            }
            {
                let task = task_repository::get_mut(&mut manager.store, task_id).unwrap();
                if let Some(step) = task.step_mut(sequence) {
                    step.begin_attempt();
                }
                task.current_step = sequence;
                task.usage.action_executions += 1;
                task.touch();
            }
            flush(manager, task_id);
            Decision::Run(Job {
                sequence,
                action,
                input,
                tab_id,
                snapshot_id,
                approval_id: None,
                provider,
            })
        }
    }
}

enum RunningPlan {
    BudgetExceeded(String),
    AwaitingStep {
        sequence: u32,
        action: String,
        input: Value,
        tab_id: Option<String>,
        snapshot_id: Option<String>,
        pending: Option<PendingApproval>,
        provider: String,
    },
    NextStep {
        sequence: u32,
        action: String,
        input: Value,
        tab_id: Option<String>,
        snapshot_id: Option<String>,
        max_tabs: u32,
        has_tabs: bool,
        provider: String,
    },
    Settled {
        settled: bool,
        failed: bool,
    },
}

enum Precheck {
    Proceed,
    AwaitApproval,
    Reject(String),
}

/// 把步骤里的 ref 变成当前快照里的真实元素引用。
///
/// Chrome DevTools 的 accessibility uid 会随快照重新编号，跨快照不能把
/// `7_4` 当作稳定名称。任务创建时又无法先读一次页面再写后续 click 的
/// ref，因此允许 `name:<可访问名称>`：只在该快照恰有一个同名元素时解析，
/// 并把解析后的 ref 写回步骤与本次输入。其余情况下保持原样走严格校验。
fn resolve_step_ref(
    snapshot: &super::snapshot::BrowserSnapshot,
    requested: &str,
) -> Option<String> {
    if snapshot.elements.iter().any(|element| element.ref_id == requested) {
        return Some(requested.to_string());
    }
    let name = requested.strip_prefix("name:")?.trim();
    if name.is_empty() {
        return None;
    }
    let mut matches = snapshot
        .elements
        .iter()
        .filter(|element| element.name.trim() == name);
    let first = matches.next()?;
    if matches.next().is_some() {
        return None;
    }
    Some(first.ref_id.clone())
}

/// 执行前只读校验：快照存在、元素有效、风险分级。
/// High 风险会登记待审批并把任务置为 WaitingApproval。
fn precheck_action(
    manager: &mut BrowserManager,
    task_id: &str,
    sequence: u32,
    action: &str,
    input: &mut Value,
) -> Precheck {
    let (tab_id, snapshot_id, requested_ref, value, provider) = {
        let task = match task_repository::get(&manager.store, task_id) {
            Some(task) => task,
            None => return Precheck::Reject("任务不存在".to_string()),
        };
        let Some(tab_id) = task.tab_ids.first().cloned() else {
            return Precheck::Reject("任务没有可用标签页".to_string());
        };
        let Some(snapshot_id) = task.last_snapshot_id.clone() else {
            return Precheck::Reject("缺少可用快照".to_string());
        };
        let Some(ref_id) = input.get("ref").and_then(Value::as_str) else {
            return Precheck::Reject("步骤缺少 ref".to_string());
        };
        let value = input
            .get("text")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        (
            tab_id,
            snapshot_id,
            ref_id.to_string(),
            value,
            task.provider.clone(),
        )
    };
    let ref_id = {
        let Some(snapshot) = manager.snapshots.get(&snapshot_id) else {
            return Precheck::Reject("快照不存在或已过期".to_string());
        };
        resolve_step_ref(snapshot, &requested_ref).unwrap_or(requested_ref.clone())
    };
    if ref_id != requested_ref {
        if let Some(object) = input.as_object_mut() {
            object.insert("ref".to_string(), Value::String(ref_id.clone()));
        }
        let task = task_repository::get_mut(&mut manager.store, task_id).unwrap();
        if let Some(step) = task.step_mut(sequence) {
            if let Some(object) = step.input.as_object_mut() {
                object.insert("ref".to_string(), Value::String(ref_id.clone()));
            }
        }
    }
    let (current_url, generation, navigation_id) = match manager.tab(&tab_id) {
        Some(tab) => (
            tab.meta.url.clone(),
            tab.generation,
            tab.navigation_id.clone(),
        ),
        // chrome_devtools 的标签页由 ChromeDevToolsProvider 管理，不在
        // WKWebView 的 TabRuntime 注册表里。它的快照自带 URL、代际与导航
        // 标识，预检应读取这些事实；实际执行仍会由 provider 再校验一次。
        None if provider == super::task_tools::CHROME_PROVIDER => {
            let Some(snapshot) = manager.snapshots.get(&snapshot_id) else {
                return Precheck::Reject("快照不存在或已过期".to_string());
            };
            (
                snapshot.url.clone(),
                snapshot.generation,
                snapshot.navigation_id.clone(),
            )
        }
        None => return Precheck::Reject("标签页不存在".to_string()),
    };
    let resolved = match manager.snapshots.get(&snapshot_id) {
        Some(snapshot) => {
            match actions::resolve(
                &tab_id,
                &current_url,
                generation,
                &navigation_id,
                snapshot,
                &ref_id,
                action,
                &value,
            ) {
                Ok(resolved) => resolved,
                Err(error) => return Precheck::Reject(error),
            }
        }
        None => return Precheck::Reject("快照不存在或已过期".to_string()),
    };
    let assessment = risk::classify(action, &resolved.element);
    match assessment.level {
        risk::RiskLevel::Critical => {
            Precheck::Reject(format!("操作被策略禁止：{}", assessment.reason))
        }
        risk::RiskLevel::High => {
            let now = now_ms();
            {
                let task = task_repository::get_mut(&mut manager.store, task_id).unwrap();
                let ttl_ms = task.budget.approval_wait_seconds as i64 * 1_000;
                task.pending_approval = Some(PendingApproval {
                    step_id: format!("{task_id}_s{sequence}"),
                    action_hash: resolved.action_hash.clone(),
                    tab_id: tab_id.clone(),
                    snapshot_id: snapshot_id.clone(),
                    reason: assessment.reason.to_string(),
                    requested_at: now,
                    expires_at: now + ttl_ms,
                    approval_id: None,
                });
                if let Some(step) = task.step_mut(sequence) {
                    step.status = StepStatus::WaitingApproval;
                }
                let _ = task.transition(BrowserTaskStatus::WaitingApproval);
                task.touch();
            }
            flush(manager, task_id);
            Precheck::AwaitApproval
        }
        risk::RiskLevel::Medium => Precheck::Proceed,
    }
}

enum Outcome {
    Done(Value),
    Failed(String),
    /// 动作已派发但结果未知（超时 / 页面关闭 / 无法判定的错误）。
    Uncertain(String),
}

/// 执行一个步骤（不持锁）。
async fn run_job(state: &BrowserState, app: &AppHandle, job: &Job) -> Outcome {
    let (result, uncertain) = match job.action.as_str() {
        "navigate" => {
            let mut args = json!({
                "url": job.input.get("url").and_then(Value::as_str).unwrap_or_default()
            });
            if let Some(tab_id) = &job.tab_id {
                args["tab_id"] = json!(tab_id);
            }
            let (result, uncertain) = call_tool(app, "browser_navigate", args, &job.provider).await;
            if let Ok(value) = &result {
                if let Some(tab_id) = value.get("tabId").and_then(Value::as_str) {
                    wait_for_load(state, tab_id).await;
                }
            }
            (result, uncertain)
        }
        "read_page" => {
            let mut args = json!({});
            if let Some(tab_id) = &job.tab_id {
                args["tab_id"] = json!(tab_id);
            }
            call_tool(app, "browser_read_page", args, &job.provider).await
        }
        "click" | "fill" => {
            let mut args = json!({
                "snapshot_id": job.snapshot_id.clone().unwrap_or_default(),
                "ref": job.input.get("ref").and_then(Value::as_str).unwrap_or_default(),
            });
            if let Some(tab_id) = &job.tab_id {
                args["tab_id"] = json!(tab_id);
            }
            if job.action == "fill" {
                args["text"] = json!(job
                    .input
                    .get("text")
                    .and_then(Value::as_str)
                    .unwrap_or_default());
            }
            if let Some(approval_id) = &job.approval_id {
                args["approval_id"] = json!(approval_id);
            }
            let tool = if job.action == "fill" {
                "browser_fill"
            } else {
                "browser_click"
            };
            call_tool(app, tool, args, &job.provider).await
        }
        "wait" => {
            let ms = job
                .input
                .get("ms")
                .and_then(Value::as_u64)
                .unwrap_or(1_000)
                .min(30_000);
            tokio::time::sleep(Duration::from_millis(ms)).await;
            (Ok(json!({ "status": "waited", "ms": ms })), false)
        }
        "verify" => verify_step(state, job),
        _ => (Err(format!("不支持的步骤动作 {}", job.action)), false),
    };
    match result {
        Ok(value) => Outcome::Done(value),
        Err(error) if uncertain => Outcome::Uncertain(error),
        Err(error) => Outcome::Failed(error),
    }
}

async fn call_tool(
    app: &AppHandle,
    tool: &str,
    arguments: Value,
    provider: &str,
) -> (Result<Value, String>, bool) {
    let call = execute_agent_tool_with_provider(app.clone(), tool, arguments, provider);
    match tokio::time::timeout(Duration::from_millis(STEP_TIMEOUT_MS), call).await {
        Err(_) => (Err(format!("{tool} 执行超时")), true),
        Ok(Err(error)) => {
            let uncertain = error_means_uncertain(&error);
            (Err(error), uncertain)
        }
        Ok(Ok(value)) => (Ok(value), false),
    }
}

/// 导航后等待标签页停止加载，让后续 read_page 拿到稳定快照。
async fn wait_for_load(state: &BrowserState, tab_id: &str) {
    for _ in 0..60 {
        let loading = state
            .manager
            .lock()
            .map(|manager| {
                manager
                    .tab(tab_id)
                    .map(|tab| tab.meta.loading || tab.pending_url.is_some())
                    .unwrap_or(false)
            })
            .unwrap_or(false);
        if !loading {
            return;
        }
        tokio::time::sleep(Duration::from_millis(300)).await;
    }
}

/// 判断错误是否意味着「动作没有真正派发」。命中已知的前置拒绝文案时
/// 可以安全重试；其余（页面关闭、响应超时等）按不确定处理，宁可保守。
fn error_means_uncertain(error: &str) -> bool {
    const SAFE_MARKERS: [&str; 15] = [
        "快照不存在",
        "页面已导航",
        "页面已发生变化",
        "元素引用",
        "目标元素",
        "遮挡",
        "只读",
        "不可编辑",
        "不是可填写",
        "审批",
        "令牌",
        "策略禁止",
        "标签页不存在",
        "还没有加载",
        "填写内容超过",
    ];
    !SAFE_MARKERS.iter().any(|marker| error.contains(marker))
}

fn verify_step(state: &BrowserState, job: &Job) -> (Result<Value, String>, bool) {
    let needle = job
        .input
        .get("contains")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_lowercase();
    let snapshot_id = job.snapshot_id.clone().unwrap_or_default();
    let manager = match state.manager.lock() {
        Ok(manager) => manager,
        Err(_) => return (Err("浏览器状态不可用".to_string()), false),
    };
    let Some(snapshot) = manager.snapshots.get(&snapshot_id) else {
        return (Err("快照不存在或已过期".to_string()), false);
    };
    let haystack = format!(
        "{} {}",
        snapshot.text.to_lowercase(),
        snapshot
            .elements
            .iter()
            .map(|element| element.name.clone())
            .collect::<Vec<_>>()
            .join(" ")
            .to_lowercase()
    );
    if needle.is_empty() || haystack.contains(&needle) {
        (
            Ok(json!({ "status": "verified", "snapshotId": snapshot_id })),
            false,
        )
    } else {
        (
            Err(format!("结果验证失败：页面内容不包含「{}」", needle)),
            false,
        )
    }
}

/// 步骤执行后落账：更新步骤、任务用量、快照引用，并处理重试预算。
fn record_outcome(manager: &mut BrowserManager, task_id: &str, job: &Job, outcome: Outcome) {
    let snapshot_limit = manager
        .store
        .tasks
        .iter()
        .find(|task| task.id == task_id)
        .map(|task| task.budget.max_snapshot_bytes as usize);
    {
        let task = match task_repository::get_mut(&mut manager.store, task_id) {
            Some(task) => task,
            None => return,
        };
        // 任务可能已被取消/暂停，结果仍要记录，但不再推进状态。
        match outcome {
            Outcome::Done(value) => {
                let oversized = if job.action == "read_page" {
                    value
                        .get("elements")
                        .map(|elements| {
                            serde_json::to_string(&json!({"e": elements}))
                                .map(|text| text.len())
                                .unwrap_or(0)
                                > snapshot_limit.unwrap_or(usize::MAX)
                        })
                        .unwrap_or(false)
                } else {
                    false
                };
                if oversized {
                    if let Some(step) = task.step_mut(job.sequence) {
                        step.fail("页面快照超过预算大小，请缩小读取范围");
                    }
                    task.usage.consecutive_failures += 1;
                } else {
                    if let Some(step) = task.step_mut(job.sequence) {
                        step.complete(value.clone());
                        if let Some(snapshot_id) = value.get("snapshotId").and_then(Value::as_str) {
                            step.snapshot_id = Some(snapshot_id.to_string());
                        }
                    }
                    task.usage.consecutive_failures = 0;
                    apply_step_effects(task, &value);
                    verify_expectation(task, job.sequence, &value);
                }
            }
            Outcome::Failed(error) => {
                let (retries, side_effect) = task
                    .step(job.sequence)
                    .map(|step| (step.attempts, step.side_effect))
                    .unwrap_or((0, false));
                let max_retries = task.budget.max_retries_per_step;
                let step = task.step_mut(job.sequence).unwrap();
                if !side_effect && retries <= max_retries {
                    // 无副作用步骤失败：回到 Pending 让调度重试。
                    step.status = StepStatus::Pending;
                    step.last_error = Some(error);
                } else {
                    step.fail(&error);
                }
                task.usage.consecutive_failures += 1;
            }
            Outcome::Uncertain(error) => {
                mark_uncertain_outcome(task, job.sequence, &error);
            }
        }
        task.touch();
    }
    flush(manager, task_id);
}

/// 一次已派发但未拿到确定回执的副作用步骤：保留原尝试次数，任务停下等人工确认。
fn mark_uncertain_outcome(task: &mut BrowserTask, sequence: u32, error: &str) {
    if let Some(step) = task.step_mut(sequence) {
        step.mark_uncertain(&format!("动作结果不确定：{error}"));
        task.uncertain_step_id = Some(step.id.clone());
    }
    task.usage.consecutive_failures += 1;
    // 不确定步骤必须人工确认，任务挂起等待用户。
    let _ = task.transition(BrowserTaskStatus::NeedsUserInput);
    task.error = Some(format!(
        "步骤 {sequence} 结果不确定，已停止自动执行：{error}"
    ));
}

/// 期望结果校验（可选）：input.expect.contains。
fn verify_expectation(task: &mut BrowserTask, sequence: u32, value: &Value) {
    let needle = match task
        .step(sequence)
        .and_then(|step| step.input.get("expect"))
        .and_then(|expect| expect.get("contains"))
        .and_then(Value::as_str)
    {
        Some(needle) => needle.to_lowercase(),
        None => return,
    };
    let text = serde_json::to_string(value)
        .unwrap_or_default()
        .to_lowercase();
    if !text.contains(&needle) {
        if let Some(step) = task.step_mut(sequence) {
            step.mark_uncertain(&format!("期望结果未出现：{needle}"));
            task.uncertain_step_id = Some(step.id.clone());
        }
        task.usage.consecutive_failures += 1;
    }
}

/// 把步骤输出里携带的页面状态同步到任务（快照引用、URL、标签页、用量）。
fn apply_step_effects(task: &mut BrowserTask, value: &Value) {
    // browser_click / browser_fill 返回内嵌 snapshot；browser_read_page 直接返回快照对象。
    let snapshot = if value.get("snapshotId").is_some() {
        Some(value)
    } else {
        value.get("snapshot")
    };
    if let Some(snapshot) = snapshot {
        let bytes = serde_json::to_string(snapshot)
            .map(|text| text.len())
            .unwrap_or(0);
        task.usage.page_reads += 1;
        task.usage.page_read_bytes += bytes as u64;
        task.usage.snapshot_bytes = task.usage.snapshot_bytes.max(bytes as u64);
        if let Some(snapshot_id) = snapshot.get("snapshotId").and_then(Value::as_str) {
            task.last_snapshot_id = Some(snapshot_id.to_string());
        }
        if let Some(navigation_id) = snapshot.get("navigationId").and_then(Value::as_str) {
            task.last_navigation_id = Some(navigation_id.to_string());
        }
        if let Some(url) = snapshot.get("url").and_then(Value::as_str) {
            task.last_url = Some(url.to_string());
        }
    }
    if let Some(tab_id) = value.get("tabId").and_then(Value::as_str) {
        if !task.tab_ids.iter().any(|existing| existing == tab_id) {
            task.tab_ids.push(tab_id.to_string());
        }
        task.usage.tabs_opened = task.tab_ids.len() as u32;
    }
    if let Some(url) = value.get("url").and_then(Value::as_str) {
        task.last_url = Some(url.to_string());
    }
}

fn fail_step(manager: &mut BrowserManager, task_id: &str, sequence: u32, message: &str) {
    {
        let task = match task_repository::get_mut(&mut manager.store, task_id) {
            Some(task) => task,
            None => return,
        };
        if let Some(step) = task.step_mut(sequence) {
            step.fail(message);
        }
        task.usage.consecutive_failures += 1;
        task.touch();
    }
    flush(manager, task_id);
}

pub fn finish(
    manager: &mut BrowserManager,
    task_id: &str,
    status: BrowserTaskStatus,
    error: Option<String>,
) {
    let audit_entry = {
        let task = match task_repository::get_mut(&mut manager.store, task_id) {
            Some(task) => task,
            None => return,
        };
        // 取消可能已经把状态改掉，这里只允许合法迁移。
        if !task.status.can_transition_to(status) {
            return;
        }
        if error.is_some() {
            task.error = error;
        }
        let _ = task.transition(status);
        task.result = Some(task.summary());
        task.pending_approval = None;
        task.touch();
        AuditEntry {
            id: new_id("au"),
            tab_id: task.tab_ids.first().cloned().unwrap_or_default(),
            action: "task_finish".to_string(),
            target: task.id.clone(),
            snapshot_id: String::new(),
            action_hash: String::new(),
            approval_id: String::new(),
            actor: "agent".to_string(),
            result: status.as_str().to_string(),
            created_at: now_ms(),
        }
    };
    manager.audit(audit_entry);
    flush(manager, task_id);
}

fn check_approval_timeout(manager: &mut BrowserManager, task_id: &str) {
    let expired = manager
        .store
        .tasks
        .iter()
        .find(|task| task.id == task_id)
        .and_then(|task| task.pending_approval.as_ref())
        .map(|pending| pending.expires_at < now_ms() && pending.approval_id.is_none())
        .unwrap_or(false);
    if !expired {
        return;
    }
    {
        let task = task_repository::get_mut(&mut manager.store, task_id).unwrap();
        let step_id = task.pending_approval.as_ref().map(|p| p.step_id.clone());
        task.pending_approval = None;
        if let Some(step_id) = step_id {
            if let Some(step) = task.steps.iter_mut().find(|step| step.id == step_id) {
                step.fail("等待人工审批超时");
            }
        }
        let _ = task.transition(BrowserTaskStatus::Failed);
        task.error = Some("等待人工审批超时，任务终止".to_string());
        task.touch();
    }
    flush(manager, task_id);
}

/// BW-06-05：恢复检查。不能只把状态改回 Running，必须逐项核对
/// 标签、WebView、URL、快照、在途动作与审批有效性。
fn apply_recovery(manager: &mut BrowserManager, task_id: &str) {
    let facts = {
        let task = match task_repository::get(&manager.store, task_id) {
            Some(task) => task,
            None => return,
        };
        let tab_id = task.tab_ids.first().cloned();
        let tab = tab_id.as_deref().and_then(|id| manager.tab(id));
        let running_step = task
            .steps
            .iter()
            .find(|step| step.status == StepStatus::Running)
            .map(|step| (step.sequence, step.action.clone(), step.side_effect));
        let waiting_step = task
            .steps
            .iter()
            .find(|step| step.status == StepStatus::WaitingApproval)
            .map(|step| step.sequence);
        let snapshot_valid = task
            .last_snapshot_id
            .as_ref()
            .map(|id| {
                manager
                    .snapshots
                    .get(id)
                    .map(|snapshot| now_ms() - snapshot.captured_at <= ELEMENT_TTL_MS)
                    .unwrap_or(false)
            })
            .unwrap_or(false);
        RecoveryFacts {
            tab_alive: tab
                .map(|tab| tab.webview.is_some() && !tab.crashed)
                .unwrap_or(false),
            current_url: tab.map(|tab| tab.meta.url.clone()).unwrap_or_default(),
            last_url: task.last_url.clone(),
            snapshot_valid,
            running_step,
            waiting_step,
            pending: task.pending_approval.clone(),
        }
    };

    if let Some((sequence, action, side_effect)) = facts.running_step {
        {
            let task = task_repository::get_mut(&mut manager.store, task_id).unwrap();
            let step = task.step_mut(sequence).unwrap();
            if side_effect {
                // 副作用动作在途时中断：结果未知，禁止盲目重放。
                step.mark_uncertain("任务中断时该动作已派发，结果不确定");
                task.uncertain_step_id = Some(step.id.clone());
                let _ = task.transition(BrowserTaskStatus::NeedsUserInput);
                task.error = Some(format!(
                    "步骤 {sequence}（{action}）中断时结果不确定，需人工确认后恢复"
                ));
                task.touch();
            } else {
                // 只读动作可安全重放。
                step.status = StepStatus::Pending;
                let _ = task.transition(BrowserTaskStatus::Running);
                task.touch();
            }
        }
        flush(manager, task_id);
        return;
    }

    if let Some(pending) = facts.pending {
        {
            let task = task_repository::get_mut(&mut manager.store, task_id).unwrap();
            if pending.expires_at < now_ms() && pending.approval_id.is_none() {
                if let Some(sequence) = facts.waiting_step {
                    if let Some(step) = task.step_mut(sequence) {
                        step.fail("恢复时发现审批等待已过期");
                    }
                }
                task.pending_approval = None;
                let _ = task.transition(BrowserTaskStatus::Failed);
                task.error = Some("审批等待过期".to_string());
            } else if !facts.snapshot_valid {
                if let Some(sequence) = facts.waiting_step {
                    if let Some(step) = task.step_mut(sequence) {
                        step.fail("恢复时页面已变化，原审批失效");
                    }
                }
                task.pending_approval = None;
                let _ = task.transition(BrowserTaskStatus::NeedsUserInput);
                task.error = Some("页面已变化，高风险步骤需要重新审批".to_string());
            } else {
                // 审批仍有效：回到等待状态，令牌保留。
                let _ = task.transition(BrowserTaskStatus::WaitingApproval);
            }
            task.touch();
        }
        flush(manager, task_id);
        return;
    }

    let url_changed = facts
        .last_url
        .as_deref()
        .map(|last| !same_document(last, &facts.current_url))
        .unwrap_or(false);
    {
        let task = task_repository::get_mut(&mut manager.store, task_id).unwrap();
        if !facts.tab_alive {
            task.tab_ids.clear();
            task.last_snapshot_id = None;
            task.last_navigation_id = None;
        }
        if !facts.tab_alive || url_changed || !facts.snapshot_valid {
            task.last_snapshot_id = None;
            task.last_navigation_id = None;
            let needs_page = task
                .next_pending_step()
                .map(|step| matches!(step.action.as_str(), "click" | "fill" | "verify"))
                .unwrap_or(false);
            if needs_page {
                let _ = task.transition(BrowserTaskStatus::NeedsUserInput);
                task.error = Some(
                    "页面状态已变化（标签关闭 / 导航 / 快照过期），元素引用失效，需要重新规划"
                        .to_string(),
                );
            } else {
                let _ = task.transition(BrowserTaskStatus::Running);
            }
        } else {
            let _ = task.transition(BrowserTaskStatus::Running);
        }
        task.touch();
    }
    flush(manager, task_id);
}

struct RecoveryFacts {
    tab_alive: bool,
    current_url: String,
    last_url: Option<String>,
    snapshot_valid: bool,
    running_step: Option<(u32, String, bool)>,
    waiting_step: Option<u32>,
    pending: Option<PendingApproval>,
}

/// 任务取消时把未落定的步骤标记为 Skipped。
pub fn skip_unsettled(task: &mut BrowserTask) {
    for step in &mut task.steps {
        if !step.status.is_settled() && step.status != StepStatus::Uncertain {
            step.status = StepStatus::Skipped;
            step.finished_at = Some(now_ms());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{error_means_uncertain, mark_uncertain_outcome, resolve_step_ref};
    use crate::browser::snapshot::{BrowserElement, BrowserSnapshot};
    use crate::browser::task::BrowserTask;
    use crate::browser::task_policy::TaskBudget;
    use crate::browser::task_state::BrowserTaskStatus;
    use crate::browser::task_step::{BrowserTaskStep, StepStatus};

    fn element(ref_id: &str, name: &str) -> BrowserElement {
        BrowserElement {
            ref_id: ref_id.to_string(),
            role: "button".to_string(),
            name: name.to_string(),
            tag_name: "button".to_string(),
            input_type: String::new(),
            placeholder: String::new(),
            visible: true,
            enabled: true,
            editable: false,
            dom_path: ref_id.to_string(),
        }
    }

    fn snapshot(elements: Vec<BrowserElement>) -> BrowserSnapshot {
        BrowserSnapshot {
            snapshot_id: "s1".to_string(),
            tab_id: "cs1".to_string(),
            navigation_id: "nav1".to_string(),
            url: "https://example.test/".to_string(),
            title: "counter".to_string(),
            captured_at: 1,
            generation: 0,
            text: String::new(),
            elements,
            omitted: 0,
        }
    }

    #[test]
    fn step_ref_keeps_a_direct_snapshot_ref() {
        let snap = snapshot(vec![element("7_4", "加一")]);
        assert_eq!(resolve_step_ref(&snap, "7_4"), Some("7_4".to_string()));
    }

    #[test]
    fn step_ref_resolves_a_unique_name_despite_changing_uid() {
        let before = snapshot(vec![element("7_4", "加一"), element("7_5", "减一")]);
        let after = snapshot(vec![element("9_2", "加一"), element("9_3", "减一")]);
        assert_eq!(resolve_step_ref(&before, "name:加一"), Some("7_4".to_string()));
        assert_eq!(resolve_step_ref(&after, "name:加一"), Some("9_2".to_string()));
        assert_eq!(resolve_step_ref(&after, "name:不存在"), None);
    }

    #[test]
    fn step_ref_refuses_an_ambiguous_or_empty_name() {
        let ambiguous = snapshot(vec![element("7_4", "删除"), element("7_5", "删除")]);
        assert_eq!(resolve_step_ref(&ambiguous, "name:删除"), None);
        assert_eq!(resolve_step_ref(&ambiguous, "name:"), None);
    }

    #[test]
    fn r07_lost_click_response_is_uncertain_and_cannot_dispatch_a_second_submit() {
        // A submit button is a click step. If the tool call times out (or the
        // response is lost after dispatch), the error is not a pre-dispatch
        // validation failure: the page may already have accepted the form.
        assert!(error_means_uncertain("browser_click 执行超时"));
        assert!(error_means_uncertain("发送失败：connection closed before response"));

        let mut step = BrowserTaskStep::new("t1", 2, "click", serde_json::json!({"ref": "e1"}));
        step.begin_attempt();
        step.mark_uncertain("动作结果不确定：browser_click 执行超时");
        assert_eq!(step.status, StepStatus::Uncertain);
        assert_eq!(step.attempts, 1);
        assert!(!step.can_replay());

        // Simulate the scheduler seeing this step after a restart: only a
        // replayable step is dispatched; this submit stays frozen at count 1.
        let mut submits = 1;
        if step.can_replay() {
            submits += 1;
        }
        assert_eq!(submits, 1);
    }

    #[test]
    fn r07_pre_dispatch_validation_failures_are_not_treated_as_uncertain() {
        assert!(!error_means_uncertain("目标元素不可见"));
        assert!(!error_means_uncertain("策略禁止访问该页面"));
        assert!(!error_means_uncertain("审批未通过"));
    }

    #[test]
    fn r07_uncertain_click_parks_the_task_without_a_second_attempt() {
        let mut task = BrowserTask::new("submit the form once", "run-r07", None, TaskBudget::default());
        task.status = BrowserTaskStatus::Running;
        let task_id = task.id.clone();
        let mut step = BrowserTaskStep::new(&task_id, 1, "click", serde_json::json!({"ref": "submit"}));
        step.begin_attempt();
        task.steps.push(step);

        mark_uncertain_outcome(&mut task, 1, "browser_click 执行超时");

        assert_eq!(task.status, BrowserTaskStatus::NeedsUserInput);
        assert_eq!(task.uncertain_step_id, Some(format!("{task_id}_s1")));
        assert_eq!(task.step(1).unwrap().status, StepStatus::Uncertain);
        assert_eq!(task.step(1).unwrap().attempts, 1);
        assert!(!task.step(1).unwrap().can_replay());
        assert!(task.error.as_deref().unwrap_or_default().contains("结果不确定"));
        assert!(task.has_uncertain_step());
        assert!(task.next_pending_step().is_none());
    }
}
