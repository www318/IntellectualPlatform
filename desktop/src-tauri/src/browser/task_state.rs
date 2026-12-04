//! BW-06-01：任务状态机。
//!
//! 状态迁移必须经过 `BrowserTaskStatus::can_transition_to` 校验；执行器、
//! 命令层和恢复流程都只能通过它改变状态，避免任意跳转。
//! 终态（COMPLETED / FAILED / CANCELLED）之后不允许再迁移。

use serde::{Deserialize, Serialize};

/// 等待人工审批的挂起信息；审批令牌由 ApprovalStore 单独持有。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PendingApproval {
    pub step_id: String,
    pub action_hash: String,
    pub tab_id: String,
    pub snapshot_id: String,
    pub reason: String,
    pub requested_at: i64,
    pub expires_at: i64,
    /// 人工批准后由命令层填入的一次性审批令牌 ID；执行器据此携带令牌执行。
    #[serde(default)]
    pub approval_id: Option<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum BrowserTaskStatus {
    /// 已创建，尚未校验计划
    Created,
    /// 计划校验 / 规范化中
    Planning,
    /// 计划就绪，等待执行器启动
    Ready,
    /// 正在执行步骤
    Running,
    /// 用户或系统暂停
    Paused,
    /// 某一步等待人工审批
    WaitingApproval,
    /// 崩溃 / 中断后的恢复检查中
    Recovering,
    /// 需要用户补充信息或确认不确定动作
    NeedsUserInput,
    /// 全部步骤成功
    Completed,
    /// 预算耗尽 / 步骤失败且不可重试
    Failed,
    /// 用户取消
    Cancelled,
}

impl BrowserTaskStatus {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Created => "created",
            Self::Planning => "planning",
            Self::Ready => "ready",
            Self::Running => "running",
            Self::Paused => "paused",
            Self::WaitingApproval => "waitingApproval",
            Self::Recovering => "recovering",
            Self::NeedsUserInput => "needsUserInput",
            Self::Completed => "completed",
            Self::Failed => "failed",
            Self::Cancelled => "cancelled",
        }
    }

    pub fn is_terminal(self) -> bool {
        matches!(self, Self::Completed | Self::Failed | Self::Cancelled)
    }

    /// 执行器视为「挂起等待」的状态：循环里只轮询，不推进步骤。
    #[allow(dead_code)]
    pub fn is_suspended(self) -> bool {
        matches!(self, Self::Paused | Self::WaitingApproval)
    }

    pub fn can_transition_to(self, next: Self) -> bool {
        use BrowserTaskStatus::*;
        match self {
            Created => matches!(next, Planning | Cancelled | Failed),
            Planning => matches!(next, Ready | Failed | Cancelled),
            Ready => matches!(next, Running | Cancelled | Failed),
            Running => matches!(
                next,
                Paused
                    | WaitingApproval
                    | Recovering
                    | NeedsUserInput
                    | Completed
                    | Failed
                    | Cancelled
            ),
            Paused => matches!(
                next,
                Running | Recovering | NeedsUserInput | Cancelled | Failed
            ),
            WaitingApproval => {
                matches!(
                    next,
                    Running | Paused | Recovering | NeedsUserInput | Cancelled | Failed
                )
            }
            Recovering => matches!(
                next,
                Running | WaitingApproval | Paused | NeedsUserInput | Failed | Cancelled
            ),
            NeedsUserInput => matches!(next, Running | Planning | Cancelled | Failed),
            Completed | Failed | Cancelled => false,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::BrowserTaskStatus::*;

    #[test]
    fn terminal_states_accept_nothing() {
        for terminal in [Completed, Failed, Cancelled] {
            for next in [Running, Paused, Completed, Failed] {
                assert!(
                    !terminal.can_transition_to(next),
                    "{terminal:?} -> {next:?} 不应被允许"
                );
            }
        }
    }

    #[test]
    fn happy_path_transitions_are_allowed() {
        assert!(Created.can_transition_to(Planning));
        assert!(Planning.can_transition_to(Ready));
        assert!(Ready.can_transition_to(Running));
        assert!(Running.can_transition_to(Completed));
    }

    #[test]
    fn pause_resume_and_approval_round_trips() {
        assert!(Running.can_transition_to(Paused));
        assert!(Paused.can_transition_to(Running));
        assert!(Running.can_transition_to(WaitingApproval));
        assert!(WaitingApproval.can_transition_to(Running));
    }

    #[test]
    fn illegal_jumps_are_rejected() {
        // 未创建不能直接运行；暂停不能直接完成。
        assert!(!Created.can_transition_to(Running));
        assert!(!Paused.can_transition_to(Completed));
        assert!(!Ready.can_transition_to(Paused));
    }

    #[test]
    fn recovery_can_ask_user_or_resume() {
        assert!(Running.can_transition_to(Recovering));
        assert!(Recovering.can_transition_to(Running));
        assert!(Recovering.can_transition_to(NeedsUserInput));
        assert!(NeedsUserInput.can_transition_to(Running));
    }
}
