/**
 * Agent Command Center 的前端契约。
 *
 * 字段与后端 `GET /api/runs/{id}/tree`、`GET /api/runs/{id}/children` 逐字对应：
 * 后端返回的是扁平列表（每项带 parent_run_id），树由前端按父子关系推导。
 * 这样画布可以自己决定布局，而不用让服务端猜前端想要什么形状。
 */

export type AgentRunState =
  | "queued"
  | "running"
  | "in_progress"
  | "completed"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "canceled"
  | "waiting_approval"
  | "waiting_input"
  | "paused"
  | "blocked"
  | "partial"
  | "partially_succeeded";

export interface AgentNode {
  run_id: string;
  parent_run_id: string | null;
  root_run_id: string | null;
  delegation_step_id: string | null;
  child_sequence: number;
  delegation_depth: number;
  agent_id: string | null;
  agent_name: string | null;
  status: string;
  sandbox_profile: string | null;
  question: string | null;
  answer: string | null;
  error: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface AgentTree {
  root_run_id: string;
  runs: AgentNode[];
  count: number;
}

/** 一条时间线条目。后端 run_events 的 payload 透传，这里只保留展示要用的字段。 */
export interface TimelineEntry {
  sequence: number;
  type: string;
  run_id: string;
  step_id?: string;
  tool?: string;
  agent_name?: string | null;
  status?: string;
  detail?: string;
  duration_ms?: number;
  child_run_id?: string;
  timestamp: string;
  raw: Record<string, unknown>;
}

export interface CanvasNodeLayout {
  node: AgentNode;
  /** 画布坐标：按拓扑层分列，同层按顺序分行。 */
  x: number;
  y: number;
  children: string[];
}

/**
 * 单个运行的真实指标。
 *
 * Token 来自 `execution.usage.reported` 事件，成本来自 cost_entries（按
 * execution_id 归集），权限与模型来自运行详情，文件访问来自 file_scope_audit。
 * 任何一项取不到都保留 null，由 UI 显示「未提供」，不能用 0 冒充真实值。
 */
export interface RunMetrics {
  detail: RunDetail | null;
  tokens: number | null;
  costUsd: number | null;
  eventCount: number | null;
  filesAudit: FilesScopeAuditEntry[];
  /** 该运行已保存的上下文快照；最新一项带真实 items，取不到为 null。 */
  contextSnapshots: RunContextSnapshot[] | null;
  error: string | null;
}

export interface RunContextSnapshotItem {
  item_id: string;
  kind: string;
  label?: string | null;
  status: string;
  reason_code?: string | null;
  estimated_tokens?: number;
  chars?: number;
  [key: string]: unknown;
}

/** `/agent/runs/{id}/context-snapshots` 的只读元数据；本轮只使用最新一项的 items。 */
export interface RunContextSnapshot {
  snapshot_id: string;
  phase: string;
  attempt: number;
  model?: string | null;
  status: string;
  coverage?: string | null;
  estimate_method?: string | null;
  estimated_input_tokens?: number;
  budget_tokens?: number;
  context_window?: number;
  max_output_tokens?: number;
  truncated?: boolean;
  included_count?: number;
  omitted_count?: number;
  created_at: string;
  items?: RunContextSnapshotItem[];
  content_retained?: boolean;
}

/** `/agent/runs/{id}` 的只读视图；这里只声明指挥中心要用的字段。 */
export interface RunDetail {
  id: string;
  question?: string | null;
  status: string;
  answer?: string | null;
  error?: string | null;
  agent_id?: string | null;
  /** 运行落库时绑定的知识库与对话；旧运行或未配置时可为空。 */
  knowledge_base_id?: string | null;
  conversation_id?: string | null;
  /** 运行时实际采用的 Agent 版本快照；旧记录可能没有记录。 */
  agent_version_id?: string | null;
  permission_mode?: string | null;
  /**
   * 本次运行按工具名称限制的白名单；接口通常按 JSON 字符串返回，空数组
   * 表示不按名称限制（仍受风险上限、审批与沙箱策略约束）。
   */
  allowed_tools?: string | string[] | null;
  model?: string | null;
  model_profile_name?: string | null;
  model_provider_name?: string | null;
  harness_id?: string | null;
  /** 运行落库时的定义快照，包含实际选用的 run_model（可能以 JSON 字符串返回）。 */
  definition_snapshot?: string | Record<string, unknown> | null;
  created_at?: string | null;
  updated_at?: string | null;
  approval_count?: number;
  resume_count?: number;
  /** 续跑/接管的租约代次与当前持有者；完成后所有者与到期时间可能被清空。 */
  lease_generation?: number | null;
  resume_owner?: string | null;
  resume_lease_expires_at?: string | null;
  /** 运行收尾时按步骤验证结果汇总的 passed / failed / mixed / not_run。 */
  verification_summary?: string | null;
  /** 运行记录里保存的风险上限；可能还被 sandbox/read-only 进一步收紧。 */
  max_risk_level?: string | null;
  sandbox_profile?: string | null;
  /** 运行落库时的能力快照（技能 / 工具），JSON 字符串；缺失表示旧运行没有记录。 */
  capability_snapshot_json?: string | null;
  /** 运行记录保存的受控文件访问范围；接口按 JSON 字符串返回。 */
  files_scope?: string | RunFilesScope | null;
  /** 运行绑定到的 worktree / 设备；Team Run 或审计没有记录时仍可从这里显示。 */
  worktree_id?: string | null;
  device_id?: string | null;
  /** 运行步骤；`/agent/runs/{id}` 额外返回的只读列表。 */
  steps?: RunStep[];
}

export interface RunFilesScope {
  version?: number;
  allowed_paths?: string[];
  denied_paths?: string[];
  read_permissions?: boolean;
  write_permissions?: boolean;
  delete_permissions?: boolean;
}

/** agent_run_steps 的一步；工具名、状态与变更文件都用于「执行」页签。 */
export interface RunStep {
  step_index: number;
  step_id: string;
  tool_name: string | null;
  status: string | null;
  error: string | null;
  purpose?: string | null;
  verification_status?: string | null;
  changed_files?: string[] | null;
  created_at?: string | null;
  completed_at?: string | null;
}

/** 运行级能力快照：技能版本钉定与工具可用性。 */
export interface RunCapabilitySnapshot {
  generated_at?: string | null;
  mode?: string | null;
  harness?: string | null;
  skills: Array<{
    id?: string | null;
    name?: string | null;
    version?: string | null;
    pinned?: boolean;
  }>;
  tools: Array<{
    id?: string | null;
    name?: string | null;
    status?: string | null;
    reasons?: string[];
  }>;
  summary?: unknown;
}

/** file_scope_audit 的一条真实文件访问决策。 */
export interface FilesScopeAuditEntry {
  agent_run_id: string | null;
  task_id: string | null;
  worktree_id: string | null;
  device_id: string | null;
  operation: string;
  normalized_path: string;
  decision: string;
  rejection_reason: string | null;
  created_at: string;
}

export type TimelineScope = "all" | "selected";
