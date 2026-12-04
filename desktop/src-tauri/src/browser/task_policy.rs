//! BW-06-06：任务预算与权限。
//!
//! 预算由后端强制执行（执行器每一步前检查），不是只写进 Prompt。
//! 模型 Token 与成本的实际消耗发生在网关侧，桌面端记录上报值并做上限检查，
//! 分工见 docs/desktop/browser-task-runtime.md。

use serde::{Deserialize, Serialize};

/// 单个任务的预算上限。默认值即产品初始建议值。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct TaskBudget {
    pub max_steps: u32,
    pub max_runtime_seconds: u64,
    pub max_tabs: u32,
    pub max_snapshot_bytes: u32,
    pub max_retries_per_step: u32,
    pub approval_wait_seconds: u64,
    pub max_consecutive_failures: u32,
    pub max_page_read_bytes: u64,
    pub max_download_bytes: u64,
    /// 网关侧强制为主，桌面端做二次上限。
    pub max_model_tokens: u64,
    /// 任务成本上限，单位：微美元。
    pub max_cost_microusd: u64,
}

impl Default for TaskBudget {
    fn default() -> Self {
        Self {
            max_steps: 20,
            max_runtime_seconds: 600,
            max_tabs: 5,
            max_snapshot_bytes: 256 * 1024,
            max_retries_per_step: 2,
            approval_wait_seconds: 300,
            max_consecutive_failures: 3,
            max_page_read_bytes: 4 * 1024 * 1024,
            max_download_bytes: 64 * 1024 * 1024,
            max_model_tokens: 200_000,
            max_cost_microusd: 5_000_000,
        }
    }
}

/// 全系统同时运行的任务上限（非单任务参数）。
pub const MAX_CONCURRENT_TASKS: u32 = 3;

/// 允许创建方覆盖的上限，防止一个任务声明天文数字预算。
const RUNTIME_SECONDS_CAP: u64 = 3_600;
const STEPS_CAP: u32 = 100;
const TABS_CAP: u32 = 10;

impl TaskBudget {
    /// 校验并夹紧到系统上限；返回错误表示请求的预算不可接受。
    pub fn validated(&self) -> Result<Self, String> {
        if self.max_steps == 0 || self.max_runtime_seconds == 0 {
            return Err("max_steps 与 max_runtime_seconds 必须大于 0".to_string());
        }
        if self.max_steps > STEPS_CAP {
            return Err(format!("max_steps 不能超过 {STEPS_CAP}"));
        }
        if self.max_runtime_seconds > RUNTIME_SECONDS_CAP {
            return Err(format!(
                "max_runtime_seconds 不能超过 {RUNTIME_SECONDS_CAP}"
            ));
        }
        if self.max_tabs == 0 || self.max_tabs > TABS_CAP {
            return Err(format!("max_tabs 必须在 1..={TABS_CAP}"));
        }
        if self.max_retries_per_step > 5 {
            return Err("单步骤重试不能超过 5 次".to_string());
        }
        if self.approval_wait_seconds < 10 || self.approval_wait_seconds > 3_600 {
            return Err("审批等待必须在 10..=3600 秒".to_string());
        }
        Ok(self.clone())
    }
}

/// 任务运行过程中的实际用量，随任务持久化。
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct BudgetUsage {
    pub action_executions: u32,
    pub page_reads: u32,
    pub page_read_bytes: u64,
    pub snapshot_bytes: u64,
    pub download_bytes: u64,
    pub tabs_opened: u32,
    pub model_tokens: u64,
    pub cost_microusd: u64,
    pub consecutive_failures: u32,
}

/// 预算检查结果；`Exceeded` 必须终止任务，`Warn` 仅记录。
#[derive(Debug, PartialEq, Eq)]
pub enum BudgetCheck {
    Ok,
    Exceeded(String),
}

#[allow(dead_code)]
impl BudgetCheck {
    #[allow(dead_code)]
    pub fn is_ok(&self) -> bool {
        matches!(self, Self::Ok)
    }

    #[allow(dead_code)]
    pub fn message(&self) -> Option<&str> {
        match self {
            Self::Ok => None,
            Self::Exceeded(message) => Some(message),
        }
    }
}

/// 在执行下一步之前检查运行时预算。步骤数与标签数在创建/打开时检查。
pub fn check_runtime(
    budget: &TaskBudget,
    usage: &BudgetUsage,
    started_at: i64,
    now: i64,
) -> BudgetCheck {
    let elapsed_ms = now.saturating_sub(started_at).max(0) as u64;
    if elapsed_ms > budget.max_runtime_seconds * 1_000 {
        return BudgetCheck::Exceeded(format!(
            "任务运行时间超过预算 {} 秒",
            budget.max_runtime_seconds
        ));
    }
    if usage.page_read_bytes > budget.max_page_read_bytes {
        return BudgetCheck::Exceeded("页面读取量超过预算".to_string());
    }
    if usage.download_bytes > budget.max_download_bytes {
        return BudgetCheck::Exceeded("下载量超过预算".to_string());
    }
    if usage.model_tokens > budget.max_model_tokens {
        return BudgetCheck::Exceeded("模型 Token 消耗超过预算".to_string());
    }
    if usage.cost_microusd > budget.max_cost_microusd {
        return BudgetCheck::Exceeded("任务成本超过预算".to_string());
    }
    if usage.consecutive_failures >= budget.max_consecutive_failures {
        return BudgetCheck::Exceeded(format!(
            "连续失败达到 {} 次，任务中止",
            budget.max_consecutive_failures
        ));
    }
    BudgetCheck::Ok
}

/// 计划步骤数量检查（创建时）。
pub fn check_planned_steps(budget: &TaskBudget, planned: usize) -> BudgetCheck {
    if planned == 0 {
        return BudgetCheck::Exceeded("任务计划不能为空".to_string());
    }
    if planned > budget.max_steps as usize {
        return BudgetCheck::Exceeded(format!(
            "计划步骤数 {planned} 超过预算 {}",
            budget.max_steps
        ));
    }
    BudgetCheck::Ok
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn defaults_match_the_approved_product_values() {
        let budget = TaskBudget::default();
        assert_eq!(budget.max_steps, 20);
        assert_eq!(budget.max_runtime_seconds, 600);
        assert_eq!(budget.max_tabs, 5);
        assert_eq!(budget.max_snapshot_bytes, 256 * 1024);
        assert_eq!(budget.max_retries_per_step, 2);
        assert_eq!(budget.approval_wait_seconds, 300);
        assert_eq!(MAX_CONCURRENT_TASKS, 3);
    }

    #[test]
    fn oversized_budgets_are_rejected() {
        let budget = TaskBudget {
            max_steps: 500,
            ..TaskBudget::default()
        };
        assert!(budget.validated().is_err());
        let budget = TaskBudget {
            max_runtime_seconds: 999_999,
            ..TaskBudget::default()
        };
        assert!(budget.validated().is_err());
        assert!(TaskBudget::default().validated().is_ok());
    }

    #[test]
    fn runtime_budget_is_enforced() {
        let budget = TaskBudget::default();
        let usage = BudgetUsage::default();
        assert!(check_runtime(&budget, &usage, 0, 599_000).is_ok());
        let exceeded = check_runtime(&budget, &usage, 0, 601_000);
        assert!(matches!(exceeded, BudgetCheck::Exceeded(_)));
    }

    #[test]
    fn consecutive_failures_stop_the_task() {
        let budget = TaskBudget::default();
        let usage = BudgetUsage {
            consecutive_failures: 3,
            ..Default::default()
        };
        assert!(check_runtime(&budget, &usage, 0, 1_000)
            .message()
            .unwrap()
            .contains("连续失败"));
    }

    #[test]
    fn empty_plan_is_rejected() {
        let budget = TaskBudget::default();
        assert!(!check_planned_steps(&budget, 0).is_ok());
        assert!(!check_planned_steps(&budget, 21).is_ok());
        assert!(check_planned_steps(&budget, 5).is_ok());
    }
}
