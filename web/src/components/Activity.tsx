import { useCallback, useEffect, useState } from "react";

import { api } from "../api";
import { formatDateTime } from "../lib/format";
import { inboxKind, severity } from "../lib/status";
import type { InboxItem, InboxResponse } from "../types";
import {
  BoundaryNote,
  CapabilityBadge,
  EmptyState,
  ErrorLine,
  PageHeader,
  Section,
  Skeleton,
  StatStrip,
  StatusChip,
} from "./ui";

/**
 * 待办：只处理「需要你」收件箱。
 *
 * 运行记录的唯一入口是「运行与 Trace」，审批决策的唯一入口是「审批中心」，
 * 因此这里不再重复这两类明细，只做收件箱聚合与跳转。
 */
export function Activity({
  notify,
  onNavigate,
  onOpenRun,
}: {
  notify: (message: string) => void;
  onNavigate: (view: string) => void;
  onOpenRun: (runId: string) => void;
}) {
  const [inbox, setInbox] = useState<InboxResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setInbox(await api.inbox(50));
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : "待办加载失败";
      setError(message);
      notify(message);
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    void load();
  }, [load]);

  const items = inbox?.items ?? [];
  const groups = (["approval", "question", "failure"] as const).map((kind) => ({
    kind,
    label: inboxKind(kind),
    items: items.filter((item) => item.kind === kind),
  }));
  const pending = items.filter((item) => item.kind === "approval").length;
  const questions = items.filter((item) => item.kind === "question").length;
  const failures = items.filter((item) => item.kind === "failure").length;

  function openItem(item: InboxItem) {
    if (item.kind === "approval") onNavigate("approvals");
    else if (item.run_id) onOpenRun(item.run_id);
  }

  return (
    <>
      <PageHeader
        title="待办"
        subtitle="等待你确认、审批或处理的条目都收在这里，处理完即消失。"
        badge={<CapabilityBadge state="partial" detail="仅聚合收件箱，不含文档/成员变更事件" />}
      />

      <BoundaryNote title="当前可用范围">
        待办只聚合「需要你」收件箱：待审批、等待确认与近期失败。运行明细在「运行与 Trace」，审批决策在「审批中心」，两处不再重复展示。
      </BoundaryNote>

      {error ? <ErrorLine message={error} onRetry={() => void load()} /> : null}

      {loading ? (
        <Section title="待办"><Skeleton lines={8} /></Section>
      ) : items.length === 0 ? (
        <Section title="待办">
          <EmptyState
            title="当前没有需要处理的事项"
            description="新的审批、待确认问题或失败运行会出现在这里。你也可以直接打开 AI 对话开始工作。"
            action={<button className="ipx-button" type="button" onClick={() => onNavigate("chat")}>打开 AI 对话</button>}
          />
        </Section>
      ) : (
        <>
          <StatStrip
            items={[
              { label: "待审批", value: pending, hint: "高风险操作", tone: pending > 0 ? "warn" : "default" },
              { label: "待确认", value: questions, hint: "Agent 需要你回答", tone: questions > 0 ? "warn" : "default" },
              { label: "近期失败", value: failures, hint: "最近 7 天", tone: failures > 0 ? "bad" : "ok" },
            ]}
          />

          {groups.map((group) => (
            <Section
              key={group.kind}
              title={`${group.label}（${group.items.length}）`}
              detail={group.kind === "failure" ? "最近 7 天内失败的运行" : undefined}
            >
              {group.items.length === 0 ? (
                <p className="ipx-small">暂无{group.label.toLowerCase()}事项。</p>
              ) : (
                <ul className="ipx-timeline">
                  {group.items.map((item) => {
                    const level = severity(item.severity);
                    return (
                      <li key={item.id}>
                        <span className={`ipx-timeline-dot tone-${level.tone}`} aria-hidden="true" />
                        <div className="ipx-timeline-body">
                          <div className="ipx-timeline-title">
                            <span>{item.title}</span>
                            <StatusChip tone={level.tone}>{level.label}</StatusChip>
                          </div>
                          <p className="ipx-timeline-meta">
                            {item.subtitle} · {formatDateTime(item.created_at)}
                          </p>
                          <div className="ipx-inline" style={{ marginTop: "var(--ipx-space-1)" }}>
                            <button className="ipx-text-button" type="button" onClick={() => openItem(item)}>
                              {item.kind === "approval" ? "前往审批" : "查看运行"}
                            </button>
                          </div>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </Section>
          ))}
        </>
      )}
    </>
  );
}
