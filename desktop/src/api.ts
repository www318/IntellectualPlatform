import { invoke, isTauri } from "@tauri-apps/api/core";

import type {
  AgentConfig,
  AgentDelegation,
  AgentDirectoryEntry,
  AgentRunDetail,
  AgentRunResult,
  AgentRunSummary,
  AgentToolLedger,
  AgentSchedule,
  AgentStreamEvent,
  AgentSummary,
  AgentTool,
  AgentToolBinding,
  AgentWorkspace,
  Artifact,
  ArtifactDetail,
  ArtifactDownload,
  AuditLog,
  AuthResult,
  Budget,
  ChangeDigestDetail,
  ChangeDigestRecord,
  ChangeReviewCoverage,
  ChangeReviewRecord,
  ChangeSet,
  CodeReviewFileInput,
  CodeReviewResult,
  CollaborationRun,
  CollaborationRunSummary,
  ContextConvention,
  ContextEntity,
  ContextFact,
  CostIntegrity,
  ConversationMessage,
  ConversationSummary,
  CostEntry,
  CostSummary,
  DailyIntelligence,
  DataSource,
  DataSourceItem,
  DataSourceRun,
  Department,
  DeviceItem,
  EvaluationReport,
  FeishuChatBinding,
  FeishuUserMapping,
  GuidanceGuide,
  GuidanceMetrics,
  GuidanceRelease,
  GuidanceReleaseDiff,
  GuidanceSearchResponse,
  GuidanceSettings,
  GuidanceStatus,
  Harness,
  HarnessInput,
  InboxResponse,
  DeviceListResponse,
  DeviceRegistered,
  DeviceRequestListResponse,
  DeviceTokenResult,
  KnowledgeBase,
  KnowledgeDocument,
  KnowledgeQueryResult,
  LayoutGalleryItem,
  LayoutGalleryList,
  LayoutGallerySort,
  McpEndpoint,
  McpProbeResult,
  McpSyncResult,
  ModelPrice,
  ModelProfile,
  ModelProfileInput,
  ModelProvider,
  ModelProviderInput,
  ModelUsageReport,
  OAuthConnection,
  Organization,
  PairingCodeGrant,
  PermissionMode,
  PluginItem,
  Project,
  ProjectMember,
  RunEventItem,
  RunEventPage,
  SkillCandidate,
  SkillDefinition,
  SkillExport,
  SkillListResponse,
  SkillPreview,
  SkillSaveInput,
  SkillVersion,
  TaskItem,
  TeamBoard,
  TeamRunSummary,
  TeamSummary,
  TemplateItem,
  ToolApproval,
  ToolDefinition,
  ToolExecution,
  User,
  AgentMemoryRecord,
  WorkflowRun,
  WorkflowRunSummary,
  WorkflowSummary,
  WorkspaceFileContent,
  WorkspaceListing,
  WorkspaceWriteResult,
} from "./types";

export const API_ORIGIN = (import.meta.env.VITE_API_ORIGIN ?? "http://localhost:18000")
  .replace(/\/+$/, "");
const BASE = `${API_ORIGIN}/api`;
// 旧版本把令牌放在 localStorage；只在迁移和浏览器开发模式下继续使用这两个键。
const TOKEN_KEY = "ipx.desktop.token";
const REFRESH_KEY = "ipx.desktop.refresh";
const SLUG_KEY = "ipx.desktop.tenant_slug";
// 系统凭据存储里的账户名。租户标识会出现在登录页提示里，不算凭据，仍留在 localStorage。
/**
 * 是否使用系统凭据存储。dev 构建不碰钥匙串：macOS 在签名不稳定时会对已存在
 * 的条目要求交互输入密码，表现为终端卡住、界面停在启动阶段。开发期两端
 * （React 外壳与 views/pages 用的这份客户端）共用 localStorage。
 */
const USE_KEYCHAIN = isTauri() && !import.meta.env.DEV;

const SECURE_ACCESS = "session.access";
const SECURE_REFRESH = "session.refresh";

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
    this.name = "ApiError";
  }
}

/** 内存中的令牌副本；系统凭据存储只在启动、写入与登出时访问。 */
let cachedToken: string | null = null;
let cachedRefresh: string | null = null;
let secureStore = false;

/**
 * 凭据写入/删除串行执行。401 登出与随后重新登录可能相邻发生，如果二者并发，
 * 删除可能晚于新令牌写入，把刚保存的登录态删掉。
 */
let credentialQueue: Promise<void> = Promise.resolve();

function enqueueCredentialWork(work: () => Promise<void>): Promise<void> {
  const next = credentialQueue.then(work, work);
  credentialQueue = next.catch(() => undefined);
  return next;
}

async function secureWrite(key: string, value: string): Promise<void> {
  if (!secureStore) {
    localStorage.setItem(key, value);
    return;
  }
  await invoke("secure_store_set", { key, value });
}

async function secureRemove(key: string): Promise<void> {
  if (!secureStore) {
    localStorage.removeItem(key);
    return;
  }
  await invoke("secure_store_delete", { key });
}

export const session = {
  /**
   * 启动时先载入令牌：桌面端从系统凭据存储读，浏览器开发模式从 localStorage 读。
   *
   * 旧安装只在 localStorage 里有令牌，这里做一次性迁移并删掉明文副本；
   * 凭据存储不可用时（钥匙串锁定、未签名构建、Linux）回退到原有存储，
   * 避免把用户直接锁在登录页。
   */
  async hydrate(): Promise<void> {
    // 与 React 侧保持一致：dev 构建不碰钥匙串（签名不稳定会触发交互式授权），
    // 两端都读写同一个 localStorage 键，登录态才能互通。
    if (!USE_KEYCHAIN) {
      cachedToken = localStorage.getItem(TOKEN_KEY);
      cachedRefresh = localStorage.getItem(REFRESH_KEY);
      secureStore = false;
      return;
    }
    try {
      const access = await invoke<string | null>("secure_store_get", { key: SECURE_ACCESS });
      const refresh = await invoke<string | null>("secure_store_get", { key: SECURE_REFRESH });
      secureStore = true;
      if (!access && !refresh) {
        const legacyAccess = localStorage.getItem(TOKEN_KEY);
        const legacyRefresh = localStorage.getItem(REFRESH_KEY);
        if (legacyAccess) {
          await secureWrite(SECURE_ACCESS, legacyAccess);
          cachedToken = legacyAccess;
        }
        if (legacyRefresh) {
          await secureWrite(SECURE_REFRESH, legacyRefresh);
          cachedRefresh = legacyRefresh;
        }
      } else {
        cachedToken = access;
        cachedRefresh = refresh;
      }
      // 迁移完成（或本来就没有明文副本）后不保留可被页面脚本读取的令牌。
      localStorage.removeItem(TOKEN_KEY);
      localStorage.removeItem(REFRESH_KEY);
    } catch (error) {
      console.warn("系统凭据存储不可用，回退到浏览器存储", error);
      secureStore = false;
      cachedToken = localStorage.getItem(TOKEN_KEY);
      cachedRefresh = localStorage.getItem(REFRESH_KEY);
    }
  },
  token(): string | null {
    // dev 下实时读：React 侧登录后写入的令牌要立即可见，不能等下次 hydrate。
    return USE_KEYCHAIN ? cachedToken : localStorage.getItem(TOKEN_KEY);
  },
  refreshToken(): string | null {
    return USE_KEYCHAIN ? cachedRefresh : localStorage.getItem(REFRESH_KEY);
  },
  tenantSlug(): string {
    return localStorage.getItem(SLUG_KEY) ?? "";
  },
  async set(accessToken: string, tenantSlug?: string, refreshToken?: string): Promise<void> {
    cachedToken = accessToken;
    if (tenantSlug) localStorage.setItem(SLUG_KEY, tenantSlug);
    if (refreshToken) cachedRefresh = refreshToken;
    if (!USE_KEYCHAIN) {
      localStorage.setItem(TOKEN_KEY, accessToken);
      if (refreshToken) localStorage.setItem(REFRESH_KEY, refreshToken);
      return;
    }
    await enqueueCredentialWork(async () => {
      try {
        await secureWrite(SECURE_ACCESS, accessToken);
        if (refreshToken) await secureWrite(SECURE_REFRESH, refreshToken);
      } catch (error) {
        // 写入失败时不能只把令牌留在内存：下次启动就没有登录态了。
        console.warn("无法写入系统凭据存储，回退到浏览器存储", error);
        secureStore = false;
        localStorage.setItem(TOKEN_KEY, accessToken);
        if (refreshToken) localStorage.setItem(REFRESH_KEY, refreshToken);
      }
    });
  },
  async clear(): Promise<void> {
    cachedToken = null;
    cachedRefresh = null;
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(REFRESH_KEY);
    if (!secureStore) return;
    await enqueueCredentialWork(async () => {
      try {
        await secureRemove(SECURE_ACCESS);
        await secureRemove(SECURE_REFRESH);
      } catch (error) {
        console.warn("无法从系统凭据存储删除令牌", error);
      }
    });
  },
};

type RequestOptions = Omit<RequestInit, "body"> & { body?: unknown; form?: FormData };

let unauthorizedHandler: (() => void) | null = null;

export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

/** 访问令牌 15 分钟过期：并发 401 只触发一次刷新。 */
let renewal: Promise<boolean> | null = null;

async function renewSession(): Promise<boolean> {
  const refreshToken = session.refreshToken();
  if (!refreshToken) return false;
  renewal ??= (async () => {
    try {
      const response = await fetch(`${BASE}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      if (!response.ok) return false;
      const result = (await response.json()) as AuthResult;
      if (!result.access_token) return false;
      await session.set(result.access_token, undefined, result.refresh_token);
      return true;
    } catch {
      return false;
    } finally {
      renewal = null;
    }
  })();
  return renewal;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers = new Headers(options.headers);
  const anonymous = path === "/auth/login" || path === "/auth/refresh";
  const { form, ...rest } = options;
  let body: BodyInit | undefined;
  if (form) {
    // 浏览器自动补 multipart boundary，不能手动设置 Content-Type。
    body = form;
  } else if (options.body !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(options.body);
  }
  const send = () => {
    const token = anonymous ? null : session.token();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    else headers.delete("Authorization");
    return fetch(`${BASE}${path}`, { ...rest, headers, body });
  };

  let response: Response;
  try {
    response = await send();
    if (response.status === 401 && !anonymous && session.refreshToken()) {
      if (await renewSession()) response = await send();
      if (response.status === 401) unauthorizedHandler?.();
    }
  } catch {
    throw new ApiError(`无法连接服务 ${API_ORIGIN}`, 0);
  }

  if (!response.ok) {
    const payload = (await response.json().catch(() => ({}))) as { detail?: unknown };
    const detail = payload.detail;
    const message = typeof detail === "string"
      ? detail
      : detail
        ? JSON.stringify(detail)
        : `请求失败 (${response.status})`;
    throw new ApiError(message, response.status);
  }
  if (response.status === 204) return null as T;
  return (await response.json()) as T;
}

/** SSE 事件流客户端：EventSource 不能带 Authorization，所以用 fetch 流。 */
export interface RunStreamHandlers {
  onEvent(event: import("./types").RunEventItem): void;
  onOpen?: () => void;
  onClose?: () => void;
}

/** Read an SSE body and hand every complete ``data:`` frame to ``onEvent``. */
async function consumeSse<T>(
  response: Response,
  onEvent: (event: T) => void,
  onClose?: () => void,
): Promise<void> {
  if (!response.body) throw new ApiError("当前环境不支持流式响应", 0);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      // 按空行切帧；TCP 分片可能把一帧拆成多块，所以只处理完整帧。
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        const block = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const data = block
          .split("\n")
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).trim())
          .join("");
        if (data) {
          try {
            onEvent(JSON.parse(data) as T);
          } catch {
            // 半帧或非 JSON 帧直接忽略，下一帧继续。
          }
        }
        boundary = buffer.indexOf("\n\n");
      }
    }
  } finally {
    onClose?.();
    reader.releaseLock();
  }
}

async function sseFailure(response: Response, label: string): Promise<ApiError> {
  const payload = (await response.json().catch(() => ({}))) as { detail?: unknown };
  const detail = payload.detail;
  const message = typeof detail === "string"
    ? detail
    : detail
      ? JSON.stringify(detail)
      : `${label} (${response.status})`;
  return new ApiError(message, response.status);
}

export async function streamRunEvents(
  runId: string,
  after: number,
  handlers: RunStreamHandlers,
  signal: AbortSignal,
): Promise<void> {
  const open = (): Promise<Response> => {
    const token = session.token();
    return fetch(`${BASE}/runs/${runId}/events?format=sse&after=${after}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      cache: "no-store",
      signal,
    });
  };

  let response = await open();
  if (response.status === 401 && session.refreshToken()) {
    if (await renewSession()) response = await open();
  }
  if (response.status === 401) {
    // 刷新令牌也失效：回到登录页，而不是把原始 401 当成事件流错误。
    unauthorizedHandler?.();
  }
  if (!response.ok) throw await sseFailure(response, "事件流连接失败");
  handlers.onOpen?.();
  await consumeSse<RunEventItem>(response, handlers.onEvent, handlers.onClose);
}

export interface AgentStreamHandlers {
  onEvent(event: AgentStreamEvent): void;
  onOpen?: () => void;
  onClose?: () => void;
}

/** Stream one Agent turn (plan/steps/tools/answer) over SSE. */
export async function streamAgentAnswer(
  kbId: string | null,
  body: unknown,
  handlers: AgentStreamHandlers,
  signal: AbortSignal,
): Promise<void> {
  const open = (): Promise<Response> => {
    const headers = new Headers({ "Content-Type": "application/json" });
    const token = session.token();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const path = kbId
      ? `/knowledge-bases/${encodeURIComponent(kbId)}/agent/stream`
      : "/agent/chat/stream";
    return fetch(`${BASE}${path}`, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
      cache: "no-store",
      signal,
    });
  };

  let response = await open();
  if (response.status === 401 && session.refreshToken()) {
    if (await renewSession()) response = await open();
  }
  if (response.status === 401) {
    // 刷新令牌也失效：交给外壳回到登录页。
    unauthorizedHandler?.();
  }
  if (!response.ok) throw await sseFailure(response, "Agent 流式连接失败");
  handlers.onOpen?.();
  await consumeSse<AgentStreamEvent>(response, handlers.onEvent, handlers.onClose);
}

export const api = {
  login(input: { email: string; password: string; tenant_slug: string }) {
    return request<AuthResult>("/auth/login", { method: "POST", body: input });
  },
  me() {
    return request<User>("/auth/me");
  },
  createPairingCode() {
    return request<PairingCodeGrant>("/auth/pairing-codes", { method: "POST" });
  },
  agentRuns(limit = 30) {
    return request<AgentRunSummary[]>(`/agent/runs?limit=${limit}`);
  },
  run(runId: string) {
    return request<AgentRunDetail>(`/agent/runs/${runId}`);
  },
  runChanges(runId: string) {
    return request<ChangeSet>(`/runs/${runId}/changes`);
  },
  decideChangeFile(fileId: string, decision: "accepted" | "rejected", note = "") {
    return request<{ status: string; change_set: ChangeSet }>(`/change-set-files/${fileId}/decision`, {
      method: "POST",
      body: { decision, note },
    });
  },
  /** 本轮全部文件一次保留或一次撤销。 */
  decideRunChanges(runId: string, decision: "accepted" | "rejected", note = "") {
    return request<{ status: string; decision: string; change_set: ChangeSet }>(
      `/runs/${runId}/changes/decision`,
      { method: "POST", body: { decision, note } },
    );
  },
  runEvents(runId: string, after = 0, limit = 200) {
    return request<RunEventPage>(`/runs/${runId}/events?format=json&after=${after}&limit=${limit}`);
  },
  /** 回答 Agent 的追问并让运行在后台继续。 */
  answerQuestion(questionId: string, answer: string) {
    return request<{ question_id: string; run_id: string; status: string }>(
      `/agent/questions/${questionId}/answer`,
      { method: "POST", body: { answer } },
    );
  },
  /** 读取暂停运行正在等待的追问（正文 + 选项）。 */
  runQuestion(runId: string) {
    return request<{ question: { id: string; question: string; options: string[] } | null }>(
      `/agent/runs/${runId}/question`,
    );
  },
  cancelRun(runId: string) {
    return request<{ run_id: string; status: string }>(
      `/agent/runs/${runId}/cancel`,
      { method: "POST" },
    );
  },
  /** 工具执行账本：UNCERTAIN 调用的参数、幂等键与已有回执。 */
  runToolExecutions(runId: string) {
    return request<AgentToolLedger>(`/agent/runs/${runId}/tool-executions`);
  },
  /** 人工核对一次结果不确定的工具调用，写审计后才能恢复运行。 */
  reconcileToolExecution(
    runId: string,
    executionId: string,
    input: { outcome: "succeeded" | "no_side_effect"; note: string },
  ) {
    return request<{
      run_id: string;
      execution_id: string;
      status: string;
      outcome: string;
      uncertain_remaining: number;
    }>(`/agent/runs/${runId}/tool-executions/${executionId}/reconcile`, {
      method: "POST",
      body: input,
    });
  },
  retryRun(runId: string) {
    return request<{ run_id: string; status: string }>(
      `/agent/runs/${runId}/retry`,
      { method: "POST" },
    );
  },
  inbox(kinds?: string[]) {
    const query = kinds && kinds.length > 0 ? `?kinds=${encodeURIComponent(kinds.join(","))}` : "";
    return request<InboxResponse>(`/inbox${query}`);
  },
  harnesses() {
    return request<Harness[]>("/harnesses");
  },
  createHarness(input: HarnessInput) {
    return request<Harness>("/harnesses", { method: "POST", body: input });
  },
  updateHarness(harnessId: string, input: Partial<HarnessInput> & { enabled?: boolean }) {
    return request<Harness>(`/harnesses/${harnessId}`, { method: "PATCH", body: input });
  },
  modelProviders() {
    return request<ModelProvider[]>("/model-providers");
  },
  createModelProvider(input: ModelProviderInput) {
    return request<ModelProvider>("/model-providers", { method: "POST", body: input });
  },
  updateModelProvider(providerId: string, input: Partial<ModelProviderInput> & { status?: string }) {
    return request<ModelProvider>(`/model-providers/${providerId}`, { method: "PATCH", body: input });
  },
  deleteModelProvider(providerId: string) {
    return request<null>(`/model-providers/${providerId}`, { method: "DELETE" });
  },
  createModelProviderProfile(providerId: string, input: Omit<ModelProfileInput, "provider_id"> & { enabled?: boolean }) {
    return request<ModelProfile>(`/model-providers/${providerId}/profiles`, { method: "POST", body: input });
  },
  updateModelProfile(profileId: string, input: Partial<Omit<ModelProfileInput, "provider_id">> & { enabled?: boolean }) {
    return request<ModelProfile>(`/model-profiles/${profileId}`, { method: "PATCH", body: input });
  },
  deleteModelProfile(profileId: string) {
    return request<null>(`/model-profiles/${profileId}`, { method: "DELETE" });
  },
  modelProfiles() {
    return request<ModelProfile[]>("/model-profiles");
  },
  createModelProfile(input: ModelProfileInput) {
    return request<ModelProfile>("/model-profiles", { method: "POST", body: input });
  },
  agents() {
    return request<AgentDirectoryEntry[]>("/agents/directory");
  },
  agentConfig(agentId: string) {
    return request<AgentConfig>(`/agents/${agentId}/config`);
  },
  updateAgent(agentId: string, input: {
    max_steps?: number;
    harness_id?: string | null;
    model_profile_id?: string | null;
    system_prompt?: string;
  }) {
    return request<{ id: string; version: number; agent_version_id: string }>(
      `/agents/${agentId}`,
      { method: "PATCH", body: input },
    );
  },
  knowledgeBases() {
    return request<KnowledgeBase[]>("/knowledge-bases");
  },
  documents(kbId: string) {
    return request<KnowledgeDocument[]>(`/knowledge-bases/${kbId}/documents`);
  },
  /** 混合检索：向量 + 全文 + 元数据过滤，返回答案与可溯源引用。 */
  queryKnowledgeBase(kbId: string, input: { question: string; limit?: number }) {
    return request<KnowledgeQueryResult>(`/knowledge-bases/${kbId}/query`, { method: "POST", body: input });
  },
  reindexDocument(docId: string) {
    return request<{ id: string; status: string }>(`/documents/${docId}/reindex`, { method: "POST" });
  },
  agentTools(agentId: string) {
    return request<AgentTool[]>(`/agents/${agentId}/tools`);
  },
  /** 同步执行：后端跑完才返回，前端用「执行中」占位表示进度。 */
  ask(kbId: string, input: {
    question: string;
    conversation_id?: string | null;
    agent_id?: string | null;
    permission_mode?: PermissionMode;
    model_profile_id?: string | null;
  }) {
    return request<AgentRunResult>(`/knowledge-bases/${kbId}/agent`, { method: "POST", body: input });
  },
  /** 不绑定知识库的 Agent 对话：桌面工作区的 Computer Use 与本地工具场景。 */
  askAgent(input: {
    question: string;
    conversation_id?: string | null;
    agent_id?: string | null;
    permission_mode?: PermissionMode;
    model_profile_id?: string | null;
  }) {
    return request<AgentRunResult>("/agent/chat", { method: "POST", body: input });
  },
  conversations(limit = 20) {
    return request<ConversationSummary[]>(`/agent/conversations?limit=${limit}`);
  },
  conversation(conversationId: string) {
    return request<{
      id: string;
      title: string;
      knowledge_base_id: string | null;
      messages: ConversationMessage[];
    }>(`/agent/conversations/${conversationId}`);
  },

  /* ---------- MCP 市场 ---------- */
  tenantTools() {
    return request<ToolDefinition[]>("/tools");
  },
  agentSummaries() {
    return request<AgentSummary[]>("/agents");
  },
  mcpEndpoints() {
    return request<McpEndpoint[]>("/mcp/endpoints");
  },
  registerMcpEndpoint(input: { name: string; endpointUrl: string; authSecretRef: string; protocolVersion: string }) {
    return request<{ id: string; name: string; endpoint_url: string }>("/mcp/endpoints", { method: "POST", body: input });
  },
  registerMcpServer(input: { name: string; endpoint_url: string; auth_env: string }) {
    return request<{ id: string; name: string; protocol_version: string; tools: string[] }>("/mcp/servers", { method: "POST", body: input });
  },
  probeMcpEndpoint(endpointId: string) {
    return request<McpProbeResult>(`/mcp/endpoints/${endpointId}/probe`, { method: "POST" });
  },
  syncMcpEndpoint(endpointId: string) {
    return request<McpSyncResult>(`/mcp/endpoints/${endpointId}/sync`, { method: "POST" });
  },
  agentToolBindings(agentId: string) {
    return request<AgentToolBinding[]>(`/agents/${agentId}/tools`);
  },
  bindAgentTool(agentId: string, toolId: string, input: { enabled: boolean; requires_approval: boolean }) {
    return request<{ agent_id: string; tool_id: string; enabled: boolean; requires_approval: boolean }>(
      `/agents/${agentId}/tools/${toolId}`,
      { method: "PUT", body: input },
    );
  },

  /* ---------- 技能 ---------- */
  skills() {
    return request<SkillListResponse>("/skills");
  },
  skill(skillId: string) {
    return request<SkillDefinition>(`/skills/${skillId}`);
  },
  createSkill(input: SkillSaveInput) {
    return request<SkillDefinition>("/skills", { method: "POST", body: input });
  },
  updateSkill(skillId: string, input: Partial<SkillSaveInput>) {
    return request<SkillDefinition>(`/skills/${skillId}`, { method: "PATCH", body: input });
  },
  deleteSkill(skillId: string) {
    return request<null>(`/skills/${skillId}`, { method: "DELETE" });
  },
  skillVersions(skillId: string) {
    return request<SkillVersion[]>(`/skills/${skillId}/versions`);
  },
  rollbackSkill(skillId: string, input: { version: number; change_note: string }) {
    return request<SkillDefinition>(`/skills/${skillId}/rollback`, { method: "POST", body: input });
  },
  previewSkills(input: { question: string; limit?: number }) {
    return request<SkillPreview>("/skills/preview", { method: "POST", body: input });
  },
  departments() {
    return request<Department[]>("/departments");
  },
  exportSkills() {
    return request<SkillExport>("/skills/export");
  },
  importSkills(skills: Record<string, unknown>[]) {
    return request<{ created: number; updated: number; skipped: number }>("/skills/import", {
      method: "POST",
      body: { skills },
    });
  },
  learningCandidates(limit = 50) {
    return request<SkillCandidate[]>(`/learning/candidates?limit=${limit}`);
  },
  createLearningCandidate(runId: string) {
    return request<{ candidate: SkillCandidate; created: boolean }>("/learning/candidates", {
      method: "POST",
      body: { run_id: runId },
    });
  },
  evaluateLearningCandidate(candidateId: string) {
    return request<SkillCandidate>(`/learning/candidates/${candidateId}/evaluate`, { method: "POST" });
  },
  decideLearningCandidate(
    candidateId: string,
    input: { decision: "approved" | "rejected"; reason: string; scope: "agent" | "enterprise" },
  ) {
    return request<SkillCandidate | { candidate: SkillCandidate; skill: SkillDefinition }>(
      `/learning/candidates/${candidateId}/decision`,
      { method: "POST", body: input },
    );
  },

  /* ---------- 现代 Web 规范 ---------- */
  guidanceStatus() {
    return request<GuidanceStatus>("/guidance/status");
  },
  guidanceReleases() {
    return request<{ releases: GuidanceRelease[] }>("/guidance/releases");
  },
  guidanceSettings() {
    return request<GuidanceSettings>("/guidance/settings");
  },
  updateGuidanceSettings(input: Partial<GuidanceSettings>) {
    return request<GuidanceSettings>("/guidance/settings", { method: "PATCH", body: input });
  },
  guidanceSearch(input: {
    query: string;
    technologies?: string[];
    environment?: string;
    limit?: number;
  }) {
    return request<GuidanceSearchResponse>("/guidance/search", { method: "POST", body: input });
  },
  guidanceGuide(slug: string, releaseId?: string | null, maxChars = 12000) {
    const params = new URLSearchParams({ max_chars: String(maxChars) });
    if (releaseId) params.set("release_id", releaseId);
    return request<GuidanceGuide>(
      `/guidance/guides/${encodeURIComponent(slug)}?${params.toString()}`,
    );
  },
  guidanceReleaseDiff(releaseId: string, against?: string | null) {
    const params = new URLSearchParams();
    if (against) params.set("against", against);
    const query = params.toString();
    return request<GuidanceReleaseDiff>(
      `/guidance/releases/${encodeURIComponent(releaseId)}/diff${query ? `?${query}` : ""}`,
    );
  },
  guidanceMetrics(windowDays = 30) {
    return request<GuidanceMetrics>(`/guidance/metrics?window_days=${windowDays}`);
  },

  /* ---------- 工作流 ---------- */
  workflows() {
    return request<WorkflowSummary[]>("/v1/workflows");
  },
  createWorkflow(input: { name: string; description: string; definition: Record<string, unknown> }) {
    return request<{ id: string; name: string; active_version: number }>("/v1/workflows", { method: "POST", body: input });
  },
  publishWorkflow(workflowId: string, definition: Record<string, unknown>) {
    return request<{ id: string; workflow_id: string; version: number; sha256: string }>(
      `/v1/workflows/${workflowId}/versions`,
      { method: "POST", body: definition },
    );
  },
  runWorkflow(workflowId: string, input: Record<string, unknown>) {
    return request<{ run_id: string; workflow_id: string; version: number; status: string }>(
      `/v1/workflows/${workflowId}/runs`,
      { method: "POST", body: input },
    );
  },
  workflowRuns(workflowId: string, limit = 20) {
    return request<WorkflowRunSummary[]>(`/v1/workflows/${workflowId}/runs?limit=${limit}`);
  },
  workflowRun(runId: string) {
    return request<WorkflowRun>(`/v1/workflows/runs/${runId}`);
  },

  /* ---------- Agent Team ---------- */
  teams() {
    return request<TeamSummary[]>("/teams");
  },
  teamRuns(limit = 30) {
    return request<TeamRunSummary[]>(`/team-runs?limit=${limit}`);
  },
  teamBoard(runId: string) {
    return request<TeamBoard>(`/team-runs/${runId}/board`);
  },

  /* ---------- 本地设备 ---------- */
  devices() {
    return request<DeviceListResponse>("/devices");
  },
  registerDevice(input: { name: string; platform: string; workspace: string; capabilities: string[] }) {
    return request<DeviceRegistered>("/devices", { method: "POST", body: input });
  },
  updateDevice(deviceId: string, input: { name?: string; platform?: string; workspace?: string; status?: "active" | "revoked" }) {
    return request<DeviceItem & { disconnected?: boolean }>(`/devices/${deviceId}`, { method: "PATCH", body: input });
  },
  approveDevice(deviceId: string) {
    return request<DeviceItem>(`/devices/${deviceId}/approve`, { method: "POST" });
  },
  rejectDevice(deviceId: string) {
    return request<{ id: string; status: string }>(`/devices/${deviceId}/reject`, { method: "POST" });
  },
  revokeDevice(deviceId: string) {
    return request<{ id: string; status: string; disconnected: boolean }>(`/devices/${deviceId}`, { method: "DELETE" });
  },
  purgeDevice(deviceId: string) {
    return request<{ id: string; deleted: boolean; disconnected: boolean }>(
      `/devices/${deviceId}/purge`,
      { method: "DELETE" },
    );
  },
  deviceToken(deviceId: string) {
    return request<DeviceTokenResult>(`/devices/${deviceId}/token`, { method: "POST" });
  },
  grantDeviceCapabilities(deviceId: string, capabilities: string[]) {
    return request<{ id: string; capabilities: string[]; disconnected: boolean; reconnect_required: boolean }>(
      `/devices/${deviceId}/capabilities`,
      { method: "PUT", body: { capabilities } },
    );
  },
  deviceRequests(deviceId: string, input: { limit?: number; status?: string } = {}) {
    const params = new URLSearchParams({ limit: String(input.limit ?? 50) });
    if (input.status) params.set("status", input.status);
    return request<DeviceRequestListResponse>(`/devices/${deviceId}/requests?${params.toString()}`);
  },

  /* ---------- 审批中心 ---------- */
  toolApprovals() {
    return request<ToolApproval[]>("/tool-approvals");
  },
  toolApproval(approvalId: string) {
    return request<ToolApproval>(`/tool-approvals/${approvalId}`);
  },
  decideApproval(approvalId: string, input: { decision: "approved" | "rejected"; reason?: string }) {
    return request<{ approval_id: string; status: string; workflow_id?: string; result?: unknown }>(
      `/tool-approvals/${approvalId}/decision`,
      { method: "POST", body: input },
    );
  },
  toolExecutions(limit = 50) {
    return request<ToolExecution[]>(`/tool-executions?limit=${limit}`);
  },

  /* ---------- 运行监控 ---------- */
  modelUsage(days: number) {
    return request<ModelUsageReport>(`/model-usage?days=${days}`);
  },
  dataSources() {
    return request<DataSourceItem[]>("/data-sources");
  },

  /* ---------- 项目 ---------- */
  projects(limit = 50) {
    return request<Project[]>(`/projects?limit=${limit}`);
  },
  project(projectId: string) {
    return request<Project>(`/projects/${projectId}`);
  },
  projectMembers(projectId: string) {
    return request<ProjectMember[]>(`/projects/${projectId}/members`);
  },
  createProject(input: { name: string; slug?: string; description?: string }) {
    return request<Project>("/projects", { method: "POST", body: input });
  },
  projectTasks(filter: { project_id?: string; status?: string; limit?: number } = {}) {
    const params = new URLSearchParams({ limit: String(filter.limit ?? 100) });
    if (filter.project_id) params.set("project_id", filter.project_id);
    if (filter.status) params.set("status", filter.status);
    return request<TaskItem[]>(`/tasks?${params.toString()}`);
  },
  createProjectTask(input: {
    project_id: string;
    title: string;
    description?: string;
    priority?: string;
    assigned_user_id?: string | null;
    due_at?: string | null;
    parent_task_id?: string | null;
  }) {
    return request<TaskItem>("/tasks", { method: "POST", body: input });
  },
  updateProjectTask(taskId: string, input: {
    title?: string;
    description?: string;
    status?: string;
    priority?: string;
    assigned_user_id?: string | null;
    due_at?: string | null;
  }) {
    return request<TaskItem>(`/tasks/${taskId}`, { method: "PATCH", body: input });
  },

  /* ---------- 交付产物 ---------- */
  artifacts(artifactKey = "") {
    const query = artifactKey ? `?artifact_key=${encodeURIComponent(artifactKey)}` : "";
    return request<Artifact[]>(`/artifacts${query}`);
  },
  artifact(artifactId: string) {
    return request<ArtifactDetail>(`/artifacts/${artifactId}`);
  },
  artifactDownload(artifactId: string) {
    return request<ArtifactDownload>(`/artifacts/${artifactId}/download`);
  },
  publishArtifact(file: File, input: { name?: string; artifact_key?: string; media_type?: string } = {}) {
    const form = new FormData();
    form.append("file", file);
    if (input.name) form.append("name", input.name);
    if (input.artifact_key) form.append("artifact_key", input.artifact_key);
    if (input.media_type) form.append("media_type", input.media_type);
    return request<Artifact>("/artifacts", { method: "POST", form });
  },
  publishArtifactVersion(artifactId: string, file: File, input: { name?: string; media_type?: string } = {}) {
    const form = new FormData();
    form.append("file", file);
    if (input.name) form.append("name", input.name);
    if (input.media_type) form.append("media_type", input.media_type);
    return request<Artifact>(`/artifacts/${artifactId}/versions`, { method: "POST", form });
  },

  /* ---------- 协作运行 ---------- */
  collaborations(limit = 50) {
    return request<{ runs: CollaborationRunSummary[] }>(`/collaborations?limit=${limit}`);
  },
  collaboration(runId: string) {
    return request<CollaborationRun>(`/collaborations/${runId}`);
  },
  createCollaboration(input: {
    objective: string;
    max_revisions: number;
    tasks: { id: string; title: string; requires: string[]; depends_on: string[]; budget_tokens: number }[];
    agents: { id: string; name: string; capabilities: string[]; max_parallel: number }[];
  }) {
    return request<CollaborationRun>("/collaborations", { method: "POST", body: input });
  },
  startCollaborationTask(runId: string, taskId: string) {
    return request<{ task_id: string; status: string }>(
      `/collaborations/${runId}/tasks/${encodeURIComponent(taskId)}/start`,
      { method: "POST" },
    );
  },
  completeCollaborationTask(runId: string, taskId: string, result: unknown) {
    return request<{ task_id: string; status: string; run_status: string }>(
      `/collaborations/${runId}/tasks/${encodeURIComponent(taskId)}/complete`,
      { method: "POST", body: { result } },
    );
  },
  failCollaborationTask(runId: string, taskId: string, error: string) {
    return request<{ task_id: string; status: string; run_status: string }>(
      `/collaborations/${runId}/tasks/${encodeURIComponent(taskId)}/fail`,
      { method: "POST", body: { error } },
    );
  },
  reviewCollaboration(runId: string, input: { verdict: "ACCEPT" | "REVISE"; feedback?: string }) {
    return request<{ verdict: string; status: string; revision: number }>(
      `/collaborations/${runId}/review`,
      { method: "POST", body: input },
    );
  },

  /* ---------- 上下文与记忆 ---------- */
  contextFacts(input: { entity?: string; predicate?: string; as_of?: string; limit?: number } = {}) {
    const params = new URLSearchParams();
    if (input.entity) params.set("entity", input.entity);
    if (input.predicate) params.set("predicate", input.predicate);
    if (input.as_of) params.set("as_of", input.as_of);
    params.set("limit", String(input.limit ?? 50));
    return request<ContextFact[]>(`/context/facts?${params.toString()}`);
  },
  contextEntities(q = "", limit = 50) {
    return request<ContextEntity[]>(`/context/entities?q=${encodeURIComponent(q)}&limit=${limit}`);
  },
  myMemories(agentId?: string) {
    const suffix = agentId ? `?agent_id=${encodeURIComponent(agentId)}` : "";
    return request<AgentMemoryRecord[]>(`/memories/me${suffix}`);
  },
  createMemory(input: { content: string; kind: "user" | "feedback" | "project" | "reference"; agent_id?: string | null }) {
    return request<AgentMemoryRecord>("/memories", { method: "POST", body: input });
  },
  deleteMemory(memoryId: string) {
    return request<null>(`/memories/${encodeURIComponent(memoryId)}`, { method: "DELETE" });
  },
  addEntityAlias(entityId: string, alias: string) {
    return request<{ entity_id: string; alias: string }>(`/context/entities/${entityId}/aliases`, {
      method: "POST",
      body: { alias },
    });
  },
  mergeEntity(entityId: string, sourceEntityId: string) {
    return request<{ entity_id: string; source_entity_id: string; facts_repointed: number }>(
      `/context/entities/${entityId}/merge`,
      { method: "POST", body: { source_entity_id: sourceEntityId } },
    );
  },

  /* ---------- 数据源 ---------- */
  connectorDataSources() {
    return request<DataSource[]>("/data-sources");
  },
  createDataSource(input: {
    name: string;
    kind: string;
    config: Record<string, unknown>;
    knowledge_base_id: string;
    sync_mode: "full" | "incremental";
    schedule: string;
  }) {
    return request<DataSource>("/data-sources", { method: "POST", body: input });
  },
  updateDataSource(
    id: string,
    input: Partial<Pick<DataSource, "name" | "config" | "sync_mode" | "schedule" | "status">>,
  ) {
    return request<DataSource>(`/data-sources/${id}`, { method: "PATCH", body: input });
  },
  deleteDataSource(id: string) {
    return request<null>(`/data-sources/${id}`, { method: "DELETE" });
  },
  syncDataSource(id: string) {
    return request<{ run_id: string; status: string }>(`/data-sources/${id}/sync?mode=inline`, { method: "POST" });
  },
  queueDataSourceSync(id: string) {
    return request<{ workflow_id: string; status: string }>(`/data-sources/${id}/sync-async`, { method: "POST" });
  },
  dataSourceRuns(id: string, limit = 20) {
    return request<DataSourceRun[]>(`/data-sources/${id}/runs?limit=${limit}`);
  },

  /* ---------- 每日情报 ---------- */
  dailyIntelligence(date?: string) {
    const query = date ? `?date=${encodeURIComponent(date)}` : "";
    return request<DailyIntelligence>(`/intelligence/daily${query}`);
  },

  /* ---------- Agent 工作区 ---------- */
  workspaces() {
    return request<AgentWorkspace[]>("/workspaces");
  },
  createWorkspace(input: { name?: string; agent_id?: string } = {}) {
    return request<AgentWorkspace>("/workspaces", { method: "POST", body: input });
  },
  workspaceFiles(workspaceId: string, path = "") {
    return request<WorkspaceListing>(`/workspaces/${workspaceId}/files?path=${encodeURIComponent(path)}`);
  },
  readWorkspaceFile(workspaceId: string, path: string, maxBytes = 65536) {
    return request<WorkspaceFileContent>(
      `/workspaces/${workspaceId}/files/content?path=${encodeURIComponent(path)}&max_bytes=${maxBytes}`,
    );
  },
  writeWorkspaceFile(
    workspaceId: string,
    input: { path: string; content: string; encoding?: "utf8" | "base64"; append?: boolean },
  ) {
    return request<WorkspaceWriteResult>(`/workspaces/${workspaceId}/files`, { method: "POST", body: input });
  },
  deleteWorkspace(workspaceId: string) {
    return request<null>(`/workspaces/${workspaceId}`, { method: "DELETE" });
  },
  snapshotWorkspace(workspaceId: string, upload = false) {
    return request<{ files: number; bytes: number; object_key?: string }>(
      `/workspaces/${workspaceId}/snapshot?upload=${upload}`,
      { method: "POST" },
    );
  },
  restoreWorkspace(workspaceId: string) {
    return request<{ files: number }>(`/workspaces/${workspaceId}/restore`, { method: "POST" });
  },

  /* ---------- 变更审阅 ---------- */
  createCodeReview(input: {
    branch: string;
    base: string;
    model_profile_id?: string;
    files: CodeReviewFileInput[];
  }) {
    return request<CodeReviewResult>("/code-reviews", { method: "POST", body: input });
  },

  /* ---------- AI Change Digest ---------- */
  createChangeDigest(input: {
    branch: string;
    signature: string;
    stats: Record<string, number>;
    files: CodeReviewFileInput[];
    batches: Array<{ index: number; files: CodeReviewFileInput[] }>;
  }) {
    return request<ChangeDigestRecord>("/change-reviews/digests", {
      method: "POST",
      body: input,
    });
  },
  listChangeDigests() {
    return request<ChangeDigestRecord[]>("/change-reviews/digests");
  },
  getChangeDigest(id: string) {
    return request<ChangeDigestDetail>(`/change-reviews/digests/${encodeURIComponent(id)}`);
  },
  deleteChangeDigest(id: string) {
    return request<{ deleted: boolean }>(`/change-reviews/digests/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
  },
  analyzeChangeDigestBatch(
    digestId: string,
    batchIndex: number,
    input: { model_profile_id?: string } = {},
  ) {
    return request<ChangeReviewRecord>(
      `/change-reviews/digests/${encodeURIComponent(digestId)}/batches/${batchIndex}/analyze`,
      { method: "POST", body: input },
    );
  },
  retryChangeReview(reviewId: string, input: { model_profile_id?: string } = {}) {
    return request<ChangeReviewRecord>(
      `/change-reviews/reviews/${encodeURIComponent(reviewId)}/retry`,
      { method: "POST", body: input },
    );
  },
  getChangeCoverage(digestId: string) {
    return request<ChangeReviewCoverage>(
      `/change-reviews/digests/${encodeURIComponent(digestId)}/coverage`,
    );
  },

  /* ---------- 自动化与委派 ---------- */
  agentSchedules() {
    return request<AgentSchedule[]>("/autonomy/schedules");
  },
  createAgentSchedule(input: {
    name: string;
    agent_id: string;
    knowledge_base_id: string;
    question: string;
    interval_seconds: number;
    enabled?: boolean;
    allowed_tools?: string[];
    max_risk_level?: AgentSchedule["max_risk_level"];
  }) {
    return request<AgentSchedule>("/autonomy/schedules", { method: "POST", body: input });
  },
  updateAgentSchedule(
    id: string,
    input: Partial<Pick<AgentSchedule, "name" | "agent_id" | "knowledge_base_id" | "question" | "interval_seconds" | "enabled" | "allowed_tools" | "max_risk_level">>,
  ) {
    return request<AgentSchedule>(`/autonomy/schedules/${id}`, { method: "PATCH", body: input });
  },
  deleteAgentSchedule(id: string) {
    return request<null>(`/autonomy/schedules/${id}`, { method: "DELETE" });
  },
  runAgentScheduleNow(id: string) {
    return request<{ run_id?: string; status?: string }>(`/autonomy/schedules/${id}/run`, { method: "POST" });
  },
  agentDelegations(limit = 50) {
    return request<AgentDelegation[]>(`/agent/delegations?limit=${limit}`);
  },

  /* ---------- 成本与评估 ---------- */
  costs(filter: { execution_id?: string; project_id?: string; limit?: number } = {}) {
    const params = new URLSearchParams({ limit: String(filter.limit ?? 100) });
    if (filter.execution_id) params.set("execution_id", filter.execution_id);
    if (filter.project_id) params.set("project_id", filter.project_id);
    return request<CostEntry[]>(`/costs?${params.toString()}`);
  },
  costSummary(groupBy: "project" | "model" | "execution") {
    return request<CostSummary[]>(`/costs/summary?group_by=${groupBy}`);
  },
  budgets() {
    return request<Budget[]>("/budgets");
  },
  updateBudget(id: string, input: { policy?: string; limit_amount?: number; status?: string }) {
    return request<Budget>(`/budgets/${id}`, { method: "PATCH", body: input });
  },
  costIntegrity(days = 7) {
    return request<CostIntegrity>(`/costs/integrity?days=${days}`);
  },
  modelPrices() {
    return request<ModelPrice[]>("/model-prices");
  },
  runEvaluation(input: { samples: unknown[]; k?: number; thresholds?: Record<string, number> }) {
    return request<EvaluationReport>("/evaluations/run", { method: "POST", body: input });
  },

  /* ---------- OAuth / 飞书 / 上下文规范 ---------- */
  oauthConnections() {
    return request<OAuthConnection[]>("/oauth/connections");
  },
  createOAuthConnection(input: {
    provider: "github" | "google" | "feishu";
    name: string;
    client_id_env: string;
    client_secret_env: string;
    scopes?: string;
  }) {
    return request<OAuthConnection>("/oauth/connections", { method: "POST", body: input });
  },
  deleteOAuthConnection(id: string) {
    return request<null>(`/oauth/connections/${id}`, { method: "DELETE" });
  },
  oauthAuthorizeUrl(id: string, redirectUri: string) {
    return request<{ authorize_url: string; state: string }>(
      `/oauth/connections/${id}/authorize-url?redirect_uri=${encodeURIComponent(redirectUri)}`,
    );
  },
  refreshOAuthConnection(id: string) {
    return request<OAuthConnection>(`/oauth/connections/${id}/refresh`, { method: "POST" });
  },
  feishuChatBindings() {
    return request<FeishuChatBinding[]>("/feishu/chat-bindings");
  },
  bindFeishuChat(input: { chat_id: string; knowledge_base_id: string; enabled: boolean }) {
    return request<{ id: string; chat_id: string; knowledge_base_id: string; enabled: boolean }>(
      "/feishu/chat-bindings",
      { method: "POST", body: input },
    );
  },
  unbindFeishuChat(chatId: string) {
    return request<null>(`/feishu/chat-bindings/${encodeURIComponent(chatId)}`, { method: "DELETE" });
  },
  feishuUserMappings() {
    return request<FeishuUserMapping[]>("/feishu/user-mappings");
  },
  mapFeishuUser(input: { open_id: string; user_id: string; default_knowledge_base_id?: string | null }) {
    return request<{ id: string; open_id: string; user_id: string }>("/feishu/user-mappings", {
      method: "POST",
      body: input,
    });
  },
  unmapFeishuUser(openId: string) {
    return request<null>(`/feishu/user-mappings/${encodeURIComponent(openId)}`, { method: "DELETE" });
  },
  contextConventions(includeArchived = false) {
    return request<ContextConvention[]>(`/context/conventions?include_archived=${includeArchived}`);
  },
  createContextConvention(input: {
    kind: "convention" | "experience";
    scope: "tenant" | "department" | "agent";
    title: string;
    content: string;
    priority: number;
    department_id?: string | null;
    agent_id?: string | null;
  }) {
    return request<ContextConvention>("/context/conventions", { method: "POST", body: input });
  },
  updateContextConvention(
    id: string,
    input: Partial<Pick<ContextConvention, "title" | "content" | "priority" | "status">>,
  ) {
    return request<{ id: string }>(`/context/conventions/${id}`, { method: "PATCH", body: input });
  },
  deleteContextConvention(id: string) {
    return request<{ id: string; deleted: boolean }>(`/context/conventions/${id}`, { method: "DELETE" });
  },

  /* ---------- 治理 ---------- */
  users() {
    return request<User[]>("/users");
  },
  organizations() {
    return request<Organization[]>("/organizations");
  },
  createOrganization(name: string) {
    return request<Organization>("/organizations", { method: "POST", body: { name } });
  },
  auditLogs(limit = 100) {
    return request<AuditLog[]>(`/audit-logs?limit=${limit}`);
  },
  templates() {
    return request<TemplateItem[]>("/templates");
  },
  createTemplate(input: { name: string; kind?: string; description?: string; definition?: Record<string, unknown> }) {
    return request<TemplateItem>("/templates", { method: "POST", body: input });
  },
  deleteTemplate(id: string) {
    return request<null>(`/templates/${id}`, { method: "DELETE" });
  },
  plugins() {
    return request<PluginItem[]>("/plugins");
  },
  registerPlugin(input: { name: string; key?: string; kind?: string; version?: string; description?: string; config?: Record<string, unknown> }) {
    return request<PluginItem>("/plugins", { method: "POST", body: input });
  },
  updatePlugin(id: string, input: { enabled?: boolean; name?: string; kind?: string; version?: string; description?: string; config?: Record<string, unknown> }) {
    return request<PluginItem>(`/plugins/${id}`, { method: "PATCH", body: input });
  },
  deletePlugin(id: string) {
    return request<null>(`/plugins/${id}`, { method: "DELETE" });
  },

  /* ---------- 布局画廊 ---------- */
  layoutGallery(input: { query?: string; sort?: LayoutGallerySort; limit?: number; offset?: number } = {}) {
    const params = new URLSearchParams({
      query: input.query ?? "",
      sort: input.sort ?? "popular",
      limit: String(input.limit ?? 24),
      offset: String(input.offset ?? 0),
    });
    return request<LayoutGalleryList>(`/layout-gallery?${params.toString()}`);
  },
  publishLayout(input: { name: string; summary?: string; document: LayoutGalleryItem["document"] }) {
    return request<LayoutGalleryItem>("/layout-gallery", { method: "POST", body: input });
  },
  starLayout(id: string) {
    return request<{ starred: boolean; star_count: number }>(`/layout-gallery/${id}/star`, {
      method: "POST",
    });
  },
  unstarLayout(id: string) {
    return request<{ starred: boolean; star_count: number }>(`/layout-gallery/${id}/star`, {
      method: "DELETE",
    });
  },
  installLayout(id: string) {
    return request<{ install_count: number }>(`/layout-gallery/${id}/install`, { method: "POST" });
  },
  deleteLayout(id: string) {
    return request<null>(`/layout-gallery/${id}`, { method: "DELETE" });
  },
};
