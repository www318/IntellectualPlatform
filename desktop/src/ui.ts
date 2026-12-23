const HTML_ESCAPES: Record<string, string> = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};

export function esc(value: unknown): string {
  return String(value ?? "").replace(/[&<>"']/g, (char) => HTML_ESCAPES[char] ?? char);
}

export function byId<T extends HTMLElement>(id: string): T {
  const element = document.getElementById(id);
  if (!element) throw new Error(`缺少元素 #${id}`);
  return element as T;
}

/** 今天 09:41 / 昨天 18:02 / 11-28 14:30 */
export function fmtTime(value?: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const time = date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
  const startOfToday = new Date();
  startOfToday.setHours(0, 0, 0, 0);
  const dayMs = 86_400_000;
  if (date.getTime() >= startOfToday.getTime()) return `今天 ${time}`;
  if (date.getTime() >= startOfToday.getTime() - dayMs) return `昨天 ${time}`;
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${month}-${day} ${time}`;
}

export function fmtDuration(from?: string | null, to?: string | null): string {
  if (!from || !to) return "—";
  const start = new Date(from).getTime();
  const end = new Date(to).getTime();
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return "—";
  const ms = end - start;
  if (ms < 1000) return `${ms}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  const minutes = Math.floor(ms / 60_000);
  const seconds = Math.round((ms % 60_000) / 1000);
  return `${minutes}m${String(seconds).padStart(2, "0")}s`;
}

const STATUS: Record<string, { label: string; tone: string }> = {
  queued: { label: "排队中", tone: "" },
  running: { label: "运行中", tone: "brand" },
  in_progress: { label: "进行中", tone: "brand" },
  waiting_approval: { label: "等待审批", tone: "warn" },
  waiting_input: { label: "等待输入", tone: "warn" },
  paused: { label: "已暂停", tone: "" },
  prepared: { label: "已准备", tone: "" },
  pending: { label: "待处理", tone: "warn" },
  completed: { label: "已完成", tone: "ok" },
  partially_completed: { label: "部分完成", tone: "warn" },
  // Reviewer / 子任务的成功态（小写），与账本大写 SUCCEEDED 区分来源但文案一致。
  succeeded: { label: "已成功", tone: "ok" },
  failed: { label: "失败", tone: "danger" },
  // Agent 步骤的恢复语义：重试是过程态，结果未知需要人工核实，都不是「失败」。
  retrying: { label: "重试中", tone: "brand" },
  uncertain: { label: "结果未知", tone: "warn" },
  skipped: { label: "已跳过", tone: "" },
  canceled: { label: "已取消", tone: "" },
  cancelled: { label: "已取消", tone: "" },
  // 工具执行账本的状态：STARTED/UNCERTAIN 表示调用可能已发出但没有确定回执。
  STARTED: { label: "已发出", tone: "warn" },
  UNCERTAIN: { label: "结果不确定", tone: "danger" },
  SUCCEEDED: { label: "已成功", tone: "ok" },
  // 账本完整性与预算周期状态。
  complete: { label: "完整", tone: "ok" },
  partial: { label: "存在缺口", tone: "warn" },
  empty: { label: "暂无数据", tone: "" },
  ok: { label: "额度充足", tone: "ok" },
  warning: { label: "接近上限", tone: "warn" },
  exceeded: { label: "已超额", tone: "danger" },
  inactive: { label: "未生效", tone: "" },
};

export function statusMeta(status: string): { label: string; tone: string } {
  return STATUS[status] ?? { label: status || "未知", tone: "" };
}

/**
 * 运行状态与账本状态都有 `partial`，但含义并不相同：运行表示部分步骤完成，
 * 账本表示数据存在缺口。运行相关的界面统一用这里的文案，避免把「存在缺口」
 * 当成任务结果，也避免把 `partially_succeeded` 这类状态直接显示成英文。
 */
export function runStatusMeta(status: string): { label: string; tone: string } {
  const key = status.toLowerCase();
  if (key === "partial") return { label: "部分完成", tone: "warn" };
  if (key === "partially_succeeded") return { label: "部分成功", tone: "warn" };
  if (key === "blocked") return { label: "已阻塞", tone: "danger" };
  if (key === "replayed") return { label: "已复用", tone: "" };
  return statusMeta(status);
}

export function statusChip(status: string): string {
  const { label, tone } = statusMeta(status);
  return `<span class="chip${tone ? ` ${tone}` : ""}">${esc(label)}</span>`;
}

const DOC_STATUS: Record<string, { label: string; tone: string }> = {
  queued: { label: "排队中", tone: "" },
  uploaded: { label: "已上传", tone: "" },
  indexing: { label: "索引中", tone: "brand" },
  processing: { label: "索引中", tone: "brand" },
  indexed: { label: "已索引", tone: "ok" },
  failed: { label: "索引失败", tone: "danger" },
};

export function documentStatusMeta(status: string): { label: string; tone: string } {
  return DOC_STATUS[status] ?? { label: status || "未知", tone: "" };
}

export function documentStatusChip(status: string): string {
  const { label, tone } = documentStatusMeta(status);
  return `<span class="chip${tone ? ` ${tone}` : ""}">${esc(label)}</span>`;
}

const RISK: Record<string, { label: string; tone: string }> = {
  LOW: { label: "低风险", tone: "ok" },
  MEDIUM: { label: "中风险", tone: "" },
  HIGH: { label: "高风险", tone: "warn" },
  CRITICAL: { label: "极高风险", tone: "danger" },
};

export function riskChip(level?: string | null): string {
  const key = (level ?? "").toUpperCase();
  const meta = RISK[key];
  if (!meta) return `<span class="chip">${esc(level || "未分级")}</span>`;
  return `<span class="chip${meta.tone ? ` ${meta.tone}` : ""}">${esc(meta.label)}</span>`;
}

export function fmtBytes(bytes: number): string {
  if (!bytes) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function emptyState(title: string, hint: string, action = ""): string {
  return `<div class="empty">
    <div class="empty-mark">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 6h16M4 12h16M4 18h10"/></svg>
    </div>
    <strong>${esc(title)}</strong>
    <p>${esc(hint)}</p>
    ${action ? `<div class="empty-actions">${action}</div>` : ""}
  </div>`;
}

export type ToastTone = "info" | "ok" | "warn" | "error";

type ToastSink = (message: string, tone: ToastTone) => void;

let toastSink: ToastSink | null = null;
const pendingToasts: Array<{ message: string; tone: ToastTone }> = [];
const MAX_PENDING = 20;

/** 由 ToastProvider 注册；注册前触发的通知会暂存并在挂载后补发。 */
export function setToastSink(sink: ToastSink | null): void {
  toastSink = sink;
  if (!sink) return;
  for (const item of pendingToasts.splice(0)) sink(item.message, item.tone);
}

export function toast(message: string, tone: ToastTone = "info"): void {
  if (toastSink) {
    toastSink(message, tone);
    return;
  }
  pendingToasts.push({ message, tone });
  if (pendingToasts.length > MAX_PENDING) pendingToasts.shift();
}

export function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 6) return "夜深了";
  if (hour < 12) return "早上好";
  if (hour < 14) return "中午好";
  if (hour < 18) return "下午好";
  return "晚上好";
}
