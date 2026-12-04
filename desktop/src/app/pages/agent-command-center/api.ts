/**
 * Agent Command Center 的数据访问层。
 *
 * 只做「取数 + 归一化」，不持有状态：状态归页面的 store，取数归这里。
 * 新增字段优先在后端 `/api/runs/...` 上扩展，避免前端自造一套查询语义。
 */

import type { AgentNode, AgentTree, TimelineEntry } from "./types";

const BASE = "/runs";

interface RequestOptions {
  signal?: AbortSignal;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const response = await fetch(path, {
    headers: { Accept: "application/json" },
    signal: options.signal,
    credentials: "include",
  });
  if (!response.ok) {
    const detail = await response.text().catch(() => "");
    throw new Error(detail || `请求失败（${response.status}）`);
  }
  return (await response.json()) as T;
}

/** 整棵任务树：根运行 + 全部子运行，按拓扑层排序。 */
export function fetchRunTree(runId: string, options: RequestOptions = {}): Promise<AgentTree> {
  return request<AgentTree>(`${BASE}/${encodeURIComponent(runId)}/tree`, options);
}

/** 单个运行的直接子运行，按 child_sequence 升序。 */
export function fetchRunChildren(
  runId: string,
  options: RequestOptions = {},
): Promise<AgentNode[]> {
  return request<AgentNode[]>(`${BASE}/${encodeURIComponent(runId)}/children`, options);
}

/** 正在执行的根运行，作为指挥中心的任务入口列表。 */
export async function fetchActiveRootRuns(limit = 20): Promise<AgentNode[]> {
  const raw = await request<Record<string, unknown>[]>(`/agent/runs?limit=${limit}`);
  return (raw ?? []).map(normalizeRun).filter((run) => !run.parent_run_id);
}

function normalizeRun(raw: Record<string, unknown>): AgentNode {
  return {
    run_id: String(raw.id ?? raw.run_id ?? ""),
    parent_run_id: (raw.parent_run_id as string | null) ?? null,
    root_run_id: (raw.root_run_id as string | null) ?? null,
    delegation_step_id: (raw.delegation_step_id as string | null) ?? null,
    child_sequence: Number(raw.child_sequence ?? 0),
    delegation_depth: Number(raw.delegation_depth ?? 0),
    agent_id: (raw.agent_id as string | null) ?? null,
    agent_name: (raw.agent_name as string | null) ?? (raw.agent_id as string | null) ?? null,
    status: String(raw.status ?? "queued"),
    sandbox_profile: (raw.sandbox_profile as string | null) ?? null,
    question: (raw.question as string | null) ?? null,
    answer: (raw.answer as string | null) ?? null,
    error: (raw.error as string | null) ?? null,
    created_at: (raw.created_at as string | null) ?? null,
    updated_at: (raw.updated_at as string | null) ?? null,
  };
}

/** 从 run_events 的 envelope 里抽出时间线要展示的字段。 */
export function toTimelineEntry(envelope: Record<string, unknown>): TimelineEntry | null {
  const payload = (envelope.payload ?? {}) as Record<string, unknown>;
  const eventType = String(envelope.event_type ?? payload.type ?? "");
  if (!eventType) return null;
  return {
    sequence: Number(envelope.aggregate_version ?? payload.sequence ?? 0),
    type: eventType,
    run_id: String(payload.run_id ?? envelope.aggregate_id ?? ""),
    step_id: payload.step_id ? String(payload.step_id) : undefined,
    tool: payload.tool ? String(payload.tool) : undefined,
    agent_name: (payload.agent_name as string | null) ?? null,
    status: payload.status ? String(payload.status) : undefined,
    detail: (payload.detail ?? payload.error ?? payload.result_summary ?? "") as string,
    duration_ms: payload.duration_ms ? Number(payload.duration_ms) : undefined,
    child_run_id: payload.child_run_id ? String(payload.child_run_id) : undefined,
    timestamp: String(envelope.occurred_at ?? new Date().toISOString()),
    raw: payload,
  };
}

/**
 * 用事件流续订读取一个运行的事件。
 *
 * `after` 是上次收到的 sequence，服务端据此只回增量，断线重连不会重复渲染。
 */
export async function fetchRunEvents(
  runId: string,
  after: number,
  limit = 200,
  options: RequestOptions = {},
): Promise<{ entries: TimelineEntry[]; nextAfter: number | null }> {
  const page = await request<{ events: Record<string, unknown>[]; next_after?: number | null }>(
    `${BASE}/${encodeURIComponent(runId)}/events?format=json&after=${after}&limit=${limit}`,
    options,
  );
  const entries = (page.events ?? []).map(toTimelineEntry).filter((e): e is TimelineEntry => e !== null);
  const nextAfter = page.next_after ?? (entries.length ? entries[entries.length - 1].sequence : null);
  return { entries, nextAfter };
}
