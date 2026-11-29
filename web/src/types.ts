/** Shapes returned by the IPX API. Keep them in sync with the routers. */

export interface User {
  id: string;
  tenant_id: string;
  email: string;
  display_name: string;
  bio?: string;
  avatar_url?: string | null;
  profile_updated_at?: string;
  roles?: string[];
}

export interface AuthResult {
  access_token: string;
  /** Rotated on every refresh; absent only if the identity service omits it. */
  refresh_token?: string;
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
  document_id?: string;
  version?: number;
  filename: string;
  text: string;
  chunk_index?: number;
  page_start?: number | null;
  page_end?: number | null;
  score?: number;
}

export interface DocumentAclEntry {
  subject_type: "user" | "group";
  subject_id: string;
  permission: "read" | "write" | "admin";
}

export interface UserChoice {
  id: string;
  email: string;
  display_name: string;
}

/** 规划阶段的步骤（后端 ``Plan.to_dict()``）：尚未执行，没有状态。 */
export interface PlanStep {
  step_id: string;
  tool: string;
  arguments?: Record<string, unknown>;
  depends_on?: string[];
  description?: string;
}

export interface AgentPlan {
  question?: string;
  steps: PlanStep[];
}

/** 执行阶段的步骤（后端 ``StepOutcome.to_dict()``）。 */
export interface ExecutedStep {
  step_id?: string;
  tool?: string;
  status?: string;
  result?: unknown;
  error?: string;
  duration_ms?: number;
  attempts?: number;
  approval_id?: string | null;
}

export interface AgentRunResult {
  run_id: string;
  conversation_id: string;
  answer: string;
  citations: Citation[];
  plan?: AgentPlan | null;
  steps?: ExecutedStep[];
  summary?: string;
  status?: string;
  approval_id?: string | null;
}

/** 最近任务列表项（``GET /api/agent/runs``）。 */
export interface AgentRunSummary {
  id: string;
  question: string;
  status: string;
  created_at: string;
  updated_at: string;
  conversation_id: string | null;
  agent_id: string | null;
  agent_name: string | null;
  knowledge_base_id: string;
  knowledge_base_name: string | null;
  step_count: number;
}

/** 运行详情的步骤行（``GET /api/agent/runs/{id}``）。 */
export interface AgentRunStep {
  step_index: number;
  tool_name: string;
  status: string;
  arguments: Record<string, unknown>;
  result: unknown;
  error: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface AgentRunDetail {
  id: string;
  question: string;
  status: string;
  answer?: string | null;
  error?: string | null;
  agent_id?: string | null;
  knowledge_base_id?: string;
  conversation_id?: string | null;
  steps: AgentRunStep[];
}

/** 会话列表项（``GET /api/agent/conversations``）。 */
export interface ConversationSummary {
  id: string;
  title: string;
  knowledge_base_id: string;
  knowledge_base_name: string | null;
  last_message: string | null;
  last_role: "user" | "assistant" | null;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface MemoryItem {
  id: string;
  content: string;
  kind: string;
  source: string;
  confidence: number | string;
  status?: string;
  expires_at: string | null;
  created_at: string;
  agent_id?: string | null;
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

export type ConnectorKind = "filesystem" | "s3" | "webdav" | "postgres" | "github" | "feishu_wiki";

export interface DataSource {
  id: string;
  name: string;
  kind: ConnectorKind | string;
  config: Record<string, unknown>;
  knowledge_base_id: string;
  sync_mode: "full" | "incremental";
  schedule: string;
  status: string;
  last_sync_at: string | null;
  last_error: string | null;
  resource_count: number;
  checkpoint_cursor?: string;
  created_at: string;
  updated_at: string;
}

export interface DataSourceRun {
  id: string;
  status: string;
  discovered: number;
  added: number;
  modified: number;
  deleted: number;
  skipped: number;
  failed: number;
  duration_ms: number;
  error: string;
  started_at: string;
  finished_at: string | null;
}

export interface SyncReport {
  discovered: number;
  added: number;
  modified: number;
  deleted: number;
  skipped: number;
  failed: number;
  duration_ms: number;
}

export interface McpEndpoint {
  id: string;
  name: string;
  endpoint_url: string;
  auth_env?: string;
  credential_configured: boolean;
  protocol_version: string;
  status: string;
  endpoint_health_status: string;
  endpoint_last_checked_at: string | null;
  endpoint_last_error: string;
  endpoint_consecutive_failures: number;
  endpoint_circuit_open_until: string | null;
  circuit_open: boolean;
  discovered_tools: unknown[];
  tool_count: number;
}

export interface ToolDefinition {
  tool_id: string;
  name: string;
  version: string;
  description: string;
  risk_level: string;
  transport: string;
  remote_name?: string | null;
  endpoint_url?: string | null;
  enabled: boolean;
  binding_count: number;
}

export interface AgentSummary {
  id: string;
  name: string;
  description: string;
  status: string;
  max_steps: number;
  created_at: string;
}

/** 数字员工目录项（``GET /api/agents/directory``）。 */
export interface AgentDirectoryEntry extends AgentSummary {
  tool_count: number;
  skill_count: number;
  schedule_count: number;
  run_count: number;
  last_run_status: string | null;
  last_run_at: string | null;
  tools: string[];
}

export interface AgentToolBinding {
  tool_id: string;
  name: string;
  version: string;
  description: string;
  risk_level: string;
  transport: string;
  remote_name?: string | null;
  endpoint_url?: string | null;
  enabled: boolean;
  requires_approval: boolean;
}

export interface ToolApproval {
  id: string;
  execution_id: string;
  requested_by: string;
  resolved_by?: string | null;
  approver_user_id?: string | null;
  status: string;
  reason?: string | null;
  expires_at: string;
  created_at: string;
  resolved_at?: string | null;
  tool_name: string;
  arguments: Record<string, unknown>;
  risk_level?: string | null;
  requested_email?: string | null;
  resolved_email?: string | null;
  approver_email?: string | null;
  execution_status?: string | null;
  execution_result?: unknown;
  execution_error?: string | null;
  execution_completed_at?: string | null;
  feishu_origin: boolean;
  feishu_notified_at?: string | null;
}

export interface ToolExecution {
  id: string;
  agent_id?: string | null;
  run_id?: string | null;
  requested_by?: string | null;
  tool_name: string;
  tool_version?: string | null;
  endpoint_url?: string | null;
  transport?: string | null;
  risk_level?: string | null;
  status: string;
  arguments: Record<string, unknown>;
  result: unknown;
  error?: string | null;
  duration_ms?: number | null;
  created_at: string;
  completed_at?: string | null;
}

export interface ContextEvidence {
  document_id: string;
  filename: string;
  page_start?: number | null;
  page_end?: number | null;
  quote: string;
}

export interface ContextFact {
  id: string;
  predicate: string;
  valid_from: string;
  valid_to?: string | null;
  status: string;
  confidence: number;
  subject_entity_id: string;
  object_entity_id?: string | null;
  subject: string;
  object?: string | null;
  evidence: ContextEvidence[];
}

export interface ContextEntity {
  id: string;
  name: string;
  type: string;
  aliases: string[];
}

export interface OAuthConnection {
  id: string;
  provider: string;
  name: string;
  client_id_env: string;
  client_secret_env: string;
  scopes: string;
  status: string;
  expires_at?: string | null;
  last_error: string;
  created_at: string;
  updated_at: string;
}

export type SkillScope = "personal" | "agent" | "department" | "enterprise" | "public";
export type SkillStatus = "draft" | "published" | "archived";

export interface SkillDefinition {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  version: number;
  scope: SkillScope;
  status: SkillStatus;
  source: string;
  owner_user_id?: string | null;
  agent_id?: string | null;
  department_id?: string | null;
  owner_email?: string | null;
  agent_name?: string | null;
  department_name?: string | null;
  reviewed_at?: string | null;
  created_at: string;
  updated_at: string;
  content?: string;
}

export interface SkillVersion {
  id: string;
  version: number;
  name: string;
  description: string;
  content: string;
  enabled: boolean;
  scope: SkillScope;
  status: SkillStatus;
  source: string;
  change_note: string;
  created_by?: string | null;
  created_at: string;
}

export interface SkillPreviewMatch {
  id: string;
  name: string;
  description: string;
  scope: SkillScope;
  version: number;
  score: number;
}

export interface SkillPreview {
  master_enabled: boolean;
  matches: SkillPreviewMatch[];
}

export interface AgentSchedule {
  id: string;
  name: string;
  agent_id: string;
  agent_name?: string | null;
  knowledge_base_id: string;
  knowledge_base_name?: string | null;
  question: string;
  interval_seconds: number;
  enabled: boolean;
  allowed_tools: string[];
  max_risk_level: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
  next_run_at: string;
  last_run_at?: string | null;
  last_run_id?: string | null;
  last_error: string;
  user_email?: string | null;
  created_at: string;
  updated_at: string;
}

export interface AgentDelegation {
  id: string;
  parent_run_id: string;
  child_run_id: string;
  parent_agent_id: string;
  target_agent_id: string;
  knowledge_base_id: string;
  question: string;
  status: "running" | "completed" | "failed" | "blocked";
  answer: string;
  error: string;
  duration_ms: number | null;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
  parent_agent_name?: string | null;
  target_agent_name?: string | null;
  parent_run_status?: string | null;
  child_run_status?: string | null;
  child_sandbox_profile?: string | null;
  child_delegation_depth?: number | null;
}

export interface AgentDelegationResult {
  delegation_id: string;
  parent_run_id: string;
  child_run_id: string;
  parent_agent_id: string;
  target_agent_id: string;
  status: AgentDelegation["status"];
  child_status: string;
  answer: string;
  citations: unknown[];
  steps: unknown[];
  error: string;
  approval_id?: string | null;
  duration_ms: number;
}

export interface SkillCandidate {
  id: string;
  agent_id?: string | null;
  agent_name?: string | null;
  run_id: string;
  conversation_id?: string | null;
  name: string;
  description: string;
  content: string;
  scope: SkillScope;
  status: "pending" | "evaluated" | "published" | "rejected";
  score: number;
  evaluation: {
    checks?: Record<string, boolean>;
    tool_sequence?: string[];
    step_count?: number;
    passed?: boolean;
    run_status?: string;
    evaluated_at?: string;
  };
  review_reason: string;
  published_skill_id?: string | null;
  reviewed_by?: string | null;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface Department {
  id: string;
  name: string;
  organization_id: string;
}

export interface ModelUsageItem {
  purpose: string;
  model: string;
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  latency_ms: number;
  ok_calls: number;
}

export interface ModelUsageReport {
  days: number;
  total_calls: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  items: ModelUsageItem[];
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

/** 多 Agent 团队（``GET /api/teams``）。 */
export interface TeamMember {
  agent_id: string;
  name: string;
  description: string;
}

export interface AgentTeam {
  id: string;
  name: string;
  description: string;
  supervisor_agent_id: string | null;
  max_parallel: number;
  max_tasks: number;
  created_at: string;
  run_count?: number;
  members: TeamMember[];
}

export interface TeamTask {
  id: string;
  task_key: string;
  title: string;
  instruction: string;
  agent_id: string | null;
  depends_on: string[];
  status: string;
  child_run_id: string | null;
  result_summary: string;
  error: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface TeamRun {
  id: string;
  team_id: string;
  knowledge_base_id: string;
  objective: string;
  status: string;
  supervisor_run_id: string | null;
  final_answer: string;
  error: string;
  started_at: string;
  completed_at: string | null;
  tasks: TeamTask[];
}

export interface TeamRunSummary {
  id: string;
  team_id: string;
  team_name: string;
  objective: string;
  status: string;
  created_at: string;
  completed_at: string | null;
  task_count: number;
}
