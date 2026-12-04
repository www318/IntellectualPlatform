//! BW-09-02：预算用量同步（网关 → 桌面）。
//!
//! 网关是预算的唯一权威：Token 与成本的实际消耗发生在网关侧，桌面端只做
//! 「记录 + 二次上限检查 + 展示」。本模块实现桌面侧的消费端：
//!
//! ```text
//! 网关 publish ──► browser_task_budget_sync { task_id, sequence, tokens, cost, steps }
//!                       │
//!                       ├─ sequence <= task.budget_sequence → 重复/过期，直接忽略（幂等）
//!                       └─ sequence >  task.budget_sequence → 覆盖 tokens/cost，持久化
//!
//! 断线重连 ──► 网关重新推送权威快照（sequence 更大），或桌面端返回
//!              browser_task_budget_snapshot 供网关/UI 校对。
//! ```
//!
//! 约束：
//! - 桌面端**不能**通过本通道修改预算上限（limits 只读）。
//! - 桌面端自己统计的动作执行数、页面读取量、下载量不受影响；网关只覆盖
//!   它权威的两项（tokens / cost），`steps` 仅用于一致性校对。

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use super::store::BrowserStore;
use super::task_repository;

/// 网关推送的预算事件（同时接受 snake_case 与 camelCase 字段名）。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BudgetSyncEvent {
    #[serde(alias = "taskId")]
    pub task_id: String,
    pub sequence: u64,
    #[serde(default)]
    pub tokens: u64,
    #[serde(default, alias = "costMicrousd")]
    pub cost_microusd: u64,
    #[serde(default)]
    pub steps: u32,
    #[serde(default)]
    pub at: i64,
}

/// 应用结果。`Duplicate` 表示事件已处理过（幂等），不产生状态变化。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BudgetSyncOutcome {
    Applied,
    Duplicate,
}

impl BudgetSyncOutcome {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Applied => "applied",
            Self::Duplicate => "duplicate",
        }
    }
}

/// 应用一次预算事件。只接受严格递增的 sequence，返回是否真正更新了状态。
pub fn apply(
    store: &mut BrowserStore,
    event: &BudgetSyncEvent,
) -> Result<BudgetSyncOutcome, String> {
    if event.task_id.trim().is_empty() {
        return Err("缺少 task_id".to_string());
    }
    if event.sequence == 0 {
        return Err("sequence 必须大于 0".to_string());
    }
    let task = task_repository::get_mut(store, &event.task_id)
        .ok_or_else(|| format!("任务不存在：{}", event.task_id))?;
    if event.sequence <= task.budget_sequence {
        // 重复投递、乱序或重连后的旧事件：一律忽略，保证幂等。
        return Ok(BudgetSyncOutcome::Duplicate);
    }
    task.usage.model_tokens = event.tokens;
    task.usage.cost_microusd = event.cost_microusd;
    task.budget_sequence = event.sequence;
    task.touch();
    Ok(BudgetSyncOutcome::Applied)
}

/// 权威快照：桌面端当前已知的 sequence、网关用量与预算上限。
/// 网关重连后据此判断是否需要补推；UI 据此展示实际用量而非本地估算。
pub fn snapshot(store: &BrowserStore, task_id: &str) -> Result<Value, String> {
    let task =
        task_repository::get(store, task_id).ok_or_else(|| format!("任务不存在：{task_id}"))?;
    Ok(json!({
        "type": "browser-task.budget.snapshot",
        "taskId": task.id,
        "rootRunId": task.root_run_id,
        "sequence": task.budget_sequence,
        "usage": {
            "tokens": task.usage.model_tokens,
            "costMicrousd": task.usage.cost_microusd,
            "steps": task.usage.action_executions,
            "pageReadBytes": task.usage.page_read_bytes,
            "downloadBytes": task.usage.download_bytes,
        },
        "limits": {
            "tokens": task.budget.max_model_tokens,
            "costMicrousd": task.budget.max_cost_microusd,
            "steps": task.budget.max_steps,
            "pageReadBytes": task.budget.max_page_read_bytes,
            "downloadBytes": task.budget.max_download_bytes,
        },
        "status": task.status.as_str(),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::browser::store::now_ms;
    use crate::browser::task::BrowserTask;
    use crate::browser::task_policy::TaskBudget;

    fn store_with_task() -> BrowserStore {
        let mut store = BrowserStore::default();
        let task = BrowserTask::new("查天气", "run_1", None, TaskBudget::default());
        task_repository::insert(&mut store, task);
        store
    }

    fn event(sequence: u64, tokens: u64, cost: u64) -> BudgetSyncEvent {
        BudgetSyncEvent {
            task_id: String::new(),
            sequence,
            tokens,
            cost_microusd: cost,
            steps: 3,
            at: now_ms(),
        }
    }

    fn first_task_id(store: &BrowserStore) -> String {
        store.tasks.first().map(|task| task.id.clone()).unwrap()
    }

    #[test]
    fn strictly_increasing_sequence_is_applied() {
        let mut store = store_with_task();
        let id = first_task_id(&store);
        let mut first = event(1, 1_000, 2_000);
        first.task_id = id.clone();
        assert_eq!(
            apply(&mut store, &first).unwrap(),
            BudgetSyncOutcome::Applied
        );
        let mut second = event(5, 12_500, 32_000);
        second.task_id = id.clone();
        assert_eq!(
            apply(&mut store, &second).unwrap(),
            BudgetSyncOutcome::Applied
        );
        let task = task_repository::get(&store, &id).unwrap();
        assert_eq!(task.usage.model_tokens, 12_500);
        assert_eq!(task.usage.cost_microusd, 32_000);
        assert_eq!(task.budget_sequence, 5);
    }

    #[test]
    fn duplicate_and_stale_sequences_are_ignored() {
        let mut store = store_with_task();
        let id = first_task_id(&store);
        let mut applied = event(7, 500, 100);
        applied.task_id = id.clone();
        apply(&mut store, &applied).unwrap();

        // 重复投递（同 sequence）与乱序旧事件（更小 sequence）都不能覆盖权威值。
        let mut replay = event(7, 999_999, 999_999);
        replay.task_id = id.clone();
        assert_eq!(
            apply(&mut store, &replay).unwrap(),
            BudgetSyncOutcome::Duplicate
        );
        let mut older = event(3, 888_888, 888_888);
        older.task_id = id.clone();
        assert_eq!(
            apply(&mut store, &older).unwrap(),
            BudgetSyncOutcome::Duplicate
        );
        let task = task_repository::get(&store, &id).unwrap();
        assert_eq!(task.usage.model_tokens, 500);
        assert_eq!(task.budget_sequence, 7);
    }

    #[test]
    fn unknown_task_and_zero_sequence_are_rejected() {
        let mut store = store_with_task();
        let mut missing = event(1, 1, 1);
        missing.task_id = "bt_missing".to_string();
        assert!(apply(&mut store, &missing).is_err());
        let id = first_task_id(&store);
        let mut zero = event(0, 1, 1);
        zero.task_id = id;
        assert!(apply(&mut store, &zero).is_err());
    }

    #[test]
    fn snapshot_never_exposes_mutable_limits_from_event() {
        let mut store = store_with_task();
        let id = first_task_id(&store);
        let mut push = event(2, 4_000, 8_000);
        push.task_id = id.clone();
        apply(&mut store, &push).unwrap();
        let snap = snapshot(&store, &id).unwrap();
        // 事件里没有 limits：桌面端不能借同步通道抬高预算上限。
        assert_eq!(snap["limits"]["tokens"], 200_000);
        assert_eq!(snap["usage"]["tokens"], 4_000);
        assert_eq!(snap["sequence"], 2);
        assert_eq!(snap["type"], "browser-task.budget.snapshot");
    }

    #[test]
    fn gateway_cannot_be_bypassed_by_local_steps_counter() {
        // 桌面端自己统计的动作执行数不被网关事件覆盖。
        let mut store = store_with_task();
        let id = first_task_id(&store);
        {
            let task = task_repository::get_mut(&mut store, &id).unwrap();
            task.usage.action_executions = 9;
        }
        let mut push = event(1, 100, 200);
        push.task_id = id.clone();
        push.steps = 2;
        apply(&mut store, &push).unwrap();
        let task = task_repository::get(&store, &id).unwrap();
        assert_eq!(task.usage.action_executions, 9);
    }
}
