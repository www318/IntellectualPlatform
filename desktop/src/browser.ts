/**
 * 工作区内嵌浏览器：Tauri 原生子 WebView + 多标签管理。
 *
 * 前端只负责布局、地址栏与内部页面（历史/书签/下载/设置/Agent 快照）；
 * 网页渲染、导航事件、下载落盘与 Agent 动作全部在 Rust 侧完成。
 */

import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";

export type BrowserView =
  | "page"
  | "newtab"
  | "history"
  | "bookmarks"
  | "downloads"
  | "settings"
  | "agent"
  | "tasks"
  | "egress";

export interface BrowserTabView {
  id: string;
  url: string;
  title: string;
  loading: boolean;
  canGoBack: boolean;
  canGoForward: boolean;
  isActive: boolean;
  isPinned: boolean;
  createdAt: number;
}

export interface BrowserStatePayload {
  tabs: BrowserTabView[];
  activeId: string | null;
  closedCount: number;
}

export interface BrowserHistoryEntry {
  id: string;
  tabId: string;
  url: string;
  title: string;
  visitedAt: number;
}

export interface BrowserBookmark {
  id: string;
  url: string;
  title: string;
  favicon: string;
  createdAt: number;
}

export interface BrowserDownload {
  id: string;
  url: string;
  fileName: string;
  filePath: string;
  totalBytes: number | null;
  receivedBytes: number;
  status: string;
  /** native：WebView 原生下载；managed：受控 HTTP 下载。 */
  mode?: string;
  createdAt: number;
  updatedAt: number;
}

export interface BrowserSettings {
  homepage: string;
  searchEngine: string;
  downloadDir: string;
  restoreSession: boolean;
  agentEnabled: boolean;
  blockedHosts: string[];
  // BW-08：出口代理是否允许本地/私有网段（开发场景显式开启，默认关闭）。
  allowLocalEgress: boolean;
}

export interface BrowserElement {
  refId: string;
  role: string;
  name: string;
  tagName: string;
  inputType: string;
  placeholder: string;
  visible: boolean;
  enabled: boolean;
  editable: boolean;
  domPath: string;
}

export interface BrowserSnapshot {
  snapshotId: string;
  tabId: string;
  /** 生成快照时的导航 ID；页面导航后旧快照不可再执行动作。 */
  navigationId: string;
  url: string;
  title: string;
  capturedAt: number;
  generation: number;
  text: string;
  elements: BrowserElement[];
  omitted: number;
}

export interface BrowserAuditEntry {
  id: string;
  tabId: string;
  action: string;
  target: string;
  snapshotId: string;
  actionHash: string;
  approvalId: string;
  actor?: string;
  result: string;
  createdAt: number;
}

export interface BrowserBlockedEvent {
  tabId: string;
  url: string;
  reason: string;
}

/* ---------------- BW-08：受控网络出口 ---------------- */
/** 出口代理决策日志行（内存环形，来自 browser_egress_log）。 */
export interface EgressLogEntry {
  target: string;
  kind: "connect" | "http" | "startup";
  allowed: boolean;
  reason: string;
  createdAt: number;
}

export interface EgressLogResponse {
  /** None 表示出口代理未启动，WebView 已降级为直连。 */
  port: number | null;
  entries: EgressLogEntry[];
}

/* ---------------- BW-09-03：导航事件完整性 ---------------- */

export type NavAttribution = "current" | "stale" | "unknown";

export interface NavTimelineEntry {
  sequence: number;
  kind: "started" | "completed" | "title";
  url: string;
  navigationId: string;
  attribution: NavAttribution;
  applied: boolean;
  at: number;
}

export interface NavigationStats {
  applied: number;
  staleDropped: number;
  unknown: number;
  unknownDropped: number;
  consistencyWarnings: number;
}

export interface NavIntegrity {
  tabId: string;
  generation: number;
  navigationId: string;
  navStartedAt: number;
  url: string;
  urlConfirmed: boolean;
  pendingUrl: string | null;
  eventSequence: number;
  stats: NavigationStats;
  timeline: NavTimelineEntry[];
}

/* ---------------- BW-06/07：Browser Task Runtime ---------------- */

export type BrowserTaskStatus =
  | "created"
  | "planning"
  | "ready"
  | "running"
  | "paused"
  | "waitingApproval"
  | "recovering"
  | "needsUserInput"
  | "completed"
  | "failed"
  | "cancelled";

export type BrowserStepStatus =
  | "pending"
  | "running"
  | "waitingApproval"
  | "completed"
  | "failed"
  | "skipped"
  | "uncertain";

export interface BrowserTaskBudget {
  maxSteps: number;
  maxRuntimeSeconds: number;
  maxTabs: number;
  maxSnapshotBytes: number;
  maxRetriesPerStep: number;
  approvalWaitSeconds: number;
  maxConsecutiveFailures: number;
  maxPageReadBytes: number;
  maxDownloadBytes: number;
  maxModelTokens: number;
  maxCostMicrousd: number;
}

export interface BrowserTaskUsage {
  actionExecutions: number;
  pageReads: number;
  pageReadBytes: number;
  snapshotBytes: number;
  downloadBytes: number;
  tabsOpened: number;
  modelTokens: number;
  costMicrousd: number;
  consecutiveFailures: number;
}

export interface BrowserTaskApproval {
  stepId: string;
  actionHash: string;
  tabId: string;
  snapshotId: string;
  reason: string;
  requestedAt: number;
  expiresAt: number;
  approvalId: string | null;
}

export interface BrowserTaskStepView {
  id: string;
  taskId: string;
  sequence: number;
  action: string;
  input: Record<string, unknown>;
  output: Record<string, unknown> | null;
  status: BrowserStepStatus;
  snapshotId: string | null;
  navigationId: string | null;
  attempts: number;
  sideEffect: boolean;
  lastError: string | null;
  startedAt: number | null;
  finishedAt: number | null;
}

export interface BrowserTaskView {
  id: string;
  rootRunId: string;
  parentRunId: string | null;
  goal: string;
  status: BrowserTaskStatus;
  maxSteps: number;
  currentStep: number;
  maxRuntimeSeconds: number;
  maxTabs: number;
  createdAt: number;
  updatedAt: number;
  steps: BrowserTaskStepView[];
  budget: BrowserTaskBudget;
  usage: BrowserTaskUsage;
  tabIds: string[];
  lastSnapshotId: string | null;
  lastNavigationId: string | null;
  lastUrl: string | null;
  pendingApproval: BrowserTaskApproval | null;
  uncertainStepId: string | null;
  startedAt: number | null;
  finishedAt: number | null;
  result: unknown;
  error: string | null;
  /** 网关预算事件的最近 sequence（去重依据）。 */
  budgetSequence: number;
}

/** browser_task_list 返回的精简行，字段是完整任务的子集。 */
export interface BrowserTaskSummary {
  id: string;
  goal: string;
  status: BrowserTaskStatus;
  rootRunId: string;
  parentRunId: string | null;
  currentStep: number;
  totalSteps: number;
  completedSteps: number;
  failedSteps: number;
  elapsedMs: number;
  usage: BrowserTaskUsage;
  result: unknown;
  error: string | null;
}

const TASK_STATUS_LABELS: Record<BrowserTaskStatus, string> = {
  created: "已创建",
  planning: "规划中",
  ready: "待执行",
  running: "执行中",
  paused: "已暂停",
  waitingApproval: "等待审批",
  recovering: "恢复中",
  needsUserInput: "需要确认",
  completed: "已完成",
  failed: "已失败",
  cancelled: "已取消",
};

const STEP_STATUS_LABELS: Record<BrowserStepStatus, string> = {
  pending: "等待",
  running: "执行中",
  waitingApproval: "待审批",
  completed: "完成",
  failed: "失败",
  skipped: "跳过",
  uncertain: "结果不确定",
};

export function taskStatusLabel(status: BrowserTaskStatus): string {
  return TASK_STATUS_LABELS[status] ?? status;
}

export function stepStatusLabel(status: BrowserStepStatus): string {
  return STEP_STATUS_LABELS[status] ?? status;
}

/** 未进入终态的任务需要 UI 持续跟踪。 */
export function isTaskActive(status: BrowserTaskStatus): boolean {
  return !["completed", "failed", "cancelled"].includes(status);
}

export function canPauseTask(status: BrowserTaskStatus): boolean {
  return isTaskActive(status) && status !== "paused";
}

export function canResumeTask(status: BrowserTaskStatus): boolean {
  return ["paused", "needsUserInput"].includes(status);
}

export function canCancelTask(status: BrowserTaskStatus): boolean {
  return isTaskActive(status);
}

/** 从完整任务推导列表行，保证事件更新与列表数据形状一致。 */
export function taskToSummary(task: BrowserTaskView): BrowserTaskSummary {
  return {
    id: task.id,
    goal: task.goal,
    status: task.status,
    rootRunId: task.rootRunId,
    parentRunId: task.parentRunId,
    currentStep: task.currentStep,
    totalSteps: task.steps.length,
    completedSteps: task.steps.filter((step) => step.status === "completed").length,
    failedSteps: task.steps.filter(
      (step) => step.status === "failed" || step.status === "uncertain",
    ).length,
    elapsedMs: task.startedAt ? (task.finishedAt ?? Date.now()) - task.startedAt : 0,
    usage: task.usage,
    result: task.result,
    error: task.error,
  };
}

/** 预算使用率（0-100，可超过 100 表示已超限）。 */
export function budgetPercent(used: number, limit: number): number {
  if (!limit) return 0;
  return Math.round((used / limit) * 100);
}

const DEFAULT_SEARCH = "https://www.google.com/search?q={query}";

/**
 * 规范化地址：允许省略协议，本地地址默认 http，其余默认 https。
 * 只接受 http/https，其他协议返回 null。
 */
export function normalizeBrowserUrl(value: string): string | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  if (/^[a-zA-Z][a-zA-Z\d+.-]*:\/\//.test(trimmed)) {
    return /^https?:\/\//i.test(trimmed) ? trimmed : null;
  }
  // 没有 `//` 的危险协议（javascript:、data: 等）不能被补全成 https 地址。
  if (/^(javascript|data|file|blob|about|mailto|tel|vbscript|filesystem):/i.test(trimmed)) {
    return null;
  }
  const isLocal = /^(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(:\d+)?([/?#]|$)/i.test(trimmed);
  return `${isLocal ? "http" : "https"}://${trimmed}`;
}

/** 地址栏输入既可能是网址，也可能是搜索词。 */
export function resolveBrowserInput(value: string, searchEngine?: string): string | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const schemeMatch = trimmed.match(/^([a-zA-Z][a-zA-Z\d+.-]*):([\s\S]*)$/);
  if (schemeMatch) {
    // 形如 `rust: tauri` 的搜索词在冒号后带有空格，仍按搜索处理。
    const rest = schemeMatch[2];
    if (rest.startsWith("//") || !/^\s/.test(rest)) {
      return normalizeBrowserUrl(trimmed);
    }
  }
  const looksLikeHost =
    !/\s/.test(trimmed) &&
    (/^localhost(:\d+)?([/?#]|$)/i.test(trimmed) ||
      /^(\d{1,3}\.){3}\d{1,3}(:\d+)?([/?#]|$)/.test(trimmed) ||
      /^\[?[a-f0-9:]+\]?(:\d+)?([/?#]|$)/i.test(trimmed) ||
      /\.[a-z]{2,}(:\d+)?([/?#]|$)/i.test(trimmed));
  if (looksLikeHost) {
    return normalizeBrowserUrl(trimmed);
  }
  const template = (searchEngine || DEFAULT_SEARCH).trim() || DEFAULT_SEARCH;
  const encoded = encodeURIComponent(trimmed);
  return template.includes("{query}")
    ? template.replace("{query}", encoded)
    : `${template}${encoded}`;
}

export function displayUrl(url: string): string {
  return url.replace(/^https?:\/\//i, "").replace(/\/$/, "");
}

/** 下载仍在进行（含等待取消生效）。 */
export function isDownloadActive(status: string): boolean {
  return ["created", "starting", "downloading", "cancelRequested"].includes(status);
}

/** 下载可以请求取消（尚未进入取消流程）。 */
export function canCancelDownload(status: string): boolean {
  return ["created", "starting", "downloading"].includes(status);
}

export function hostOf(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return "";
  }
}

function boundsOf(host: HTMLElement): { x: number; y: number; width: number; height: number } | null {
  if (!host.isConnected) return null;
  const rect = host.getBoundingClientRect();
  if (rect.width < 2 || rect.height < 2) return null;
  return { x: rect.left, y: rect.top, width: rect.width, height: rect.height };
}

/** 观察宿主元素，把布局变化转成原生 WebView 的矩形更新。 */
export function observeBrowserHost(
  host: HTMLElement,
  onChange: (bounds: { x: number; y: number; width: number; height: number }) => void,
): () => void {
  let frame = 0;
  const schedule = () => {
    if (frame) return;
    frame = window.requestAnimationFrame(() => {
      frame = 0;
      const bounds = boundsOf(host);
      if (bounds) onChange(bounds);
    });
  };
  const observer = new ResizeObserver(schedule);
  observer.observe(host);
  window.addEventListener("resize", schedule);
  document.addEventListener("scroll", schedule, { capture: true, passive: true });
  schedule();
  return () => {
    if (frame) window.cancelAnimationFrame(frame);
    observer.disconnect();
    window.removeEventListener("resize", schedule);
    document.removeEventListener("scroll", schedule, { capture: true });
  };
}

export function browserBounds(host: HTMLElement): { x: number; y: number; width: number; height: number } | null {
  return boundsOf(host);
}

export const browserApi = {
  state: () => invoke<BrowserStatePayload>("browser_state"),
  createTab: (url: string | null, rect: { x: number; y: number; width: number; height: number }) =>
    invoke<BrowserTabView>("browser_create_tab", { url, ...rect }),
  ensureTab: (rect: { x: number; y: number; width: number; height: number }) =>
    invoke<BrowserTabView>("browser_ensure_tab", rect),
  activateTab: (tabId: string, rect: { x: number; y: number; width: number; height: number }) =>
    invoke<BrowserTabView>("browser_activate_tab", { tabId, ...rect }),
  closeTab: (tabId: string) => invoke<void>("browser_close_tab", { tabId }),
  reopenTab: () => invoke<BrowserTabView>("browser_reopen_tab"),
  closeAll: () => invoke<void>("browser_close_all"),
  reorderTab: (from: number, to: number) => invoke<void>("browser_reorder_tab", { from, to }),
  togglePin: (tabId: string) => invoke<void>("browser_toggle_pin", { tabId }),
  navigate: (tabId: string, url: string) => invoke<BrowserTabView>("browser_navigate", { tabId, url }),
  back: (tabId: string) => invoke<BrowserTabView>("browser_back", { tabId }),
  forward: (tabId: string) => invoke<BrowserTabView>("browser_forward", { tabId }),
  reload: (tabId: string) => invoke<void>("browser_reload", { tabId }),
  stop: (tabId: string) => invoke<void>("browser_stop", { tabId }),
  setBounds: (tabId: string, rect: { x: number; y: number; width: number; height: number }) =>
    invoke<void>("browser_set_bounds", { tabId, ...rect }),
  hide: () => invoke<void>("browser_hide"),
  show: () => invoke<void>("browser_show"),
  syncUrl: (tabId: string) => invoke<string | null>("browser_sync_url", { tabId }),
  snapshot: (tabId: string) => invoke<BrowserSnapshot>("browser_snapshot", { tabId }),
  history: (query: string, limit = 200) =>
    invoke<BrowserHistoryEntry[]>("browser_history", { query, limit }),
  deleteHistory: (id: string) => invoke<void>("browser_history_delete", { id }),
  clearHistory: () => invoke<void>("browser_history_clear"),
  bookmarks: () => invoke<BrowserBookmark[]>("browser_bookmarks"),
  addBookmark: (url: string, title: string) =>
    invoke<BrowserBookmark>("browser_bookmark_add", { url, title }),
  removeBookmark: (id: string) => invoke<void>("browser_bookmark_remove", { id }),
  downloads: () => invoke<BrowserDownload[]>("browser_downloads"),
  cancelDownload: (id: string) => invoke<void>("browser_download_cancel", { id }),
  retryDownload: (id: string) => invoke<BrowserDownload>("browser_download_retry", { id }),
  settings: () => invoke<BrowserSettings>("browser_settings"),
  saveSettings: (settings: BrowserSettings) =>
    invoke<BrowserSettings>("browser_settings_save", { settings }),
  audit: (limit = 100) => invoke<BrowserAuditEntry[]>("browser_audit", { limit }),
  devtools: (tabId: string) => invoke<void>("browser_devtools", { tabId }),
  tasks: (status: string | null, limit = 50) =>
    invoke<{ tasks: BrowserTaskSummary[]; activeCount: number }>("browser_tasks", { status, limit }),
  taskDetail: (taskId: string) =>
    invoke<{ task: BrowserTaskView }>("browser_task_detail", { taskId }),
  taskPause: (taskId: string) =>
    invoke<{ status: string; task: BrowserTaskSummary }>("browser_task_pause", { taskId }),
  taskResume: (taskId: string, acceptUncertain = false) =>
    invoke<{ status: string; task: BrowserTaskSummary }>("browser_task_resume", {
      taskId,
      acceptUncertain,
    }),
  taskCancel: (taskId: string) =>
    invoke<{ status: string; task: BrowserTaskSummary }>("browser_task_cancel", { taskId }),
  taskApprove: (taskId: string, decision: "approve" | "deny") =>
    invoke<{ status: string; approvalId: string | null; task: BrowserTaskSummary }>(
      "browser_task_approve",
      { taskId, decision },
    ),
  egressLog: (limit = 100) => invoke<EgressLogResponse>("browser_egress_log", { limit }),
  navigationIntegrity: (tabId: string | null = null) =>
    invoke<{ tabs: NavIntegrity[] }>("browser_navigation_integrity", { tabId }),
};

export async function checkBrowserUrl(
  url: string,
): Promise<{ ok: true } | { ok: false; error: string }> {
  try {
    await invoke("browser_check", { url });
    return { ok: true };
  } catch (error) {
    return { ok: false, error: typeof error === "string" ? error : "无法访问该地址" };
  }
}

export function onBrowserState(
  handler: (payload: BrowserStatePayload) => void,
): Promise<UnlistenFn> {
  return listen<BrowserStatePayload>("browser-state", (event) => handler(event.payload));
}

export function onBrowserDownloads(
  handler: (payload: BrowserDownload[]) => void,
): Promise<UnlistenFn> {
  return listen<BrowserDownload[]>("browser-downloads", (event) => handler(event.payload));
}

export function onBrowserBlocked(
  handler: (payload: BrowserBlockedEvent) => void,
): Promise<UnlistenFn> {
  return listen<BrowserBlockedEvent>("browser-blocked", (event) => handler(event.payload));
}

export function onBrowserAudit(
  handler: (payload: BrowserAuditEntry[]) => void,
): Promise<UnlistenFn> {
  return listen<BrowserAuditEntry[]>("browser-audit", (event) => handler(event.payload));
}

/** 任务状态每次变化都会广播完整任务（含步骤与预算用量）。 */
export function onBrowserTask(
  handler: (payload: { task: BrowserTaskView }) => void,
): Promise<UnlistenFn> {
  return listen<{ task: BrowserTaskView }>("browser-task", (event) => handler(event.payload));
}

/** BW-09-02：网关推送的权威预算快照（桌面端按 sequence 去重后广播）。 */
export interface BrowserTaskBudgetSnapshot {
  type: "browser-task.budget.snapshot";
  taskId: string;
  rootRunId: string;
  sequence: number;
  usage: {
    tokens: number;
    costMicrousd: number;
    steps: number;
    pageReadBytes: number;
    downloadBytes: number;
  };
  limits: {
    tokens: number;
    costMicrousd: number;
    steps: number;
    pageReadBytes: number;
    downloadBytes: number;
  };
  status: string;
}

export function onBrowserTaskBudget(
  handler: (payload: BrowserTaskBudgetSnapshot) => void,
): Promise<UnlistenFn> {
  return listen<BrowserTaskBudgetSnapshot>("browser-task-budget", (event) =>
    handler(event.payload),
  );
}
