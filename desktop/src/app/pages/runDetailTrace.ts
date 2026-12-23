import type { RunEventItem } from "../../types";
import type { TraceEntry } from "../ui";

/**
 * RunDetail 的事件行只描述发生过什么。
 *
 * 事件里的 payload.status 是事件发生时的运行快照，不能当成当前状态 chip。
 * 当前运行状态仍由页面顶栏、状态分布和步骤记录负责。
 */
export function runDetailTraceEntry(event: RunEventItem): TraceEntry {
  const payload = event.payload as Record<string, unknown>;
  const detail = [
    payload.tool ? String(payload.tool) : "",
    payload.step_id ? `步骤 ${String(payload.step_id)}` : "",
    payload.error ? String(payload.error).slice(0, 80) : "",
  ]
    .filter(Boolean)
    .join(" · ");

  return {
    id: `${event.event_id}-${event.aggregate_version}`,
    sequence: event.aggregate_version,
    timestamp: event.occurred_at,
    type: event.event_type,
    detail,
    durationMs: typeof payload.latency_ms === "number" ? payload.latency_ms : null,
    payload: event.payload,
  };
}
