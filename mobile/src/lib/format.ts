import type { Tone } from '@/constants/theme';

export type { Tone };

export const RUN_STATUS_LABEL: Record<string, string> = {
  queued: '排队中',
  running: '运行中',
  waiting_approval: '等待审批',
  waiting_input: '等待回答',
  succeeded: '成功',
  completed: '成功',
  failed: '失败',
  cancelled: '已取消',
  skipped: '已跳过',
};

const APPROVAL_STATUS_LABEL: Record<string, string> = {
  pending: '待审批',
  approved: '已允许',
  rejected: '已拒绝',
  expired: '已过期',
  cancelled: '已取消',
};

export function runStatusLabel(status: string | null | undefined): string {
  if (!status) return '未知';
  return RUN_STATUS_LABEL[status] ?? status;
}

export function runStatusTone(status: string | null | undefined): Tone {
  switch (status) {
    case 'succeeded':
    case 'completed':
      return 'success';
    case 'failed':
      return 'danger';
    case 'cancelled':
    case 'skipped':
      return 'textSecondary';
    case 'waiting_approval':
    case 'waiting_input':
      return 'warning';
    case 'running':
    case 'queued':
      return 'tint';
    default:
      return 'textSecondary';
  }
}

export function approvalStatusLabel(status: string | null | undefined): string {
  if (!status) return '未知';
  return APPROVAL_STATUS_LABEL[status] ?? status;
}

export function approvalStatusTone(status: string | null | undefined): Tone {
  switch (status) {
    case 'pending':
      return 'warning';
    case 'approved':
      return 'success';
    case 'rejected':
      return 'danger';
    default:
      return 'textSecondary';
  }
}

const EVENT_TYPE_LABEL: Record<string, string> = {
  'execution.run.queued': '排队中',
  'execution.run.started': '开始执行',
  'execution.run.waiting_approval': '等待审批',
  'execution.run.waiting_input': '等待回答',
  'execution.run.succeeded': '执行成功',
  'execution.run.failed': '执行失败',
  'execution.run.cancelled': '已取消',
  'execution.step.started': '步骤开始',
  'execution.step.succeeded': '步骤成功',
  'execution.step.failed': '步骤失败',
  'execution.step.skipped': '步骤跳过',
  'execution.step.waiting_approval': '步骤等待审批',
  'execution.step.waiting_input': '步骤等待回答',
  'execution.question.asked': 'Agent 提问',
  'execution.question.answered': '已回答',
  'execution.step.cancelled': '步骤取消',
  'execution.tool.started': '调用工具',
  'execution.tool.succeeded': '工具成功',
  'execution.tool.failed': '工具失败',
  'execution.plan.created': '生成计划',
  'execution.answer.ready': '答案就绪',
  'execution.usage.reported': '用量上报',
  'execution.message.created': '消息',
  'execution.harness.started': '启动 Harness',
  'execution.team.started': '团队开始',
  'execution.team.task.started': '团队任务开始',
  'execution.team.task.succeeded': '团队任务成功',
  'execution.team.task.failed': '团队任务失败',
  'execution.team.succeeded': '团队成功',
  'execution.team.failed': '团队失败',
  'execution.team.cancelled': '团队取消',
};

export function eventTypeLabel(eventType: string): string {
  return EVENT_TYPE_LABEL[eventType] ?? eventType;
}

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  const hh = `${d.getHours()}`.padStart(2, '0');
  const mm = `${d.getMinutes()}`.padStart(2, '0');
  if (sameDay) return `${hh}:${mm}`;
  return `${d.getMonth() + 1}/${d.getDate()} ${hh}:${mm}`;
}

export function formatDuration(startISO: string | null | undefined, endISO?: string | null): string {
  if (!startISO) return '';
  const start = new Date(startISO).getTime();
  if (Number.isNaN(start)) return '';
  const end = endISO ? new Date(endISO).getTime() : Date.now();
  if (Number.isNaN(end) || end < start) return '';
  const seconds = Math.round((end - start) / 1000);
  if (seconds < 60) return `${seconds} 秒`;
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  if (minutes < 60) return rest ? `${minutes} 分 ${rest} 秒` : `${minutes} 分`;
  const hours = Math.floor(minutes / 60);
  const remaining = minutes % 60;
  return remaining ? `${hours} 小时 ${remaining} 分` : `${hours} 小时`;
}

export function formatCost(usd: number | null | undefined): string {
  if (typeof usd !== 'number' || Number.isNaN(usd)) return '—';
  return usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(2)}`;
}

export function formatTokens(count: number | null | undefined): string {
  if (typeof count !== 'number' || Number.isNaN(count)) return '—';
  if (count < 1000) return `${count}`;
  return `${(count / 1000).toFixed(1)}k`;
}
