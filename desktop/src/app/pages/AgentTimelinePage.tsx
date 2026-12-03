import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";

import type {
  AgentRunDetail,
  AgentRunSummary,
  AgentToolExecution,
  AgentToolLedger,
  CostEntry,
  GuidanceFinding,
  GuidanceScanReport,
  RunEventItem,
} from "../../types";
import { fmtDuration, fmtTime, statusMeta } from "../../ui";
import { client } from "../api";
import { useNavigate } from "../router";

interface Envelope {
  event_id?: string;
  event_type?: string;
  tenant_id?: string;
  source?: string;
  aggregate_id?: string;
  aggregate_version?: number;
  occurred_at?: string;
  payload?: Record<string, unknown>;
}

function toItem(envelope: Envelope, sequence: number): RunEventItem {
  return {
    event_id: envelope.event_id ?? `local-${sequence}`,
    event_type: envelope.event_type ?? "event",
    tenant_id: envelope.tenant_id ?? "",
    source: envelope.source ?? "ipx.execution",
    aggregate_id: envelope.aggregate_id ?? "",
    aggregate_version: envelope.aggregate_version ?? sequence,
    occurred_at: envelope.occurred_at ?? "",
    payload: envelope.payload ?? {},
  };
}

const NEEDS_STATUSES = new Set(["waiting_approval", "waiting_input", "paused"]);
const WORKING_STATUSES = new Set(["queued", "running", "in_progress"]);

function isActiveRunStatus(status: string | null | undefined): boolean {
  if (!status) return false;
  return NEEDS_STATUSES.has(status) || WORKING_STATUSES.has(status);
}

function formatAmount(amount: number, currency: string): string {
  if (!Number.isFinite(amount) || amount <= 0) return "—";
  const symbol =
    currency === "CNY" || currency === "RMB" || currency === "¥"
      ? "¥"
      : currency === "USD"
        ? "$"
        : currency === "EUR"
          ? "€"
          : currency
            ? `${currency} `
            : "¥";
  return `${symbol}${amount.toFixed(amount >= 100 ? 0 : 2)}`;
}

function formatRunDuration(
  start: string | null | undefined,
  end: string | null | undefined,
  now: number = Date.now(),
): string {
  if (!start) return "—";
  const from = new Date(start).getTime();
  if (Number.isNaN(from)) return "—";
  const to = end ? new Date(end).getTime() : now;
  if (Number.isNaN(to) || to < from) return "—";
  const ms = to - from;
  if (ms < 1000) return `${Math.max(0, Math.round(ms))}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  const minutes = Math.floor(ms / 60_000);
  const seconds = Math.round((ms % 60_000) / 1000);
  if (minutes < 60) return `${minutes}m${String(seconds).padStart(2, "0")}s`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h${String(minutes % 60).padStart(2, "0")}m`;
}

function costByRun(costs: CostEntry[]): Map<string, { amount: number; currency: string }> {
  const totals = new Map<string, { amount: number; currency: string }>();
  for (const entry of costs) {
    if (!entry.agent_run_id) continue;
    const current = totals.get(entry.agent_run_id) ?? { amount: 0, currency: entry.currency || "" };
    current.amount += Number(entry.amount) || 0;
    if (!current.currency && entry.currency) current.currency = entry.currency;
    totals.set(entry.agent_run_id, current);
  }
  return totals;
}

function usageTotals(events: RunEventItem[]): { prompt: number; completion: number; total: number } {
  let prompt = 0;
  let completion = 0;
  for (const event of events) {
    if (event.event_type !== "execution.usage.reported") continue;
    prompt += Number(event.payload?.prompt_tokens) || 0;
    completion += Number(event.payload?.completion_tokens) || 0;
  }
  return { prompt, completion, total: prompt + completion };
}

const EVENT_LABELS: Record<string, string> = {
  "execution.run.started": "开始执行",
  "execution.run.waiting_approval": "等待审批",
  "execution.run.waiting_input": "等待回答",
  "execution.run.succeeded": "执行成功",
  "execution.run.failed": "执行失败",
  "execution.run.cancelled": "已取消",
  "execution.step.started": "步骤开始",
  "execution.step.succeeded": "步骤成功",
  "execution.step.failed": "步骤失败",
  "execution.step.skipped": "步骤跳过",
  "execution.step.waiting_approval": "步骤等待审批",
  "execution.step.waiting_input": "步骤等待回答",
  "execution.step.cancelled": "步骤取消",
  "execution.question.asked": "Agent 提问",
  "execution.question.answered": "已回答",
  "execution.tool.started": "调用工具",
  "execution.tool.succeeded": "工具成功",
  "execution.tool.failed": "工具失败",
  "execution.plan.created": "生成计划",
  "execution.answer.ready": "答案就绪",
  "execution.usage.reported": "用量上报",
  "execution.message.created": "消息",
  "execution.harness.started": "启动 Harness",
  "execution.team.started": "团队开始",
  "execution.team.task.started": "团队任务开始",
  "execution.team.task.succeeded": "团队任务成功",
  "execution.team.task.failed": "团队任务失败",
  "execution.team.succeeded": "团队成功",
  "execution.team.failed": "团队失败",
  "execution.team.cancelled": "团队取消",
};

function eventLabel(type: string): string {
  return EVENT_LABELS[type] ?? type.replace(/^execution\./, "");
}

function clipText(value: string, max: number): string {
  return value.length > max ? `${value.slice(0, max)}…` : value;
}

function eventSummary(event: RunEventItem): string {
  const payload = event.payload ?? {};
  const parts: string[] = [];
  if (payload.tool) parts.push(String(payload.tool));
  if (payload.step_id) parts.push(`步骤 ${String(payload.step_id)}`);
  if (Array.isArray(payload.steps)) parts.push(`${payload.steps.length} 个计划步骤`);
  if (typeof payload.latency_ms === "number") parts.push(`${payload.latency_ms} ms`);
  if (event.event_type === "execution.usage.reported") {
    const prompt = Number(payload.prompt_tokens) || 0;
    const completion = Number(payload.completion_tokens) || 0;
    if (payload.model) parts.push(String(payload.model));
    if (prompt + completion > 0) parts.push(`${prompt} / ${completion} tokens`);
  }
  if (payload.question) parts.push(clipText(String(payload.question), 90));
  if (typeof payload.answer === "string") parts.push(`${payload.answer.length} 字答案`);
  if (payload.error) parts.push(clipText(String(payload.error), 100));
  return parts.join(" · ");
}

function runTone(status: string): string {
  if (status === "failed" || status === "cancelled" || status === "canceled") return "error";
  if (status === "waiting_approval" || status === "waiting_input" || status === "paused") return "waiting";
  if (status === "queued" || status === "running" || status === "in_progress") return "running";
  return "done";
}

function eventTone(type: string): string {
  if (/failed|error|cancelled/.test(type)) return "failed";
  if (/waiting/.test(type)) return "waiting";
  if (/succeeded|completed|answer\.ready/.test(type)) return "done";
  return "";
}

function StatusChip({ status }: { status: string }) {
  const { label, tone } = statusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
}

function EmptyState({ title, hint, action }: { title: string; hint: string; action?: ReactNode }) {
  return (
    <div className="empty">
      <div className="empty-mark">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
          <path d="M4 6h16M4 12h16M4 18h10" />
        </svg>
      </div>
      <strong>{title}</strong>
      <p>{hint}</p>
      {action ? <div className="empty-actions">{action}</div> : null}
    </div>
  );
}

function RunList({
  runs,
  runId,
  onPick,
}: {
  runs: AgentRunSummary[];
  runId: string | null;
  onPick: (id: string) => void;
}) {
  if (runs.length === 0) {
    return <div className="agent-run-list-empty">还没有运行记录</div>;
  }
  return (
    <>
      {runs.map((run) => {
        const title = run.question?.trim() || run.id.slice(0, 8);
        return (
          <button
            key={run.id}
            className={`agent-run-item${run.id === runId ? " active" : ""}`}
            type="button"
            onClick={() => onPick(run.id)}
          >
            <span className={`agent-run-dot ${runTone(run.status)}`} aria-hidden="true"></span>
            <span className="agent-run-main">
              <span className="agent-run-title">{title}</span>
              <span className="agent-run-sub">
                {run.agent_name || "自动路由"} · {fmtTime(run.updated_at)}
              </span>
            </span>
          </button>
        );
      })}
    </>
  );
}

function currentActivity(detail: AgentRunDetail | null, events: RunEventItem[]): string {
  const pending = detail?.steps.find((step) =>
    ["running", "waiting_approval", "waiting_input", "paused"].includes(step.status),
  );
  if (pending) {
    return `${pending.tool_name} · ${statusMeta(pending.status).label}`;
  }
  const latest = [...events].sort((a, b) => b.aggregate_version - a.aggregate_version)[0];
  if (latest) {
    const summary = eventSummary(latest);
    return `${eventLabel(latest.event_type)}${summary ? ` · ${summary}` : ""}`;
  }
  if (detail) return `已结束 · ${statusMeta(detail.status).label}`;
  return "等待事件";
}

function EventsPanel({ events }: { events: RunEventItem[] }) {
  if (events.length === 0) {
    return <div className="muted-box">该运行还没有持久化事件，运行中会自动刷新。</div>;
  }
  const ordered = [...events].sort((a, b) => a.aggregate_version - b.aggregate_version).slice(-200);
  return (
    <div className="agent-event-list">
      {ordered.map((event) => {
        const summary = eventSummary(event);
        const time = new Date(event.occurred_at).toLocaleTimeString("zh-CN", { hour12: false });
        return (
          <div key={event.event_id} className={`agent-event ${eventTone(event.event_type)}`}>
            <span className="agent-event-time">{time}</span>
            <span className="agent-event-dot" aria-hidden="true"></span>
            <span className="agent-event-body">
              <span className="agent-event-title">
                {eventLabel(event.event_type)}
                <span className="agent-event-seq">#{event.aggregate_version}</span>
              </span>
              {summary ? <span className="agent-event-sub">{summary}</span> : null}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function StepsPanel({ detail }: { detail: AgentRunDetail | null }) {
  const steps = detail ? [...detail.steps].sort((a, b) => a.step_index - b.step_index) : [];
  if (steps.length === 0) {
    return <div className="muted-box">暂无工具步骤记录。</div>;
  }
  return (
    <table className="tbl admin-table">
      <thead>
        <tr>
          <th>#</th>
          <th>工具</th>
          <th>状态</th>
          <th>耗时</th>
          <th>错误</th>
        </tr>
      </thead>
      <tbody>
        {steps.map((step) => (
          <tr key={step.step_index}>
            <td className="mono">{step.step_index}</td>
            <td className="mono">{step.tool_name}</td>
            <td>
              <StatusChip status={step.status} />
            </td>
            <td className="mono">{fmtDuration(step.created_at, step.completed_at)}</td>
            <td>{step.error ? step.error.slice(0, 120) : "—"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function argumentSummary(execution: AgentToolExecution): string {
  return Object.entries(execution.arguments)
    .map(([key, value]) => `${key}=${value}`)
    .join(" · ");
}

function ReconcileForm({
  runId,
  execution,
  onSubmit,
}: {
  runId: string;
  execution: AgentToolExecution;
  onSubmit: (event: FormEvent<HTMLFormElement>, executionId: string) => void;
}) {
  return (
    <form
      className="admin-form tool-reconcile"
      data-form="tool-reconcile"
      data-run-id={runId}
      data-execution-id={execution.id}
      onSubmit={(event) => onSubmit(event, execution.id)}
    >
      <label className="span-2">
        核对依据
        <textarea
          name="note"
          rows={2}
          required
          minLength={4}
          maxLength={1000}
          placeholder="例如：飞书回执显示消息已送达；或远端日志没有这次请求"
        ></textarea>
      </label>
      <label className="span-2">
        核对结论
        <select name="outcome">
          <option value="succeeded">确认已成功（远端已生效，重放这条回执）</option>
          <option value="no_side_effect">确认无副作用（可安全重试这次调用）</option>
        </select>
      </label>
      <div className="admin-form-actions">
        <button className="btn primary" type="submit">
          提交核对
        </button>
      </div>
      <p className="admin-hint">核对会写入审计；确认无副作用后删除调用声明，让重试可以重新执行这一步。</p>
    </form>
  );
}

function LedgerItem({
  runId,
  execution,
  onSubmit,
}: {
  runId: string;
  execution: AgentToolExecution;
  onSubmit: (event: FormEvent<HTMLFormElement>, executionId: string) => void;
}) {
  const uncertain = execution.status === "STARTED" || execution.status === "UNCERTAIN";
  const args = argumentSummary(execution);
  const reconciliation = execution.reconciliation;
  return (
    <li className={`tool-ledger-item${uncertain ? " uncertain" : ""}`}>
      <div className="tool-ledger-head">
        <span className="tool-ledger-step mono">{execution.tool_call_id || execution.tool_name}</span>
        <b className="mono">{execution.tool_name}</b>
        <StatusChip status={execution.status} />
        <span className="tool-ledger-time">{fmtTime(execution.updated_at || execution.created_at)}</span>
      </div>
      <div className="tool-ledger-meta">
        <span>
          幂等键 <code>{execution.idempotency_key.slice(0, 16)}…</code>
        </span>
        <span>
          参数指纹 <code>{execution.arguments_sha256.slice(0, 12)}…</code>
        </span>
        <span>尝试 {execution.attempt_count} 次</span>
      </div>
      {args ? (
        <div className="tool-ledger-line">
          参数{" "}
          <code>
            {args.slice(0, 300)}
            {args.length > 300 ? "…" : ""}
          </code>
        </div>
      ) : null}
      {execution.error ? <div className="tool-ledger-line danger">{execution.error.slice(0, 240)}</div> : null}
      {execution.result_summary ? (
        <div className="tool-ledger-line">
          回执 <code>{execution.result_summary}</code>
        </div>
      ) : null}
      {reconciliation ? (
        <div className="tool-ledger-line">
          人工核对 · {reconciliation.outcome === "succeeded" ? "确认已成功" : "确认无副作用"} ·{" "}
          {reconciliation.note} · {fmtTime(reconciliation.at)}
        </div>
      ) : null}
      {uncertain ? <ReconcileForm runId={runId} execution={execution} onSubmit={onSubmit} /> : null}
    </li>
  );
}

function LedgerPanel({
  ledger,
  runId,
  onSubmit,
}: {
  ledger: AgentToolLedger | null;
  runId: string | null;
  onSubmit: (event: FormEvent<HTMLFormElement>, executionId: string) => void;
}) {
  const executions = ledger?.executions ?? [];
  if (!runId) return <div className="muted-box">选择运行后查看工具执行账本。</div>;
  if (executions.length === 0) {
    return <div className="muted-box">没有待核对或已记录的工具调用。</div>;
  }
  return (
    <ul className="tool-ledger">
      {executions.map((execution) => (
        <LedgerItem key={execution.id} runId={runId} execution={execution} onSubmit={onSubmit} />
      ))}
    </ul>
  );
}

function GuidanceVerify({ events }: { events: RunEventItem[] }) {
  const verifyEvents = events.filter((event) => event.event_type === "guidance.verify");
  if (verifyEvents.length === 0) return null;

  const findings: GuidanceFinding[] = [];
  let limits = "";
  for (const event of verifyEvents) {
    const payload = (event.payload ?? {}) as Partial<GuidanceScanReport>;
    if (Array.isArray(payload.findings)) {
      for (const item of payload.findings) {
        if (item && typeof item === "object") findings.push(item as GuidanceFinding);
      }
    }
    if (typeof payload.limits === "string" && payload.limits) limits = payload.limits;
  }

  const severityTone = (severity: string): string => {
    if (severity === "error") return " danger";
    if (severity === "warning") return " warn";
    return "";
  };

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>规范检查</h2>
        <span className="more">
          {findings.length} 条发现 · {verifyEvents.length} 次检查
        </span>
      </div>
      <div className="panel-body">
        {findings.length === 0 ? (
          <div className="muted-box">已完成规范检查，未发现规则包中的确定性问题。</div>
        ) : (
          <table className="tbl guidance-findings">
            <thead>
              <tr>
                <th>规则</th>
                <th>级别</th>
                <th>位置</th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              {findings.map((finding, index) => (
                <tr key={`${finding.rule_id}-${index}`}>
                  <td className="mono">{finding.rule_id}</td>
                  <td>
                    <span className={`chip${severityTone(finding.severity)}`}>{finding.severity}</span>
                  </td>
                  <td className="mono">
                    {finding.file ?? "—"}
                    {typeof finding.line === "number" ? `:${finding.line}` : ""}
                  </td>
                  <td>
                    {finding.message ?? ""}
                    {finding.fix_hint ? <span className="guidance-fix">建议：{finding.fix_hint}</span> : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="table-foot">
          {limits || "静态启发式检查，仅覆盖规则包中的确定性模式，不是完整代码审计"}
        </p>
      </div>
    </section>
  );
}

function DetailPanel({
  runs,
  runId,
  detail,
  ledger,
  events,
  terminal,
  costs,
  loading,
  error,
  onRetry,
  onDetail,
  onSubmitReconcile,
}: {
  runs: AgentRunSummary[];
  runId: string | null;
  detail: AgentRunDetail | null;
  ledger: AgentToolLedger | null;
  events: RunEventItem[];
  terminal: boolean;
  costs: CostEntry[];
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  onDetail: () => void;
  onSubmitReconcile: (event: FormEvent<HTMLFormElement>, executionId: string) => void;
}) {
  const summary = runs.find((run) => run.id === runId);
  const title = summary?.question?.trim() || detail?.question?.trim() || "（无问题描述）";
  const status = detail?.status ?? summary?.status ?? "";
  const active = isActiveRunStatus(status);
  const tokens = usageTotals(events);
  const cost = runId ? costByRun(costs).get(runId) : undefined;
  const steps = detail?.steps.length ?? summary?.step_count ?? 0;
  const duration = formatRunDuration(summary?.created_at, active ? null : summary?.updated_at);
  const uncertain = ledger?.uncertain_count ?? 0;
  const retryable = ["failed", "cancelled", "canceled", "dispatch_failed"].includes(status);

  return (
    <div className="agent-timeline-main">
      <div className="agent-timeline-head">
        <div className="agent-timeline-title">
          <h2>{title}</h2>
          <p>
            {(runId ?? "").slice(0, 8)} · {summary?.agent_name || "自动路由"} ·{" "}
            {summary?.model || "平台默认模型"} · {summary?.knowledge_base_name || "全部知识库"}
            {summary ? ` · ${fmtTime(summary.created_at)}` : ""}
          </p>
        </div>
        <div className="agent-timeline-actions">
          {status ? <StatusChip status={status} /> : null}
          {retryable && runId ? (
            <button
              className="btn sm"
              type="button"
              onClick={onRetry}
              disabled={uncertain > 0}
              title={uncertain > 0 ? "先核对结果不确定的工具调用" : "从计划检查点继续"}
            >
              重试运行
            </button>
          ) : null}
          <button className="btn sm" type="button" onClick={onDetail}>
            任务详情
          </button>
        </div>
      </div>

      {error ? <div className="io-block danger admin-error">{error}</div> : null}

      {loading && !detail ? (
        <div className="muted-box">正在读取运行详情与事件…</div>
      ) : (
        <>
          <div className="agent-metrics">
            <div className="agent-metric">
              <span>总耗时</span>
              <strong>{duration}</strong>
            </div>
            <div className="agent-metric">
              <span>步骤</span>
              <strong>{steps}</strong>
            </div>
            <div className="agent-metric">
              <span>Token</span>
              <strong>{tokens.total > 0 ? tokens.total.toLocaleString("zh-CN") : "—"}</strong>
            </div>
            <div className="agent-metric">
              <span>成本</span>
              <strong>{cost ? formatAmount(cost.amount, cost.currency) : "—"}</strong>
            </div>
          </div>

          <div className="agent-current">
            <span className="agent-current-label">当前活动</span>
            <span className="agent-current-text">{currentActivity(detail, events)}</span>
            <span className="agent-current-state">{terminal ? "事件流已结束" : "实时刷新中"}</span>
          </div>

          <section className="panel">
            <div className="panel-head">
              <h2>执行事件</h2>
              <span className="more">{events.length} 条</span>
            </div>
            <div className="panel-body">
              <EventsPanel events={events} />
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>步骤</h2>
              <span className="more">{steps} 步</span>
            </div>
            <div className="panel-body admin-table-wrap">
              <StepsPanel detail={detail} />
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>工具执行账本</h2>
              <span className="more">{uncertain > 0 ? `${uncertain} 条待核对` : "无待核对调用"}</span>
            </div>
            <div className="panel-body">
              <LedgerPanel ledger={ledger} runId={runId} onSubmit={onSubmitReconcile} />
            </div>
          </section>

          <GuidanceVerify events={events} />

          {detail?.error ? (
            <section className="panel">
              <div className="panel-head">
                <h2>失败原因</h2>
              </div>
              <div className="panel-body">
                <div className="io-block danger">{detail.error}</div>
              </div>
            </section>
          ) : null}

          {detail?.answer ? (
            <section className="panel">
              <div className="panel-head">
                <h2>答案摘要</h2>
                <span className="more">{detail.answer.length} 字</span>
              </div>
              <div className="panel-body">
                <div className="io-block">
                  {detail.answer.length > 600 ? `${detail.answer.slice(0, 600)}…` : detail.answer}
                </div>
              </div>
            </section>
          ) : null}
        </>
      )}
    </div>
  );
}

/**
 * 运行时间线。
 *
 * 左侧运行列表 + 右侧执行时序；React 负责选中的 run、详情/账本/事件流三路加载、
 * 重试、核对与跳转。
 */
export function AgentTimelinePage({ runId }: { runId: string | null }) {
  const navigate = useNavigate();
  const [runs, setRuns] = useState<AgentRunSummary[]>([]);
  const [detail, setDetail] = useState<AgentRunDetail | null>(null);
  const [ledger, setLedger] = useState<AgentToolLedger | null>(null);
  const [events, setEvents] = useState<RunEventItem[]>([]);
  const [costs, setCosts] = useState<CostEntry[]>([]);
  const [terminal, setTerminal] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<number | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    client
      .request<AgentRunSummary[]>("/agent/runs?limit=50")
      .then((rows) => {
        if (!alive) return;
        setRuns(rows);
        setUpdatedAt(Date.now());
        setError(null);
      })
      .catch((cause: unknown) => {
        if (alive) setError(cause instanceof Error ? cause.message : String(cause));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [reloadKey]);

  useEffect(() => {
    if (!runId) {
      setDetail(null);
      setLedger(null);
      setCosts([]);
      setEvents([]);
      setTerminal(false);
      return;
    }
    let alive = true;
    setEvents([]);
    setTerminal(false);
    void Promise.all([
      client.request<AgentRunDetail>(`/agent/runs/${encodeURIComponent(runId)}`),
      client.request<AgentToolLedger>(`/agent/runs/${encodeURIComponent(runId)}/tool-executions`),
      client.request<CostEntry[]>("/costs?limit=200"),
    ])
      .then(([runDetail, toolLedger, entries]) => {
        if (!alive) return;
        setDetail(runDetail);
        setLedger(toolLedger);
        setCosts(entries.filter((entry) => entry.agent_run_id === runId));
      })
      .catch((cause: unknown) => {
        if (alive) setError(cause instanceof Error ? cause.message : String(cause));
      });
    return () => {
      alive = false;
    };
  }, [runId, reloadKey]);

  useEffect(() => {
    if (!runId) return;
    const controller = new AbortController();
    let alive = true;
    let sequence = 0;
    void (async () => {
      try {
        for await (const frame of client.stream(
          `/runs/${encodeURIComponent(runId)}/events?after=0`,
          { signal: controller.signal },
        )) {
          if (!alive) break;
          let envelope: Envelope;
          try {
            envelope = JSON.parse(frame.data) as Envelope;
          } catch {
            continue;
          }
          sequence += 1;
          const item = toItem(envelope, sequence);
          setEvents((previous) => [...previous, item]);
          if (item.event_type === "done") setTerminal(true);
        }
      } catch {
        if (alive) setTerminal(true);
      }
    })();
    return () => {
      alive = false;
      controller.abort();
    };
  }, [runId, reloadKey]);

  const retry = useCallback(async (id: string) => {
    try {
      await client.request(`/agent/runs/${encodeURIComponent(id)}/retry`, { method: "POST" });
      setReloadKey((key) => key + 1);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }, []);

  async function submitReconcile(event: FormEvent<HTMLFormElement>, executionId: string) {
    event.preventDefault();
    if (!runId) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    const note = String(data.get("note") ?? "").trim();
    const outcome = String(data.get("outcome") ?? "succeeded") as "succeeded" | "no_side_effect";
    try {
      await client.request(
        `/agent/runs/${encodeURIComponent(runId)}/tool-executions/${encodeURIComponent(executionId)}/reconcile`,
        { method: "POST", body: { outcome, note } },
      );
      setReloadKey((key) => key + 1);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }

  return (
    <section className="view active" data-panel="agent-timeline">
      <div className="page-head">
        <div>
          <h1>Agent Timeline</h1>
          <p>单个 Agent Run 的执行历史、当前活动与资源消耗；数据来自运行事件与成本记录。</p>
        </div>
        <div className="actions">
          <button className="btn" type="button" onClick={() => setReloadKey((key) => key + 1)}>
            刷新
          </button>
          <button className="btn" type="button" onClick={() => navigate("tasks")}>
            任务列表
          </button>
        </div>
      </div>

      {runs.length === 0 && error ? <div className="io-block danger admin-error">{error}</div> : null}

      {runs.length === 0 ? (
        <EmptyState
          title={loading ? "正在读取运行列表…" : "还没有运行记录"}
          hint={loading ? "正在请求最近 50 条 Agent 运行" : "先在任务中心发起一次任务，再回来查看时间线"}
          action={
            <button className="btn primary" type="button" onClick={() => navigate("tasks")}>
              去任务中心
            </button>
          }
        />
      ) : (
        <div className="agent-timeline">
          <aside className="agent-run-list" aria-label="最近运行">
            <div className="agent-run-list-head">
              <span>最近运行</span>
              <span>{runs.length}</span>
            </div>
            <RunList
              runs={runs}
              runId={runId}
              onPick={(id) => navigate("agent-timeline", id)}
            />
          </aside>
          {runId ? (
            <DetailPanel
              runs={runs}
              runId={runId}
              detail={detail}
              ledger={ledger}
              events={events}
              terminal={terminal}
              costs={costs}
              loading={loading}
              error={error}
              onRetry={() => void retry(runId)}
              onDetail={() => navigate("task-detail", runId)}
              onSubmitReconcile={(event, executionId) => void submitReconcile(event, executionId)}
            />
          ) : (
            <div className="agent-timeline-main">
              <EmptyState title="选择一条运行" hint="从左侧选择运行后查看事件与资源消耗" />
            </div>
          )}
        </div>
      )}

      <p className="table-foot">
        只读视图 · 运行中每 8 秒刷新 · 更新于{" "}
        {updatedAt ? fmtTime(new Date(updatedAt).toISOString()) : "—"}
      </p>
    </section>
  );
}
