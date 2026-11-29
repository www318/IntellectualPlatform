import type {
  AgentDelegation,
  AgentDelegationResult,
  AgentDirectoryEntry,
  AgentRunDetail,
  AgentRunResult,
  AgentRunSummary,
  AgentTeam,
  AuditLog,
  AgentSchedule,
  AgentSummary,
  AgentToolBinding,
  AuthResult,
  ContextEntity,
  ContextFact,
  ConversationMessage,
  ConversationSummary,
  Department,
  DataSource,
  DataSourceRun,
  DocumentItem,
  DocumentAclEntry,
  KnowledgeBase,
  McpEndpoint,
  MemoryItem,
  ModelUsageReport,
  OAuthConnection,
  Organization,
  SkillCandidate,
  SkillDefinition,
  SkillPreview,
  SkillVersion,
  SyncReport,
  TeamRun,
  TeamRunSummary,
  ToolApproval,
  ToolDefinition,
  ToolExecution,
  PresignResult,
  User,
  UserChoice,
  WorkflowRun,
  WorkflowRunSummary,
  WorkflowSummary,
} from "./types";

const TOKEN_KEY = "ipx_token";
const REFRESH_KEY = "ipx_refresh_token";
const SLUG_KEY = "ipx_tenant_slug";
const BASE = "/api";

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
      const response = await fetch(`${BASE}/auth/refresh`, {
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
  const anonymous = path === "/auth/login" || path === "/auth/register" || path === "/auth/refresh";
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
    return fetch(`${BASE}${path}`, { ...options, headers, body: body as BodyInit | undefined });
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

export const api = {
  register(input: { tenant_name: string; name: string; email: string; password: string }) {
    return request<AuthResult>("/auth/register", { method: "POST", body: input });
  },
  login(input: { email: string; password: string; tenant_slug: string }) {
    return request<AuthResult>("/auth/login", { method: "POST", body: input });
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
  documents(kbId: string) {
    return request<DocumentItem[]>(`/knowledge-bases/${kbId}/documents`);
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
  run(runId: string) {
    return request<AgentRunDetail>(`/agent/runs/${runId}`);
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
  decideLearningCandidate(id: string, input: { decision: "approved" | "rejected"; reason?: string; scope?: "agent" | "enterprise" }) {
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
