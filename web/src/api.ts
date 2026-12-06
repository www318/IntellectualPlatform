import type {
  AgentDelegation,
  AgentDelegationResult,
  AgentDirectoryEntry,
  AgentRunDetail,
  AgentRunResult,
  AgentRunSummary,
  AgentQuestion,
  AgentTeam,
  AgentWorkspace,
  Artifact,
  ArtifactDetail,
  ArtifactDownload,
  AuditLog,
  AgentSchedule,
  AgentSummary,
  AgentToolBinding,
  ApprovalDiff,
  AuthResult,
  Budget,
  Citation,
  CollaborationRun,
  CollaborationRunSummary,
  ContextBundle,
  ContextConvention,
  ContextEntity,
  ContextFact,
  ConversationMessage,
  ConversationSummary,
  CostEntry,
  CostIntegrity,
  CostSummary,
  Department,
  DeviceItem,
  DeviceListResponse,
  DeviceRequestListResponse,
  DeviceRegistered,
  DeviceTokenResult,
  DataSource,
  DataSourceRun,
  DocumentItem,
  DocumentAclEntry,
  DocumentRelation,
  DocumentDiff,
  DocumentVersionList,
  EvaluationReport,
  ExecutionRun,
  HarnessInfo,
  InboxResponse,
  KnowledgeGraph,
  DailyIntelligence,
  IngestUrlResult,
  RestoreDocumentResult,
  PluginItem,
  TemplateItem,
  FeishuChatBinding,
  FeishuUserMapping,
  KnowledgeBase,
  McpEndpoint,
  MemoryItem,
  ModelPrice,
  ModelUsageReport,
  OAuthConnection,
  Organization,
  Project,
  ProjectMember,
  PhoneDeviceList,
  PhoneInvokeResult,
  RunEventsResponse,
  RunSpan,
  RunTrace,
  SkillCandidate,
  SkillCandidateSource,
  SkillDefinition,
  SkillPreview,
  SkillEffectiveness,
  SkillEffectivenessRun,
  SkillVersion,
  SkillVersionDetail,
  SkillVersionEvaluation,
  SyncReport,
  TaskDetail,
  TaskItem,
  TeamRun,
  TeamRunSummary,
  ToolApproval,
  ToolDefinition,
  ToolExecution,
  PresignResult,
  User,
  UserChoice,
  WorkspaceFileContent,
  WorkspaceListing,
  WorkspaceWriteResult,
  WorkflowRun,
  WorkflowRunSummary,
  WorkflowSummary,
} from "./types";

const TOKEN_KEY = "ipx_token";
const REFRESH_KEY = "ipx_refresh_token";
const SLUG_KEY = "ipx_tenant_slug";
/**
 * Web 端与 API 同源，`/api` 即可；桌面端（Tauri）没有同源代理，必须指向
 * IPX 服务的绝对地址，由构建时的 `VITE_API_BASE` 注入。
 */
export const API_BASE: string = (import.meta.env.VITE_API_BASE ?? "/api").replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
    this.name = "ApiError";
  }
}

export const session = {
  token(): string | null {
    return localStorage.getItem(TOKEN_KEY);
  },
  refreshToken(): string | null {
    return localStorage.getItem(REFRESH_KEY);
  },
  tenantSlug(): string {
    return localStorage.getItem(SLUG_KEY) ?? "";
  },
  set(token: string, tenantSlug?: string, refreshToken?: string): void {
    localStorage.setItem(TOKEN_KEY, token);
    if (tenantSlug) localStorage.setItem(SLUG_KEY, tenantSlug);
    if (refreshToken) localStorage.setItem(REFRESH_KEY, refreshToken);
  },
  clear(): void {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(REFRESH_KEY);
  },
};

type RequestOptions = Omit<RequestInit, "body"> & { body?: unknown };

let unauthorizedHandler: (() => void) | null = null;

/** The app installs one handler so an expired token returns to the login form. */
export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

/** Rotate the refresh token once; concurrent 401s share a single attempt. */
let renewal: Promise<boolean> | null = null;

async function renewSession(): Promise<boolean> {
  const refreshToken = session.refreshToken();
  if (!refreshToken) return false;
  renewal ??= (async () => {
    try {
      const response = await fetch(`${API_BASE}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      if (!response.ok) return false;
      const result = (await response.json()) as AuthResult;
      if (!result.access_token) return false;
      session.set(result.access_token, undefined, result.refresh_token);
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
  const anonymous = path === "/auth/login" || path === "/auth/register" || path === "/auth/refresh"
    || path === "/auth/pairing-codes/redeem";
  const hadSession = Boolean(session.token() || session.refreshToken());
  let body = options.body;
  if (body !== undefined && !(body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(body);
  }
  const send = () => {
    const token = anonymous ? null : session.token();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    else headers.delete("Authorization");
    return fetch(`${API_BASE}${path}`, { ...options, headers, body: body as BodyInit | undefined });
  };
  let response = await send();
  // Access tokens live 15 minutes: rotate the refresh token before dropping the session.
  if (response.status === 401 && !anonymous && hadSession) {
    if (await renewSession()) response = await send();
    if (response.status === 401) unauthorizedHandler?.();
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new ApiError(payload.detail || `请求失败 (${response.status})`, response.status);
  }
  if (response.status === 204) return null as T;
  return response.json() as Promise<T>;
}

/** One event of an Agent run, as emitted by `POST /knowledge-bases/{id}/agent/stream`. */
export interface AgentStreamEvent {
  type: "run" | "plan" | "step_started" | "step_finished" | "delta" | "answer" | "done" | "error";
  run_id?: string;
  conversation_id?: string;
  agent_id?: string;
  knowledge_base_id?: string;
  status?: string;
  steps?: { step_id: string; tool: string }[];
  step_id?: string;
  tool?: string;
  duration_ms?: number;
  attempts?: number;
  error?: string;
  /** A piece of the answer, as the model writes it. */
  text?: string;
  answer?: string;
  citations?: Citation[];
  summary?: string;
  detail?: string;
  approval_id?: string | null;
  reused?: boolean;
}

/** Parse one SSE frame into an event; frames without data are heartbeats. */
function parseFrame(frame: string): AgentStreamEvent | null {
  let name = "";
  let data = "";
  for (const line of frame.split("\n")) {
    if (line.startsWith("event:")) name += line.slice("event:".length).trim();
    else if (line.startsWith("data:")) data += line.slice("data:".length).trim();
  }
  if (!name || !data) return null;
  try {
    return { ...(JSON.parse(data) as AgentStreamEvent), type: name } as AgentStreamEvent;
  } catch {
    return null;
  }
}

/**
 * Run an Agent turn and receive its progress as it happens.
 *
 * `EventSource` cannot be used here: it only issues GET requests and cannot
 * carry the bearer token, and this endpoint needs both a POST body and the
 * authorization header. Reading the response body directly gives us the same
 * event stream plus the ability to cancel a run.
 */
export async function streamAgent(
  kbId: string,
  body: { question: string; conversation_id?: string | null; agent_id?: string | null; limit?: number },
  onEvent: (event: AgentStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const headers = new Headers({ "Content-Type": "application/json" });
  const send = () => {
    const token = session.token();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    else headers.delete("Authorization");
    return fetch(`${API_BASE}/knowledge-bases/${encodeURIComponent(kbId)}/agent/stream`, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
      signal,
    });
  };

  let response = await send();
  // Same 15 minute access token as the blocking calls: renew before giving up.
  if (response.status === 401 && session.refreshToken() && await renewSession()) {
    response = await send();
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new ApiError(payload.detail || `请求失败 (${response.status})`, response.status);
  }
  if (!response.body) throw new ApiError("当前环境不支持流式响应", 0);

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const event = parseFrame(buffer.slice(0, boundary));
      buffer = buffer.slice(boundary + 2);
      if (event) onEvent(event);
      boundary = buffer.indexOf("\n\n");
    }
  }
  const tail = parseFrame(buffer);
  if (tail) onEvent(tail);
}

export const api = {
  register(input: { tenant_name: string; name: string; email: string; password: string }) {
    return request<AuthResult>("/auth/register", { method: "POST", body: input });
  },
  login(input: { email: string; password: string; tenant_slug: string }) {
    return request<AuthResult>("/auth/login", { method: "POST", body: input });
  },
  redeemPairingCode(code: string) {
    // 接口本身匿名，码就是凭证；成功后由调用方保存返回的令牌。
    return request<AuthResult>("/auth/pairing-codes/redeem", {
      method: "POST",
      body: { code },
    });
  },
  me() {
    return request<User>("/auth/me");
  },
  updateProfile(input: { display_name: string; bio: string }) {
    return request<User>("/auth/me", { method: "PATCH", body: input });
  },
  uploadAvatar(file: File) {
    const body = new FormData();
    body.append("file", file);
    return request<User>("/auth/me/avatar", { method: "POST", body });
  },
  deleteAvatar() {
    return request<User>("/auth/me/avatar", { method: "DELETE" });
  },
  knowledgeBases() {
    return request<KnowledgeBase[]>("/knowledge-bases");
  },
  createKnowledgeBase(input: { name: string; description?: string }) {
    return request<KnowledgeBase>("/knowledge-bases", { method: "POST", body: input });
  },
  documents(kbId: string, filter?: Record<string, unknown>) {
    const query = filter ? `?filter=${encodeURIComponent(JSON.stringify(filter))}` : "";
    return request<DocumentItem[]>(`/knowledge-bases/${kbId}/documents${query}`);
  },
  presign(kbId: string, input: { filename: string; media_type: string; byte_size: number; sha256: string }) {
    return request<PresignResult>(`/knowledge-bases/${kbId}/uploads/presign`, { method: "POST", body: input });
  },
  completeUpload(documentId: string) {
    return request<{ id: string; status: string }>(`/documents/${documentId}/complete`, { method: "POST" });
  },
  downloadUrl(documentId: string) {
    return request<{ download_url: string }>(`/documents/${documentId}/download-url`);
  },
  sourceLink(documentId: string, version: number, chunkIndex: number) {
    return request<{ source_url: string; page: number | null; chunk_index: number }>(
      `/documents/${documentId}/source-link?version=${version}&chunk_index=${chunkIndex}`,
    );
  },
  documentAcl(documentId: string) {
    return request<DocumentAclEntry[]>(`/documents/${documentId}/acl`);
  },
  setDocumentAcl(documentId: string, entries: DocumentAclEntry[]) {
    return request<DocumentAclEntry[]>(`/documents/${documentId}/acl`, { method: "PUT", body: { entries } });
  },
  users() {
    return request<UserChoice[]>("/users");
  },
  deleteDocument(documentId: string) {
    return request<null>(`/documents/${documentId}`, { method: "DELETE" });
  },
  reindexDocument(documentId: string) {
    return request<{ id: string; status: string }>(`/documents/${documentId}/reindex`, { method: "POST" });
  },
  documentMetadata(documentId: string, metadata: Record<string, unknown>) {
    return request<{ id: string; metadata: Record<string, unknown> }>(`/documents/${documentId}/metadata`, { method: "PATCH", body: { metadata } });
  },
  documentRelations(documentId: string) {
    return request<DocumentRelation[]>(`/documents/${documentId}/relations`);
  },
  documentBacklinks(documentId: string) {
    return request<DocumentRelation[]>(`/documents/${documentId}/backlinks`);
  },
  createDocumentRelation(documentId: string, input: { target_document_id: string; relation_type?: string; context?: string }) {
    return request<DocumentRelation>(`/documents/${documentId}/relations`, { method: "POST", body: input });
  },
  deleteDocumentRelation(documentId: string, relationId: string) {
    return request<null>(`/documents/${documentId}/relations/${relationId}`, { method: "DELETE" });
  },
  documentGraph(documentId: string) {
    return request<KnowledgeGraph>(`/documents/${documentId}/graph`);
  },
  documentVersions(documentId: string) {
    return request<DocumentVersionList>(`/documents/${documentId}/versions`);
  },
  documentDiff(documentId: string, fromVersion: number, toVersion: number) {
    return request<DocumentDiff>(`/documents/${documentId}/versions/${fromVersion}/diff/${toVersion}`);
  },
  restoreDocumentVersion(documentId: string, version: number) {
    return request<RestoreDocumentResult>(`/documents/${documentId}/restore/${version}`, { method: "POST" });
  },
  ingestUrl(kbId: string, url: string) {
    return request<IngestUrlResult>(`/knowledge-bases/${kbId}/ingest-url`, { method: "POST", body: { url } });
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
  dailyIntelligence(date?: string) {
    const query = date ? `?date=${encodeURIComponent(date)}` : "";
    return request<DailyIntelligence>(`/intelligence/daily${query}`);
  },
  askAgent(kbId: string, input: { question: string; conversation_id?: string | null; agent_id?: string | null }) {
    return request<AgentRunResult>(`/knowledge-bases/${kbId}/agent`, { method: "POST", body: input });
  },
  conversation(conversationId: string) {
    return request<{ messages: ConversationMessage[] }>(`/agent/conversations/${conversationId}`);
  },
  conversations(limit = 20) {
    return request<ConversationSummary[]>(`/agent/conversations?limit=${limit}`);
  },
  agentRuns(limit = 20) {
    return request<AgentRunSummary[]>(`/agent/runs?limit=${limit}`);
  },
  createAgentRun(input: {
    knowledge_base_id: string;
    question: string;
    conversation_id?: string | null;
    agent_id?: string | null;
    permission_mode?: "default" | "auto" | "read_only";
  }) {
    return request<AgentRunResult>("/agent/runs", { method: "POST", body: input });
  },
  cancelAgentRun(runId: string) {
    return request<{ run_id: string; status: string }>(`/agent/runs/${runId}/cancel`, {
      method: "POST",
    });
  },
  run(runId: string) {
    return request<AgentRunDetail>(`/agent/runs/${runId}`);
  },
  runQuestion(runId: string) {
    return request<{ question: AgentQuestion | null }>(`/agent/runs/${runId}/question`);
  },
  answerAgentQuestion(questionId: string, answer: string) {
    return request<{ question_id: string; run_id: string; status: string }>(
      `/agent/questions/${questionId}/answer`,
      { method: "POST", body: { answer } },
    );
  },
  memories(agentId?: string, limit = 50) {
    const params = new URLSearchParams({ limit: String(limit) });
    if (agentId) params.set("agent_id", agentId);
    return request<MemoryItem[]>(`/memories/me?${params.toString()}`);
  },
  createMemory(content: string, kind = "preference") {
    return request<MemoryItem>("/memories", { method: "POST", body: { content, kind } });
  },
  deleteMemory(id: string) {
    return request<null>(`/memories/${id}`, { method: "DELETE" });
  },
  dataSources() {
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
    return request<{ run_id: string; status: string; report: SyncReport }>(`/data-sources/${id}/sync?mode=inline`, {
      method: "POST",
    });
  },
  queueDataSourceSync(id: string) {
    return request<{ workflow_id: string; status: string }>(`/data-sources/${id}/sync-async`, { method: "POST" });
  },
  dataSourceRuns(id: string, limit = 20) {
    return request<DataSourceRun[]>(`/data-sources/${id}/runs?limit=${limit}`);
  },
  mcpEndpoints() {
    return request<McpEndpoint[]>("/mcp/endpoints");
  },
  registerMcpServer(input: { name: string; endpoint_url: string; auth_env?: string }) {
    return request<{ id: string; name: string; protocol_version: string; tools: string[] }>("/mcp/servers", {
      method: "POST",
      body: input,
    });
  },
  registerMcpEndpoint(input: { name: string; endpointUrl: string; authSecretRef?: string; protocolVersion?: string }) {
    return request<{ id: string; name: string; endpoint_url: string }>("/mcp/endpoints", {
      method: "POST",
      body: input,
    });
  },
  probeMcpEndpoint(id: string) {
    return request<{ endpoint_id: string; healthy: boolean; status: string; last_error?: string }>(`/mcp/endpoints/${id}/probe`, {
      method: "POST",
    });
  },
  syncMcpEndpoint(id: string) {
    return request<{ protocol_version: string; tools: string[]; created: number; versioned: number; disabled: number }>(
      `/mcp/endpoints/${id}/sync`,
      { method: "POST" },
    );
  },
  tools() {
    return request<ToolDefinition[]>("/tools");
  },
  agents() {
    return request<AgentSummary[]>("/agents");
  },
  agentDirectory() {
    return request<AgentDirectoryEntry[]>("/agents/directory");
  },
  createAgent(input: { name: string; description?: string; max_steps?: number }) {
    return request<{ id: string; name: string; status: string }>("/agents", { method: "POST", body: input });
  },
  duplicateAgent(agentId: string) {
    return request<{ id: string; source_agent_id: string; version: number }>(
      `/agents/${agentId}/duplicate`,
      { method: "POST" },
    );
  },
  agentTools(agentId: string) {
    return request<AgentToolBinding[]>(`/agents/${agentId}/tools`);
  },
  bindAgentTool(agentId: string, toolId: string, input: { enabled: boolean; requires_approval: boolean }) {
    return request<{ agent_id: string; tool_id: string; enabled: boolean; requires_approval: boolean }>(
      `/agents/${agentId}/tools/${toolId}`,
      { method: "PUT", body: input },
    );
  },
  toolApprovals() {
    return request<ToolApproval[]>("/tool-approvals");
  },
  toolExecutions(limit = 50) {
    return request<ToolExecution[]>(`/tool-executions?limit=${limit}`);
  },
  approvalDiff(approvalId: string) {
    return request<ApprovalDiff>(`/tool-approvals/${approvalId}/diff`);
  },
  decideToolApproval(approvalId: string, input: { decision: "approved" | "rejected"; reason?: string }) {
    return request<{ approval_id: string; status: string; workflow_id?: string }>(
      `/tool-approvals/${approvalId}/decision`,
      { method: "POST", body: input },
    );
  },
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
  modelUsage(days = 7) {
    return request<ModelUsageReport>(`/model-usage?days=${days}`);
  },
  skills() {
    return request<{ scope: string; master_enabled: boolean; skills: SkillDefinition[] }>("/skills");
  },
  skill(id: string) {
    return request<SkillDefinition>(`/skills/${id}`);
  },
  createSkill(input: Record<string, unknown>) {
    return request<SkillDefinition>("/skills", { method: "POST", body: input });
  },
  updateSkill(id: string, input: Record<string, unknown>) {
    return request<SkillDefinition>(`/skills/${id}`, { method: "PATCH", body: input });
  },
  deleteSkill(id: string) {
    return request<null>(`/skills/${id}`, { method: "DELETE" });
  },
  skillVersions(id: string) {
    return request<SkillVersion[]>(`/skills/${id}/versions`);
  },
  skillVersion(id: string, version: number) {
    return request<SkillVersionDetail>(`/skills/${id}/versions/${version}`);
  },
  evaluateSkillVersion(id: string, version: number) {
    return request<SkillVersionEvaluation>(`/skills/${id}/versions/${version}/evaluate`, {
      method: "POST",
    });
  },
  skillVersionEvaluations(id: string, version: number) {
    return request<SkillVersionEvaluation[]>(`/skills/${id}/versions/${version}/evaluations`);
  },
  skillEffectiveness(params: {
    days?: number;
    project_id?: string;
    agent_id?: string;
    skill_id?: string;
    limit_runs?: number;
  } = {}) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== "") query.set(key, String(value));
    }
    const suffix = query.toString();
    return request<SkillEffectiveness>(`/skills/effectiveness${suffix ? `?${suffix}` : ""}`);
  },
  skillEffectivenessRuns(params: {
    days?: number;
    project_id?: string;
    agent_id?: string;
    skill_id?: string;
    limit?: number;
  } = {}) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== "") query.set(key, String(value));
    }
    const suffix = query.toString();
    return request<SkillEffectivenessRun[]>(
      `/skills/effectiveness/runs${suffix ? `?${suffix}` : ""}`,
    );
  },
  rollbackSkill(id: string, version: number, changeNote = "") {
    return request<SkillDefinition>(`/skills/${id}/rollback`, {
      method: "POST",
      body: { version, change_note: changeNote },
    });
  },
  previewSkills(input: { question: string; agent_id?: string; limit?: number }) {
    return request<SkillPreview>("/skills/preview", { method: "POST", body: input });
  },
  exportSkills() {
    return request<{ exported_at: string; skills: Record<string, unknown>[] }>("/skills/export");
  },
  importSkills(skills: Record<string, unknown>[]) {
    return request<{ created: number; updated: number; skipped: number }>("/skills/import", {
      method: "POST",
      body: { skills },
    });
  },
  departments() {
    return request<Department[]>("/departments");
  },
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
  teams() {
    return request<AgentTeam[]>("/teams");
  },
  createTeam(input: {
    name: string;
    description?: string;
    supervisor_agent_id?: string | null;
    member_ids: string[];
    max_tasks?: number;
    max_parallel?: number;
  }) {
    return request<AgentTeam>("/teams", { method: "POST", body: input });
  },
  deleteTeam(id: string) {
    return request<null>(`/teams/${id}`, { method: "DELETE" });
  },
  runTeam(teamId: string, input: { knowledge_base_id: string; objective: string; max_tasks?: number }) {
    return request<TeamRun>(`/teams/${teamId}/runs`, { method: "POST", body: input });
  },
  teamRuns(limit = 10) {
    return request<TeamRunSummary[]>(`/team-runs?limit=${limit}`);
  },
  teamRun(id: string) {
    return request<TeamRun>(`/team-runs/${id}`);
  },
  delegateToAgent(
    parentAgentId: string,
    input: {
      target_agent_id: string;
      knowledge_base_id: string;
      question: string;
      limit?: number;
      parent_run_id?: string;
    },
  ) {
    return request<AgentDelegationResult>(`/agents/${parentAgentId}/delegate`, {
      method: "POST",
      body: input,
    });
  },
  learningCandidates(status?: string, limit = 50) {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    params.set("limit", String(limit));
    return request<SkillCandidate[]>(`/learning/candidates?${params.toString()}`);
  },
  createLearningCandidate(runId: string) {
    return request<{ candidate: SkillCandidate; created: boolean }>("/learning/candidates", {
      method: "POST",
      body: { run_id: runId },
    });
  },
  evaluateLearningCandidate(id: string) {
    return request<SkillCandidate>(`/learning/candidates/${id}/evaluate`, { method: "POST" });
  },
  extractSkillCandidates(input: { project_id?: string; limit?: number }) {
    return request<{
      events: number; projects: number; candidates: number; created: number;
      sources_added: number; unchanged: number;
    }>("/learning/candidates/extract", { method: "POST", body: input });
  },
  listCandidateSources(id: string) {
    return request<SkillCandidateSource[]>(`/learning/candidates/${id}/sources`);
  },
  addCandidateSource(
    id: string,
    input: {
      source_type: SkillCandidateSource["source_type"];
      source_id: string;
      project_id?: string;
      evidence_ref?: string;
      contribution?: string;
    },
  ) {
    return request<{ source: SkillCandidateSource; created: boolean }>(
      `/learning/candidates/${id}/sources`,
      { method: "POST", body: input },
    );
  },
  decideLearningCandidate(
    id: string,
    input: {
      decision: "approved" | "rejected" | "publish" | "reject" | "request_changes";
      reason?: string;
      scope?: "agent" | "enterprise" | "project";
    },
  ) {
    return request<{ candidate: SkillCandidate; skill?: SkillDefinition } | SkillCandidate>(
      `/learning/candidates/${id}/decision`,
      { method: "POST", body: input },
    );
  },
  organizations() {
    return request<Organization[]>("/organizations");
  },
  createOrganization(name: string) {
    return request<Organization>("/organizations", { method: "POST", body: { name } });
  },
  auditLogs(limit = 30) {
    return request<AuditLog[]>(`/audit-logs?limit=${limit}`);
  },
  devices() {
    return request<DeviceListResponse>("/devices");
  },
  registerDevice(input: {
    name: string;
    platform?: string;
    workspace?: string;
    capabilities: string[];
  }) {
    return request<DeviceRegistered>("/devices", { method: "POST", body: input });
  },
  updateDevice(
    id: string,
    input: Partial<Pick<DeviceItem, "name" | "platform" | "workspace" | "status">>,
  ) {
    return request<DeviceItem & { disconnected?: boolean }>(`/devices/${id}`, {
      method: "PATCH",
      body: input,
    });
  },
  setDeviceCapabilities(id: string, capabilities: string[]) {
    return request<{ id: string; capabilities: string[]; disconnected: boolean; reconnect_required: boolean }>(
      `/devices/${id}/capabilities`,
      { method: "PUT", body: { capabilities } },
    );
  },
  revokeDevice(id: string) {
    return request<{ id: string; status: string; disconnected: boolean }>(`/devices/${id}`, {
      method: "DELETE",
    });
  },
  deviceToken(id: string) {
    return request<DeviceTokenResult>(`/devices/${id}/token`, { method: "POST" });
  },
  deviceRequests(id: string, options: { limit?: number; status?: string } = {}) {
    const params = new URLSearchParams({ limit: String(options.limit ?? 50) });
    if (options.status) params.set("status", options.status);
    return request<DeviceRequestListResponse>(`/devices/${id}/requests?${params.toString()}`);
  },
  phoneDevices() {
    return request<PhoneDeviceList>("/phone/devices");
  },
  phoneInvoke(deviceId: string, input: { tool: string; arguments: Record<string, unknown>; timeout_ms?: number }) {
    return request<PhoneInvokeResult>(`/phone/devices/${deviceId}/invoke`, {
      method: "POST",
      body: input,
    });
  },
  workflows() {
    return request<WorkflowSummary[]>("/v1/workflows");
  },
  createWorkflow(input: { name: string; description?: string; definition: unknown }) {
    return request<WorkflowSummary>("/v1/workflows", { method: "POST", body: input });
  },
  publishWorkflow(workflowId: string, definition: unknown) {
    return request<{ version: number }>(`/v1/workflows/${workflowId}/versions`, { method: "POST", body: definition });
  },
  runWorkflow(workflowId: string) {
    return request<{ run_id: string }>(`/v1/workflows/${workflowId}/runs`, { method: "POST", body: {} });
  },
  workflowRuns(workflowId: string, limit = 20) {
    return request<WorkflowRunSummary[]>(`/v1/workflows/${workflowId}/runs?limit=${limit}`);
  },
  workflowRun(runId: string) {
    return request<WorkflowRun>(`/v1/workflows/runs/${runId}`);
  },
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
    const body = new FormData();
    body.append("file", file);
    if (input.name) body.append("name", input.name);
    if (input.artifact_key) body.append("artifact_key", input.artifact_key);
    if (input.media_type) body.append("media_type", input.media_type);
    return request<Artifact>("/artifacts", { method: "POST", body });
  },
  publishArtifactVersion(artifactId: string, file: File, input: { name?: string; media_type?: string } = {}) {
    const body = new FormData();
    body.append("file", file);
    if (input.name) body.append("name", input.name);
    if (input.media_type) body.append("media_type", input.media_type);
    return request<Artifact>(`/artifacts/${artifactId}/versions`, { method: "POST", body });
  },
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
    return request<CollaborationRun>(`/collaborations/${runId}/tasks/${encodeURIComponent(taskId)}/start`, {
      method: "POST",
    });
  },
  completeCollaborationTask(runId: string, taskId: string, result: unknown) {
    return request<CollaborationRun>(`/collaborations/${runId}/tasks/${encodeURIComponent(taskId)}/complete`, {
      method: "POST",
      body: { result },
    });
  },
  failCollaborationTask(runId: string, taskId: string, error: string) {
    return request<CollaborationRun>(`/collaborations/${runId}/tasks/${encodeURIComponent(taskId)}/fail`, {
      method: "POST",
      body: { error },
    });
  },
  reviewCollaboration(runId: string, input: { verdict: "ACCEPT" | "REVISE"; feedback?: string }) {
    return request<CollaborationRun>(`/collaborations/${runId}/review`, { method: "POST", body: input });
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
  contextBundle(question: string, agentId?: string) {
    const params = new URLSearchParams({ question });
    if (agentId) params.set("agent_id", agentId);
    return request<ContextBundle>(`/context/bundle?${params.toString()}`);
  },

  /* --- 项目与任务 --- */

  projects(limit = 50) {
    return request<Project[]>(`/projects?limit=${limit}`);
  },
  project(id: string) {
    return request<Project>(`/projects/${id}`);
  },
  projectMembers(id: string) {
    return request<ProjectMember[]>(`/projects/${id}/members`);
  },
  createProject(input: { name: string; slug?: string; description?: string }) {
    return request<Project>("/projects", { method: "POST", body: input });
  },
  tasks(filter: { project_id?: string; status?: string; limit?: number } = {}) {
    const params = new URLSearchParams({ limit: String(filter.limit ?? 100) });
    if (filter.project_id) params.set("project_id", filter.project_id);
    if (filter.status) params.set("status", filter.status);
    return request<TaskItem[]>(`/tasks?${params.toString()}`);
  },
  task(id: string) {
    return request<TaskDetail>(`/tasks/${id}`);
  },
  createTask(input: {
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
  updateTask(id: string, input: {
    title?: string;
    description?: string;
    status?: string;
    priority?: string;
    assigned_user_id?: string | null;
    due_at?: string | null;
  }) {
    return request<TaskItem>(`/tasks/${id}`, { method: "PATCH", body: input });
  },
  inbox(limit = 50) {
    return request<InboxResponse>(`/inbox?limit=${limit}`);
  },

  /* --- Harness --- */

  harnesses() {
    return request<HarnessInfo[]>("/harnesses");
  },
  harnessHealth(id: string) {
    return request<{ harness_id: string; healthy: boolean; status: string; detail?: string }>(
      `/harnesses/${id}/health`,
    );
  },

  /* --- 运行、Trace 与成本 --- */

  runs(filter: { limit?: number; kind?: string; status?: string } = {}) {
    const params = new URLSearchParams({ limit: String(filter.limit ?? 50) });
    if (filter.kind) params.set("kind", filter.kind);
    if (filter.status) params.set("status", filter.status);
    return request<ExecutionRun[]>(`/runs?${params.toString()}`);
  },
  executionRun(id: string) {
    return request<ExecutionRun>(`/runs/${id}`);
  },
  runEvents(id: string) {
    return request<RunEventsResponse>(`/runs/${id}/events?format=json&after=0&limit=500`);
  },
  runTraces(id: string) {
    return request<RunTrace[]>(`/runs/${id}/traces`);
  },
  traceSpans(traceId: string) {
    return request<RunSpan[]>(`/traces/${traceId}/spans`);
  },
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
  costIntegrity(days = 7) {
    return request<CostIntegrity>(`/costs/integrity?days=${days}`);
  },
  modelPrices() {
    return request<ModelPrice[]>("/model-prices");
  },
  runEvaluation(input: { samples: unknown[]; k?: number; thresholds?: Record<string, number> }) {
    return request<EvaluationReport>("/evaluations/run", { method: "POST", body: input });
  },
};

/** SHA-256 of the file, the checksum the upload API verifies. */
export async function fileSha256(file: File): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

/** Browser direct upload: presign -> PUT to RustFS -> complete. */
export async function uploadDocument(kbId: string, file: File): Promise<{ status: string }> {
  const checksum = await fileSha256(file);
  const mediaType = file.type || (file.name.toLowerCase().endsWith(".pdf") ? "application/pdf" : "text/plain");
  const signed = await api.presign(kbId, {
    filename: file.name,
    media_type: mediaType,
    byte_size: file.size,
    sha256: checksum,
  });
  const uploaded = await fetch(signed.upload_url, { method: "PUT", headers: signed.headers, body: file });
  if (!uploaded.ok) throw new ApiError(`对象存储上传失败 (${uploaded.status})`, uploaded.status);
  const result = await api.completeUpload(signed.document_id);
  return { status: result.status };
}
