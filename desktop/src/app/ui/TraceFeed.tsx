/**
 * 实时执行事件流。
 *
 * 四处执行视图（指挥中心、任务详情、Agent Timeline、Change Review）共享同一
 * 套行结构：序号、时间、泳道、类型、详情、耗时与状态。数据层仍由各页面负责，
 * 这里只做展示、跟随滚动与暂停计数。
 */

import { useEffect, useRef, useState } from "react";

import { fmtTime, statusMeta } from "../../ui";
import { eventLabel as defaultEventLabel } from "../event-labels";
import { Button } from "./Button";
import { EmptyState } from "./StateViews";

export interface TraceEntry {
  id: string;
  sequence?: number | null;
  timestamp?: string | null;
  type: string;
  /** 业务域可以覆盖通用文案，例如 Change Review 的「审查启动」。 */
  label?: string | null;
  detail?: string | null;
  durationMs?: number | null;
  lane?: string | null;
  laneId?: string | null;
  status?: string | null;
  /** Structured event data. When present the row can expose the original payload. */
  payload?: unknown;
}

export interface TraceFeedProps {
  entries: TraceEntry[];
  labelOf?: (type: string) => string;
  showSequence?: boolean;
  onLaneClick?: (laneId: string) => void;
  /** 与当前选中 Agent 对齐的泳道，仅做视觉强调。 */
  activeLaneId?: string | null;
  emptyTitle?: string;
  emptyDescription?: string;
  /** 是否在组件内部滚动；长列表建议开启。 */
  scrollable?: boolean;
  maxHeight?: number;
  className?: string;
}

export interface EventPayloadDetailProps {
  eventId: string;
  sequence?: number | null;
  type: string;
  payload: unknown;
}

/** Shared raw-payload disclosure used by event streams that expose real payloads. */
export function EventPayloadDetail({
  eventId,
  sequence,
  type,
  payload,
}: EventPayloadDetailProps) {
  return (
    <div
      className="trace-event-detail"
      role="region"
      aria-label={`事件 #${sequence ?? eventId} 原始载荷`}
    >
      <div className="trace-event-detail-meta">
        <span>事件 ID</span>
        <code>{eventId}</code>
        <span>事件类型</span>
        <code>{type}</code>
        <span>事件发生时的原始载荷</span>
      </div>
      <pre>{JSON.stringify(payload, null, 2)}</pre>
    </div>
  );
}

export function TraceFeed({
  entries,
  labelOf = defaultEventLabel,
  showSequence = false,
  onLaneClick,
  activeLaneId = null,
  emptyTitle = "还没有执行事件",
  emptyDescription = "任务开始执行后，事件会出现在这里。",
  scrollable = false,
  maxHeight = 260,
  className = "",
}: TraceFeedProps) {
  const listRef = useRef<HTMLOListElement | null>(null);
  const previousLength = useRef(entries.length);
  const [following, setFollowing] = useState(true);
  const [unseen, setUnseen] = useState(0);
  const [expandedId, setExpandedId] = useState<string | null>(null);

  useEffect(() => {
    const element = listRef.current;
    const added = entries.length - previousLength.current;
    previousLength.current = entries.length;
    if (!element) return;
    if (following) {
      element.scrollTop = element.scrollHeight;
      setUnseen(0);
    } else if (added > 0) {
      setUnseen((count) => count + added);
    }
  }, [entries.length, following]);

  useEffect(() => {
    if (expandedId && !entries.some((entry) => entry.id === expandedId)) {
      setExpandedId(null);
    }
  }, [entries, expandedId]);

  if (!entries.length) {
    return <EmptyState title={emptyTitle} description={emptyDescription} />;
  }

  return (
    <div className={`trace-feed-wrap${className ? ` ${className}` : ""}`}>
      {scrollable ? (
        <div className="trace-feed-toolbar">
          <span className="trace-feed-follow" aria-live="polite">
            {following ? "自动跟随最新事件" : unseen > 0 ? `${unseen} 条新事件` : "已暂停跟随"}
          </span>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              setFollowing((current) => !current);
              setUnseen(0);
            }}
          >
            {following ? "暂停跟随" : "继续跟随"}
          </Button>
        </div>
      ) : null}

      <ol
        ref={listRef}
        className="trace-feed"
        style={scrollable ? { maxHeight } : undefined}
        aria-label="执行事件"
      >
        {entries.map((entry) => {
          const tone = toneOf(entry.type, entry.status);
          const expandable = entry.payload !== undefined;
          const expanded = expandedId === entry.id;
          return (
            <li
              key={entry.id}
              className={`trace-row${expandable ? " has-detail" : ""}${tone ? ` is-${tone}` : ""}${
                activeLaneId && entry.laneId === activeLaneId ? " is-active" : ""
              }`}
            >
              {showSequence && entry.sequence != null ? (
                <span className="trace-seq">#{entry.sequence}</span>
              ) : null}
              <span className="trace-time">{fmtTime(entry.timestamp ?? "")}</span>
              {entry.lane ? (
                onLaneClick && entry.laneId ? (
                  <button
                    type="button"
                    className="linklike trace-lane"
                    onClick={() => onLaneClick(entry.laneId!)}
                  >
                    {entry.lane}
                  </button>
                ) : (
                  <span className="trace-lane">{entry.lane}</span>
                )
              ) : null}
              <span className={`trace-dot${tone ? ` is-${tone}` : ""}`} aria-hidden="true" />
              <span className="trace-type" title={entry.type}>
                {entry.label ?? labelOf(entry.type)}
              </span>
              <span className="trace-detail">{entry.detail ?? ""}</span>
              {entry.durationMs ? <span className="trace-ms">{entry.durationMs}ms</span> : null}
              {entry.status ? (
                <span className={`chip${tone ? ` ${tone}` : ""}`}>{statusMeta(entry.status).label}</span>
              ) : null}
              {expandable ? (
                <button
                  type="button"
                  className="trace-event-toggle"
                  aria-expanded={expanded}
                  aria-label={`${expanded ? "收起" : "查看"} #${entry.sequence ?? entry.id} 事件详情`}
                  onClick={() => setExpandedId(expanded ? null : entry.id)}
                >
                  {expanded ? "收起" : "详情"}
                </button>
              ) : null}
              {expanded ? (
                <EventPayloadDetail
                  eventId={entry.id}
                  sequence={entry.sequence}
                  type={entry.type}
                  payload={entry.payload}
                />
              ) : null}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function toneOf(type: string, status: string | null | undefined): "" | "ok" | "warn" | "brand" | "danger" {
  const value = (status ?? "").toLowerCase();
  if (value === "failed" || value === "error" || /(^|\.)(failed|error|cancelled|canceled|blocked)($|\.)/.test(type)) {
    return "danger";
  }
  if (value === "succeeded" || value === "completed" || /\.succeeded$/.test(type)) return "ok";
  if (value === "running" || /\.started$/.test(type)) return "brand";
  if (value === "waiting_approval" || value === "waiting_input" || /\.waiting/.test(type)) return "warn";
  return "";
}
