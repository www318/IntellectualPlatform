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
  metadata?: Record<string, unknown>;
  created_at: string;
}

export interface DocumentRelation {
  id: string;
  relation_type: string;
  context: string;
  weight: number;
  created_at: string;
  /** 关系另一端的文档（正向引用为 target，反向链接为 source）。 */
  document_id: string;
  filename: string;
  version: number;
  status: string;
}

export interface KnowledgeGraphNode {
  id: string;
  kind: "document" | "entity";
  label: string;
  version?: number;
  status?: string;
  type?: string;
  central?: boolean;
}

export interface KnowledgeGraphEdge {
  source: string;
  target: string;
  relation: string;
  kind: "document" | "entity";
}

export interface KnowledgeGraph {
  nodes: KnowledgeGraphNode[];
  edges: KnowledgeGraphEdge[];
}

export interface DocumentVersion {
  document_id: string;
  version: number;
  status: string;
  chunk_count: number;
  byte_size: number;
  checksum: string;
  index_error?: string | null;
  media_type: string;
  created_at: string;
  is_current: boolean;
}

export interface DocumentVersionList {
  document_id: string;
  knowledge_base_id: string;
  filename: string;
  latest_version: number | null;
  versions: DocumentVersion[];
}

export interface DiffChangeEntry {
  kind: "added" | "removed" | "changed";
  chunk_index?: number;
  page_start?: number;
  page_end?: number;
  text?: string;
  before?: string;
  after?: string;
}

export interface DocumentDiff {
  counts: { added: number; removed: number; changed: number; unchanged: number };
  similarity: number;
  changes: { added: DiffChangeEntry[]; removed: DiffChangeEntry[]; changed: DiffChangeEntry[] };
  ignored_noise: string[];
  truncated: boolean;
  sections: { before: number; after: number; ignored_before: number; ignored_after: number };
  document_id: string;
  knowledge_base_id: string;
  filename: string;
  from: { version: number; document_id: string; created_at: string; checksum: string };
  to: { version: number; document_id: string; created_at: string; checksum: string };
  answer: string;
}

/** 每日情报（GET /api/intelligence/daily） */
export interface DailyIntelligence {
  date: string;
  agents: { total: number; by_status: Record<string, number> };
  workflows: { total: number; by_status: Record<string, number> };
  tokens: { prompt: number; completion: number; cost_usd: number };
  knowledge: { new_documents: number };
  top_agents: { name: string; runs: number }[];
  decisions: { action: string; resource_type: string; resource_id: string; created_at: string }[];
}

/** 资源模板（GET /api/templates） */
export interface TemplateItem {
  id: string;
  name: string;
  kind: string;
  description: string;
  definition: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

/** 插件/扩展（GET /api/plugins） */
export interface PluginItem {
  id: string;
  key: string;
  name: string;
  kind: string;
  version: string;
  description: string;
  enabled: boolean;
  config: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

/** URL 导入结果（POST /api/knowledge-bases/{id}/ingest-url） */
export interface IngestUrlResult {
  id: string;
  filename: string;
  version: number;
  status: string;
  title: string;
}

/** 文档版本恢复结果（POST /api/documents/{id}/restore/{version}） */
export interface RestoreDocumentResult {
  id: string;
  filename: string;
  version: number;
  restored_from: number;
  status: string;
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
  source_type?: "document" | "web" | string;
  evidence_id?: string;
  url?: string;
  source_url?: string;
  fetched_at?: string | null;
  published_at?: string | null;
  citation_status?: "cited" | "retrieved" | "fetched" | string;
  providers?: string[];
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
  created_at?: string;
  updated_at?: string;
  steps: AgentRunStep[];
}

export interface AgentQuestion {
  id: string;
  question: string;
  options: string[];
  created_at: string;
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
  id?: string;
  action: string;
  resource_type: string;
  resource_id: string;
  details?: unknown;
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
  /** 平台内置角色预设，只读；租户复制后自定义。 */
  is_builtin: boolean;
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
  run_id?: string | null;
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

export interface ApprovalDiff {
  path: string;
  diff: string;
  added: number;
  removed: number;
  created: boolean;
  truncated: boolean;
  binary: boolean;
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

export type SkillScope = "personal" | "agent" | "department" | "enterprise" | "public" | "project";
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
  project_id?: string | null;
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
  project_id?: string | null;
  status: SkillStatus;
  source: string;
  change_note: string;
  content_hash?: string;
  parent_version_id?: string | null;
  validation_status?: "pending" | "passed" | "failed";
  required_tools?: string[];
  created_by?: string | null;
  created_at: string;
}

export interface SkillVersionEvaluation {
  id: string;
  tenant_id: string;
  skill_id: string;
  version_id: string;
  version: number;
  content_hash: string;
  verdict: "passed" | "failed";
  score: number;
  checks: Record<string, { passed: boolean; advisory?: boolean; [key: string]: unknown }>;
  evaluator_id?: string | null;
  note: string;
  created_at: string;
}

export interface SkillVersionDetail extends SkillVersion {
  latest_evaluation?: SkillVersionEvaluation | null;
}

export interface SkillEffectivenessMetrics {
  runs: number;
  terminal_runs: number;
  completed: number;
  failed: number;
  completed_rate: number | null;
  failure_rate: number | null;
  sufficient_sample: boolean;
  avg_tokens: number | null;
  tokens_covered_runs: number;
  avg_duration_ms: number | null;
  duration_ms_p50: number | null;
  tool_error_rate: number | null;
  tool_steps: number;
  tool_errors: number;
  avg_approvals: number | null;
}

export interface SkillEffectivenessEntry extends SkillEffectivenessMetrics {
  skill_id: string;
  name: string;
  version: number;
  content_digest: string;
  exposures: number;
  deltas_vs_baseline: {
    completed_rate: number | null;
    avg_tokens: number | null;
    avg_duration_ms: number | null;
    tool_error_rate: number | null;
  };
}

export interface SkillEffectiveness {
  generated_at: string;
  window: { days: number; from: string; to: string };
  filters: {
    project_id: string | null;
    agent_id: string | null;
    skill_id: string | null;
    limit_runs: number;
  };
  attribution: {
    mode: "observational";
    unit: string;
    causal_claim: boolean;
    exposure_is_not_usage: boolean;
    min_sample: number;
    notes: string[];
  };
  baseline: SkillEffectivenessMetrics & { definition: string };
  skills: SkillEffectivenessEntry[];
  uncounted: {
    runs: number;
    runs_without_snapshot: number;
    invalid_snapshots: number;
    runs_without_usage: number;
    non_terminal_runs: number;
  };
}

export interface SkillEffectivenessRun {
  run_id: string;
  agent_id: string | null;
  project_id: string | null;
  status: string;
  terminal: boolean;
  created_at: string | null;
  duration_ms: number | null;
  tokens: number | null;
  tool_steps: number | null;
  tool_errors: number | null;
  approval_count: number;
  resume_count: number;
  snapshot_present: boolean;
  skills: Array<{
    skill_id: string;
    name: string;
    version: number;
    content_digest: string;
    pinned: boolean;
  }>;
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
  run_id?: string | null;
  conversation_id?: string | null;
  skill_id?: string | null;
  project_id?: string | null;
  dedupe_key?: string;
  name: string;
  description: string;
  purpose?: string;
  preconditions?: unknown[];
  steps?: Array<{ order: number; action: string; tool?: string; status?: string; expected?: string }>;
  required_tools?: string[];
  expected_outputs?: unknown[];
  failure_handling?: string;
  content: string;
  content_hash?: string;
  confidence?: number;
  scope: SkillScope;
  status: "pending" | "evaluated" | "changes_requested" | "published" | "rejected";
  score: number;
  evaluation: {
    checks?: Record<string, boolean>;
    tool_sequence?: string[];
    step_count?: number;
    passed?: boolean;
    evidence_ok?: boolean;
    confidence?: number;
    source_count?: number;
    run_status?: string;
    evaluated_at?: string;
  };
  review_reason: string;
  published_skill_id?: string | null;
  published_version_id?: string | null;
  reviewed_by?: string | null;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface SkillCandidateSource {
  id: string;
  tenant_id: string;
  candidate_id: string;
  source_type: "run" | "team_run" | "delivery" | "experience_session";
  source_id: string;
  project_id?: string | null;
  evidence_ref: string;
  contribution: string;
  created_at: string;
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

/** 设备注册接口返回的本地设备；`online` 为 null 表示网关不可达，无法判断。 */
export interface DeviceItem {
  id: string;
  name: string;
  platform: string;
  status: "active" | "revoked" | string;
  workspace: string;
  capabilities: string[];
  online: boolean | null;
  last_seen_at: string | null;
  created_at: string | null;
}

export interface DeviceListResponse {
  devices: DeviceItem[];
  gateway: "ok" | "unreachable";
}

/** 注册响应额外带一次派生令牌；令牌不落库，只能在这里或重新配对时拿到。 */
export interface DeviceRegistered extends DeviceItem {
  token: string;
}

export interface DeviceTokenResult {
  device_id: string;
  token: string;
}

export type DeviceRequestStatus = "pending" | "ok" | "failed" | "timeout" | "offline";

/** 一次下发审计：网关写行，管理端只读（参数、结果大小、错误与耗时）。 */
export interface DeviceRequestItem {
  id: string;
  tool_name: string;
  status: DeviceRequestStatus | string;
  arguments: Record<string, unknown>;
  result_bytes: number;
  error: string | null;
  run_id: string | null;
  created_at: string;
  completed_at: string | null;
  duration_ms: number | null;
}

export interface DeviceRequestListResponse {
  device_id: string;
  requests: DeviceRequestItem[];
}

/** 手机控制台看到的设备：只含 active 设备与已授权能力。 */
export interface PhoneDevice {
  id: string;
  name: string;
  platform: string;
  workspace: string;
  capabilities: string[];
  online: boolean | null;
  last_seen_at: string | null;
}

export interface PhoneDeviceList {
  devices: PhoneDevice[];
  gateway: "ok" | "unreachable";
}

export interface PhoneInvokeResult {
  device_id: string;
  tool: string;
  result: unknown;
}

/** Agent 工作区：服务端为每个运行分配的可写目录，带文件数与字节配额。 */
export interface AgentWorkspace {
  id: string;
  tenant_id: string;
  agent_id: string | null;
  owner_user_id: string;
  name: string;
  status: string;
  file_count: number;
  byte_count: number;
  quota_files: number;
  quota_bytes: number;
  run_id: string | null;
  expires_at: string;
  last_activity_at: string;
  created_at: string;
}

/** 目录项：``type`` 为 ``dir`` 时不能读取内容。 */
export interface WorkspaceEntry {
  path: string;
  type: "dir" | "file" | string;
  bytes: number;
  modified_at: string;
}

export interface WorkspaceListing {
  path: string;
  entries: WorkspaceEntry[];
  files: number;
  bytes: number;
  quota_files: number;
  quota_bytes: number;
}

export interface WorkspaceFileContent {
  path: string;
  encoding: string;
  content: string;
  truncated: boolean;
  bytes: number;
}

export interface WorkspaceWriteResult {
  path: string;
  bytes: number;
  files: number;
  workspace_bytes: number;
}

/** 交付产物：一次发布是一行，新版本通过 ``parent_id`` 串成历史。 */
export interface Artifact {
  id: string;
  artifact_key: string;
  name: string;
  filename: string;
  media_type: string;
  size_bytes: number;
  sha256: string;
  version: number;
  parent_id: string | null;
  status: string;
  workspace_id: string | null;
  agent_id: string | null;
  run_id: string | null;
  created_by: string;
  created_at: string;
  metadata: Record<string, unknown>;
}

export interface ArtifactEvent {
  event: string;
  actor_user_id: string | null;
  detail: Record<string, unknown>;
  created_at: string;
}

export interface ArtifactVersion {
  id: string;
  version: number;
  filename: string;
  size_bytes: number;
  sha256: string;
  media_type?: string;
  created_at: string;
}

export interface ArtifactDetail extends Artifact {
  events: ArtifactEvent[];
  versions: ArtifactVersion[];
}

export interface ArtifactDownload {
  artifact_id: string;
  version: number;
  filename: string;
  media_type: string;
  sha256: string;
  download_url: string;
}

/** 协作运行列表项（``GET /api/collaborations``）。 */
export interface CollaborationRunSummary {
  id: string;
  objective: string;
  status: string;
  revision: number;
  max_revisions: number;
  version: number;
  created_at: string;
  updated_at: string;
}

/** 任务定义（``TaskSpec.to_dict()``）。 */
export interface CollaborationTaskSpec {
  task_id: string;
  title: string;
  requires: string[];
  depends_on: string[];
  budget_tokens: number;
}

export interface CollaborationTask {
  spec: CollaborationTaskSpec;
  status: string;
  assignee: string | null;
  attempts: number;
  result: unknown;
  error: string | null;
}

/** 协作消息：任务回执、评审结论与取消原因。 */
export interface CollaborationMessage {
  type: string;
  task_id?: string;
  agent_id?: string | null;
  verdict?: string;
  reviewer?: string;
  feedback?: string;
  revision?: number;
  reason?: string;
}

/** 协作运行详情（``GET /api/collaborations/{id}`` 与所有变更接口的响应）。 */
export interface CollaborationRun {
  run_id: string;
  tenant_id: string;
  objective: string;
  status: string;
  revision: number;
  max_revisions: number;
  tasks: Record<string, CollaborationTask>;
  messages: CollaborationMessage[];
  shared: Record<string, string>;
  version: number;
  ready_tasks: string[];
  terminal: boolean;
  assignments?: Record<string, string>;
}

/** 飞书群与知识库的绑定（``GET /api/feishu/chat-bindings``）。 */
export interface FeishuChatBinding {
  id: string;
  chat_id: string;
  knowledge_base_id: string;
  knowledge_base_name: string;
  enabled: boolean;
  created_at: string;
}

/** 飞书身份映射（``GET /api/feishu/user-mappings``）。 */
export interface FeishuUserMapping {
  id: string;
  open_id: string;
  user_id: string;
  email: string;
  display_name: string;
  default_knowledge_base_id: string | null;
  enabled: boolean;
  created_at: string;
}

/** 企业规范 / 历史经验（``GET /api/context/conventions``）。 */
export interface ContextConvention {
  id: string;
  kind: "convention" | "experience";
  scope: "tenant" | "department" | "agent";
  department_id: string | null;
  agent_id: string | null;
  title: string;
  content: string;
  priority: number;
  status: string;
  created_by: string | null;
  created_at?: string;
  updated_at?: string;
}

/** 上下文快照里的一条来源。 */
export interface ContextBundleItem {
  section: string;
  source: string;
  label: string;
  text: string;
}

export interface ContextBundleSection {
  count: number;
  dropped: number;
  chars: number;
}

/** 任务开始时的上下文快照（``GET /api/context/bundle``）。 */
export interface ContextBundle {
  generated_at: string;
  empty: boolean;
  items: ContextBundleItem[];
  sections: Record<string, ContextBundleSection>;
  prompt: string;
}

/* --- 产品信息架构：项目、任务、运行、Trace、成本、评估（第二轮） --- */

export interface Project {
  id: string;
  name: string;
  slug: string;
  description: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface ProjectMember {
  id: string;
  user_id: string;
  role: "owner" | "member" | "viewer";
  created_at: string;
  email: string;
  display_name: string | null;
}

export interface TaskItem {
  id: string;
  project_id: string;
  parent_task_id: string | null;
  title: string;
  description: string;
  status: string;
  priority: string;
  assigned_user_id: string | null;
  due_at: string | null;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface TaskDetail extends TaskItem {
  dependencies: { id: string; depends_on_task_id: string; dependency_type: string }[];
  assignments: { id: string; agent_id: string; agent_version_id: string | null; assignment_type: string }[];
  runs: string[];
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

export interface ExecutionRun {
  id: string;
  kind: string;
  status: string;
  permission_mode: string;
  project_id: string | null;
  parent_run_id: string | null;
  trace_id: string | null;
  created_by: string;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  next_sequence: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_cost_usd: number;
  question?: string | null;
  answer?: string | null;
  error?: string | null;
  agent_id?: string | null;
  knowledge_base_id?: string | null;
  conversation_id?: string | null;
  updated_at?: string | null;
}

export interface RunEventEnvelope {
  event_id: string;
  event_type: string;
  tenant_id: string;
  source: string;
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

export interface RunTrace {
  id: string;
  execution_id: string;
  trace_id: string;
  root_span_id: string | null;
  status: string;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
}

export interface RunSpan {
  id: string;
  trace_id: string;
  span_id: string;
  parent_span_id: string | null;
  run_id: string;
  span_type: string;
  name: string;
  status: string;
  attributes: Record<string, unknown> | string | null;
  started_at: string | null;
  ended_at: string | null;
  created_at: string;
}

export interface CostEntry {
  id: string;
  execution_id: string;
  agent_run_id: string | null;
  usage_record_id: string | null;
  price_id: string | null;
  cost_type: string;
  quantity: number;
  unit_price: number;
  amount: number;
  currency: string;
  calculation_status: string;
  created_at: string;
}

export interface CostSummary {
  key: string;
  amount: number;
  entries: number;
}

export interface Budget {
  id: string;
  project_id: string | null;
  budget_type: string;
  limit_amount: number;
  currency: string;
  period: string;
  warning_threshold: number;
  status: string;
  /** warn 只告警；pause 超额拒绝模型调用；approval 要求管理员先调额。 */
  policy: "warn" | "pause" | "approval";
  /** 服务端按当前周期从账本计算，不落库。 */
  spent: number;
  ratio: number;
  state: "ok" | "warning" | "exceeded" | "inactive";
  created_at: string;
  updated_at: string;
}

export interface CostIntegrity {
  days: number;
  state: "empty" | "partial" | "complete";
  complete: boolean;
  usage_calls: number;
  usage_priced: number;
  usage_unpriced: number;
  pricing_errors: number;
  usage_unmetered: number;
  cost_entries: number;
  amount_total: number;
  amount_estimated: number;
  amount_actual: number;
  missing_prices: { provider: string; model: string; calls: number }[];
}

export interface ModelPrice {
  id: string;
  provider: string;
  model: string;
  price_version: number;
  currency: string;
  input_price_per_million: number;
  output_price_per_million: number;
  cached_input_price_per_million: number;
  cache_write_price_per_million: number;
  effective_from: string | null;
  effective_to: string | null;
  created_at: string;
}

export interface EvaluationReport {
  metrics: Record<string, number>;
  sample_count: number;
  failures: string[];
  passed: boolean;
}

export interface HarnessInfo {
  id: string;
  name: string;
  kind: string;
  version: string;
  description: string;
  default_model_profile_id: string | null;
  default_model_profile_name: string | null;
  enabled: boolean;
  config_schema: Record<string, unknown>;
  config: Record<string, unknown>;
  capabilities: string[];
  created_at: string;
  updated_at: string;
}
