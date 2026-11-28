import type {
  AgentRunResult,
  AuditLog,
  AuthResult,
  ConversationMessage,
  DocumentItem,
  KnowledgeBase,
  Organization,
  PresignResult,
  User,
  WorkflowRun,
  WorkflowRunSummary,
  WorkflowSummary,
} from "./types";

const TOKEN_KEY = "ipx_token";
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
  tenantSlug(): string {
    return localStorage.getItem(SLUG_KEY) ?? "";
  },
  set(token: string, tenantSlug?: string): void {
    localStorage.setItem(TOKEN_KEY, token);
    if (tenantSlug) localStorage.setItem(SLUG_KEY, tenantSlug);
  },
  clear(): void {
    localStorage.removeItem(TOKEN_KEY);
  },
};

type RequestOptions = Omit<RequestInit, "body"> & { body?: unknown };

let unauthorizedHandler: (() => void) | null = null;

/** The app installs one handler so an expired token returns to the login form. */
export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers = new Headers(options.headers);
  const token = session.token();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let body = options.body;
  if (body !== undefined && !(body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(body);
  }
  const response = await fetch(`${BASE}${path}`, { ...options, headers, body: body as BodyInit | undefined });
  if (response.status === 401 && token) {
    unauthorizedHandler?.();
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
  deleteDocument(documentId: string) {
    return request<null>(`/documents/${documentId}`, { method: "DELETE" });
  },
  askAgent(kbId: string, input: { question: string; conversation_id?: string | null }) {
    return request<AgentRunResult>(`/knowledge-bases/${kbId}/agent`, { method: "POST", body: input });
  },
  conversation(conversationId: string) {
    return request<{ messages: ConversationMessage[] }>(`/agent/conversations/${conversationId}`);
  },
  run(runId: string) {
    return request<{ id: string; status: string; answer?: string; error?: string | null }>(`/agent/runs/${runId}`);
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
