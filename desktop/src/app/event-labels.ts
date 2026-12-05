/**
 * 运行事件的展示文案。
 *
 * 事件名以服务端 `run_events.event_type` 为准；这里只做中文化，不新增、
 * 不重命名事件。页面不应再各自维护一份映射。
 */

const EVENT_LABELS: Record<string, string> = {
  "execution.run.started": "开始执行",
  "execution.run.waiting_approval": "等待审批",
  "execution.run.waiting_input": "等待回答",
  "execution.run.succeeded": "执行成功",
  "execution.run.failed": "执行失败",
  "execution.run.cancelled": "已取消",
  "execution.step.started": "步骤开始",
  "execution.step.succeeded": "步骤成功",
  "execution.step.failed": "步骤失败",
  "execution.step.skipped": "步骤跳过",
  "execution.step.waiting_approval": "步骤等待审批",
  "execution.step.waiting_input": "步骤等待回答",
  "execution.step.cancelled": "步骤取消",
  "execution.question.asked": "Agent 提问",
  "execution.question.answered": "已回答",
  "execution.tool.started": "调用工具",
  "execution.tool.succeeded": "工具成功",
  "execution.tool.failed": "工具失败",
  "execution.plan.created": "生成计划",
  "execution.answer.ready": "答案就绪",
  "execution.usage.reported": "用量上报",
  "execution.message.created": "消息",
  "execution.harness.started": "启动 Harness",
  "execution.team.started": "团队开始",
  "execution.team.task.started": "团队任务开始",
  "execution.team.task.succeeded": "团队任务成功",
  "execution.team.task.failed": "团队任务失败",
  "execution.team.succeeded": "团队成功",
  "execution.team.failed": "团队失败",
  "execution.team.cancelled": "团队取消",
};

export function eventLabel(type: string): string {
  return EVENT_LABELS[type] ?? type.replace(/^execution\./, "");
}
