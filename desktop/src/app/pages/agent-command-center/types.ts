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
 * agent_run_id 归集），权限与模型来自运行详情。任何一项取不到都保留 null，
 * 由 UI 显示「未提供」，不能用 0 冒充真实值。
 */
export interface RunMetrics {
  detail: RunDetail | null;
  tokens: number | null;
  costUsd: number | null;
  eventCount: number | null;
  error: string | null;
}

/** `/agent/runs/{id}` 的只读视图；这里只声明指挥中心要用的字段。 */
export interface RunDetail {
  id: string;
  question?: string | null;
  status: string;
  answer?: string | null;
  error?: string | null;
  agent_id?: string | null;
  permission_mode?: string | null;
  model?: string | null;
  model_profile_name?: string | null;
  model_provider_name?: string | null;
  harness_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  approval_count?: number;
  resume_count?: number;
}

export type TimelineScope = "all" | "selected";
