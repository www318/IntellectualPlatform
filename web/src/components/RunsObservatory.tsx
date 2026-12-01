import { useCallback, useEffect, useMemo, useState } from "react";

import { api } from "../api";
import { formatDateTime, formatMoney } from "../lib/format";
import { costStatus, runKind, runStatus } from "../lib/status";
import type {
  CostEntry,
  ExecutionRun,
  RunEventsResponse,
  RunSpan,
  RunTrace,
} from "../types";
import { ExecutionDiagram } from "./ExecutionDiagram";
import {
  BoundaryNote,
  CapabilityBadge,
  EmptyState,
  ErrorLine,
  JsonBlock,
  PageHeader,
  Section,
  Skeleton,
  StatusChip,
  Tabs,
} from "./ui";

const RUN_KINDS = ["", "agent", "team", "workflow", "collaboration"];
const RUN_STATUSES = ["", "queued", "running", "waiting_approval", "succeeded", "failed", "cancelled"];
const TAB_ITEMS = [
  { id: "overview", label: "概览" },
  { id: "diagram", label: "调用图" },
  { id: "events", label: "事件" },
  { id: "trace", label: "Trace" },
  { id: "cost", label: "成本" },
];

function spanLabel(status: string): string {
  const value = status.toLowerCase();
  if (value === "ok" || value === "succeeded" || value === "success") return "成功";
  if (value === "error" || value === "failed") return "错误";
  if (value === "unset") return "未设置";
  if (value === "pending") return "进行中";
  return status || "未知";
}

function spanDepth(span: RunSpan, index: Map<string, RunSpan>): number {
  let depth = 0;
  let parent = span.parent_span_id;
  const seen = new Set<string>();
  while (parent && index.has(parent) && !seen.has(parent) && depth < 12) {
    seen.add(parent);
    depth += 1;
    parent = index.get(parent)?.parent_span_id ?? null;
  }
  return depth;
}

export function RunsObservatory({
  focusRunId,
  notify,
}: {
  focusRunId?: string | null;
  notify: (message: string) => void;
}) {
  const [runs, setRuns] = useState<ExecutionRun[]>([]);
  const [kind, setKind] = useState("");
  const [status, setStatus] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(focusRunId ?? null);
  const [detail, setDetail] = useState<ExecutionRun | null>(null);
  const [events, setEvents] = useState<RunEventsResponse | null>(null);
  const [traces, setTraces] = useState<RunTrace[]>([]);
  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(null);
  const [spans, setSpans] = useState<RunSpan[]>([]);
  const [costs, setCosts] = useState<CostEntry[]>([]);
  const [tab, setTab] = useState("overview");
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState("");

  const loadRuns = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const rows = await api.runs({ limit: 80, kind: kind || undefined, status: status || undefined });
      setRuns(rows);
      setSelectedId((current) => current && rows.some((row) => row.id === current) ? current : rows[0]?.id ?? null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "运行列表加载失败");
    } finally {
      setLoading(false);
    }
  }, [kind, status]);

  useEffect(() => {
    void loadRuns();
  }, [loadRuns]);

  useEffect(() => {
    if (focusRunId) setSelectedId(focusRunId);
  }, [focusRunId]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      setEvents(null);
      setTraces([]);
      setCosts([]);
      return;
    }
    let cancelled = false;
    setDetailLoading(true);
    void Promise.all([
      api.executionRun(selectedId),
      api.runEvents(selectedId).catch(() => null),
      api.runTraces(selectedId).catch(() => []),
      api.costs({ execution_id: selectedId, limit: 200 }).catch(() => []),
    ])
      .then(([nextDetail, nextEvents, nextTraces, nextCosts]) => {
        if (cancelled) return;
        setDetail(nextDetail);
        setEvents(nextEvents);
        setTab(["succeeded", "failed", "cancelled"].includes(nextDetail.status) ? "diagram" : "overview");
        setTraces(nextTraces);
        setCosts(nextCosts);
        setSelectedTraceId(nextTraces[0]?.trace_id ?? null);
      })
      .catch((reason: unknown) => {
        if (!cancelled) notify(reason instanceof Error ? reason.message : "运行详情加载失败");
      })
      .finally(() => {
        if (!cancelled) setDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId, notify]);

  useEffect(() => {
    if (!selectedId || !detail || ["succeeded", "failed", "cancelled"].includes(detail.status)) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      void Promise.all([api.executionRun(selectedId), api.runEvents(selectedId).catch(() => null)])
        .then(([nextDetail, nextEvents]) => {
          if (cancelled) return;
          setDetail(nextDetail);
          setEvents(nextEvents);
          setRuns((current) => current.map((run) => run.id === nextDetail.id ? { ...run, status: nextDetail.status } : run));
          if (["succeeded", "failed", "cancelled"].includes(nextDetail.status)) setTab("diagram");
        })
        .catch(() => undefined);
    }, 2500);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [selectedId, detail?.status]);

  useEffect(() => {
    if (!selectedTraceId) {
      setSpans([]);
      return;
    }
    let cancelled = false;
    void api.traceSpans(selectedTraceId)
      .then((rows) => {
        if (!cancelled) setSpans(rows);
      })
      .catch(() => {
        if (!cancelled) setSpans([]);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedTraceId]);

  const spanIndex = useMemo(() => new Map(spans.map((span) => [span.span_id, span])), [spans]);
  const traceWindow = useMemo(() => {
    const starts = spans.map((span) => (span.started_at ? new Date(span.started_at).getTime() : NaN)).filter(Number.isFinite);
    const ends = spans
      .map((span) => (span.ended_at ? new Date(span.ended_at).getTime() : span.started_at ? new Date(span.started_at).getTime() : NaN))
      .filter(Number.isFinite);
    if (starts.length === 0 || ends.length === 0) return null;
    const start = Math.min(...starts);
    const end = Math.max(...ends);
    return { start, duration: Math.max(1, end - start) };
  }, [spans]);

  return (
    <>
      <PageHeader
        title="运行与 Trace"
        subtitle="查看每次 Agent、团队、工作流与协作执行的统一运行记录、事件流、调用链与成本。"
        badge={<CapabilityBadge state="partial" detail="Trace 仅覆盖已写入 Span 的运行时" />}
      />

      <BoundaryNote title="当前可用范围">
        运行、事件与成本来自统一执行记录；Trace 已落库，但并非所有运行时都会写入 Span，因此部分运行没有 Trace。Replay、Benchmark 与跨运行对比尚未提供。
      </BoundaryNote>

      <div className="ipx-filter-bar">
        <label className="ipx-field">
          <span className="ipx-field-label">类型</span>
          <select value={kind} onChange={(event) => setKind(event.target.value)}>
            {RUN_KINDS.map((value) => (
              <option value={value} key={value || "all"}>{value ? runKind(value) : "全部类型"}</option>
            ))}
          </select>
        </label>
        <label className="ipx-field">
          <span className="ipx-field-label">状态</span>
          <select value={status} onChange={(event) => setStatus(event.target.value)}>
            {RUN_STATUSES.map((value) => (
              <option value={value} key={value || "all"}>{value ? runStatus(value).label : "全部状态"}</option>
            ))}
          </select>
        </label>
        <button className="ipx-button" type="button" onClick={() => void loadRuns()}>刷新</button>
      </div>

      {error ? <ErrorLine message={error} onRetry={() => void loadRuns()} /> : null}

      {loading ? (
        <Section title="运行列表"><Skeleton lines={8} /></Section>
      ) : runs.length === 0 ? (
        <Section title="运行列表">
          <EmptyState
            title="没有符合条件的运行"
            description="运行会在 Agent 对话、团队执行、工作流或协作运行时产生。调整过滤条件或先发起一次执行。"
          />
        </Section>
      ) : (
        <div className="ipx-split">
          <div className="ipx-table-wrap">
            <table className="ipx-table">
              <thead>
                <tr>
                  <th>运行</th>
                  <th>类型</th>
                  <th>状态</th>
                  <th className="num">Token</th>
                  <th className="num">成本</th>
                  <th>创建时间</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((run) => (
                  <tr
                    key={run.id}
                    className={run.id === selectedId ? "is-selected" : ""}
                    onClick={() => setSelectedId(run.id)}
                  >
                    <td>
                      <button className="ipx-text-button" type="button" title={run.id} onClick={() => setSelectedId(run.id)}>
                        {run.id.slice(0, 8)}
                      </button>
                      {run.question ? <div className="ipx-small">{run.question.slice(0, 40)}</div> : null}
                    </td>
                    <td>{runKind(run.kind)}</td>
                    <td><StatusChip tone={runStatus(run.status).tone}>{runStatus(run.status).label}</StatusChip></td>
                    <td className="num">{run.total_prompt_tokens + run.total_completion_tokens}</td>
                    <td className="num">{formatMoney(run.total_cost_usd)}</td>
                    <td className="nowrap">{formatDateTime(run.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <aside className="ipx-detail-panel">
            {detailLoading ? (
              <Skeleton lines={8} />
            ) : !detail ? (
              <p className="ipx-muted">选择左侧运行查看详情。</p>
            ) : (
              <>
                <h2>运行 {detail.id.slice(0, 8)}</h2>
                <div className="ipx-inline" style={{ marginBottom: "var(--ipx-space-3)" }}>
                  <StatusChip tone={runStatus(detail.status).tone}>{runStatus(detail.status).label}</StatusChip>
                  <span className="ipx-small">{runKind(detail.kind)} · {formatDateTime(detail.created_at)}</span>
                </div>

                <Tabs items={TAB_ITEMS} active={tab} onChange={setTab} label="运行详情" />

                {tab === "overview" ? (
                  <>
                    <dl className="ipx-kv">
                      <dt>权限模式</dt>
                      <dd>{detail.permission_mode || "默认"}</dd>
                      <dt>开始时间</dt>
                      <dd>{formatDateTime(detail.started_at)}</dd>
                      <dt>完成时间</dt>
                      <dd>{formatDateTime(detail.completed_at)}</dd>
                      <dt>Prompt Token</dt>
                      <dd>{detail.total_prompt_tokens}</dd>
                      <dt>Completion Token</dt>
                      <dd>{detail.total_completion_tokens}</dd>
                      <dt>成本</dt>
                      <dd>{formatMoney(detail.total_cost_usd)}</dd>
                      <dt>Event 序号</dt>
                      <dd>{detail.next_sequence}</dd>
                    </dl>
                    {detail.question ? (
                      <div className="ipx-detail-section">
                        <h3>问题</h3>
                        <p className="ipx-muted">{detail.question}</p>
                      </div>
                    ) : null}
                    {detail.answer ? (
                      <div className="ipx-detail-section">
                        <h3>回答</h3>
                        <p className="ipx-muted">{detail.answer}</p>
                      </div>
                    ) : null}
                    {detail.error ? (
                      <div className="ipx-detail-section">
                        <h3>错误</h3>
                        <p className="ipx-alert">{detail.error}</p>
                      </div>
                    ) : null}
                  </>
                ) : null}

                {tab === "events" ? (
                  !events || events.events.length === 0 ? (
                    <p className="ipx-small">该运行没有记录事件。</p>
                  ) : (
                    <ul className="ipx-timeline">
                      {events.events.map((event) => (
                        <li key={event.event_id}>
                          <span className="ipx-timeline-dot" aria-hidden="true" />
                          <div className="ipx-timeline-body">
                            <div className="ipx-timeline-title">
                              <span className="ipx-strong">{event.event_type}</span>
                              <span className="ipx-timeline-meta">#{event.aggregate_version} · {formatDateTime(event.occurred_at)}</span>
                            </div>
                            <JsonBlock value={event.payload} summary="事件负载" />
                          </div>
                        </li>
                      ))}
                    </ul>
                  )
                ) : null}

                {tab === "diagram" ? (
                  <ExecutionDiagram run={detail} events={events?.events ?? []} />
                ) : null}

                {tab === "trace" ? (
                  traces.length === 0 ? (
                    <EmptyState
                      title="该运行没有 Trace"
                      description="Trace 存储已启用，但并非所有运行时都会写入 Span。Agent 运行时才会产生调用链。"
                    />
                  ) : (
                    <>
                      <div className="ipx-filter-bar">
                        <label className="ipx-field">
                          <span className="ipx-field-label">Trace</span>
                          <select value={selectedTraceId ?? ""} onChange={(event) => setSelectedTraceId(event.target.value)}>
                            {traces.map((trace) => (
                              <option value={trace.trace_id} key={trace.id}>
                                {trace.trace_id.slice(0, 12)} · {trace.status}
                              </option>
                            ))}
                          </select>
                        </label>
                      </div>
                      {spans.length === 0 ? (
                        <p className="ipx-small">该 Trace 没有 Span 记录。</p>
                      ) : (
                        <div className="ipx-waterfall">
                          {spans.map((span) => {
                            const depth = spanDepth(span, spanIndex);
                            const start = span.started_at ? new Date(span.started_at).getTime() : null;
                            const end = span.ended_at ? new Date(span.ended_at).getTime() : start;
                            const duration = start !== null && end !== null ? Math.max(0, end - start) : null;
                            const left = traceWindow && start !== null ? ((start - traceWindow.start) / traceWindow.duration) * 100 : 0;
                            const width = traceWindow && duration !== null ? Math.max(1, (duration / traceWindow.duration) * 100) : 100;
                            return (
                              <div className="ipx-waterfall-row" key={span.id}>
                                <div className="ipx-waterfall-name" style={{ paddingLeft: `calc(var(--ipx-space-3) * ${depth})` }} title={span.name}>
                                  <code>{span.span_type}</code>
                                  {span.name}
                                </div>
                                <div className="ipx-bar-track">
                                  <div
                                    className={`ipx-bar${span.status.toLowerCase() === "error" ? " is-error" : ""}`}
                                    style={{ marginLeft: `${Math.min(99, Math.max(0, left))}%`, width: `${Math.min(100 - Math.min(99, Math.max(0, left)), width)}%` }}
                                    title={`${spanLabel(span.status)}${duration !== null ? ` · ${duration} ms` : ""}`}
                                  />
                                </div>
                                <div className="ipx-waterfall-time">{duration !== null ? `${duration} ms` : "—"}</div>
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </>
                  )
                ) : null}

                {tab === "cost" ? (
                  costs.length === 0 ? (
                    <p className="ipx-small">该运行没有成本条目；可能尚未计价或模型未配置价格。</p>
                  ) : (
                    <table className="ipx-table">
                      <thead>
                        <tr><th>类型</th><th className="num">数量</th><th className="num">单价</th><th className="num">金额</th><th>状态</th></tr>
                      </thead>
                      <tbody>
                        {costs.map((entry) => (
                          <tr key={entry.id}>
                            <td>{entry.cost_type}</td>
                            <td className="num">{entry.quantity}</td>
                            <td className="num">{entry.unit_price}</td>
                            <td className="num">{formatMoney(entry.amount, entry.currency)}</td>
                            <td>{costStatus(entry.calculation_status).label}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )
                ) : null}
              </>
            )}
          </aside>
        </div>
      )}
    </>
  );
}
