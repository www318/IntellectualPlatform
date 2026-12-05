/**
 * 全局执行时间线。
 *
 * 并行执行的子 Agent 不能被硬压成一条顺序流水，所以这里按 Agent 分泳道：
 * 同一时刻谁在跑、谁在等、谁失败了，一眼可见。事件顺序由服务端 sequence
 * 保证，客户端只做增量追加，断线重连按 sequence 续订。
 */

import { useMemo } from "react";

import { Button, EmptyState } from "../../ui";
import { fmtTime } from "../../../ui";
import { eventLabel } from "../../event-labels";
import type { AgentNode, TimelineEntry } from "./types";

interface Props {
  entries: TimelineEntry[];
  runs: AgentNode[];
  filter: "all" | "errors" | "tools";
  onFilterChange: (filter: "all" | "errors" | "tools") => void;
  onJumpToRun: (runId: string) => void;
}

const FILTERS: Array<{ key: "all" | "errors" | "tools"; label: string }> = [
  { key: "all", label: "全部" },
  { key: "errors", label: "仅错误" },
  { key: "tools", label: "仅工具" },
];

export function ExecutionTimeline({
  entries,
  runs,
  filter,
  onFilterChange,
  onJumpToRun,
}: Props) {
  const lanes = useMemo(() => {
    const names = new Map<string, string>();
    for (const run of runs) names.set(run.run_id, run.agent_name || run.run_id.slice(0, 8));
    return names;
  }, [runs]);

  const visible = useMemo(() => {
    const sorted = [...entries].sort((a, b) => a.sequence - b.sequence);
    if (filter === "errors") {
      return sorted.filter(
        (entry) =>
          entry.status === "failed" ||
          entry.status === "error" ||
          /(^|\.)(failed|error|cancelled|canceled|blocked)($|\.)/.test(entry.type),
      );
    }
    if (filter === "tools") {
      return sorted.filter(
        (entry) => Boolean(entry.tool) || entry.type.includes("tool") || entry.type.includes("step"),
      );
    }
    return sorted;
  }, [entries, filter]);

  const hasEntries = entries.length > 0;

  return (
    <section className="acc-timeline" aria-label="执行时间线">
      <header className="acc-timeline-head">
        <strong>执行时间线</strong>
        <span className="acc-timeline-count" aria-live="polite">根运行 · {visible.length} 条</span>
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

      {visible.length ? (
        <ol className="acc-lane-list" aria-label="执行事件">
          {visible.map((entry) => (
            <li key={`${entry.run_id}-${entry.sequence}`} className="acc-lane-row">
              <span className="acc-lane-time">{fmtTime(entry.timestamp)}</span>
              <button
                type="button"
                className="linklike acc-lane-agent"
                onClick={() => onJumpToRun(entry.run_id)}
              >
                {lanes.get(entry.run_id) ?? entry.run_id.slice(0, 8)}
              </button>
              <span className="acc-lane-type" title={entry.type}>{eventLabel(entry.type)}</span>
              <span className="acc-lane-detail">{entry.detail || entry.tool || ""}</span>
              {entry.duration_ms ? <span className="acc-lane-ms">{entry.duration_ms}ms</span> : null}
            </li>
          ))}
        </ol>
      ) : (
        <EmptyState
          title={hasEntries ? "没有符合筛选条件的事件" : "还没有执行事件"}
          description={
            hasEntries
              ? "切换筛选，或等待新的执行事件。"
              : "任务开始执行后，根运行的编排事件会按 Agent 分泳道显示。"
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
