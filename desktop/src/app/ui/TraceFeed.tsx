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
          return (
            <li
              key={entry.id}
              className={`trace-row${tone ? ` is-${tone}` : ""}${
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
