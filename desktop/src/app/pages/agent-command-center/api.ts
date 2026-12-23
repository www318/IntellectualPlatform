/**
 * Agent Command Center 的数据访问层。
 *
 * 只做「取数 + 归一化」，不持有状态：状态归页面的 store，取数归这里。
 * 新增字段优先在后端 `/api/runs/...` 上扩展，避免前端自造一套查询语义。
 */

import { client } from "../../api";
import { openRunEventStream } from "../../realtime/run-events";
import type { TeamBoard, TeamRunSummary } from "../../../types";
import type {
  AgentNode,
  AgentTree,
  FilesScopeAuditEntry,
  RunContextSnapshot,
  RunDetail,
  RunMetrics,
  TimelineEntry,
} from "./types";

const BASE = "/runs";

interface RequestOptions {
  signal?: AbortSignal;
}

/** 整棵任务树：根运行 + 全部子运行，按拓扑层排序。 */
export function fetchRunTree(runId: string, options: RequestOptions = {}): Promise<AgentTree> {
  return client.request<AgentTree>(`${BASE}/${encodeURIComponent(runId)}/tree`, {
    signal: options.signal,
  });
}

/**
 * 从一个运行节点读取它所属的完整血缘。
 *
 * `GET /runs/{id}/tree` 以传入 id 为子树根：传子运行只会返回它自己。
 * 详情页拿到的可能是子运行，此时行上的 root_run_id 才指向真正的 TeamRun。
 * 如果请求的不是根节点，就再用该根 id 取一次全树；响应里已经有根节点时
 * 不再多发请求，旧数据缺少 root_run_id 时保留原来的单节点结果。
 */
export async function fetchRunLineageTree(
  runId: string,
  options: RequestOptions = {},
): Promise<AgentTree> {
  const tree = await fetchRunTree(runId, options);
  const current = tree.runs.find((run) => run.run_id === runId);
  const rootId = current?.root_run_id;
  if (!rootId || rootId === runId || tree.runs.some((run) => run.run_id === rootId)) {
    return tree;
  }
  return fetchRunTree(rootId, options);
}

/** 单个运行的直接子运行，按 child_sequence 升序。 */
export function fetchRunChildren(
  runId: string,
  options: RequestOptions = {},
): Promise<AgentNode[]> {
  return client.request<AgentNode[]>(`${BASE}/${encodeURIComponent(runId)}/children`, {
    signal: options.signal,
  });
}

/**
 * 正在执行的根运行，作为指挥中心的任务入口列表。
 *
 * `/agent/runs` 默认按最近更新返回，子运行也占名额；只取 `limit` 条再过滤会把
 * 根运行挤出列表。服务端会同时返回 lineage（老服务端没有时退回 parent_run_id），
 * 这里统一只取根运行并拿到最大窗口。没有 query 时按更新时间截断，让任务导航
 * 可以按需展开超出首屏的历史任务。有 query 时由同一账号范围的 API 扫描历史匹配
 * 并按相关度返回根运行，这里必须保留服务端顺序，不能再按更新时间重排。
 * 取满一个 100 条的窗口之后，用 offset 沿同一排序继续读更早的一页。
 */
export async function fetchActiveRootRuns(
  limit = 20,
  query = "",
  offset = 0,
): Promise<AgentNode[]> {
  const text = query.trim();
  const search = text ? `&q=${encodeURIComponent(text)}` : "";
  const paging = offset > 0 ? `&offset=${offset}` : "";
  const raw = await client.request<Record<string, unknown>[]>(
    `/agent/runs?limit=100${search}&roots_only=true${paging}`,
  );
  const roots = (raw ?? [])
    .map(normalizeRun)
    .filter(
      (run) =>
        run.root_run_id === run.run_id || (!run.root_run_id && !run.parent_run_id),
    );
  if (text) return roots.slice(0, limit);
  return roots
    .sort(
      (a, b) =>
        timestamp(b.updated_at ?? b.created_at) - timestamp(a.updated_at ?? a.created_at),
    )
    .slice(0, limit);
}

function timestamp(value: string | null): number {
  if (!value) return 0;
  const parsed = new Date(value).getTime();
  return Number.isNaN(parsed) ? 0 : parsed;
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
): Promise<{ entries: TimelineEntry[]; nextAfter: number | null; terminal: boolean }> {
  const page = await client.request<{
    events: Record<string, unknown>[];
    next_after?: number | null;
    terminal?: boolean;
  }>(`${BASE}/${encodeURIComponent(runId)}/events?format=json&after=${after}&limit=${limit}`, {
    signal: options.signal,
  });
  const entries = (page.events ?? []).map(toTimelineEntry).filter((e): e is TimelineEntry => e !== null);
  const nextAfter = page.next_after ?? (entries.length ? entries[entries.length - 1].sequence : null);
  return { entries, nextAfter, terminal: page.terminal === true };
}

/** SSE 事件流，映射成时间线条目；非法帧由 `toTimelineEntry` 丢弃。 */
export async function* openTimelineStream(
  runId: string,
  after: number,
  signal: AbortSignal,
): AsyncGenerator<TimelineEntry, void, void> {
  for await (const envelope of openRunEventStream(runId, after, signal)) {
    const entry = toTimelineEntry(envelope as unknown as Record<string, unknown>);
    if (entry) yield entry;
  }
}

/** 时间线条目的去重键：sequence 只在单个 run 内唯一。 */
export function timelineKey(entry: TimelineEntry): string {
  return `${entry.run_id}:${entry.sequence}`;
}

/** 多 Agent 合并后必须按真实时间排，sequence 只在单个 run 内可比。 */
export function compareTimeline(a: TimelineEntry, b: TimelineEntry): number {
  return timestamp(a.timestamp) - timestamp(b.timestamp) || a.sequence - b.sequence;
}

/**
 * 合并根运行与各子运行的时间线条目。
 *
 * 只接受当前树里已知的 `run_id`：切换根运行后，旧根的子流缓存不能混进新树。
 * 同一 `(run_id, sequence)` 只保留一份；排序按真实时间，sequence 只做同刻兜底。
 *
 * 注意：子流结束（例如 Agent 完成）不代表它的历史事件应该消失。调用方要保留
 * 所有已收到的子流，而不是只传“仍在运行”的那几条。
 */
export function mergeTimelineEntries(
  groups: Iterable<TimelineEntry>[],
  isKnownRun: (runId: string) => boolean,
): TimelineEntry[] {
  const merged = new Map<string, TimelineEntry>();
  for (const group of groups) {
    for (const entry of group) {
      if (!isKnownRun(entry.run_id)) continue;
      merged.set(timelineKey(entry), entry);
    }
  }
  return [...merged.values()].sort(compareTimeline);
}

/** 运行详情：权限、模型、审批次数与时间戳都来自后端的只读视图。 */
export function fetchRunDetail(runId: string, options: RequestOptions = {}): Promise<RunDetail> {
  return client.request<RunDetail>(`/agent/runs/${encodeURIComponent(runId)}`, {
    signal: options.signal,
  });
}

/**
 * 一次运行的全部事件快照，用于汇总 Token 与事件数。
 *
 * 按服务端的 `next_after` 翻完所有页，不能只统计第一页 500 条。Token 按既有
 * 约定从 `execution.usage.reported` 累加；没有任何用量事件时返回 null，而不是
 * 0——0 会被误读成“确实没有消耗”。
 */
export async function fetchRunEventSummary(
  runId: string,
  options: RequestOptions = {},
): Promise<{ tokens: number | null; eventCount: number }> {
  let tokens = 0;
  let reported = false;
  let eventCount = 0;
  let after = 0;
  for (;;) {
    const page = await client.request<{
      events?: Record<string, unknown>[];
      next_after?: number | null;
    }>(`${BASE}/${encodeURIComponent(runId)}/events?format=json&after=${after}&limit=500`, {
      signal: options.signal,
    });
    const events = page.events ?? [];
    eventCount += events.length;
    for (const event of events) {
      if (String(event.event_type ?? "") !== "execution.usage.reported") continue;
      const payload = (event.payload ?? {}) as Record<string, unknown>;
      tokens += Number(payload.prompt_tokens ?? 0) + Number(payload.completion_tokens ?? 0);
      reported = true;
    }
    const lastSequence = events.length ? Number(events[events.length - 1].sequence) : NaN;
    const nextAfter = page.next_after === undefined ? lastSequence : page.next_after;
    // 空页、没有游标、或游标没有前进（坏响应）都必须停下来，不能无限翻页。
    if (events.length === 0 || nextAfter === null || !Number.isFinite(nextAfter) || nextAfter <= after) {
      break;
    }
    after = nextAfter;
  }
  return { tokens: reported ? tokens : null, eventCount };
}

/**
 * 该运行的成本。
 *
 * 模型调用把 Agent Run 的 id 写入成本账本的 execution_id；agent_run_id 是
 * 额外的归因字段，普通 Agent 调用通常为空。直接让账本按 execution_id 过滤，
 * 不再拿最近一页的 agent_run_id 当运行归属。没有匹配条目时返回 null，明确
 * 表示“账本未记录”，不把它当成 0 成本。
 */
export async function fetchRunCost(
  runId: string,
  options: RequestOptions = {},
): Promise<number | null> {
  const rows = await client.request<Record<string, unknown>[]>(
    `/costs?execution_id=${encodeURIComponent(runId)}&limit=500`,
    { signal: options.signal },
  );
  const matches = (rows ?? []).filter((row) => String(row.execution_id ?? "") === runId);
  if (!matches.length) return null;
  return matches.reduce((sum, row) => sum + Number(row.amount ?? 0), 0);
}

/**
 * 读取一次运行保存的上下文快照，并为最新一项补上真实 items。
 *
 * 列表接口只给摘要，detail 才包含条目；后端按 created_at 升序返回，这里仍
 * 排序后取最后一项，并保留所有摘要以便 Inspector 以后扩展。旧服务端直接
 * 返回数组时兼容，缺少 snapshots 数组则明确失败。
 */
export async function fetchRunContextSnapshots(
  runId: string,
  options: RequestOptions = {},
): Promise<RunContextSnapshot[]> {
  const encodedRunId = encodeURIComponent(runId);
  const payload = await client.request<
    RunContextSnapshot[] | { run_id?: string; snapshots?: RunContextSnapshot[]; count?: number }
  >(`/agent/runs/${encodedRunId}/context-snapshots`, { signal: options.signal });
  const rows = Array.isArray(payload) ? payload : payload?.snapshots;
  if (!Array.isArray(rows)) throw new Error("上下文快照响应格式无效");
  if (!rows.length) return [];
  const sorted = [...rows].sort((left, right) =>
    String(left.created_at ?? "").localeCompare(String(right.created_at ?? "")),
  );
  const latest = sorted[sorted.length - 1];
  if (!latest?.snapshot_id) throw new Error("上下文快照缺少 snapshot_id");
  const detail = await client.request<RunContextSnapshot>(
    `/agent/runs/${encodedRunId}/context-snapshots/${encodeURIComponent(latest.snapshot_id)}`,
    { signal: options.signal },
  );
  sorted[sorted.length - 1] = detail;
  return sorted;
}

/**
 * Inspector 的一次性指标读取。
 *
 * 五个数据源各自失败都不应拖垮整块面板：成功的字段照常展示，失败的项目在
 * `error` 里说明，UI 对 null 显示「未提供」。
 */
export async function fetchRunMetrics(runId: string, signal: AbortSignal): Promise<RunMetrics> {
  const [detail, events, cost, audit, contextSnapshots] = await Promise.allSettled([
    fetchRunDetail(runId, { signal }),
    fetchRunEventSummary(runId, { signal }),
    fetchRunCost(runId, { signal }),
    fetchRunFilesScopeAudit(runId, signal),
    fetchRunContextSnapshots(runId, { signal }),
  ]);
  const problems: string[] = [];
  if (detail.status === "rejected") problems.push("运行详情");
  if (events.status === "rejected") problems.push("Token");
  if (cost.status === "rejected") problems.push("成本");
  if (audit.status === "rejected") problems.push("文件访问");
  if (contextSnapshots.status === "rejected") problems.push("上下文快照");
  return {
    detail: detail.status === "fulfilled" ? detail.value : null,
    tokens: events.status === "fulfilled" ? events.value.tokens : null,
    eventCount: events.status === "fulfilled" ? events.value.eventCount : null,
    costUsd: cost.status === "fulfilled" ? cost.value : null,
    filesAudit: audit.status === "fulfilled" ? audit.value : [],
    contextSnapshots: contextSnapshots.status === "fulfilled" ? contextSnapshots.value : null,
    error: problems.length ? `部分指标不可用：${problems.join("、")}` : null,
  };
}

/** `/agent/runs/{id}/files-scope-audit` 的只读文件访问记录。 */
export function fetchRunFilesScopeAudit(
  runId: string,
  signal?: AbortSignal,
): Promise<FilesScopeAuditEntry[]> {
  return client.request<FilesScopeAuditEntry[]>(
    `/agent/runs/${encodeURIComponent(runId)}/files-scope-audit`,
    { signal },
  );
}

/**
 * 根运行对应的 Team Run 看板。
 *
 * 先按 `supervisor_run_id` 精确查询，再校验返回的看板确实指向同一个根运行：
 * 旧服务端会忽略未知查询参数，如果不校验就可能把别的 Team Run 当成当前任务。
 * 没有关联 Team Run 时返回 null，由 UI 显示「未提供」而不是编造。
 */
export async function fetchTeamBoardForSupervisor(
  supervisorRunId: string,
  options: RequestOptions = {},
): Promise<TeamBoard | null> {
  const rows = await client.request<TeamRunSummary[]>(
    `/team-runs?limit=1&supervisor_run_id=${encodeURIComponent(supervisorRunId)}`,
    { signal: options.signal },
  );
  const teamRun = (rows ?? [])[0];
  if (!teamRun) return null;
  const board = await client.request<TeamBoard>(
    `/team-runs/${encodeURIComponent(teamRun.id)}/board`,
    { signal: options.signal },
  );
  if (board?.run?.supervisor_run_id !== supervisorRunId) return null;
  return board;
}

/** 取消 Team Run；后端状态机负责级联子运行，前端只发一次真实请求。 */
export function cancelTeamRun(teamRunId: string): Promise<unknown> {
  return client.request(`/team-runs/${encodeURIComponent(teamRunId)}/cancel`, { method: "POST" });
}

/** 取消单个 Agent 根运行。 */
export function cancelAgentRun(runId: string): Promise<unknown> {
  return client.request(`/agent/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" });
}

/** 事件流断开后的快照补齐；返回 terminal 表示该运行已经结束。 */
export async function recoverTimeline(
  runId: string,
  after: number,
  signal: AbortSignal,
): Promise<{ items: TimelineEntry[]; cursor: number; terminal: boolean }> {
  const page = await fetchRunEvents(runId, after, 200, { signal });
  return {
    items: page.entries,
    cursor: page.nextAfter ?? after,
    terminal: page.terminal,
  };
}
