import type { AgentRunDetail, AgentRunSummary, ToolApproval } from "../types";

/**
 * 手机远程控制台的纯函数与类型：主题、时间/状态文案、审批预览与搜索匹配。
 * 从 PhoneConsole.tsx 原样拆出，不依赖 React。
 */

export type AuthMode = "code" | "password";
export type Screen = "home" | "run";
export type Filter = "all" | "waiting" | "running";
export type PhoneTheme = "light" | "dark";

export function readPhoneTheme(): PhoneTheme {
  try {
    const saved = window.localStorage.getItem("ipx-phone-theme");
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    // localStorage can be unavailable in private contexts; fall back to system.
  }
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export const ACTIVE_RUN_STATUSES = new Set(["queued", "running", "waiting_approval", "waiting_input"]);

export const TOOL_LABELS: Record<string, string> = {
  local_list_dir: "列出目录",
  local_read_file: "读取文件",
  local_run_command: "运行命令",
  shell: "运行命令",
  bash: "运行命令",
  write_file: "写入文件",
  workspace_write: "写入文件",
};

export function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

export function relativeTime(value?: string | null): string {
  if (!value) return "";
  const time = new Date(value).getTime();
  if (Number.isNaN(time)) return "";
  const seconds = Math.max(0, Math.round((Date.now() - time) / 1000));
  if (seconds < 45) return "刚刚";
  if (seconds < 3600) return `${Math.round(seconds / 60)} 分钟`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} 小时`;
  return `${Math.round(seconds / 86400)} 天`;
}

export function elapsedLabel(start?: string, end?: string): string {
  if (!start) return "";
  const begin = new Date(start).getTime();
  const finish = end ? new Date(end).getTime() : Date.now();
  if (Number.isNaN(begin) || Number.isNaN(finish)) return "";
  const seconds = Math.max(0, Math.round((finish - begin) / 1000));
  if (seconds < 60) return `用时 ${seconds} 秒`;
  return `用时 ${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
}

export function statusMeta(status: string): { label: string; tone: string } {
  switch (status) {
    case "completed":
      return { label: "已完成", tone: "ok" };
    case "waiting_approval":
      return { label: "等你批准", tone: "warn" };
    case "waiting_input":
      return { label: "等你回复", tone: "warn" };
    case "running":
      return { label: "运行中", tone: "run" };
    case "queued":
      return { label: "排队中", tone: "run" };
    case "failed":
      return { label: "失败", tone: "danger" };
    case "cancelled":
      return { label: "已取消", tone: "muted" };
    case "dispatch_failed":
      return { label: "下发失败", tone: "danger" };
    default:
      return { label: status || "未知", tone: "muted" };
  }
}

export function isWaiting(status: string): boolean {
  return status === "waiting_approval" || status === "waiting_input";
}

export function stepSummary(step: AgentRunDetail["steps"][number]): string {
  const args = step.arguments || {};
  if (typeof args.command === "string") return args.command;
  if (typeof args.path === "string") return args.path;
  if (typeof args.query === "string") return args.query;
  const text = JSON.stringify(args);
  return text && text !== "{}" ? text.slice(0, 160) : "";
}

export function approvalCommand(approval: ToolApproval): string {
  const args = approval.arguments || {};
  if (typeof args.command === "string") return args.command;
  try {
    return JSON.stringify(args, null, 2);
  } catch {
    return String(args);
  }
}

export function approvalAction(approval: ToolApproval): string {
  switch (approval.tool_name) {
    case "local_run_command":
      return "想运行命令";
    case "local_read_file":
      return "想读取文件";
    case "local_list_dir":
      return "想查看目录";
    case "write_file":
      return "想写入文件";
    default:
      return `想使用 ${TOOL_LABELS[approval.tool_name] ?? approval.tool_name}`;
  }
}

/** 首页审批卡的一行预览：命令带提示符，路径只显示路径，其余压缩成单行。 */
export function approvalPreview(approval: ToolApproval): string {
  const args = approval.arguments || {};
  if (approval.tool_name === "local_run_command" && typeof args.command === "string") {
    return `$ ${args.command}`;
  }
  if (typeof args.path === "string") return args.path;
  return approvalCommand(approval).replace(/\s+/g, " ").slice(0, 140);
}

export function matchesRun(run: AgentRunSummary, term: string): boolean {
  if (!term) return true;
  return [run.question, run.agent_name, run.status, statusMeta(run.status).label]
    .filter(Boolean)
    .join(" ")
    .toLowerCase()
    .includes(term);
}

export function matchesApproval(approval: ToolApproval, run: AgentRunSummary | undefined, term: string): boolean {
  if (!term) return true;
  return [
    run?.question,
    run?.agent_name,
    approval.tool_name,
    TOOL_LABELS[approval.tool_name],
    approvalAction(approval),
    approvalPreview(approval),
    approval.reason,
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase()
    .includes(term);
}

export function formatResult(value: unknown): string {
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2) ?? String(value);
  } catch {
    return String(value);
  }
}
