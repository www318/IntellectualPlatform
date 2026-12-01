import Constants from "expo-constants";

import type {
  AgentQuestionAnswerResult,
  AgentRunResult,
  AgentRunSummary,
  AuthResult,
  ExecutionRun,
  InboxResponse,
  KnowledgeBase,
  PushDeviceRegistration,
  RunActionResult,
  RunEventsResponse,
  ToolApproval,
  User,
} from "@/types";

import { tokenStore } from "./token-store";

/**
 * The IPX server the app talks to. Point this at your deployed API (or a LAN
 * address like `http://192.168.1.20:8000/api` when testing on a device).
 *
 * Configure it per-build in `app.json` under `expo.extra.apiBase`, or fall back
 * to the value below.
 */
const DEFAULT_API_BASE = "http://localhost:8000/api";

/**
 * `EXPO_PUBLIC_API_BASE` wins over `expo.extra.apiBase`, so EAS builds can
 * point at the deployed API without editing app.json. Expo inlines this at
 * bundle time; a missing value falls back to local development.
 */
const ENV_API_BASE = process.env.EXPO_PUBLIC_API_BASE;

export const API_BASE: string = (
  ENV_API_BASE ??
  (Constants.expoConfig?.extra as { apiBase?: string } | undefined)?.apiBase ??
  DEFAULT_API_BASE
).replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type RequestOptions = Omit<RequestInit, "body"> & { body?: unknown };

const ANONYMOUS_PATHS = new Set([
  "/auth/login",
  "/auth/register",
  "/auth/pairing-codes/redeem",
  "/auth/refresh",
]);

let unauthorizedHandler: (() => void) | null = null;

/** The auth provider installs one handler so an expired session returns to login. */
export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

// One refresh at a time: a burst of 401s must not rotate the refresh token N times.
let refreshPromise: Promise<string | null> | null = null;
let refreshInvalid = false;

async function performRefresh(): Promise<string | null> {
  refreshInvalid = false;
  const session = await tokenStore.load();
  if (!session?.refreshToken) {
    refreshInvalid = true;
    return null;
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: session.refreshToken }),
    });
  } catch {
    // Transport failure: keep the stored session so the next attempt can work.
    return null;
  }

  if (response.status === 401 || response.status === 403) {
    refreshInvalid = true;
    await tokenStore.clear();
    return null;
  }
  if (!response.ok) {
    // 5xx and other transient failures must not sign the user out.
    return null;
  }

  const result = (await response.json().catch(() => ({}))) as AuthResult;
  if (!result.access_token) {
    refreshInvalid = true;
    await tokenStore.clear();
    return null;
  }
  await tokenStore.save({
    token: result.access_token,
    refreshToken: result.refresh_token ?? session.refreshToken,
    tenantSlug: result.tenant_slug ?? session.tenantSlug,
  });
  refreshInvalid = false;
  return result.access_token;
}

function refreshAccessToken(): Promise<string | null> {
  if (!refreshPromise) {
    refreshPromise = performRefresh().finally(() => {
      refreshPromise = null;
    });
  }
  return refreshPromise;
}

async function send(
  path: string,
  options: RequestOptions,
  anonymous: boolean,
  tokenOverride?: string,
): Promise<Response> {
  const headers = new Headers(options.headers);
  let body = options.body;
  if (body !== undefined && !(body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(body);
  }

  let token = tokenOverride ?? null;
  if (!token && !anonymous) {
    token = (await tokenStore.load())?.token ?? null;
  }
  if (token) headers.set("Authorization", `Bearer ${token}`);
  else headers.delete("Authorization");

  return fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    body: body as BodyInit | undefined,
  });
}

async function parse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const payload = (await response.json().catch(() => ({}))) as { detail?: string };
    throw new ApiError(payload.detail || `请求失败 (${response.status})`, response.status);
  }
  if (response.status === 204) return null as T;
  return response.json() as Promise<T>;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const anonymous = ANONYMOUS_PATHS.has(path);
  let response = await send(path, options, anonymous);

  if (response.status === 401 && !anonymous) {
    const refreshed = await refreshAccessToken();
    if (refreshed) {
      response = await send(path, options, anonymous, refreshed);
      if (response.status !== 401) return parse<T>(response);
      unauthorizedHandler?.();
      throw new ApiError("登录已过期，请重新登录", 401);
    }
    if (refreshInvalid) {
      unauthorizedHandler?.();
      throw new ApiError("登录已过期，请重新登录", 401);
    }
    throw new ApiError("网络连接失败，请稍后重试", 0);
  }

  return parse<T>(response);
}

export const api = {
  login(input: { email: string; password: string; tenant_slug: string }) {
    return request<AuthResult>("/auth/login", { method: "POST", body: input });
  },

  redeemPairingCode(code: string) {
    return request<AuthResult>("/auth/pairing-codes/redeem", {
      method: "POST",
      body: { code },
    });
  },

  logout(refreshToken?: string) {
    return request<void>("/auth/logout", {
      method: "POST",
      body: refreshToken ? { refresh_token: refreshToken } : {},
    });
  },

  me() {
    return request<User>("/auth/me");
  },

  inbox(limit = 50) {
    return request<InboxResponse>(`/inbox?limit=${limit}`);
  },

  toolApprovals() {
    return request<ToolApproval[]>("/tool-approvals");
  },

  toolApproval(approvalId: string) {
    return request<ToolApproval>(`/tool-approvals/${approvalId}`);
  },

  decideToolApproval(approvalId: string, input: { decision: "approved" | "rejected"; reason?: string }) {
    return request<{ approval_id: string; status: string }>(
      `/tool-approvals/${approvalId}/decision`,
      { method: "POST", body: input },
    );
  },

  knowledgeBases() {
    return request<KnowledgeBase[]>("/knowledge-bases");
  },

  askAgent(kbId: string, input: { question: string; conversation_id?: string | null; agent_id?: string | null }) {
    return request<AgentRunResult>(`/knowledge-bases/${kbId}/agent`, {
      method: "POST",
      body: input,
    });
  },

  agentRuns(limit = 20) {
    return request<AgentRunSummary[]>(`/agent/runs?limit=${limit}`);
  },

  executionRun(id: string) {
    return request<ExecutionRun>(`/runs/${id}`);
  },

  runEvents(id: string, after = 0) {
    return request<RunEventsResponse>(`/runs/${id}/events?format=json&after=${after}&limit=500`);
  },

  answerAgentQuestion(questionId: string, answer: string) {
    return request<AgentQuestionAnswerResult>(`/agent/questions/${questionId}/answer`, {
      method: "POST",
      body: { answer },
    });
  },

  cancelAgentRun(id: string) {
    return request<RunActionResult>(`/agent/runs/${id}/cancel`, { method: "POST" });
  },

  retryAgentRun(id: string) {
    return request<RunActionResult>(`/agent/runs/${id}/retry`, { method: "POST" });
  },

  registerPushDevice(input: PushDeviceRegistration) {
    return request<{ id: string; platform: string; provider: string }>("/push/devices", {
      method: "POST",
      body: input,
    });
  },

  unregisterPushDevice(token: string) {
    return request<void>("/push/devices", {
      method: "DELETE",
      body: { token },
    });
  },
};
