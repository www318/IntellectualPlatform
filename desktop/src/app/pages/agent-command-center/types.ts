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

export type ConnectionState = "idle" | "live" | "reconnecting" | "polling";

export interface CanvasNodeLayout {
  node: AgentNode;
  /** 画布坐标：按拓扑层分列，同层按顺序分行。 */
  x: number;
  y: number;
  children: string[];
}
