/**
 * React 外壳的 API 装配层。
 *
 * 传输、会话与 SSE 解析都在 `@ipx/ui-contract` 里；这里只做两件平台相关的事：
 * 决定令牌落到哪里（系统凭据存储 vs 浏览器 localStorage），以及把基址固定到
 * 本机 API。换 Web/React 之外的外壳时，这一层可以整份复用。
 */
import { invoke, isTauri } from "@tauri-apps/api/core";
import {
  SessionStore,
  createApiClient,
  type TokenPair,
  type TokenStorage,
} from "@ipx/ui-contract";

export const API_ORIGIN = (import.meta.env.VITE_API_ORIGIN ?? "http://127.0.0.1:18080").replace(
  /\/+$/,
  "",
);

/** 登录时记住的租户 slug；只属于 Desktop 的本地上下文，不进共享 SessionStore。 */
export const TENANT_SLUG_KEY = "ipx.desktop.tenant_slug";

export function readTenantSlug(): string {
  try {
    return localStorage.getItem(TENANT_SLUG_KEY) ?? "";
  } catch {
    return "";
  }
}

/** 登录成功后记住租户 slug；存储不可用时忽略，不影响本次会话。 */
export function writeTenantSlug(slug: string): void {
  const trimmed = slug.trim();
  if (!trimmed) return;
  try {
    localStorage.setItem(TENANT_SLUG_KEY, trimmed);
  } catch {
    // 浏览器禁用 localStorage 时只是下次要重新输入。
  }
}

const TOKEN_KEY = "ipx.desktop.token";
const REFRESH_KEY = "ipx.desktop.refresh";
const SECURE_ACCESS = "session.access";
const SECURE_REFRESH = "session.refresh";

function legacyPair(): TokenPair {
  return { access: localStorage.getItem(TOKEN_KEY), refresh: localStorage.getItem(REFRESH_KEY) };
}

/**
 * 是否使用系统凭据存储。
 *
 * dev 构建刻意不碰钥匙串：macOS 的 `security` 命令在签名不稳定（每次 cargo
 * 重编译都会变）时会对已存在的条目要求交互输入密码，表现为终端卡在
 * `password data for new item:`、界面停在启动阶段。开发期用 localStorage，
 * 打包后的正式构建才写入钥匙串。
 */
const USE_KEYCHAIN = isTauri() && !import.meta.env.DEV;

class DesktopTokenStorage implements TokenStorage {
  async load(): Promise<TokenPair> {
    if (!USE_KEYCHAIN) return legacyPair();
    try {
      const access = await invoke<string | null>("secure_store_get", { key: SECURE_ACCESS });
      if (access) {
        const refresh = await invoke<string | null>("secure_store_get", { key: SECURE_REFRESH });
        // 旧安装把令牌明文放在 localStorage：迁移后立即删掉明文副本。
        localStorage.removeItem(TOKEN_KEY);
        localStorage.removeItem(REFRESH_KEY);
        return { access, refresh };
      }
      const legacy = legacyPair();
      if (legacy.access) {
        await this.save(legacy);
        localStorage.removeItem(TOKEN_KEY);
        localStorage.removeItem(REFRESH_KEY);
      }
      return legacy;
    } catch {
      // 凭据存储不可用（用户拒绝授权 / Linux 无后端）时退回旧位置，保证能登录。
      return legacyPair();
    }
  }

  async save(pair: TokenPair): Promise<void> {
    if (!USE_KEYCHAIN) {
      if (pair.access) localStorage.setItem(TOKEN_KEY, pair.access);
      if (pair.refresh) localStorage.setItem(REFRESH_KEY, pair.refresh);
      return;
    }
    // Each token is persisted independently: a partial keychain failure must not
    // duplicate an already-securely-stored token into localStorage.
    if (pair.access) {
      try {
        await invoke("secure_store_set", { key: SECURE_ACCESS, value: pair.access });
        localStorage.removeItem(TOKEN_KEY);
      } catch {
        localStorage.setItem(TOKEN_KEY, pair.access);
      }
    }
    if (pair.refresh) {
      try {
        await invoke("secure_store_set", { key: SECURE_REFRESH, value: pair.refresh });
        localStorage.removeItem(REFRESH_KEY);
      } catch {
        localStorage.setItem(REFRESH_KEY, pair.refresh);
      }
    }
  }

  async clear(): Promise<void> {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(REFRESH_KEY);
    window.dispatchEvent(new Event("ipx:session-cleared"));
    if (!USE_KEYCHAIN) return;
    await Promise.all([
      invoke("secure_store_delete", { key: SECURE_ACCESS }).catch(() => undefined),
      invoke("secure_store_delete", { key: SECURE_REFRESH }).catch(() => undefined),
    ]);
  }
}

export const session = new SessionStore(new DesktopTokenStorage());

export const client = createApiClient({
  baseUrl: `${API_ORIGIN}/api`,
  session,
});

/** 统一任务控制面的动作能力；`supported=false` 时 UI 不得显示可点击按钮。 */
export interface TaskActionCapability {
  supported: boolean;
  states?: string[];
  reason?: string;
}

export interface TaskControlQuestion {
  id: string;
  question: string;
  options: string[];
  created_at?: string;
}

export interface TaskControlSnapshot {
  id: string;
  kind: string;
  status: string;
  created_at: string;
  started_at?: string | null;
  completed_at?: string | null;
  parent_run_id?: string | null;
  next_sequence: number;
  permission_mode?: string;
  question_preview?: string;
  answer_preview?: string;
  agent?: {
    id: string;
    agent_name: string;
    question: string;
    answer: string;
    error: string;
    status: string;
  } | null;
  pending_question?: TaskControlQuestion | null;
  pending_approval_id?: string | null;
  children?: Array<{ id: string; kind: string; status: string; created_at: string }>;
  actions: Record<string, TaskActionCapability>;
}

export interface TaskControlEventPage {
  task_id: string;
  status: string;
  events: Array<{
    event_id: string;
    event_type: string;
    aggregate_version: number;
    occurred_at: string;
    payload: Record<string, unknown>;
  }>;
  next_after: number | null;
  terminal: boolean;
  sse_url: string;
}

export function listControlTasks(params: {
  status?: string;
  kind?: string;
  owner?: string;
  parent_id?: string;
  limit?: number;
} = {}): Promise<TaskControlSnapshot[]> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") query.set(key, String(value));
  }
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return client.request<TaskControlSnapshot[]>(`/task-control/tasks${suffix}`);
}

export function getControlTask(taskId: string): Promise<TaskControlSnapshot> {
  return client.request<TaskControlSnapshot>(`/task-control/tasks/${encodeURIComponent(taskId)}`);
}

export function getControlTaskEvents(
  taskId: string,
  after = 0,
  signal?: AbortSignal,
): Promise<TaskControlEventPage> {
  return client.request<TaskControlEventPage>(
    `/task-control/tasks/${encodeURIComponent(taskId)}/events?after=${after}`,
    { signal },
  );
}

export function cancelControlTask(taskId: string): Promise<{ task_id: string; status: string }> {
  return client.request<{ task_id: string; status: string }>(
    `/task-control/tasks/${encodeURIComponent(taskId)}/cancel`,
    { method: "POST" },
  );
}

export function resumeControlTask(taskId: string): Promise<{ task_id: string; status: string }> {
  return client.request<{ task_id: string; status: string }>(
    `/task-control/tasks/${encodeURIComponent(taskId)}/resume`,
    { method: "POST" },
  );
}

export function answerControlTask(taskId: string, answer: string): Promise<{ task_id: string; status: string }> {
  return client.request<{ task_id: string; status: string }>(
    `/task-control/tasks/${encodeURIComponent(taskId)}/input`,
    { method: "POST", body: { answer } },
  );
}

export function waitControlTask(taskId: string, timeoutSeconds = 30): Promise<{
  task: TaskControlSnapshot;
  terminal: boolean;
  timed_out: boolean;
}> {
  return client.request<{ task: TaskControlSnapshot; terminal: boolean; timed_out: boolean }>(
    `/task-control/tasks/${encodeURIComponent(taskId)}/wait`,
    { method: "POST", body: { timeout_seconds: timeoutSeconds } },
  );
}
