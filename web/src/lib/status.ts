/** 业务状态到中文文案与语义色的唯一映射。新页面不得直接渲染后端枚举。 */

export type StatusTone = "ok" | "warn" | "bad" | "info" | "neutral";

export interface StatusMeta {
  label: string;
  tone: StatusTone;
}

function pick(map: Record<string, StatusMeta>, value: string | null | undefined): StatusMeta {
  if (!value) return { label: "未知", tone: "neutral" };
  return map[value.toLowerCase()] ?? { label: "未知", tone: "neutral" };
}

const RUN_STATUS: Record<string, StatusMeta> = {
  queued: { label: "排队中", tone: "neutral" },
  pending: { label: "等待中", tone: "warn" },
  running: { label: "运行中", tone: "info" },
  waiting_approval: { label: "等待审批", tone: "warn" },
  waiting_review: { label: "等待复核", tone: "warn" },
  succeeded: { label: "已成功", tone: "ok" },
  completed: { label: "已完成", tone: "ok" },
  failed: { label: "失败", tone: "bad" },
  cancelled: { label: "已取消", tone: "neutral" },
  expired: { label: "已过期", tone: "warn" },
};

export function runStatus(value: string | null | undefined): StatusMeta {
  return pick(RUN_STATUS, value);
}

const RUN_KIND: Record<string, string> = {
  agent: "Agent 运行",
  agent_run: "Agent 运行",
  team: "Agent 团队",
  team_run: "Agent 团队",
  workflow: "工作流",
  workflow_run: "工作流",
  collaboration: "协作运行",
  collaboration_run: "协作运行",
  evaluation: "评估",
};

export function runKind(value: string | null | undefined): string {
  if (!value) return "未知";
  return RUN_KIND[value.toLowerCase()] ?? value;
}

const TASK_STATUS: Record<string, StatusMeta> = {
  open: { label: "待开始", tone: "neutral" },
  in_progress: { label: "进行中", tone: "info" },
  blocked: { label: "受阻", tone: "bad" },
  done: { label: "已完成", tone: "ok" },
  cancelled: { label: "已取消", tone: "neutral" },
};

export function taskStatus(value: string | null | undefined): StatusMeta {
  return pick(TASK_STATUS, value);
}

const TASK_PRIORITY: Record<string, StatusMeta> = {
  low: { label: "低", tone: "neutral" },
  medium: { label: "中", tone: "neutral" },
  high: { label: "高", tone: "warn" },
  critical: { label: "紧急", tone: "bad" },
};

export function taskPriority(value: string | null | undefined): StatusMeta {
  return pick(TASK_PRIORITY, value);
}

const APPROVAL_STATUS: Record<string, StatusMeta> = {
  pending: { label: "待审批", tone: "warn" },
  approved: { label: "已批准", tone: "ok" },
  rejected: { label: "已拒绝", tone: "bad" },
  expired: { label: "已过期", tone: "neutral" },
};

export function approvalStatus(value: string | null | undefined): StatusMeta {
  return pick(APPROVAL_STATUS, value);
}

const SEVERITY: Record<string, StatusMeta> = {
  low: { label: "低风险", tone: "neutral" },
  medium: { label: "中风险", tone: "warn" },
  high: { label: "高风险", tone: "warn" },
  critical: { label: "严重", tone: "bad" },
};

export function severity(value: string | null | undefined): StatusMeta {
  return pick(SEVERITY, value);
}

const INBOX_KIND: Record<string, string> = {
  approval: "待审批",
  question: "等待确认",
  failure: "近期失败",
};

export function inboxKind(value: string | null | undefined): string {
  if (!value) return "未知";
  return INBOX_KIND[value.toLowerCase()] ?? value;
}

const HARNESS_KIND: Record<string, string> = {
  native: "原生运行时",
  "ipx-jsonl": "外部 JSONL",
  acp: "ACP",
};

export function harnessKind(value: string | null | undefined): string {
  if (!value) return "未知";
  return HARNESS_KIND[value.toLowerCase()] ?? value;
}

const COST_STATUS: Record<string, StatusMeta> = {
  calculated: { label: "已计算", tone: "ok" },
  pending: { label: "待计算", tone: "warn" },
  failed: { label: "计算失败", tone: "bad" },
  skipped: { label: "未计价", tone: "neutral" },
};

export function costStatus(value: string | null | undefined): StatusMeta {
  return pick(COST_STATUS, value);
}

const BUDGET_STATUS: Record<string, StatusMeta> = {
  active: { label: "生效中", tone: "ok" },
  paused: { label: "已暂停", tone: "warn" },
  archived: { label: "已归档", tone: "neutral" },
};

export function budgetStatus(value: string | null | undefined): StatusMeta {
  return pick(BUDGET_STATUS, value);
}

const BUDGET_STATE: Record<string, StatusMeta> = {
  ok: { label: "额度充足", tone: "ok" },
  warning: { label: "接近上限", tone: "warn" },
  exceeded: { label: "已超额", tone: "bad" },
  inactive: { label: "未生效", tone: "neutral" },
};

/** 预算在本周期的实际消耗状态；服务端从账本计算。 */
export function budgetState(value: string | null | undefined): StatusMeta {
  return pick(BUDGET_STATE, value);
}

const BUDGET_POLICY: Record<string, StatusMeta> = {
  warn: { label: "仅告警", tone: "neutral" },
  pause: { label: "暂停调用", tone: "warn" },
  approval: { label: "需审批", tone: "bad" },
};

export function budgetPolicy(value: string | null | undefined): StatusMeta {
  return pick(BUDGET_POLICY, value);
}
