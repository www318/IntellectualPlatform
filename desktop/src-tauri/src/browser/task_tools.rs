//! BW-06-02：任务工具服务层。
//!
//! 8 个 `browser_task_*` 工具与前端 Tauri 命令共用这里的实现，保证
//! Agent 与用户看到的任务语义完全一致。所有页面动作最终仍由执行器经
//! Action Engine 派发，工具层本身不触碰 WebView。

use std::time::Duration;

use serde_json::{json, Value};
use tauri::Emitter;

use super::core::BrowserState;
use super::executor;
use super::planner;
use super::store::{new_id, now_ms, AuditEntry};
use super::task::BrowserTask;
use super::task_policy::{TaskBudget, MAX_CONCURRENT_TASKS};
use super::task_repository;
use super::task_state::BrowserTaskStatus;
use super::task_step::StepStatus;

/// 工具契约版本，随结果返回，便于网关侧做 schema 演进。
/// 1.1.0：`browser_task_create` 新增可选 `provider` 参数（BRT-04 任务级后端选择）。
pub const TASK_TOOL_SCHEMA_VERSION: &str = "1.1.0";

/// 默认后端：Tauri 原生子 WebView（macOS 为 WKWebView）。
pub const DEFAULT_PROVIDER: &str = "tauri_webview";
/// Chrome DevTools MCP 后端（独立 Chrome 实例，出口强制）。
pub const CHROME_PROVIDER: &str = "chrome_devtools";

/// Chrome 后端可用性轻量检查（不启动进程）：Chrome 二进制存在，且
/// vendor 固定安装或 npx 至少其一可用。完整健康检查在首次工具调用时由
/// Provider 连接执行，失败以 BackendUnavailable 错误上抛。
pub fn chrome_provider_available() -> bool {
    let chrome =
        std::path::Path::new("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome");
    if !chrome.exists() {
        return false;
    }
    let vendor = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../vendor/chrome-devtools-mcp/node_modules/.bin/chrome-devtools-mcp");
    if vendor.exists() || std::env::var("IPX_CHROME_DEVTOOLS_MCP_BIN").is_ok() {
        return true;
    }
    // npx 是否存在（PATH 检查，不执行）。
    std::env::var_os("PATH")
        .is_some_and(|paths| std::env::split_paths(&paths).any(|dir| dir.join("npx").exists()))
}

/// 后端参数校验（纯函数，便于单测）：未知值拒绝，chrome 需可用性通过。
pub fn validate_provider_choice(
    requested: Option<&str>,
    chrome_available: bool,
) -> Result<String, String> {
    match requested {
        None | Some(DEFAULT_PROVIDER) => Ok(DEFAULT_PROVIDER.to_string()),
        Some(CHROME_PROVIDER) if chrome_available => Ok(CHROME_PROVIDER.to_string()),
        Some(CHROME_PROVIDER) => Err(
            "Chrome DevTools 后端不可用：需要本机 Chrome 与 chrome-devtools-mcp（make chrome-mcp）"
                .to_string(),
        ),
        Some(other) => Err(format!("不支持的浏览器后端：{other}")),
    }
}

pub fn create(state: &BrowserState, arguments: &Value) -> Result<Value, String> {
    let goal = arguments
        .get("goal")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .ok_or_else(|| "缺少 goal".to_string())?;
    if goal.len() > 2_000 {
        return Err("goal 超过 2000 字节".to_string());
    }
    // root_run_id 必填于网关侧调用；本地 UI 直接创建时生成占位运行 ID。
    let root_run_id = arguments
        .get("root_run_id")
        .or_else(|| arguments.get("rootRunId"))
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(str::to_string)
        .unwrap_or_else(|| format!("local_{}", new_id("run")));
    let parent_run_id = arguments
        .get("parent_run_id")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(str::to_string);
    let steps = arguments
        .get("steps")
        .ok_or_else(|| "缺少 steps：任务计划必须由 Agent 提供".to_string())?;

    let budget: TaskBudget = match arguments.get("budget") {
        None | Some(Value::Null) => TaskBudget::default(),
        Some(value) => {
            let requested: TaskBudget = serde_json::from_value(value.clone())
                .map_err(|error| format!("budget 结构不合法：{error}"))?;
            requested.validated()?
        }
    };

    // BRT-04：任务级后端选择。创建时确定，运行中不得切换（契约提案 §5）。
    let provider = validate_provider_choice(
        arguments
            .get("provider")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|value| !value.is_empty()),
        chrome_provider_available(),
    )?;

    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    if task_repository::active_count(&manager.store) >= MAX_CONCURRENT_TASKS as usize {
        return Err(format!("并发浏览器任务已达上限 {MAX_CONCURRENT_TASKS}"));
    }

    let mut task = BrowserTask::new(goal, &root_run_id, parent_run_id, budget);
    task.provider = provider;
    task.transition(BrowserTaskStatus::Planning)?;
    let plan = match planner::validate_plan(&task.id, steps, &task.budget) {
        Ok(plan) => plan,
        Err(error) => {
            let _ = task.transition(BrowserTaskStatus::Failed);
            task.error = Some(error.clone());
            task_repository::insert(&mut manager.store, task);
            return Err(format!("计划校验失败：{error}"));
        }
    };
    task.steps = plan.steps;
    task.max_steps = task.steps.len() as u32;
    task.transition(BrowserTaskStatus::Ready)?;
    task.transition(BrowserTaskStatus::Running)?;
    let id = task.id.clone();
    let estimated = json!({
        "estimatedRisk": plan.estimated_risk,
        "needsApproval": plan.needs_approval,
        "estimatedRuntimeSeconds": plan.estimated_runtime_seconds,
    });
    task.result = Some(json!({ "plan": estimated }));
    task_repository::insert(&mut manager.store, task);
    manager.audit(AuditEntry {
        id: new_id("au"),
        tab_id: String::new(),
        action: "task_create".to_string(),
        target: id.clone(),
        snapshot_id: String::new(),
        action_hash: String::new(),
        approval_id: String::new(),
        actor: "agent".to_string(),
        result: "running".to_string(),
        created_at: now_ms(),
    });
    manager.persist();
    drop(manager);

    executor::start(state.clone(), id.clone());
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    Ok(json!({
        "status": "created",
        "schemaVersion": TASK_TOOL_SCHEMA_VERSION,
        "task": task_repository::get(&manager.store, &id).map(|task| task.summary()),
        "plan": estimated,
    }))
}

pub fn get(state: &BrowserState, arguments: &Value) -> Result<Value, String> {
    let task_id = required(arguments, "task_id", "taskId")?;
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let task =
        task_repository::get(&manager.store, &task_id).ok_or_else(|| "任务不存在".to_string())?;
    Ok(json!({ "task": task }))
}

pub fn list(state: &BrowserState, arguments: &Value) -> Result<Value, String> {
    let status = arguments
        .get("status")
        .and_then(Value::as_str)
        .and_then(parse_status);
    let limit = arguments
        .get("limit")
        .and_then(Value::as_u64)
        .unwrap_or(20)
        .clamp(1, 100) as usize;
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let tasks: Vec<Value> = task_repository::list(&manager.store, status, limit)
        .iter()
        .map(|task| task.summary())
        .collect();
    Ok(json!({ "tasks": tasks, "activeCount": task_repository::active_count(&manager.store) }))
}

pub fn pause(state: &BrowserState, arguments: &Value) -> Result<Value, String> {
    let task_id = required(arguments, "task_id", "taskId")?;
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let outcome = {
        let task = task_repository::get_mut(&mut manager.store, &task_id)
            .ok_or_else(|| "任务不存在".to_string())?;
        if matches!(
            task.status,
            BrowserTaskStatus::Completed | BrowserTaskStatus::Failed | BrowserTaskStatus::Cancelled
        ) {
            return Err("任务已结束，无法暂停".to_string());
        }
        task.transition(BrowserTaskStatus::Paused)?;
        task.error = None;
        task.touch();
        task.summary()
    };
    manager.persist();
    Ok(json!({ "status": "paused", "task": outcome }))
}

pub fn resume(state: &BrowserState, arguments: &Value) -> Result<Value, String> {
    let task_id = required(arguments, "task_id", "taskId")?;
    let accept_uncertain = arguments
        .get("accept_uncertain")
        .or_else(|| arguments.get("acceptUncertain"))
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let outcome = {
        let task = task_repository::get_mut(&mut manager.store, &task_id)
            .ok_or_else(|| "任务不存在".to_string())?;
        // 用户确认不确定的副作用步骤：标记为人工确认完成，绝不自动重放。
        if accept_uncertain {
            if let Some(step_id) = task.uncertain_step_id.take() {
                if let Some(step) = task
                    .steps
                    .iter_mut()
                    .find(|step| step.id == step_id && step.status == StepStatus::Uncertain)
                {
                    step.status = StepStatus::Completed;
                    step.output =
                        Some(json!({ "confirmedBy": "user", "note": "用户确认接受不确定结果" }));
                    step.finished_at = Some(now_ms());
                }
            }
        }
        task.transition(BrowserTaskStatus::Running)?;
        task.error = None;
        task.touch();
        task.summary()
    };
    manager.persist();
    drop(manager);
    // 执行循环可能已随应用重启消失，resume 负责把它拉回来（幂等）。
    executor::start(state.clone(), task_id.clone());
    Ok(json!({ "status": "resumed", "task": outcome }))
}

pub fn cancel(state: &BrowserState, arguments: &Value) -> Result<Value, String> {
    let task_id = required(arguments, "task_id", "taskId")?;
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let outcome = {
        let task = task_repository::get_mut(&mut manager.store, &task_id)
            .ok_or_else(|| "任务不存在".to_string())?;
        if task.status.is_terminal() {
            return Err("任务已结束，无法取消".to_string());
        }
        executor::skip_unsettled(task);
        task.transition(BrowserTaskStatus::Cancelled)?;
        task.result = Some(task.summary());
        task.pending_approval = None;
        task.touch();
        task.summary()
    };
    manager.audit(AuditEntry {
        id: new_id("au"),
        tab_id: String::new(),
        action: "task_cancel".to_string(),
        target: task_id.clone(),
        snapshot_id: String::new(),
        action_hash: String::new(),
        approval_id: String::new(),
        actor: "user".to_string(),
        result: "cancelled".to_string(),
        created_at: now_ms(),
    });
    manager.persist();
    drop(manager);
    // 循环若仍在运行，会在下一个检查点看到 Cancelled 并退出。
    Ok(json!({ "status": "cancelled", "task": outcome }))
}

/// 人工审批任务中的高风险步骤。
pub fn approve(state: &BrowserState, arguments: &Value) -> Result<Value, String> {
    let task_id = required(arguments, "task_id", "taskId")?;
    let decision = required(arguments, "decision", "result")?;
    if !matches!(decision.as_str(), "approve" | "deny") {
        return Err("decision 必须是 approve 或 deny".to_string());
    }
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let pending = {
        let task = task_repository::get(&manager.store, &task_id)
            .ok_or_else(|| "任务不存在".to_string())?;
        if task.status != BrowserTaskStatus::WaitingApproval {
            return Err("任务当前不在等待审批状态".to_string());
        }
        task.pending_approval
            .clone()
            .ok_or_else(|| "没有待审批的步骤".to_string())?
    };
    if pending.expires_at < now_ms() {
        return Err("审批请求已过期".to_string());
    }
    // 先签发/准备令牌，再修改任务，避免同时借用 store 与 approvals。
    let token = if decision == "approve" {
        let ttl_ms = task_repository::get(&manager.store, &task_id)
            .map(|task| task.budget.approval_wait_seconds as i64 * 1_000)
            .unwrap_or(300_000);
        Some(manager.approvals.grant(
            &pending.action_hash,
            &pending.tab_id,
            &pending.snapshot_id,
            ttl_ms,
        ))
    } else {
        None
    };
    let summary = {
        let task = task_repository::get_mut(&mut manager.store, &task_id).unwrap();
        if let Some(step) = task
            .steps
            .iter_mut()
            .find(|step| step.id == pending.step_id)
        {
            if decision == "deny" {
                step.fail("人工拒绝了该步骤");
            }
        }
        task.pending_approval = token
            .as_ref()
            .map(|token| super::task_state::PendingApproval {
                approval_id: Some(token.approval_id.clone()),
                ..pending.clone()
            });
        let next = if decision == "approve" {
            BrowserTaskStatus::Running
        } else {
            BrowserTaskStatus::Failed
        };
        task.transition(next)?;
        if decision == "deny" {
            task.error = Some(format!(
                "人工拒绝了步骤 {}：{}",
                pending.step_id, pending.reason
            ));
            task.result = Some(task.summary());
        }
        task.touch();
        task.summary()
    };
    manager.audit(AuditEntry {
        id: new_id("au"),
        tab_id: pending.tab_id.clone(),
        action: "task_approve".to_string(),
        target: pending.step_id.clone(),
        snapshot_id: pending.snapshot_id.clone(),
        action_hash: pending.action_hash.clone(),
        approval_id: token
            .as_ref()
            .map(|token| token.approval_id.clone())
            .unwrap_or_default(),
        actor: "user".to_string(),
        result: decision.clone(),
        created_at: now_ms(),
    });
    manager.persist();
    Ok(json!({
        "status": decision,
        "approvalId": token.map(|token| token.approval_id),
        "task": summary,
    }))
}

pub fn get_result(state: &BrowserState, arguments: &Value) -> Result<Value, String> {
    let task_id = required(arguments, "task_id", "taskId")?;
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let task =
        task_repository::get(&manager.store, &task_id).ok_or_else(|| "任务不存在".to_string())?;
    Ok(json!({
        "status": task.status.as_str(),
        "result": task.result,
        "error": task.error,
        "steps": task.steps,
        "usage": task.usage,
    }))
}

/// `browser_task_get_result` 的 Agent 等待窗口：任务创建会立即返回，
/// 如果调用方紧接着取结果，就会拿到 running 而无法继续产证。这里在
/// 工具调用内做有界轮询；到终态后再留一小段旁路证据上传时间。
const RESULT_WAIT_TIMEOUT: Duration = Duration::from_millis(20_000);
const RESULT_POLL_INTERVAL: Duration = Duration::from_millis(200);
const RESULT_EVIDENCE_GRACE: Duration = Duration::from_millis(800);

pub async fn wait_for_result(
    state: &BrowserState,
    arguments: &Value,
) -> Result<Value, String> {
    let started = std::time::Instant::now();
    loop {
        let snapshot = get_result(state, arguments)?;
        let status = snapshot
            .get("status")
            .and_then(Value::as_str)
            .unwrap_or_default();
        let terminal = matches!(status, "completed" | "failed" | "cancelled");
        let suspended = matches!(status, "paused" | "waitingApproval" | "needsUserInput");
        if terminal {
            // 证据由执行循环在任务终态后旁路发布；等它完成报告上传，
            // 调用方紧接的 artifact_list 才不会看到空列表。
            tokio::time::sleep(RESULT_EVIDENCE_GRACE).await;
            return get_result(state, arguments);
        }
        if suspended || started.elapsed() >= RESULT_WAIT_TIMEOUT {
            return Ok(snapshot);
        }
        tokio::time::sleep(RESULT_POLL_INTERVAL).await;
    }
}

/// BW-09-02：接收网关推送的权威预算用量（网关 → 桌面）。
/// 桌面端只覆盖 tokens / cost，不接受任何预算上限修改；重复 sequence 幂等忽略。
pub fn budget_sync(state: &BrowserState, arguments: &Value) -> Result<Value, String> {
    let event: super::budget_sync::BudgetSyncEvent = serde_json::from_value(arguments.clone())
        .map_err(|error| format!("预算事件结构不合法：{error}"))?;
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let outcome = super::budget_sync::apply(&mut manager.store, &event)?;
    let snapshot = super::budget_sync::snapshot(&manager.store, &event.task_id)?;
    if outcome == super::budget_sync::BudgetSyncOutcome::Applied {
        manager.persist();
        // UI 订阅该事件展示网关权威用量，而不是桌面端本地估算。
        let _ = manager.app.emit("browser-task-budget", &snapshot);
    }
    Ok(json!({
        "status": outcome.as_str(),
        "schemaVersion": TASK_TOOL_SCHEMA_VERSION,
        "snapshot": snapshot,
    }))
}

/// BW-09-02：返回桌面端当前已知的权威预算快照（重连后网关据此补推）。
pub fn budget_snapshot(state: &BrowserState, arguments: &Value) -> Result<Value, String> {
    let task_id = required(arguments, "task_id", "taskId")?;
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    super::budget_sync::snapshot(&manager.store, &task_id)
}

fn required(arguments: &Value, snake: &str, camel: &str) -> Result<String, String> {
    for key in [snake, camel] {
        if let Some(value) = arguments.get(key).and_then(Value::as_str) {
            let value = value.trim();
            if !value.is_empty() {
                return Ok(value.to_string());
            }
        }
    }
    Err(format!("缺少 {snake}"))
}

fn parse_status(raw: &str) -> Option<BrowserTaskStatus> {
    Some(match raw.trim() {
        "created" => BrowserTaskStatus::Created,
        "planning" => BrowserTaskStatus::Planning,
        "ready" => BrowserTaskStatus::Ready,
        "running" => BrowserTaskStatus::Running,
        "paused" => BrowserTaskStatus::Paused,
        "waitingApproval" | "waiting_approval" => BrowserTaskStatus::WaitingApproval,
        "recovering" => BrowserTaskStatus::Recovering,
        "needsUserInput" | "needs_user_input" => BrowserTaskStatus::NeedsUserInput,
        "completed" => BrowserTaskStatus::Completed,
        "failed" => BrowserTaskStatus::Failed,
        "cancelled" => BrowserTaskStatus::Cancelled,
        _ => return None,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn provider_defaults_to_webview() {
        assert_eq!(
            validate_provider_choice(None, false).unwrap(),
            DEFAULT_PROVIDER
        );
        assert_eq!(
            validate_provider_choice(Some("tauri_webview"), true).unwrap(),
            DEFAULT_PROVIDER
        );
    }

    #[test]
    fn chrome_provider_requires_availability() {
        assert_eq!(
            validate_provider_choice(Some("chrome_devtools"), true).unwrap(),
            CHROME_PROVIDER
        );
        let error = validate_provider_choice(Some("chrome_devtools"), false).unwrap_err();
        assert!(error.contains("不可用"), "{error}");
    }

    #[test]
    fn unknown_provider_is_rejected() {
        let error = validate_provider_choice(Some("firefox"), true).unwrap_err();
        assert!(error.contains("不支持"), "{error}");
    }

    #[test]
    fn task_provider_defaults_and_serializes() {
        let task = BrowserTask::new("g", "r1", None, TaskBudget::default());
        assert_eq!(task.provider, DEFAULT_PROVIDER);
        let summary = task.summary();
        assert_eq!(summary["provider"], DEFAULT_PROVIDER);
    }
}
