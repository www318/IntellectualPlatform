/**
 * 全局执行时间线。
 *
 * 并行执行的子 Agent 不能被硬压成一条顺序流水，所以这里按 Agent 分泳道：
 * 同一时刻谁在跑、谁在等、谁失败了，一眼可见。
 *
 * 多运行合并后不能按 sequence 排——sequence 只在单个 run 内唯一；这里按真实
 * 时间排，再以 sequence 作为同一时刻的次序。选中 Agent 或点击泳道都会与画布、
 * Inspector 双向定位。
 */

import { useMemo } from "react";

import { Button, EmptyState, TraceFeed } from "../../ui";
import { CONNECTION_META } from "../../realtime/labels";
import type { RealtimeConnection } from "../../realtime/realtime";
import { compareTimeline } from "./api";
import type { AgentNode, TimelineEntry, TimelineScope } from "./types";

interface Props {
  entries: TimelineEntry[];
  runs: AgentNode[];
  filter: "all" | "errors" | "tools";
  onFilterChange: (filter: "all" | "errors" | "tools") => void;
  onJumpToRun: (runId: string) => void;
  scope: TimelineScope;
  onScopeChange: (scope: TimelineScope) => void;
  selectedRunId: string | null;
  connection: RealtimeConnection;
  error: string | null;
}

const FILTERS: Array<{ key: "all" | "errors" | "tools"; label: string }> = [
  { key: "all", label: "全部" },
  { key: "errors", label: "仅错误" },
  { key: "tools", label: "仅工具" },
];

const SCOPES: Array<{ key: TimelineScope; label: string }> = [
  { key: "all", label: "全部 Agent" },
  { key: "selected", label: "当前 Agent" },
];

export function ExecutionTimeline({
  entries,
  runs,
  filter,
  onFilterChange,
  onJumpToRun,
  scope,
  onScopeChange,
  selectedRunId,
  connection,
  error,
}: Props) {
  const lanes = useMemo(() => {
    const names = new Map<string, string>();
    for (const run of runs) names.set(run.run_id, run.agent_name || run.run_id.slice(0, 8));
    return names;
  }, [runs]);

  const scoped = useMemo(() => {
    const matched =
      scope === "selected" && selectedRunId
        ? entries.filter(
            (entry) => entry.run_id === selectedRunId || entry.child_run_id === selectedRunId,
          )
        : entries;
    return [...matched].sort(compareTimeline);
  }, [entries, scope, selectedRunId]);

  const visible = useMemo(() => {
    if (filter === "errors") {
      return scoped.filter(
        (entry) =>
          entry.status === "failed" ||
          entry.status === "error" ||
          /(^|\.)(failed|error|cancelled|canceled|blocked)($|\.)/.test(entry.type),
      );
    }
    if (filter === "tools") {
      return scoped.filter(
        (entry) => Boolean(entry.tool) || entry.type.includes("tool") || entry.type.includes("step"),
      );
    }
    return scoped;
  }, [scoped, filter]);

  const conn = CONNECTION_META[connection];
  const hasEntries = scoped.length > 0;
  const selectedName = selectedRunId ? lanes.get(selectedRunId) ?? selectedRunId.slice(0, 8) : null;

  return (
    <section className="acc-timeline" aria-label="执行时间线">
      <header className="acc-timeline-head">
        <strong>执行时间线</strong>
        <span className={`chip ${conn.tone}`} role="status" aria-live="polite">
          {conn.label}
        </span>
        <span className="acc-timeline-count" aria-live="polite">
          {scope === "selected" ? `${selectedName ?? "未选中"} · ` : "全部 Agent · "}
          {visible.length} 条
        </span>
        <div className="acc-timeline-scopes" role="group" aria-label="时间线范围">
          {SCOPES.map((item) => (
            <Button
              key={item.key}
              size="sm"
              variant={scope === item.key ? "primary" : "secondary"}
              aria-pressed={scope === item.key}
              disabled={item.key === "selected" && !selectedRunId}
              onClick={() => onScopeChange(item.key)}
            >
              {item.label}
            </Button>
          ))}
        </div>
        <div className="acc-timeline-filters" role="group" aria-label="时间线筛选">
          {FILTERS.map((item) => (
            <Button
              key={item.key}
              size="sm"
              variant={filter === item.key ? "primary" : "secondary"}
              aria-pressed={filter === item.key}
              onClick={() => onFilterChange(item.key)}
            >
              {item.label}
            </Button>
          ))}
        </div>
      </header>

      {error ? (
        <p className="acc-timeline-note" role="status">
          事件连接异常：{error}。已收到的事件仍保留，连接恢复后会按 sequence 续传。
        </p>
      ) : null}

      {visible.length ? (
        <TraceFeed
          entries={visible.map((entry) => ({
            id: `${entry.run_id}-${entry.sequence}`,
            timestamp: entry.timestamp,
            type: entry.type,
            detail: entry.detail || entry.tool || "",
            durationMs: entry.duration_ms,
            lane: lanes.get(entry.run_id) ?? entry.run_id.slice(0, 8),
            laneId: entry.run_id,
            status: entry.status,
          }))}
          onLaneClick={onJumpToRun}
          activeLaneId={selectedRunId}
          scrollable
          maxHeight={160}
          className="acc-trace-feed"
        />
      ) : (
        <EmptyState
          title={
            !hasEntries
              ? scope === "selected"
                ? "当前 Agent 还没有执行事件"
                : "还没有执行事件"
              : "没有符合筛选条件的事件"
          }
          description={
            !hasEntries
              ? scope === "selected"
                ? "该 Agent 的事件独立订阅，开始执行后步骤与工具调用会出现在这里。"
                : "任务开始执行后，根运行与并行子 Agent 的事件会按泳道显示。"
              : "切换范围或筛选，或等待新的执行事件。"
          }
          action={
            hasEntries && filter !== "all" ? (
              <Button size="sm" onClick={() => onFilterChange("all")}>显示全部</Button>
            ) : undefined
          }
        />
      )}
    </section>
  );
}
