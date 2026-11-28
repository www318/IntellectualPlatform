/** Shapes returned by the IPX API. Keep them in sync with the routers. */

export interface User {
  id: string;
  tenant_id: string;
  email: string;
  display_name: string;
  roles?: string[];
}

export interface AuthResult {
  access_token: string;
  token_type?: string;
  expires_in?: number;
  /** Only the register response carries it; login requires it as an input. */
  tenant_slug?: string;
  user?: { id: string; tenant_id: string; email: string; name?: string };
}

export interface KnowledgeBase {
  id: string;
  name: string;
  description: string | null;
  document_count: number;
  created_at: string;
}

export interface DocumentItem {
  id: string;
  filename: string;
  media_type: string;
  byte_size: number;
  version: number;
  status: string;
  checksum: string;
  chunk_count: number;
  index_error?: string;
  created_at: string;
}

export interface PresignResult {
  document_id: string;
  upload_url: string;
  headers: Record<string, string>;
  expires_in?: number;
}

export interface Citation {
  filename: string;
  text: string;
  chunk_index?: number;
  page_start?: number | null;
  page_end?: number | null;
  score?: number;
}

export interface PlanStep {
  step: number;
  action: string;
  status: string;
  tool?: string;
  error?: string;
}

export interface AgentRunResult {
  run_id: string;
  conversation_id: string;
  answer: string;
  citations: Citation[];
  plan: PlanStep[];
  steps: Array<{ step?: number; tool?: string; status?: string; error?: string }>;
  summary?: string;
  status?: string;
  approval_id?: string | null;
}

export interface ConversationMessage {
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  created_at?: string;
}

export interface Organization {
  id: string;
  name: string;
  department_count: number;
}

export interface AuditLog {
  action: string;
  resource_type: string;
  resource_id: string;
  created_at: string;
  user_id?: string | null;
}

export interface WorkflowSummary {
  id: string;
  name: string;
  active_version: number;
  run_count: number;
  description?: string | null;
}

export interface WorkflowNodeRun {
  node_id: string;
  status: string;
  output?: unknown;
  error?: string | null;
}

export interface WorkflowRun {
  id: string;
  status: string;
  error?: string | null;
  result?: unknown;
  nodes: WorkflowNodeRun[];
  started_at?: string | null;
  created_at?: string | null;
}

export interface WorkflowRunSummary {
  id: string;
  status: string;
  started_at?: string | null;
  created_at?: string | null;
}
