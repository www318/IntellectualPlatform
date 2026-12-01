/**
 * Shapes returned by the IPX API. Mirrors the subset the mobile app needs,
 * kept in sync with `web/src/types.ts`.
 */

export interface User {
  id: string;
  tenant_id: string;
  email: string;
  display_name: string;
  avatar_url?: string | null;
  roles?: string[];
}

export interface AuthResult {
  access_token: string;
  refresh_token?: string;
  token_type?: string;
  expires_in?: number;
  tenant_slug?: string;
  user?: { id: string; tenant_id: string; email: string; name?: string };
}

export interface InboxItem {
  id: string;
  kind: "approval" | "question" | "failure";
  title: string;
  subtitle: string;
  status: string;
  severity: string;
  run_id: string | null;
  approval_id: string | null;
  requested_by: string | null;
  created_at: string;
}

export interface InboxResponse {
  generated_at: string;
  counts: Record<string, number>;
  items: InboxItem[];
}

export interface ToolApproval {
  id: string;
  execution_id: string;
  requested_by: string;
  status: string;
  reason?: string | null;
  expires_at: string;
  created_at: string;
  resolved_at?: string | null;
  tool_name: string;
  arguments: Record<string, unknown>;
  risk_level?: string | null;
  requested_email?: string | null;
  approver_email?: string | null;
  run_id?: string | null;
  agent_id?: string | null;
  execution_status?: string | null;
  execution_error?: string | null;
}

export interface PushDeviceRegistration {
  token: string;
  platform: "ios" | "android";
  provider: "expo" | "apns" | "fcm";
}

export interface PendingQuestion {
  id: string;
  step_id: string;
  question: string;
  options: string[];
  created_at: string;
}

export interface ExecutionRun {
  id: string;
  kind: string;
  status: string;
  permission_mode: string;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_cost_usd: number;
  question?: string | null;
  answer?: string | null;
  error?: string | null;
  pending_question?: PendingQuestion | null;
}

export interface AgentQuestionAnswerResult {
  question_id: string;
  run_id: string;
  status: string;
}

export interface RunActionResult {
  run_id: string;
  status: string;
}

export interface RunEventEnvelope {
  event_id: string;
  event_type: string;
  aggregate_id: string;
  aggregate_version: number;
  occurred_at: string;
  payload: Record<string, unknown>;
}

export interface RunEventsResponse {
  run_id: string;
  status: string;
  events: RunEventEnvelope[];
  next_after: number | null;
  terminal: boolean;
}

export interface AgentRunSummary {
  id: string;
  question: string;
  status: string;
  created_at: string;
  updated_at: string;
  conversation_id: string | null;
  agent_id: string | null;
  knowledge_base_id: string;
  knowledge_base_name: string | null;
  step_count: number;
}

export interface AgentRunResult {
  run_id: string;
  conversation_id: string;
  answer: string;
  citations: unknown[];
  steps?: unknown[];
  status?: string;
  approval_id?: string | null;
}

export interface KnowledgeBase {
  id: string;
  name: string;
  description: string | null;
  document_count: number;
  created_at: string;
}
