/**
 * 右侧 Agent 详情面板。
 *
 * 画布只回答「谁在做什么」，这里回答「为什么、用了什么、结果是什么」。
 * 五个页签分责明确：Overview 看身份与血缘，Events 看过程，Tools 看权限，
 * Context 看输入，Metrics 看开销。不要把所有细节都塞进画布节点。
 */

import { useState } from "react";

import { Button, EmptyState, Tabs } from "../../ui";
import { fmtTime, statusMeta } from "../../../ui";
import { eventLabel } from "../../event-labels";
import { CONNECTION_META } from "../../realtime/labels";
import { useRealtimeEvents } from "../../realtime/useRealtimeEvents";
import { openTimelineStream, recoverTimeline, timelineKey } from "./api";
import type { AgentNode, TimelineEntry } from "./types";
import { isFailed } from "./layout";

const TABS = [
  { id: "overview", label: "概览" },
  { id: "events", label: "事件" },
  { id: "sandbox", label: "沙箱" },
  { id: "result", label: "结果" },
] as const;

type Tab = (typeof TABS)[number]["id"];

interface Props {
  node: AgentNode | null;
  /** 根运行事件由页面统一订阅，Inspector 只在选中子运行时另开一条。 */
  rootRunId: string | null;
  entries: TimelineEntry[];
  onOpenRun: (runId: string) => void;
}

export function AgentInspector({ node, rootRunId, entries, onOpenRun }: Props) {
  const [tab, setTab] = useState<Tab>("overview");
  const childRunId = node && node.run_id !== rootRunId ? node.run_id : null;
  const isChild = childRunId !== null;
  const live = useRealtimeEvents<TimelineEntry>(
    childRunId
      ? {
          key: childRunId,
          open: (after, signal) => openTimelineStream(childRunId, after, signal),
          interpret: (entry, cursor) => ({ item: entry, cursor: Math.max(cursor, entry.sequence) }),
          keyOf: timelineKey,
          recover: (after, signal) => recoverTimeline(childRunId, after, signal),
        }
      : null,
    { enabled: tab === "events" },
  );

  if (!node) {
    return (
      <aside className="acc-inspector" aria-label="Agent 详情">
        <EmptyState
          title="未选中 Agent"
          description="在画布上点击一个节点，这里会显示它的任务、状态与执行记录。"
        />
      </aside>
    );
  }

  const meta = statusMeta(node.status);
  const rootEntries = entries.filter(
    (entry) => entry.run_id === node.run_id || entry.child_run_id === node.run_id,
  );
  // 子运行用自己的事件流；根事件里与它相关的委派事件仍然保留，按 sequence 去重。
  const nodeEntries = isChild ? mergeTimeline(live.items, rootEntries) : rootEntries;
  const liveMeta = CONNECTION_META[live.connection];
  const activeLabel = TABS.find((item) => item.id === tab)?.label ?? "";

  return (
    <aside className="acc-inspector" aria-label="Agent 详情">
      <header className="acc-inspector-head">
        <div>
          <h2>{node.agent_name || "未命名 Agent"}</h2>
          <p className="acc-inspector-sub">
            运行 {node.run_id.slice(0, 8)} · 层级 {node.delegation_depth}
          </p>
        </div>
        <span className={`chip ${meta.tone}`}>{meta.label}</span>
      </header>

      <Tabs
        items={TABS}
        active={tab}
        onSelect={(id) => setTab(id as Tab)}
        ariaLabel="Agent 详情标签"
        className="acc-tabs"
      />

      <div
        className="acc-inspector-body"
        role="tabpanel"
        aria-label={`${node.agent_name || "Agent"} · ${activeLabel}`}
      >
        {tab === "overview" ? (
          <dl className="acc-kv">
            <dt>任务</dt>
            <dd>{node.question || "—"}</dd>
            <dt>Agent ID</dt>
            <dd><code>{node.agent_id ?? "—"}</code></dd>
            <dt>父运行</dt>
            <dd>
              {node.parent_run_id ? (
                <button type="button" className="linklike" onClick={() => onOpenRun(node.parent_run_id!)}>
                  {node.parent_run_id.slice(0, 8)}
                </button>
              ) : (
                "根运行"
              )}
            </dd>
            <dt>委派步骤</dt>
            <dd>{node.delegation_step_id ?? "—"}</dd>
            <dt>子序列</dt>
            <dd>{node.child_sequence}</dd>
            <dt>开始</dt>
            <dd>{fmtTime(node.created_at)}</dd>
            <dt>更新</dt>
            <dd>{fmtTime(node.updated_at)}</dd>
            {node.error ? (
              <>
                <dt>错误</dt>
                <dd className="danger">{node.error}</dd>
              </>
            ) : null}
          </dl>
        ) : null}

        {tab === "events" ? (
          <>
            {isChild ? (
              <p className="acc-inspector-note">
                <span
                  className={`chip${liveMeta.tone ? ` ${liveMeta.tone}` : ""}`}
                  role="status"
                  aria-live="polite"
                >
                  {liveMeta.label}
                </span>
                <span>{live.error || "该 Agent 的事件单独订阅，断线后从 sequence 续传。"}</span>
              </p>
            ) : (
              <p className="acc-inspector-note">根运行事件与上方执行时间线一致。</p>
            )}
            {nodeEntries.length ? (
              <ol className="acc-event-list">
                {nodeEntries.map((entry) => (
                  <li key={`${entry.run_id}-${entry.sequence}`}>
                    <span className="acc-event-type" title={entry.type}>{eventLabel(entry.type)}</span>
                    <span className="acc-event-detail">{entry.detail || entry.tool || ""}</span>
                    {entry.duration_ms ? <span className="acc-event-ms">{entry.duration_ms}ms</span> : null}
                  </li>
                ))}
              </ol>
            ) : (
              <EmptyState
                title={
                  isChild && ["connecting", "reconnecting", "polling"].includes(live.connection)
                    ? "正在读取该 Agent 的事件"
                    : "这个 Agent 还没有事件"
                }
                description={
                  isChild
                    ? "事件流连接后，步骤与工具调用会出现在这里。"
                    : "任务开始执行后，步骤与工具调用会出现在这里。"
                }
              />
            )}
          </>
        ) : null}

        {tab === "sandbox" ? (
          <dl className="acc-kv">
            <dt>沙箱档位</dt>
            <dd>{node.sandbox_profile || "—"}</dd>
            <dt>风险天花板</dt>
            <dd>{node.sandbox_profile === "restricted" ? "MEDIUM" : "CRITICAL"}</dd>
            <dt>需审批工具</dt>
            <dd>{node.sandbox_profile === "restricted" ? "不可见" : "按策略"}</dd>
            <dt>可再委派</dt>
            <dd>{node.sandbox_profile === "restricted" ? "否（工具不可见）" : "是"}</dd>
            <dt>说明</dt>
            <dd>
              子运行的权限是父权限、Agent 自身授权与本次任务授权的交集，
              不会因为被委派就继承父 Agent 的高风险工具。
            </dd>
          </dl>
        ) : null}

        {tab === "result" ? (
          node.answer ? (
            <pre className="acc-answer">{node.answer}</pre>
          ) : (
            <EmptyState
              title={isFailed(node.status) ? "该 Agent 未产出结果" : "尚未产出结果"}
              description="任务完成后，最终交付内容会显示在这里。"
            />
          )
        ) : null}
      </div>

      <footer className="acc-inspector-foot">
        <Button size="sm" onClick={() => onOpenRun(node.run_id)}>
          打开完整运行
        </Button>
      </footer>
    </aside>
  );
}

function mergeTimeline(...groups: TimelineEntry[][]): TimelineEntry[] {
  const byKey = new Map<string, TimelineEntry>();
  for (const group of groups) {
    for (const entry of group) byKey.set(`${entry.run_id}:${entry.sequence}`, entry);
  }
  return [...byKey.values()].sort(
    (a, b) => timestamp(a.timestamp) - timestamp(b.timestamp) || a.sequence - b.sequence,
  );
}

function timestamp(value: string): number {
  const parsed = new Date(value).getTime();
  return Number.isNaN(parsed) ? 0 : parsed;
}
