import type { LayoutDocument } from "./workspace/layout/schema";

export interface AuthResult {
  access_token: string;
  refresh_token?: string;
  token_type?: string;
  expires_in?: number;
  tenant_slug?: string;
  user?: { id: string; tenant_id: string; email: string; name?: string };
}

export interface User {
  id: string;
  tenant_id: string;
  email: string;
  display_name: string;
  bio?: string | null;
  avatar_url?: string | null;
  profile_updated_at?: string;
  roles?: string[];
}

/** 桌面端签发的手机扫码登录配对码。 */
export interface PairingCodeGrant {
  code: string;
  expires_at: string;
  expires_in: number;
}

export interface KnowledgeBase {
  id: string;
  name: string;
  description: string | null;
  document_count: number;
  created_at: string;
}

export interface AgentDirectoryEntry {
  id: string;
  name: string;
  description: string;
  status: string;
  max_steps: number;
  is_builtin: boolean;
  tool_count: number;
  skill_count: number;
  schedule_count: number;
  run_count: number;
  last_run_status: string | null;
  last_run_at: string | null;
  tools: string[];
}

export interface AgentTool {
  tool_id: string;
  name: string;
  version: number;
  description: string;
  input_schema: Record<string, unknown>;
  risk_level: string | null;
  transport: string;
  remote_name: string | null;
  endpoint_url: string | null;
  enabled: boolean;
  requires_approval: boolean;
}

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
  permission_mode?: PermissionMode;
  model_profile_name?: string | null;
  model?: string | null;
  model_provider_name?: string | null;
}

export type PermissionMode = "default" | "auto" | "read_only";

export type RunEventConnection =
  | "idle"
  | "connecting"
  | "live"
  | "reconnecting"
  | "polling"
  | "closed"
  | "failed";

export interface AgentRunStep {
  step_index: number;
  step_id?: string | null;
  tool_name: string;
  status: string;
  arguments: Record<string, unknown>;
  result: unknown;
  error: string | null;
  created_at: string;
  completed_at: string | null;
  purpose?: "edit" | "verification" | null;
  verification_status?: "passed" | "failed" | "not_run" | null;
  changed_files?: Array<{
    path: string;
    backup_id: string;
    undo_basis: "backup" | "git" | "none";
    diff_ref: string;
  }> | null;
}

export interface AgentRunDetail {
  id: string;
  question: string;
  status: string;
  answer?: string | null;
  error?: string | null;
  agent_id?: string | null;
  agent_version_id?: string | null;
  knowledge_base_id?: string | null;
  project_id?: string | null;
  task_id?: string | null;
  conversation_id?: string | null;
  /** 持久化的委派血缘与子运行序号；旧运行可能没有记录。 */
  root_run_id?: string | null;
  parent_run_id?: string | null;
  delegation_depth?: number | null;
  child_sequence?: number | null;
  delegation_step_id?: string | null;
  /** 续跑/接管的租约代次与当前持有者；完成后所有者与到期时间可能被清空。 */
  lease_generation?: number | null;
  resume_owner?: string | null;
  resume_lease_expires_at?: string | null;
  /** Persisted tool-name allowlist; empty means no name restriction, not unrestricted execution. */
  allowed_tools?: string | string[] | null;
  permission_mode?: PermissionMode;
  model_profile_name?: string | null;
  model?: string | null;
  model_provider_name?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  /** Persisted definition snapshot (including the actual name and run_model chosen for this run). */
  definition_snapshot?: string | Record<string, unknown> | null;
  steps: AgentRunStep[];
  pending_approval_id?: string | null;
  approval_count?: number;
  resume_count?: number;
  verification_summary?: string | null;
  /** 运行启动时保存的能力快照（工具可用性与选中的技能），JSON 字符串。 */
  capability_snapshot_json?: string | null;
  /** 运行落库时记录的风险上限与沙箱档位；实际生效上限还可能被只读/restricted 收紧。 */
  max_risk_level?: string | null;
  sandbox_profile?: string | null;
  /** 运行绑定的 worktree / 设备；旧运行可能没有记录。 */
  worktree_id?: string | null;
  device_id?: string | null;
  /** 运行记录保存的受控文件访问范围；接口通常按 JSON 字符串返回。 */
  files_scope?:
    | string
    | {
        version?: number;
        allowed_paths?: string[];
        denied_paths?: string[];
        read_permissions?: boolean;
        write_permissions?: boolean;
        delete_permissions?: boolean;
      }
    | null;
}

/** 一轮运行中被 Agent 写过的本地文件与人工审阅结论。 */
export interface ChangeSetFile {
  id: string;
  path: string;
  created: boolean;
  bytes: number;
  backup: string;
  /** 撤销依据：有备份、可回退到 Git，或没有恢复依据。 */
  undo_basis?: "backup" | "git" | "none";
  decision: "pending" | "accepted" | "rejected";
  note: string;
  decided_at: string | null;
}

export interface ChangeSet {
  id?: string;
  run_id: string;
  status: "none" | "pending" | "accepted" | "rejected" | "partial";
  created_at?: string;
  decided_at?: string | null;
  files: ChangeSetFile[];
}

/** 工具执行账本中的一条记录（``GET /api/agent/runs/{id}/tool-executions``）。 */
export interface AgentToolExecution {
  id: string;
  tool_call_id: string;
  tool_name: string;
  status: string;
  arguments: Record<string, string>;
  arguments_sha256: string;
  idempotency_key: string;
  attempt_count: number;
  error: string;
  result_summary: string;
  reconciliation: {
    outcome: "succeeded" | "no_side_effect";
    note: string;
    by: string;
    at: string;
  } | null;
  created_at: string;
  updated_at: string;
}

export interface AgentToolLedger {
  run_id: string;
  executions: AgentToolExecution[];
  uncertain_count: number;
}

export interface KnowledgeDocument {
  id: string;
  filename: string;
  media_type: string | null;
  byte_size: number;
  version: number;
  status: string;
  checksum: string;
  chunk_count: number | null;
  index_error: string | null;
  created_at: string;
}

export interface AgentMemoryRecord {
  id: string;
  agent_id: string | null;
  kind: string;
  content: string;
  confidence: number;
  source: string;
  status: string;
  expires_at: string | null;
  created_at: string;
}

/** ``POST /api/knowledge-bases/{id}/query`` 的混合检索返回。 */
export interface KnowledgeQueryResult {
  question: string;
  answer: string;
  citations: Citation[];
  mode: string;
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

/** 桌面端工作区对话里展示的单条消息。 */
export type ChatProcessKind = "tool" | "retrieval" | "mcp" | "agent" | "workspace" | "web" | "plan";
/**
 * `retrying` 是"可安全重放、正在退避"，`uncertain` 是"可能已生效但无法确认"。
 * 两者必须分开：前者等一会儿会自己变，后者需要人重新观察或对账。
 */
export type ChatProcessStatus =
  | "pending"
  | "running"
  | "retrying"
  | "uncertain"
  | "completed"
  | "failed"
  | "skipped"
  | "waiting";

/** One observable step of an Agent run (plan entry, tool call, retrieval...). */
export interface ChatProcessStep {
  id: string;
  tool: string;
  label: string;
  kind: ChatProcessKind;
  status: ChatProcessStatus;
  durationMs?: number;
  detail?: string;
  /** 工具返回的已脱敏摘要；只有运行事件真的带上时才展示。 */
  summary?: string;
  /** 运行事件记录的重试次数；1 次或缺失时不展示。 */
  attempts?: number;
  /** 停在等待态时区分"等审批"与"等用户回答"，文案不同。 */
  waitingFor?: "approval" | "input";
  /** 补丁步骤的内联差异；默认折叠，点开查看。 */
  diff?: {
    path: string;
    hunks: Array<{ start_line?: number; before?: string; after?: string }>;
    undo_basis?: "backup" | "git" | "none";
  };
  /** 验证命令的结果；没有验证步骤时为空。 */
  verification?: {
    command: string;
    status: "passed" | "failed" | "not_run" | string;
    output?: string;
  };
}

/** Token usage reported by the model gateway during a run. */
export interface ChatUsage {
  model?: string;
  promptTokens?: number;
  completionTokens?: number;
}

export interface ChatAttachment {
  path: string;
  content: string;
  truncated: boolean;
  /** 展示用文件名；旧数据没有时从 path 推断。 */
  name?: string;
  kind?: "text" | "image";
  mediaType?: string;
  /** 图片的 data URL 预览。 */
  preview?: string | null;
  bytes?: number;
  /** 内容来自图片 OCR 而不是原文件文本。 */
  ocr?: boolean;
}

/** 对话框里待发送的附件：导入时已复制进工作区并完成 OCR/文本提取。 */
export interface ChatAttachmentDraft {
  id: string;
  name: string;
  path: string;
  size: number;
  kind: "text" | "image";
  mediaType: string;
  text: string;
  truncated: boolean;
  preview: string | null;
  ocrError: string | null;
}

export interface ChatMessageView {
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  runId?: string;
  error?: boolean;
  cancelled?: boolean;
  /** 该消息是 Agent 的追问，等待用户回答。 */
  questionId?: string;
  questionOptions?: string[];
  pendingAnswer?: boolean;
  answered?: boolean;
  /** 回答仍在流式执行：显示过程与思考态，隐藏复制等收尾操作。 */
  streaming?: boolean;
  /** 运行停在工具审批上：不是完成，批准后才会继续。 */
  waitingApproval?: boolean;
  /** 待处理的审批单；对话框里就地展示，不必跳去审批页。 */
  approvalId?: string;
  approval?: ToolApproval;
  /** 审批详情读取失败（过期、已处理或权限不足）时的提示。 */
  approvalError?: string;
  /** 模型返回的思考过程（仅本次连接可见，不落库）。 */
  reasoning?: string;
  process?: ChatProcessStep[];
  usage?: ChatUsage;
  agentLabel?: string;
  modelLabel?: string;
  createdAt?: number;
  durationMs?: number;
  prompt?: string;
  attachments?: ChatAttachment[];
  /** 从服务端会话记录恢复的消息：不再提示“未调用工具”，也不提供重试。 */
  fromHistory?: boolean;
  /** 本轮 Agent 改动的文件与审阅结论；对话框里可直接全部保留/撤销。 */
  changes?: ChangeSet | null;
}

/** ``POST /api/knowledge-bases/{id}/agent/stream`` 的 SSE 事件。 */
export interface AgentStreamEvent {
  type: string;
  run_id?: string;
  conversation_id?: string;
  status?: string;
  agent_id?: string;
  step_id?: string;
  tool?: string;
  agent_name?: string;
  steps?: { step_id: string; tool: string; agent_name?: string; description?: string }[];
  iteration?: number;
  decision?: string;
  result_summary?: string;
  /** 规划来源诊断（``type=planner``）。 */
  mode?: string;
  reason?: string;
  fallback?: boolean;
  degraded?: boolean;
  candidates?: string[];
  planned_steps?: string[];
  attributes?: { iteration?: number; replan?: boolean; decision?: string; result_summary?: string; [key: string]: unknown };
  duration_ms?: number;
  attempts?: number;
  /** 恢复事件（``type=step_recovery``）的字段。 */
  attempt?: number;
  next_attempt?: number | null;
  max_attempts?: number;
  delay_ms?: number;
  requires_observation?: boolean;
  error?: string;
  detail?: string;
  question?: string;
  question_id?: string;
  options?: string[];
  answer?: string;
  /** 流式增量文本（``type=delta``）。 */
  text?: string;
  citations?: Citation[];
  approval_id?: string | null;
  summary?: string;
  model?: string;
  prompt_tokens?: number;
  completion_tokens?: number;
}

/** ``POST /api/knowledge-bases/{id}/agent`` 的同步返回。 */
export interface AgentRunResult {
  run_id: string;
  conversation_id: string;
  answer: string;
  citations: Citation[];
  summary?: string;
  status?: string;
  approval_id?: string | null;
  question_id?: string | null;
  /** 暂停追问的正文；仅在 waiting_input 状态下非空。 */
  question?: string | null;
  question_options?: string[];
}

export interface ConversationSummary {
  id: string;
  title: string;
  knowledge_base_id: string | null;
  knowledge_base_name: string | null;
  last_message: string | null;
  last_role: "user" | "assistant" | null;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationMessage {
  id?: string;
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  run_id?: string | null;
  created_at?: string;
}

/* ---------------- 租户管理：MCP / 工具 / 绑定 ---------------- */

export interface AgentSummary {
  id: string;
  name: string;
  description: string;
  status: string;
  max_steps: number;
  created_at: string;
}

export interface ToolDefinition {
  tool_id: string;
  name: string;
  version: string | number;
  description: string;
  input_schema?: Record<string, unknown>;
  risk_level: string;
  transport: string;
  remote_name?: string | null;
  endpoint_url?: string | null;
  enabled: boolean;
  binding_count: number;
}

export interface AgentToolBinding {
  tool_id: string;
  name: string;
  version: string | number;
  description: string;
  input_schema?: Record<string, unknown>;
  risk_level: string;
  transport: string;
  remote_name?: string | null;
  endpoint_url?: string | null;
  enabled: boolean;
  requires_approval: boolean;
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

export interface McpProbeResult {
  endpoint_id?: string;
  healthy: boolean;
  status: string;
  last_checked_at?: string;
  last_error?: string;
  consecutive_failures?: number;
  circuit_open_until?: string | null;
  protocol_version?: string;
  discovered_tools?: string[];
}

export interface McpSyncResult {
  protocol_version?: string;
  tools: string[];
  created: number;
  versioned: number;
  disabled: number;
}

/* ---------------- 技能 ---------------- */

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

export interface SkillListResponse {
  scope: string;
  master_enabled: boolean;
  skills: SkillDefinition[];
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

export interface SkillSaveInput {
  name: string;
  description: string;
  content: string;
  enabled: boolean;
  scope: SkillScope;
  status: SkillStatus;
  change_note: string;
  agent_id?: string | null;
  department_id?: string | null;
}

export interface Department {
  id: string;
  name: string;
  organization_id: string;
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

export interface SkillExport {
  exported_at: string;
  skills: Record<string, unknown>[];
}

/* ---------------- 工作流 ---------------- */

export interface WorkflowSummary {
  id: string;
  name: string;
  description?: string | null;
  active_version: number;
  created_at: string;
  updated_at: string;
  run_count: number;
}

export interface WorkflowRunSummary {
  id: string;
  version?: number;
  status: string;
  started_by?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  error?: string | null;
  created_at?: string | null;
}

export interface WorkflowNodeRun {
  node_id: string;
  node_type?: string;
  status: string;
  input?: unknown;
  output?: unknown;
  error?: string | null;
  attempt_count?: number;
  started_at?: string | null;
  completed_at?: string | null;
}

export interface WorkflowRun {
  id: string;
  workflow_id?: string;
  status: string;
  error?: string | null;
  input?: unknown;
  result?: unknown;
  nodes: WorkflowNodeRun[];
  started_at?: string | null;
  completed_at?: string | null;
  created_at?: string | null;
}

/* ---------------- 本地设备 ---------------- */

export interface DeviceItem {
  id: string;
  name: string;
  platform: string;
  status: string;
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

export interface DeviceRegistered extends DeviceItem {
  token: string;
}

export interface DeviceTokenResult {
  device_id: string;
  token: string;
}

export interface DeviceRequestItem {
  id: string;
  tool_name: string;
  status: string;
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

/* ---------------- 审批与监控 ---------------- */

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
  transport?: string | null;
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

export interface DataSourceItem {
  id: string;
  name: string;
  kind: string;
  status: string;
  last_sync_at: string | null;
  last_error: string | null;
  resource_count: number;
}

export interface RunEventItem {
  event_id: string;
  event_type: string;
  tenant_id: string;
  source: string;
  aggregate_id: string;
  aggregate_version: number;
  occurred_at: string;
  payload: Record<string, unknown>;
}

export interface RunEventPage {
  run_id: string;
  status: string;
  events: RunEventItem[];
  next_after: number | null;
  terminal: boolean;
}

export interface ModelProvider {
  id: string;
  name: string;
  kind: string;
  base_url: string;
  auth_ref: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface ModelProfile {
  id: string;
  provider_id: string;
  provider_name: string;
  name: string;
  model: string;
  params: Record<string, unknown>;
  context_window: number;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface VerifiedHarnessCapabilities {
  adapter_support: boolean;
  protocol_compatible: boolean;
  tool_request_proxy: boolean;
  tool_result_input: boolean;
  filesystem_isolation: boolean;
  network_isolation: boolean;
  process_isolation: boolean;
  resource_limits: boolean;
  credential_isolation: boolean;
  verification_status: "verified" | "unverified" | "unsupported" | "failed";
  verification_source: string;
  verified_at: string;
  failure_reason: string;
}

export interface EffectiveHarnessCapabilities {
  message_streaming: boolean;
  usage_reporting: boolean;
  controlled_tool_execution: boolean;
  approval_wait: boolean;
  native_tool_execution: boolean;
  tool_proxy_disabled_reason: string;
}

export interface Harness {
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
  declared_capabilities?: Record<string, unknown>;
  verified_capabilities?: VerifiedHarnessCapabilities;
  effective_capabilities?: EffectiveHarnessCapabilities;
  created_at: string;
  updated_at: string;
}

export interface HarnessInput {
  name: string;
  kind: string;
  version: string;
  description: string;
  default_model_profile_id: string | null;
  capabilities: string[];
  config?: Record<string, unknown>;
}

export interface ModelProviderInput {
  name: string;
  kind: string;
  base_url: string;
  auth_ref: string;
}

export interface ModelProfileInput {
  provider_id: string;
  name: string;
  model: string;
  params: Record<string, unknown>;
  context_window: number;
}

/* ---------------- 需要你 / Agent Team ---------------- */

export type InboxKind = "approval" | "question" | "failure";

export interface InboxItem {
  id: string;
  kind: InboxKind;
  title: string;
  subtitle: string;
  status: string;
  severity: "critical" | "high" | "medium" | "low";
  run_id: string | null;
  approval_id: string | null;
  requested_by?: string | null;
  created_at: string;
}

export interface InboxResponse {
  generated_at: string;
  counts: { approval: number; question: number; failure: number; total: number };
  items: InboxItem[];
}

export interface TeamSummary {
  id: string;
  name: string;
  description: string;
  supervisor_agent_id: string | null;
  max_parallel: number;
  max_tasks: number;
  created_at: string;
  run_count: number;
  members: { agent_id: string; name: string; description: string }[];
}

export interface TeamRunSummary {
  id: string;
  team_id: string;
  project_id?: string | null;
  team_name: string;
  objective: string;
  status: string;
  created_at: string;
  completed_at: string | null;
  task_count: number;
}

export interface TeamTask {
  id: string;
  task_key: string;
  title: string;
  instruction: string;
  agent_id: string | null;
  agent_name: string | null;
  status: string;
  column: "pending" | "running" | "succeeded" | "failed";
  depends_on: string[];
  child_run_id: string | null;
  result_summary: string | null;
  error: string | null;
  started_at: string | null;
  completed_at: string | null;
  worktree: { id: string; branch: string; status: string; device_id: string } | null;
}

export interface TeamBoard {
  run: {
    id: string;
    team_id: string;
    project_id?: string | null;
    team_name: string;
    supervisor_run_id: string | null;
    objective: string;
    status: string;
    error: string;
    created_at: string;
    completed_at: string | null;
    files_scope: {
      version?: number;
      allowed_paths?: string[];
      denied_paths?: string[];
      read_permissions?: boolean;
      write_permissions?: boolean;
      delete_permissions?: boolean;
    } | null;
    total_tokens: number;
    total_cost_usd: number;
  };
  columns: Record<"pending" | "running" | "succeeded" | "failed", string[]>;
  stats: { total: number; pending: number; running: number; succeeded: number; failed: number };
  tasks: TeamTask[];
}

export interface AgentConfig {
  id: string;
  name: string;
  description: string;
  max_steps: number;
  status: string;
  harness_id: string | null;
  harness_name: string | null;
  model_profile_id: string | null;
  model_profile_name: string | null;
  system_prompt: string;
  is_builtin: boolean;
  agent_version_id: string | null;
  agent_version: number;
  version_created_at: string | null;
}

/* ---------------- Web 对齐：项目 / 交付物 / 协作 ---------------- */

export interface Project {
  id: string;
  name: string;
  slug: string;
  description: string;
  status: string;
  created_by?: string | null;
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

export interface ProjectRepository {
  id: string;
  project_id: string;
  provider: "local_git";
  repository_url: string | null;
  repository_identity: string;
  default_branch: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface ProjectWorkspace {
  id: string;
  project_id: string;
  repository_id: string;
  device_id: string;
  local_path: string;
  git_root: string;
  branch: string | null;
  status: "active" | "missing" | "dirty" | "error";
  last_verified_at: string | null;
  created_at: string;
  updated_at: string;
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

export interface CollaborationTaskExecution {
  id: string;
  run_id: string;
  task_id: string;
  attempt: number;
  status: string;
  child_run_id: string | null;
  result: unknown;
  error: string;
  reconcile_version: number;
  reconciled_by: string | null;
  reconciled_at: string | null;
  reconcile_note: string;
  last_checked_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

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
  executions?: CollaborationTaskExecution[];
}

/* ---------------- Web 对齐：上下文与数据源 ---------------- */

export interface ContextEvidence {
  document_id: string;
  filename: string;
  quote: string;
  page_start?: number | null;
  page_end?: number | null;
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

export interface ContextConvention {
  id: string;
  kind: "convention" | "experience";
  scope: "tenant" | "department" | "agent";
  title: string;
  content: string;
  priority: number;
  status: string;
  department_id?: string | null;
  agent_id?: string | null;
  created_at: string;
  updated_at: string;
}

export interface DataSource {
  id: string;
  name: string;
  kind: string;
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

export interface DailyIntelligence {
  date: string;
  agents: { total: number; by_status: Record<string, number> };
  workflows: { total: number; by_status: Record<string, number> };
  tokens: { prompt: number; completion: number; cost_usd: number };
  knowledge: { new_documents: number };
  top_agents: { name: string; runs: number }[];
  decisions: { action: string; resource_type: string; resource_id: string; created_at: string }[];
}

/* ---------------- Web 对齐：Agent 工作区与自动化 ---------------- */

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

/* ---------- 变更审阅 ---------- */

export interface CodeReviewFileInput {
  path: string;
  status: string;
  additions: number;
  deletions: number;
  diff: string;
}

export interface CodeReviewGroup {
  id: string;
  title: string;
  summary: string;
  files: string[];
  additions: number;
  deletions: number;
}

export interface CodeReviewResult {
  id: string;
  created_at: string;
  model: string;
  latency_ms: number;
  totals: { files: number; additions: number; deletions: number };
  groups: CodeReviewGroup[];
  ungrouped: string[];
}

/** AI Change Digest：服务端持久化的变更快照。 */
export interface ChangeDigestRecord {
  id: string;
  branch: string;
  signature: string;
  stats: Record<string, number>;
  fileCount: number;
  batchCount: number;
  status: string;
  createdAt: string;
  updatedAt: string;
}

/** 审阅记录与 CodeReviewResult 同形，可直接送进结果区。 */
export interface ChangeReviewRecord extends CodeReviewResult {
  digestId: string;
  batchIndex: number;
  status: "ok" | "failed";
  error: string;
  latencyMs: number;
  promptTokens: number;
  completionTokens: number;
  estimatedCostUsd: number;
  retryOf: string | null;
  createdAt: string;
  result: CodeReviewResult | null;
}

export interface ChangeReviewCoverage {
  totalFiles: number;
  coveredFiles: number;
  missingFiles: number;
  percent: number;
  /** 所有所属批次都成功的文件数：完整审阅率。 */
  completeFiles: number;
  completePercent: number;
  totalBatches: number;
  completedBatches: number;
  batchPercent: number;
  missingBatches: number[];
  files: Array<{
    path: string;
    status: "covered" | "missing";
    complete: boolean;
    batches: number[];
    requiredBatches: number[];
    additions: number;
    deletions: number;
  }>;
  batches: Array<{ batchIndex: number; title: string; files: string[] }>;
}

export interface ChangeDigestDetail extends ChangeDigestRecord {
  digest: {
    files: CodeReviewFileInput[];
    batches: Array<{
      index: number;
      files: CodeReviewFileInput[];
      additions: number;
      deletions: number;
      diffChars: number;
      withDiff: number;
      pathOnly: number;
      partial: number;
    }>;
  };
  reviews: ChangeReviewRecord[];
  coverage: ChangeReviewCoverage;
}

export interface ChangeDigestCostEstimate {
  method: string;
  promptTokens: number;
  completionTokens: number;
  costUsd: number;
  currency: string;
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
}

/* ---------------- Web 对齐：成本与评估 ---------------- */

export interface CostEntry {
  id: string;
  /** 成本账本允许没有关联运行（例如 code_review 用量），API 会返回 null。 */
  execution_id: string | null;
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

/** 成本账本的完整性：每条调用是否被定价、计量，金额是否只是估算。 */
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

/* ---------------- Web 对齐：集成与治理 ---------------- */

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

export interface FeishuChatBinding {
  id: string;
  chat_id: string;
  knowledge_base_id: string;
  knowledge_base_name: string;
  enabled: boolean;
  created_at: string;
}

export interface FeishuUserMapping {
  id: string;
  open_id: string;
  user_id: string;
  user_email?: string | null;
  default_knowledge_base_id?: string | null;
  created_at: string;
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

export interface TemplateItem {
  id: string;
  name: string;
  kind: string;
  description: string;
  definition: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface PluginItem {
  id: string;
  key: string;
  name: string;
  kind: string;
  version: string;
  description: string;
  enabled: boolean;
  config: Record<string, unknown>;
  /** 生命周期状态（PLG-05 状态机；列表/详情都返回）。 */
  state?: string;
  /** 运行时形态：none | process | container（PLG-06）。 */
  runtime_kind?: string;
  /** L1 声明式权限（`<resource>:<action>`）。 */
  permissions?: string[];
  /** L1 声明式 hook 声明。 */
  hooks?: PluginHookInfo[];
  created_at: string;
  updated_at: string;
}

export interface PluginCapabilityInfo {
  type?: string;
  id?: string;
  description?: string;
  inputSchema?: Record<string, unknown>;
  side_effects?: boolean;
}

export interface PluginHookInfo {
  event?: string;
  effect?: string;
  tool?: string;
  action?: string;
  message?: string;
}

/** 插件包清单（ipx-plugin.json / plugin_versions.manifest_json）。 */
export interface PluginManifestInfo {
  key?: string;
  name?: string;
  version?: string;
  type?: string;
  runtime?: string;
  entrypoint?: string[];
  description?: string;
  capabilities?: PluginCapabilityInfo[];
  permissions?: string[];
  hooks?: PluginHookInfo[];
  config_schema?: Record<string, unknown>;
  network?: string;
  sandbox?: Record<string, unknown>;
}

export interface PluginVersionItem {
  id: string;
  plugin_id: string;
  version: string;
  manifest: PluginManifestInfo;
  digest: string;
  source: string;
  artifact_ref: string;
  signature: Record<string, unknown> | null;
  status: string;
  created_at: string;
}

/** GET /api/plugins/{id}：注册表详情（含当前安装版本）。 */
export interface PluginDetail extends PluginItem {
  current_version: PluginVersionItem | null;
}

export interface PluginInstallJob {
  id: string;
  plugin_id: string;
  version_id: string | null;
  action: string;
  status: string;
  attempts: number;
  max_attempts: number;
  progress: Record<string, unknown>;
  error: string | null;
  created_at: string;
}

export interface PluginAcceptedJob {
  job_id: string;
  status: string;
  created: boolean;
}

export interface PluginRuntimeInstance {
  id: string;
  mode: string;
  state: string;
  pid: number | null;
  container_id: string | null;
  restarts: number;
  last_error: string;
  started_at: string | null;
  last_health_at: string | null;
  stopped_at: string | null;
}

export interface PluginRuntimeView {
  instance: PluginRuntimeInstance | null;
}

export interface PluginConfigView {
  config_version: number | null;
  values: Record<string, unknown>;
  schema: Record<string, unknown>;
  /** 引用了但环境缺失的 secret 名称（读取时即报，而非运行时静默为空）。 */
  missing_secrets?: string[];
}

export interface PluginConfigVersion {
  config_version: number;
  values: Record<string, unknown>;
  created_by: string | null;
  created_at: string;
  activated_at: string | null;
}

export interface PluginToolSyncResult {
  tools: string[];
  count: number;
}

/** 市场上架条目（PLG-11）。 */
export interface PluginMarketListing {
  id: string;
  plugin_id: string;
  title: string;
  summary: string;
  category: string;
  visibility: string;
  published: boolean;
  latest_version: string | null;
  latest_version_id: string | null;
  publisher: string;
  created_at: string;
  updated_at: string;
}

/** 上架提交与审核时间线（PLG-11）。 */
export interface PluginSubmission {
  id: string;
  plugin_id: string;
  version_id: string | null;
  status: string;
  note: string;
  decided_by: string | null;
  decided_at: string | null;
  created_at: string;
  updated_at: string;
}

/** 用量汇总（PLG-12）。 */
export interface PluginUsageSummary {
  plugin_id: string;
  calls: number;
  errors: number;
  p50_ms: number;
  p95_ms: number;
  cost_usd: number;
  by_tool: Array<{ tool: string; calls: number; errors: number }>;
  recent_traces: Array<{ trace_id: string; tool: string; status: string; created_at: string }>;
}

/* ---------------- 现代 Web 规范（guidance） ---------------- */

export interface GuidanceStatus {
  master_enabled: boolean;
  tenant_enabled: boolean;
  effective_release_id: string | null;
  release_commit: string | null;
  guide_count: number;
  budget_chars: number;
  search_limit: number;
  skill_present: boolean;
  skill_enabled: boolean;
  releases_count?: number;
}

export interface GuidanceRelease {
  id: string;
  source: string;
  upstream_commit: string;
  upstream_url: string;
  license: string;
  manifest_hash: string;
  guide_count: number;
  status: string;
  imported_at: string;
  notes: string;
}

export interface GuidanceSettings {
  enabled: boolean;
  pinned_release_id: string | null;
  search_limit: number;
  budget_chars: number;
}

export interface GuidanceSearchMatch {
  slug: string;
  title: string;
  summary: string;
  score: number;
  title_hits: number;
  matched_terms: string[];
  tags: string[];
  technologies: string[];
  content_hash: string;
  source_url: string;
  snippet: string;
}

export interface GuidanceSearchResponse {
  release_id: string | null;
  release_commit?: string | null;
  queried_terms: string[];
  matches: GuidanceSearchMatch[];
  excluded: number;
  elapsed_ms: number;
  reason: string;
}

export interface GuidanceGuide {
  release_id: string;
  slug: string;
  title: string;
  summary: string;
  body: string;
  fallback: string;
  tags: string[];
  technologies: string[];
  environments: string[];
  applies_to: string[];
  baseline: Record<string, unknown>;
  source_url: string;
  content_hash: string;
  truncated: boolean;
  omitted_chars: number;
  safety_flags: string[];
}

export interface GuidanceFinding {
  rule_id: string;
  kind?: string;
  severity: string;
  guide_slug?: string;
  guide_hash?: string;
  file?: string;
  line?: number;
  excerpt?: string;
  message?: string;
  fix_hint?: string;
}

export interface GuidanceScanReport {
  release_id?: string | null;
  environment?: string;
  scanned?: { files?: number; code_blocks?: number; chars?: number };
  summary?: Record<string, number> & { truncated?: boolean };
  findings: GuidanceFinding[];
  limits?: string;
}

export interface GuidanceReleaseDiff {
  base_release_id: string;
  against_release_id: string | null;
  added: string[];
  removed: string[];
  changed: string[];
  unchanged: string[];
}

export interface GuidanceMetrics {
  window_days: number;
  runs: number;
  trigger: { total: number; triggered: number; rate: number };
  search: {
    total: number;
    hit: number;
    hit_rate: number;
    injected_p50: number;
    injected_p95: number;
    truncated: number;
    hit_count: number;
  };
  retrieve_count: number;
  verify: {
    scans: number;
    findings: number;
    top_rules: { rule_id: string; count: number }[];
  };
  errors: { count: number; rate: number };
}

/** 租户布局画廊里的一份整窗布局。 */
export interface LayoutGalleryItem {
  id: string;
  name: string;
  summary: string;
  document: LayoutDocument;
  owner_id: string | null;
  owner_name: string;
  star_count: number;
  install_count: number;
  starred: boolean;
  owned: boolean;
  created_at: string;
  updated_at: string;
}

export interface LayoutGalleryList {
  items: LayoutGalleryItem[];
  total: number;
}

export type LayoutGallerySort = "popular" | "new";
