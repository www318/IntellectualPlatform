/**
 * 本机恢复索引：只记录定位与同步元数据，不保存令牌、提示词或文件正文。
 *
 * 键按租户 + 用户隔离；每条记录带格式版本，写入时按最近同步时间排序并限量。
 * 它只帮助主窗口找到上次查看的 Team Run，服务端事实仍须通过只读接口重新核对。
 */
import type { TeamBoard } from "../types";
import type { RunDeliveryAttempt } from "./pages/RunDeliveries";

export const RECOVERY_CHANGED_EVENT = "ipx:recovery-index-changed";
export const RECOVERY_INDEX_VERSION = 1;
export const RECOVERY_MAX_ENTRIES = 8;

export interface RecoveryScope {
  tenant_id: string;
  user_id: string;
}

export interface RecoveryEntry {
  format_version: 1;
  tenant_id: string;
  user_id: string;
  project_id: string | null;
  run_id: string;
  view: "teams";
  last_event_seq: number | null;
  last_status: string;
  last_synced_at: string;
}

export interface RecoveryEntryInput {
  project_id: string | null;
  run_id: string;
  view?: "teams";
  last_event_seq?: number | null;
  last_status: string;
  last_synced_at?: string;
}

export interface RecoveryIndex {
  version: 1;
  entries: RecoveryEntry[];
}

function emptyIndex(): RecoveryIndex {
  return { version: RECOVERY_INDEX_VERSION, entries: [] };
}

export function recoveryStorageKey(scope: RecoveryScope): string {
  return `ipx.desktop.recovery.v1:${encodeURIComponent(scope.tenant_id)}:${encodeURIComponent(scope.user_id)}`;
}

function dismissedStorageKey(scope: RecoveryScope): string {
  return `ipx.desktop.recovery.dismissed.v1:${encodeURIComponent(scope.tenant_id)}:${encodeURIComponent(scope.user_id)}`;
}

function isRecoveryEntry(value: unknown, scope: RecoveryScope): value is RecoveryEntry {
  if (!value || typeof value !== "object") return false;
  const entry = value as Record<string, unknown>;
  return (
    entry.format_version === 1 &&
    entry.tenant_id === scope.tenant_id &&
    entry.user_id === scope.user_id &&
    (typeof entry.project_id === "string" || entry.project_id === null) &&
    typeof entry.run_id === "string" &&
    entry.run_id.length > 0 &&
    entry.view === "teams" &&
    (entry.last_event_seq === null ||
      (typeof entry.last_event_seq === "number" && Number.isFinite(entry.last_event_seq))) &&
    typeof entry.last_status === "string" &&
    typeof entry.last_synced_at === "string"
  );
}

function sorted(entries: RecoveryEntry[]): RecoveryEntry[] {
  return [...entries].sort((a, b) => {
    const time = Date.parse(b.last_synced_at) - Date.parse(a.last_synced_at);
    return Number.isFinite(time) && time !== 0 ? time : a.run_id.localeCompare(b.run_id);
  });
}

export function readRecoveryIndex(storage: Storage, scope: RecoveryScope): RecoveryIndex {
  let parsed: unknown;
  try {
    const raw = storage.getItem(recoveryStorageKey(scope));
    if (!raw) return emptyIndex();
    parsed = JSON.parse(raw);
  } catch {
    return emptyIndex();
  }
  if (!parsed || typeof parsed !== "object") return emptyIndex();
  const candidate = parsed as { version?: unknown; entries?: unknown };
  if (candidate.version !== RECOVERY_INDEX_VERSION || !Array.isArray(candidate.entries)) {
    return emptyIndex();
  }
  // 损坏、跨账号或未知版本的条目一律忽略；旧格式不会被当作已验证事实展示。
  const seen = new Set<string>();
  const entries: RecoveryEntry[] = [];
  for (const value of candidate.entries) {
    if (!isRecoveryEntry(value, scope) || seen.has(value.run_id)) continue;
    seen.add(value.run_id);
    entries.push(value);
  }
  return { version: RECOVERY_INDEX_VERSION, entries: sorted(entries).slice(0, RECOVERY_MAX_ENTRIES) };
}

export function readRecoveryEntries(storage: Storage, scope: RecoveryScope): RecoveryEntry[] {
  return readRecoveryIndex(storage, scope).entries;
}

function writeRecoveryIndex(storage: Storage, scope: RecoveryScope, entries: RecoveryEntry[]): void {
  try {
    const index: RecoveryIndex = { version: RECOVERY_INDEX_VERSION, entries: sorted(entries).slice(0, RECOVERY_MAX_ENTRIES) };
    storage.setItem(recoveryStorageKey(scope), JSON.stringify(index));
  } catch {
    // 存储不可用或配额已满时恢复卡片不出现，但正常页面仍可使用。
  }
}

export function rememberRecoveryEntry(
  storage: Storage,
  scope: RecoveryScope,
  input: RecoveryEntryInput,
): RecoveryIndex {
  const current = readRecoveryEntries(storage, scope);
  const existing = current.find((entry) => entry.run_id === input.run_id);
  const previousSeq = existing?.last_event_seq ?? 0;
  const nextSeq = Math.max(previousSeq, input.last_event_seq ?? 0);
  const entry: RecoveryEntry = {
    format_version: 1,
    tenant_id: scope.tenant_id,
    user_id: scope.user_id,
    project_id: input.project_id ?? existing?.project_id ?? null,
    run_id: input.run_id,
    view: input.view ?? "teams",
    last_event_seq: nextSeq > 0 ? nextSeq : null,
    last_status: input.last_status || existing?.last_status || "unknown",
    last_synced_at: input.last_synced_at ?? new Date().toISOString(),
  };
  const merged = [...current.filter((item) => item.run_id !== entry.run_id), entry];
  writeRecoveryIndex(storage, scope, merged);
  return readRecoveryIndex(storage, scope);
}

export function removeRecoveryEntry(storage: Storage, scope: RecoveryScope, runId: string): void {
  writeRecoveryIndex(
    storage,
    scope,
    readRecoveryEntries(storage, scope).filter((entry) => entry.run_id !== runId),
  );
}

export function readDismissedRecoveryIds(session: Storage, scope: RecoveryScope): string[] {
  try {
    const raw = session.getItem(dismissedStorageKey(scope));
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((item): item is string => typeof item === "string") : [];
  } catch {
    return [];
  }
}

export function dismissRecovery(session: Storage, scope: RecoveryScope, runIds: readonly string[]): void {
  try {
    const next = new Set([...readDismissedRecoveryIds(session, scope), ...runIds]);
    session.setItem(dismissedStorageKey(scope), JSON.stringify([...next]));
  } catch {
    // 会话存储失败只影响本次弹窗抑制，不影响恢复入口。
  }
}

export function notifyRecoveryChanged(): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(RECOVERY_CHANGED_EVENT));
}

export type RecoveryPhase = "completed" | "running" | "needs-decision";

function compareAttempt(a: RunDeliveryAttempt, b: RunDeliveryAttempt): number {
  if (a.attempt_no !== b.attempt_no) return a.attempt_no - b.attempt_no;
  return (a.created_at ?? "").localeCompare(b.created_at ?? "");
}

export function latestDeliveryAttempt(attempts: readonly RunDeliveryAttempt[]): RunDeliveryAttempt | null {
  return attempts.reduce<RunDeliveryAttempt | null>(
    (latest, attempt) => (latest === null || compareAttempt(attempt, latest) > 0 ? attempt : latest),
    null,
  );
}

export function latestPassedDeliveryAttempt(attempts: readonly RunDeliveryAttempt[]): RunDeliveryAttempt | null {
  return attempts.reduce<RunDeliveryAttempt | null>((latest, attempt) => {
    if (attempt.status !== "passed") return latest;
    return latest === null || compareAttempt(attempt, latest) > 0 ? attempt : latest;
  }, null);
}

/**
 * 最新一次失败不能被前一次通过覆盖。只有本次 Team Run 是最新交付通过时才算“已完成”。
 */
export function recoveryPhase(board: TeamBoard, attempts: readonly RunDeliveryAttempt[]): RecoveryPhase {
  const status = String(board.run.status ?? "").toLowerCase();
  const waiting = board.tasks.some((task) => /waiting_approval|approval_required|awaiting_approval/i.test(task.status ?? ""));
  if (waiting || status === "waiting_approval") return "needs-decision";
  if (["running", "pending", "queued"].includes(status)) return "running";
  if (status === "completed") {
    const latest = latestDeliveryAttempt(attempts);
    return latest?.status === "passed" ? "completed" : "needs-decision";
  }
  return "needs-decision";
}

export function deliveryFileCount(attempt: RunDeliveryAttempt | null | undefined): number {
  const build = attempt?.build;
  const manifest = build && typeof build === "object" ? (build as { manifest?: unknown }).manifest : null;
  const files = manifest && typeof manifest === "object" ? (manifest as { files?: unknown }).files : null;
  return Array.isArray(files) ? files.length : 0;
}
