//! BW-06-01：任务步骤模型。
//!
//! Step 是任务中的具体操作，与 Task（业务执行单元）、Run（执行追踪单元）
//! 严格区分。每个步骤持久化自己的执行状态，崩溃后可据此判断是否可重放。

use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::store::now_ms;

/// 执行器当前支持的步骤动作。计划校验（planner）只接受这些值。
pub const STEP_ACTIONS: [&str; 6] = ["navigate", "read_page", "click", "fill", "wait", "verify"];

/// 会产生页面副作用、结果不确定时禁止盲目重放的动作。
pub fn has_side_effect(action: &str) -> bool {
    matches!(action, "navigate" | "click" | "fill")
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub enum StepStatus {
    /// 等待执行
    #[default]
    Pending,
    /// 正在执行
    Running,
    /// 等待人工审批
    WaitingApproval,
    /// 执行成功
    Completed,
    /// 执行失败（重试耗尽后为终态）
    Failed,
    /// 被跳过（如取消剩余步骤、前置失败）
    Skipped,
    /// 已发起但结果不确定（崩溃 / 超时）：禁止自动重放，需人工确认
    Uncertain,
}

impl StepStatus {
    #[allow(dead_code)]
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Pending => "pending",
            Self::Running => "running",
            Self::WaitingApproval => "waitingApproval",
            Self::Completed => "completed",
            Self::Failed => "failed",
            Self::Skipped => "skipped",
            Self::Uncertain => "uncertain",
        }
    }

    /// 不再需要执行器推进的状态。
    pub fn is_settled(self) -> bool {
        matches!(self, Self::Completed | Self::Failed | Self::Skipped)
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct BrowserTaskStep {
    pub id: String,
    pub task_id: String,
    pub sequence: u32,
    pub action: String,
    pub input: Value,
    pub output: Option<Value>,
    pub status: StepStatus,
    pub snapshot_id: Option<String>,
    pub navigation_id: Option<String>,
    /// 已尝试次数（含首次执行）。
    pub attempts: u32,
    /// 是否带页面副作用，恢复时据此禁止盲目重放。
    pub side_effect: bool,
    pub last_error: Option<String>,
    pub started_at: Option<i64>,
    pub finished_at: Option<i64>,
}

impl BrowserTaskStep {
    pub fn new(task_id: &str, sequence: u32, action: &str, input: Value) -> Self {
        Self {
            id: format!("{task_id}_s{sequence}"),
            task_id: task_id.to_string(),
            sequence,
            action: action.to_string(),
            input,
            output: None,
            status: StepStatus::Pending,
            snapshot_id: None,
            navigation_id: None,
            attempts: 0,
            side_effect: has_side_effect(action),
            last_error: None,
            started_at: None,
            finished_at: None,
        }
    }

    pub fn begin_attempt(&mut self) {
        self.attempts += 1;
        self.status = StepStatus::Running;
        self.started_at = Some(now_ms());
    }

    pub fn complete(&mut self, output: Value) {
        self.status = StepStatus::Completed;
        self.output = Some(output);
        self.last_error = None;
        self.finished_at = Some(now_ms());
    }

    pub fn fail(&mut self, error: &str) {
        self.status = StepStatus::Failed;
        self.last_error = Some(error.to_string());
        self.finished_at = Some(now_ms());
    }

    /// 结果不确定：保持失败语义但标记为 Uncertain，恢复流程不会自动重放。
    pub fn mark_uncertain(&mut self, reason: &str) {
        self.status = StepStatus::Uncertain;
        self.last_error = Some(reason.to_string());
        self.finished_at = Some(now_ms());
    }

    /// 该步骤还可以安全地再次执行吗？
    #[allow(dead_code)]
    pub fn can_replay(&self) -> bool {
        match self.status {
            StepStatus::Pending => true,
            // 无副作用的失败步骤允许重试；有副作用的必须人工确认。
            StepStatus::Failed => !self.side_effect,
            _ => false,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn side_effect_actions_are_classified() {
        assert!(has_side_effect("navigate"));
        assert!(has_side_effect("click"));
        assert!(has_side_effect("fill"));
        assert!(!has_side_effect("read_page"));
        assert!(!has_side_effect("wait"));
        assert!(!has_side_effect("verify"));
    }

    #[test]
    fn uncertain_side_effect_step_cannot_replay() {
        let mut step = BrowserTaskStep::new("task1", 1, "click", serde_json::json!({"ref": "e1"}));
        assert!(step.can_replay());
        step.begin_attempt();
        step.mark_uncertain("WebView 崩溃，动作结果未知");
        assert_eq!(step.status, StepStatus::Uncertain);
        assert!(!step.can_replay());
    }

    #[test]
    fn failed_read_page_can_retry_but_failed_click_cannot() {
        let mut read = BrowserTaskStep::new("task1", 1, "read_page", serde_json::json!({}));
        read.begin_attempt();
        read.fail("超时");
        assert!(read.can_replay());

        let mut click = BrowserTaskStep::new("task1", 2, "click", serde_json::json!({"ref": "e1"}));
        click.begin_attempt();
        click.fail("被遮挡");
        assert!(!click.can_replay());
    }

    #[test]
    fn step_id_is_derived_from_task_and_sequence() {
        let step = BrowserTaskStep::new("task1", 3, "wait", serde_json::json!({"ms": 100}));
        assert_eq!(step.id, "task1_s3");
        assert!(!step.side_effect);
    }
}
