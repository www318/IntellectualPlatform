/**
 * 全局执行时间线。
 *
 * 并行执行的子 Agent 不能被硬压成一条顺序流水，所以上半部分按 Agent 分泳道：
 * 同一时刻谁在跑、谁在等、谁失败了，一眼可见；下半部分保留事件流，
 * 选中 Agent 或点击泳道都会与画布、Inspector 双向定位。
 *
 * 时间数据只来自真实字段：运行起点/终点取 `created_at / updated_at`，
 * 工具与审批标记取事件时间戳与 duration_ms。仍在运行的运行画开放区间，
 * 不按固定进度推算，也不伪造完成度。
 */

import { useEffect, useMemo, useState } from "react";

import { Button, EmptyState, TraceFeed } from "../../ui";
import { CONNECTION_META } from "../../realtime/labels";
import type { RealtimeConnection } from "../../realtime/realtime";
import { compareTimeline } from "./api";
import { isDone, isFailed, isRunning } from "./layout";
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
  onReconnect: () => void;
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

const RULER_TICKS = 5;

interface Marker {
  kind: "tool" | "approval" | "error" | "delegation";
  at: number;
  width: number;
  label: string;
}

interface Lane {
  id: string;
  name: string;
  status: string;
  start: number | null;
  end: number | null;
  open: boolean;
  markers: Marker[];
}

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
  onReconnect,
}: Props) {
  const names = useMemo(() => {
    const map = new Map<string, string>();
    for (const run of runs) map.set(run.run_id, run.agent_name || run.run_id.slice(0, 8));
    return map;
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

  // 只在还有开放区间（运行中）时每秒推进一次，终态时间线不产生额外渲染。
  const [now, setNow] = useState(() => Date.now());
  const hasOpen = useMemo(
    () => runs.some((run) => !run.updated_at || isOpenStatus(run.status)),
    [runs],
  );
  useEffect(() => {
    if (!hasOpen) return undefined;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 5_000);
    return () => window.clearInterval(timer);
  }, [hasOpen]);

  const lanes = useMemo<Lane[]>(() => {
    const scopedRuns =
      scope === "selected" && selectedRunId
        ? runs.filter((run) => run.run_id === selectedRunId)
        : runs;
    return [...scopedRuns]
      .sort(
        (a, b) =>
          (a.delegation_depth - b.delegation_depth) ||
          timestamp(a.created_at) - timestamp(b.created_at) ||
          a.child_sequence - b.child_sequence,
      )
      .map((run) => {
        const start = timestamp(run.created_at) || null;
        const rawEnd = timestamp(run.updated_at) || null;
        const open = !rawEnd || isOpenStatus(run.status);
        const end =
          start == null ? null : open ? Math.max(now, start) : Math.max(rawEnd ?? start, start);
        const markers = buildMarkers(
          scoped.filter((entry) => entry.run_id === run.run_id),
          filter,
        );
        return {
          id: run.run_id,
          name: run.agent_name || run.run_id.slice(0, 8),
          status: run.status,
          start,
          end,
          open,
          markers,
        };
      });
  }, [filter, now, runs, scope, scoped, selectedRunId]);

  const domain = useMemo(() => {
    let min = Number.POSITIVE_INFINITY;
    let max = Number.NEGATIVE_INFINITY;
    for (const lane of lanes) {
      if (lane.start) min = Math.min(min, lane.start);
      if (lane.end) max = Math.max(max, lane.end);
      for (const marker of lane.markers) {
        min = Math.min(min, marker.at);
        max = Math.max(max, marker.at + marker.width);
      }
    }
    if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) return null;
    return { min, max };
  }, [lanes]);

  const conn = CONNECTION_META[connection];
  const hasEntries = scoped.length > 0;
  const selectedName = selectedRunId ? names.get(selectedRunId) ?? selectedRunId.slice(0, 8) : null;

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
        <div className="acc-timeline-note" role="alert">
          <span>
            事件连接异常：{error}。已收到的事件仍保留；重新连接会重新读取运行事件。
          </span>
          <Button size="sm" variant="secondary" onClick={onReconnect}>
            重新连接
          </Button>
        </div>
      ) : null}

      {domain && lanes.length ? (
        <div className="acc-timeline-lanes" aria-label="Agent 并行泳道">
          <div className="acc-lane-ruler" aria-hidden="true">
            <span />
            <div className="acc-lane-ruler-track">
              {Array.from({ length: RULER_TICKS }, (_, index) => {
                const ratio = index / (RULER_TICKS - 1);
                return (
                  <span key={index} style={{ left: `${ratio * 100}%` }}>
                    {formatOffset((domain.max - domain.min) * ratio)}
                  </span>
                );
              })}
            </div>
          </div>
          <div className="acc-lane-list">
            {lanes.map((lane) => {
              const active = lane.id === selectedRunId;
              return (
                <button
                  key={lane.id}
                  type="button"
                  className={`acc-lane${active ? " active" : ""}`}
                  aria-label={`泳道 ${lane.name}`}
                  aria-pressed={active}
                  title={`${lane.name} · ${lane.status}`}
                  onClick={() => onJumpToRun(lane.id)}
                >
                  <span className="acc-lane-name">
                    <i className={`acc-lane-dot ${laneTone(lane.status)}`} aria-hidden="true" />
                    <span>{lane.name}</span>
                  </span>
                  <span className="acc-lane-track">
                    {lane.start && lane.end ? (
                      <i
                        className={`acc-lane-bar ${laneTone(lane.status)}${lane.open ? " open" : ""}`}
                        style={{
                          left: `${percent(lane.start, domain)}%`,
                          width: `${widthPercent(lane.start, lane.end, domain)}%`,
                        }}
                        title={
                          lane.open
                            ? `进行中 · 起点 ${new Date(lane.start).toLocaleTimeString("zh-CN")} · 开放区间`
                            : `完成 · ${new Date(lane.start).toLocaleTimeString("zh-CN")} → ${new Date(lane.end).toLocaleTimeString("zh-CN")}`
                        }
                      />
                    ) : null}
                    {lane.markers.map((marker, index) => (
                      <i
                        key={`${marker.kind}-${index}`}
                        className={`acc-lane-mark ${marker.kind}`}
                        style={{
                          left: `${percent(marker.at, domain)}%`,
                          width: `${widthPercent(marker.at, marker.at + Math.max(marker.width, 1), domain)}%`,
                        }}
                        title={marker.label}
                      />
                    ))}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      ) : null}

      <div className="acc-timeline-feed">
        {visible.length ? (
          <TraceFeed
            entries={visible.map((entry) => ({
              id: `${entry.run_id}-${entry.sequence}`,
              timestamp: entry.timestamp,
              type: entry.type,
              detail: entry.detail || entry.tool || "",
              durationMs: entry.duration_ms,
              lane: names.get(entry.run_id) ?? entry.run_id.slice(0, 8),
              laneId: entry.run_id,
              // 事件里的 payload.status 是事件发生时的运行快照，不是当前位置的
              // 运行状态。历史事件行不再把它显示成「运行中」；当前状态由上方
              // 泳道和画布/Inspector 的 run 真值呈现。
            }))}
            onLaneClick={onJumpToRun}
            activeLaneId={selectedRunId}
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
      </div>
    </section>
  );
}

function buildMarkers(entries: TimelineEntry[], filter: "all" | "errors" | "tools"): Marker[] {
  const markers: Marker[] = [];
  for (const entry of entries) {
    const at = timestamp(entry.timestamp);
    if (!at) continue;
    const errorEvent =
      entry.status === "failed" ||
      entry.status === "error" ||
      /(^|\.)(failed|error|cancelled|canceled|blocked)($|\.)/.test(entry.type);
    const approval = entry.type.includes("approval");
    const tool = Boolean(entry.tool) || entry.type.includes("tool") || entry.type.includes("step");
    const delegation = Boolean(entry.child_run_id);

    if (filter === "errors" && !errorEvent) continue;
    if (filter === "tools" && !tool) continue;

    if (errorEvent) {
      markers.push({ kind: "error", at, width: entry.duration_ms ?? 1, label: "失败事件" });
    } else if (approval) {
      markers.push({ kind: "approval", at, width: entry.duration_ms ?? 1, label: "审批请求" });
    } else if (delegation) {
      markers.push({ kind: "delegation", at, width: entry.duration_ms ?? 1, label: "委派子运行" });
    } else if (tool) {
      markers.push({
        kind: "tool",
        at,
        width: entry.duration_ms ?? 1,
        label: `${entry.tool || entry.type}${entry.duration_ms ? ` · ${entry.duration_ms}ms` : ""}`,
      });
    }
  }
  return markers;
}

function laneTone(status: string): string {
  if (isDone(status)) return "ok";
  if (isFailed(status)) return "bad";
  if (status === "waiting_approval" || status === "waiting_input" || status === "queued") return "wait";
  return "run";
}

/** 未进入终态的运行都画开放区间：等待审批 / 待输入不是完成，不能画成闭合条。 */
function isOpenStatus(status: string): boolean {
  return (
    isRunning(status) ||
    ["waiting_approval", "waiting_input", "queued", "pending", "paused"].includes(status)
  );
}

function timestamp(value: string | null | undefined): number {
  if (!value) return 0;
  const parsed = new Date(value).getTime();
  return Number.isNaN(parsed) ? 0 : parsed;
}

function percent(at: number, domain: { min: number; max: number }): number {
  return clampPercent(((at - domain.min) / (domain.max - domain.min)) * 100);
}

function widthPercent(from: number, to: number, domain: { min: number; max: number }): number {
  const width = ((to - from) / (domain.max - domain.min)) * 100;
  return clampPercent(width, 0.6);
}

function clampPercent(value: number, min = 0): number {
  return Math.max(min, Math.min(100, value));
}

function formatOffset(ms: number): string {
  const totalSeconds = Math.max(0, Math.round(ms / 1000));
  if (totalSeconds < 60) return `${totalSeconds}s`;
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return seconds ? `${minutes}m${String(seconds).padStart(2, "0")}s` : `${minutes}m`;
}
