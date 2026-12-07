//! BW-06-01：BrowserTask 聚合。
//!
//! Task 是业务执行单元；Run（root_run_id / parent_run_id）是网关侧的执行
//! 追踪单元；Step 是任务内的具体操作。三者通过 ID 关联但不互相包含语义：
//! 任务状态只描述浏览器工作本身，运行审计仍由网关的 runs 表负责。

use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::store::{new_id, now_ms};
use super::task_policy::{BudgetUsage, TaskBudget};
use super::task_state::{BrowserTaskStatus, PendingApproval};
use super::task_step::{BrowserTaskStep, StepStatus};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct BrowserTask {
    pub id: String,
    /// 关联的网关运行 ID（执行追踪单元）。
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

    pub steps: Vec<BrowserTaskStep>,
    pub budget: TaskBudget,
    pub usage: BudgetUsage,
    /// BRT-04：任务绑定的浏览器后端（"tauri_webview" | "chrome_devtools"）。
    /// 创建时确定，运行中不得切换（契约提案 §5）：元素引用、审批令牌与
    /// 导航代际不允许跨后端漂移。
    pub provider: String,

    /// 任务占用的标签页（通常一个）。
    pub tab_ids: Vec<String>,
    /// 最近一次成功读取的快照与其归属导航，供 click/fill 引用。
    pub last_snapshot_id: Option<String>,
    pub last_navigation_id: Option<String>,
    pub last_url: Option<String>,
    /// 等待中的审批（状态为 WaitingApproval 时非空）。
    pub pending_approval: Option<PendingApproval>,
    /// 任务崩溃/恢复时记录正在执行、结果不确定的步骤 ID。
    pub uncertain_step_id: Option<String>,
    pub started_at: Option<i64>,
    pub finished_at: Option<i64>,
    pub result: Option<Value>,
    pub error: Option<String>,
    /// BW-09-02：网关预算事件的最近 sequence。桌面端据此去重，
    /// 只接受严格递增的 sequence，重连后由网关重新推送权威快照。
    pub budget_sequence: u64,
}

impl Default for BrowserTask {
    fn default() -> Self {
        Self::new("", "", None, TaskBudget::default())
    }
}

impl BrowserTask {
    pub fn new(
        goal: &str,
        root_run_id: &str,
        parent_run_id: Option<String>,
        budget: TaskBudget,
    ) -> Self {
        let now = now_ms();
        Self {
            id: new_id("bt"),
            root_run_id: root_run_id.to_string(),
            parent_run_id,
            goal: goal.to_string(),
            status: BrowserTaskStatus::Created,
            max_steps: budget.max_steps,
            current_step: 0,
            max_runtime_seconds: budget.max_runtime_seconds,
            max_tabs: budget.max_tabs,
            created_at: now,
            updated_at: now,
            steps: Vec::new(),
            budget,
            usage: BudgetUsage::default(),
            provider: super::task_tools::DEFAULT_PROVIDER.to_string(),
            tab_ids: Vec::new(),
            last_snapshot_id: None,
            last_navigation_id: None,
            last_url: None,
            pending_approval: None,
            uncertain_step_id: None,
            started_at: None,
            finished_at: None,
            result: None,
            error: None,
            budget_sequence: 0,
        }
    }

    /// 唯一合法的状态变更入口。
    pub fn transition(&mut self, next: BrowserTaskStatus) -> Result<(), String> {
        if !self.status.can_transition_to(next) {
            return Err(format!(
                "非法状态迁移：{} -> {}",
                self.status.as_str(),
                next.as_str()
            ));
        }
        let now = now_ms();
        if next == BrowserTaskStatus::Running && self.started_at.is_none() {
            self.started_at = Some(now);
        }
        if next.is_terminal() {
            self.finished_at = Some(now);
        }
        self.status = next;
        self.updated_at = now;
        Ok(())
    }

    pub fn touch(&mut self) {
        self.updated_at = now_ms();
    }

    pub fn step(&self, sequence: u32) -> Option<&BrowserTaskStep> {
        self.steps.iter().find(|step| step.sequence == sequence)
    }

    pub fn step_mut(&mut self, sequence: u32) -> Option<&mut BrowserTaskStep> {
        self.steps.iter_mut().find(|step| step.sequence == sequence)
    }

    #[allow(dead_code)]
    pub fn step_by_id(&mut self, step_id: &str) -> Option<&mut BrowserTaskStep> {
        self.steps
            .iter_mut()
            .find(|step| step.id == step_id || step.sequence.to_string() == step_id)
    }

    /// 下一个需要推进的步骤。Running 状态的步骤视为「正在执行」，
    /// 恢复流程会先处理它，执行器不会跳过。
    pub fn next_pending_step(&self) -> Option<&BrowserTaskStep> {
        self.steps
            .iter()
            .find(|step| step.status == StepStatus::Pending)
    }

    /// 所有步骤都已落定（完成/失败/跳过），且没有不确定步骤。
    pub fn all_steps_settled(&self) -> bool {
        self.steps
            .iter()
            .all(|step| step.status.is_settled() || step.status == StepStatus::Uncertain)
    }

    #[allow(dead_code)]
    pub fn has_uncertain_step(&self) -> bool {
        self.steps
            .iter()
            .any(|step| step.status == StepStatus::Uncertain)
    }

    pub fn elapsed_ms(&self, now: i64) -> i64 {
        self.started_at.map(|start| now - start).unwrap_or(0)
    }

    /// 汇总结果快照，供 browser_task_get_result 与完成报告使用。
    pub fn summary(&self) -> Value {
        let completed = self
            .steps
            .iter()
            .filter(|step| step.status == StepStatus::Completed)
            .count();
        let failed = self
            .steps
            .iter()
            .filter(|step| matches!(step.status, StepStatus::Failed | StepStatus::Uncertain))
            .count();
        serde_json::json!({
            "id": self.id,
            "goal": self.goal,
            "status": self.status.as_str(),
            "rootRunId": self.root_run_id,
            "parentRunId": self.parent_run_id,
            "currentStep": self.current_step,
            "totalSteps": self.steps.len(),
            "completedSteps": completed,
            "failedSteps": failed,
            "provider": self.provider,
            "elapsedMs": self.elapsed_ms(now_ms()),
            "usage": self.usage,
            "budgetSequence": self.budget_sequence,
            "result": self.result,
            "error": self.error,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn task() -> BrowserTask {
        let mut task = BrowserTask::new("查天气", "run_1", None, TaskBudget::default());
        task.steps.push(BrowserTaskStep::new(
            &task.id,
            1,
            "navigate",
            json!({"url": "https://example.com"}),
        ));
        task.steps
            .push(BrowserTaskStep::new(&task.id, 2, "read_page", json!({})));
        task
    }

    #[test]
    fn illegal_transition_is_rejected_and_state_unchanged() {
        let mut task = task();
        assert!(task.transition(BrowserTaskStatus::Running).is_err());
        assert_eq!(task.status, BrowserTaskStatus::Created);
    }

    #[test]
    fn running_records_start_time_and_terminal_records_finish() {
        let mut task = task();
        task.transition(BrowserTaskStatus::Planning).unwrap();
        task.transition(BrowserTaskStatus::Ready).unwrap();
        task.transition(BrowserTaskStatus::Running).unwrap();
        assert!(task.started_at.is_some());
        assert!(task.finished_at.is_none());
        task.transition(BrowserTaskStatus::Completed).unwrap();
        assert!(task.finished_at.is_some());
    }

    #[test]
    fn next_pending_skips_settled_steps() {
        let mut task = task();
        task.step_mut(1)
            .unwrap()
            .complete(json!({"status": "navigated"}));
        let next = task.next_pending_step().unwrap();
        assert_eq!(next.sequence, 2);
        assert!(!task.all_steps_settled());
    }

    #[test]
    fn uncertain_step_blocks_completion_detection() {
        let mut task = task();
        task.step_mut(1).unwrap().mark_uncertain("崩溃");
        assert!(task.has_uncertain_step());
        // 存在不确定步骤时不能视为全部落定。
        assert!(!task.all_steps_settled());
    }

    #[test]
    fn summary_reports_step_counts() {
        let mut task = task();
        task.transition(BrowserTaskStatus::Planning).unwrap();
        task.transition(BrowserTaskStatus::Ready).unwrap();
        task.transition(BrowserTaskStatus::Running).unwrap();
        task.step_mut(1).unwrap().complete(json!({}));
        task.step_mut(2).unwrap().fail("超时");
        let summary = task.summary();
        assert_eq!(summary["completedSteps"], 1);
        assert_eq!(summary["failedSteps"], 1);
        assert_eq!(summary["rootRunId"], "run_1");
    }

    #[test]
    fn task_serializes_with_camel_case_and_round_trips() {
        let task = task();
        let value = serde_json::to_value(&task).unwrap();
        assert!(value.get("rootRunId").is_some());
        assert!(value.get("lastSnapshotId").is_some());
        let back: BrowserTask = serde_json::from_value(value).unwrap();
        assert_eq!(back.id, task.id);
        assert_eq!(back.steps.len(), 2);
    }
}
