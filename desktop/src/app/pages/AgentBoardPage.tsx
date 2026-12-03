import { Fragment, useCallback, useEffect, useState, type ReactNode } from "react";

import type { AgentConfig, AgentDirectoryEntry, AgentRunSummary, AgentTool, CostEntry, Harness, ModelProfile, ToolApproval, ToolExecution } from "../../types";
import { fmtTime, statusMeta, toast } from "../../ui";
import { client } from "../api";
import { useNavigate } from "../router";

/** 看板是"当前正在发生什么"，所以保持与经典界面一致的轮询节奏。 */
const REFRESH_MS = 20_000;

const NEEDS_STATUSES = new Set(["waiting_approval", "waiting_input", "paused"]);
const WORKING_STATUSES = new Set(["queued", "running", "in_progress"]);
const DONE_STATUSES = new Set(["completed", "succeeded", "failed", "cancelled", "canceled"]);

function isActiveRunStatus(status: string | null | undefined): boolean {
  if (!status) return false;
  return NEEDS_STATUSES.has(status) || WORKING_STATUSES.has(status);
}

function compareTime(a: string | null | undefined, b: string | null | undefined): number {
  const left = a ? new Date(a).getTime() : 0;
  const right = b ? new Date(b).getTime() : 0;
  if (Number.isNaN(left) || Number.isNaN(right)) return 0;
  return left - right;
}

function pendingApprovalsByRun(
  approvals: ToolApproval[],
  executions: ToolExecution[],
): Map<string, ToolApproval[]> {
  const runByExecution = new Map<string, string>();
  for (const execution of executions) {
    if (execution.id && execution.run_id) runByExecution.set(execution.id, execution.run_id);
  }
  const grouped = new Map<string, ToolApproval[]>();
  for (const approval of approvals) {
    if (approval.status !== "pending") continue;
    const runId = approval.execution_id ? runByExecution.get(approval.execution_id) : undefined;
    if (!runId) continue;
    const list = grouped.get(runId) ?? [];
    list.push(approval);
    grouped.set(runId, list);
  }
  return grouped;
}

function latestExecutionByRun(executions: ToolExecution[]): Map<string, ToolExecution> {
  const latest = new Map<string, ToolExecution>();
  for (const execution of executions) {
    if (!execution.run_id) continue;
    const current = latest.get(execution.run_id);
    if (!current || compareTime(execution.created_at, current.created_at) > 0) {
      latest.set(execution.run_id, execution);
    }
  }
  return latest;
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

interface BoardGroups {
  needsRuns: AgentRunSummary[];
  standaloneApprovals: ToolApproval[];
  working: AgentRunSummary[];
  done: AgentRunSummary[];
}

function groupRuns(
  runs: AgentRunSummary[],
  approvals: ToolApproval[],
  executions: ToolExecution[],
): BoardGroups {
  const pendingByRun = pendingApprovalsByRun(approvals, executions);
  const runIds = new Set(runs.map((run) => run.id));
  const runByExecution = new Map<string, string>();
  for (const execution of executions) {
    if (execution.id && execution.run_id) runByExecution.set(execution.id, execution.run_id);
  }
  const needsRuns = runs
    .filter((run) => NEEDS_STATUSES.has(run.status))
    .sort((a, b) => {
      const pendingDiff = Number(pendingByRun.has(b.id)) - Number(pendingByRun.has(a.id));
      return pendingDiff !== 0 ? pendingDiff : compareTime(b.updated_at, a.updated_at);
    });
  const working = runs
    .filter((run) => WORKING_STATUSES.has(run.status))
    .sort((a, b) => compareTime(b.updated_at, a.updated_at));
  const done = runs
    .filter((run) => DONE_STATUSES.has(run.status))
    .sort((a, b) => compareTime(b.updated_at, a.updated_at))
    .slice(0, 20);
  const standaloneApprovals = approvals.filter((approval) => {
    if (approval.status !== "pending") return false;
    const runId = runByExecution.get(approval.execution_id);
    return !runId || !runIds.has(runId);
  });
  return { needsRuns, standaloneApprovals, working, done };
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

const RISK: Record<string, { label: string; tone: string }> = {
  LOW: { label: "低风险", tone: "ok" },
  MEDIUM: { label: "中风险", tone: "" },
  HIGH: { label: "高风险", tone: "warn" },
  CRITICAL: { label: "极高风险", tone: "danger" },
};

function StatusChip({ status }: { status: string }) {
  const { label, tone } = statusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
}

function RiskChip({ level }: { level?: string | null }) {
  const meta = RISK[(level ?? "").toUpperCase()];
  if (!meta) return <span className="chip">{level || "未分级"}</span>;
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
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

function activityText(
  run: AgentRunSummary,
  approvals: ToolApproval[],
  latest: ToolExecution | undefined,
): string {
  if (approvals.length > 0) {
    const tools = approvals.map((approval) => approval.tool_name).join("、");
    return `等待审批：${tools}`;
  }
  if (latest) {
    return latest.status === "running"
      ? `正在执行 ${latest.tool_name}`
      : `最近 ${latest.tool_name} · ${statusMeta(latest.status).label}`;
  }
  if (run.status === "queued") return "排队等待执行";
  if (run.status === "running") return "Agent 正在规划步骤";
  if (run.status === "waiting_approval") return "等待人工审批";
  if (run.status === "waiting_input") return "等待回答 Agent 的追问";
  return statusMeta(run.status).label;
}

function RunCard({
  run,
  approvals,
  latest,
  cost,
  onOpen,
  onApproval,
  onDetail,
}: {
  run: AgentRunSummary;
  approvals: ToolApproval[];
  latest: ToolExecution | undefined;
  cost: { amount: number; currency: string } | undefined;
  onOpen: () => void;
  onApproval: () => void;
  onDetail: () => void;
}) {
  const title = run.question?.trim() || "（无问题描述）";
  const active = isActiveRunStatus(run.status);
  const duration = formatRunDuration(run.created_at, active ? null : run.updated_at);
  const meta = [
    run.agent_name || "自动路由",
    run.knowledge_base_name || "全部知识库",
    run.model || "默认模型",
  ];

  return (
    <article className="agent-card">
      <button
        className="agent-card-main"
        type="button"
        onClick={onOpen}
        aria-label={`查看运行时间线：${title}`}
      >
        <span className="agent-card-head">
          <span className="agent-card-title">{title}</span>
          <StatusChip status={run.status} />
        </span>
        <span className="agent-card-meta">
          {meta.map((item, index) => (
            <Fragment key={index}>
              {index > 0 ? <span className="agent-card-sep">·</span> : null}
              <span>{item}</span>
            </Fragment>
          ))}
        </span>
        <span className="agent-card-stats">
          <span>{run.step_count} 步</span>
          <span>{duration}</span>
          <span>{cost ? formatAmount(cost.amount, cost.currency) : "—"}</span>
        </span>
        <span className="agent-card-activity">{activityText(run, approvals, latest)}</span>
      </button>
      <div className="agent-card-actions">
        <span className="agent-card-time">{fmtTime(run.updated_at)}</span>
        <span className="agent-card-buttons">
          {approvals.length > 0 ? (
            <button className="btn sm" type="button" onClick={onApproval}>
              去审批
            </button>
          ) : null}
          <button className="btn sm" type="button" onClick={onDetail}>
            详情
          </button>
        </span>
      </div>
    </article>
  );
}

function ApprovalCard({ approval, onApproval }: { approval: ToolApproval; onApproval: () => void }) {
  return (
    <article className="agent-card agent-card--approval">
      <div className="agent-card-main agent-card-main--static">
        <span className="agent-card-head">
          <span className="agent-card-title">审批：{approval.tool_name}</span>
          <RiskChip level={approval.risk_level} />
        </span>
        <span className="agent-card-meta">
          <span>{approval.requested_email || approval.requested_by || "未知请求人"}</span>
          <span className="agent-card-sep">·</span>
          <span>{fmtTime(approval.created_at)}</span>
        </span>
        <span className="agent-card-stats">
          <span>执行 {approval.execution_id.slice(0, 8)}</span>
          <span>过期 {fmtTime(approval.expires_at)}</span>
        </span>
        <span className="agent-card-activity">该审批未关联到当前账号最近的运行，请到审批中心处理。</span>
      </div>
      <div className="agent-card-actions">
        <span className="agent-card-time">需要你的决定</span>
        <span className="agent-card-buttons">
          <button className="btn sm" type="button" onClick={onApproval}>
            去审批
          </button>
        </span>
      </div>
    </article>
  );
}

function Column({
  title,
  hint,
  count,
  body,
}: {
  title: string;
  hint: string;
  count: number;
  body: ReactNode;
}) {
  return (
    <section className="agent-col">
      <header className="agent-col-head">
        <div>
          <h2>{title}</h2>
          <p>{hint}</p>
        </div>
        <span className="agent-col-count">{count}</span>
      </header>
      <div className="agent-col-body">{body}</div>
    </section>
  );
}

/**
 * 运行看板。
 *
 * 四路数据、20 秒轮询与三个跳转钩子；标记与经典看板保持一致。
 */
export function AgentBoardPage() {
  const navigate = useNavigate();
  const [agents, setAgents] = useState<AgentDirectoryEntry[]>([]);
  const [selectedAgentId, setSelectedAgentId] = useState<string | null>(null);
  const [agentTools, setAgentTools] = useState<AgentTool[]>([]);
  const [agentConfig, setAgentConfig] = useState<AgentConfig | null>(null);
  const [harnesses, setHarnesses] = useState<Harness[]>([]);
  const [profiles, setProfiles] = useState<ModelProfile[]>([]);
  const [detailTab, setDetailTab] = useState<"overview" | "tools" | "config" | "runs">("overview");
  const [runs, setRuns] = useState<AgentRunSummary[]>([]);
  const [approvals, setApprovals] = useState<ToolApproval[]>([]);
  const [executions, setExecutions] = useState<ToolExecution[]>([]);
  const [costs, setCosts] = useState<CostEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<number | null>(null);

  const load = useCallback(async (alive: () => boolean) => {
    setLoading(true);
    try {
      const [runList, pending, ledger, spend, directory, harnessList, profileList] = await Promise.all([
        client.request<AgentRunSummary[]>("/agent/runs?limit=50"),
        client.request<ToolApproval[]>("/tool-approvals"),
        client.request<ToolExecution[]>("/tool-executions?limit=50"),
        client.request<CostEntry[]>("/costs?limit=100"),
        client.request<AgentDirectoryEntry[]>("/agents/directory"),
        client.request<Harness[]>("/harnesses"),
        client.request<ModelProfile[]>("/model-profiles"),
      ]);
      if (!alive()) return;
      setRuns(runList);
      setApprovals(pending);
      setExecutions(ledger);
      setCosts(spend);
      setAgents(directory);
      setSelectedAgentId((current) => current ?? directory[0]?.id ?? null);
      setHarnesses(harnessList);
      setProfiles(profileList);
      setUpdatedAt(Date.now());
      setError(null);
    } catch (cause) {
      if (alive()) setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (alive()) setLoading(false);
    }
  }, []);

  useEffect(() => {
    let live = true;
    void load(() => live);
    const timer = window.setInterval(() => void load(() => live), REFRESH_MS);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, [load]);

  useEffect(() => {
    if (!selectedAgentId) { setAgentTools([]); setAgentConfig(null); return; }
    let live = true;
    void Promise.all([
      client.request<AgentTool[]>(`/agents/${encodeURIComponent(selectedAgentId)}/tools`),
      client.request<AgentConfig>(`/agents/${encodeURIComponent(selectedAgentId)}/config`),
    ]).then(([tools, config]) => {
      if (!live) return;
      setAgentTools(tools);
      setAgentConfig(config);
    }).catch((cause: unknown) => {
      if (live) toast(cause instanceof Error ? cause.message : String(cause), "error");
    });
    return () => { live = false; };
  }, [selectedAgentId]);

  async function saveAgentConfig(form: HTMLFormElement) {
    const data = new FormData(form);
    if (!selectedAgentId) return;
    try {
      await client.request(`/agents/${encodeURIComponent(selectedAgentId)}`, { method: "PATCH", body: {
        harness_id: String(data.get("harness_id") ?? "") || null,
        model_profile_id: String(data.get("model_profile_id") ?? "") || null,
        max_steps: Number(data.get("max_steps") ?? 8) || 8,
        system_prompt: String(data.get("system_prompt") ?? ""),
      }});
      const fresh = await client.request<AgentConfig>(`/agents/${encodeURIComponent(selectedAgentId)}/config`);
      setAgentConfig(fresh);
      toast(`执行配置已保存为 v${fresh.agent_version}`, "ok");
    } catch (cause) { toast(cause instanceof Error ? cause.message : String(cause), "error"); }
  }

  const { needsRuns, standaloneApprovals, working, done } = groupRuns(runs, approvals, executions);
  const pendingByRun = pendingApprovalsByRun(approvals, executions);
  const latestByRun = latestExecutionByRun(executions);
  const costByRunId = costByRun(costs);
  const needsCount = needsRuns.length + standaloneApprovals.length;
  const empty = runs.length === 0 && approvals.length === 0;
  const selectedAgent = agents.find((agent) => agent.id === selectedAgentId) ?? null;
  const agentRuns = selectedAgent ? runs.filter((run) => run.agent_id === selectedAgent.id).slice(0, 6) : [];

  function cardFor(run: AgentRunSummary) {
    return (
      <RunCard
        key={run.id}
        run={run}
        approvals={pendingByRun.get(run.id) ?? []}
        latest={latestByRun.get(run.id)}
        cost={costByRunId.get(run.id)}
        onOpen={() => navigate("agent-timeline", run.id)}
        onApproval={() => navigate("approvals")}
        onDetail={() => navigate("task-detail", run.id)}
      />
    );
  }

  const needsBody: ReactNode[] = [
    ...needsRuns.map(cardFor),
    ...standaloneApprovals.map((approval) => (
      <ApprovalCard key={approval.id} approval={approval} onApproval={() => navigate("approvals")} />
    )),
  ];

  return (
    <section className="view active agent-board-page" data-panel="agent-board">
      <div className="page-head">
        <div>
          <h1>Agent 目录与协作看板</h1>
          <p>统一管理 Agent 能力、执行配置、工具绑定与运行状态。</p>
        </div>
        <div className="actions">
          <button className="btn" type="button" onClick={() => void load(() => true)}>
            刷新
          </button>
          <button className="btn" type="button" onClick={() => navigate("tasks")}>
            所有任务
          </button>
          <button className="btn primary" type="button" onClick={() => navigate("workspace")}>新建 Agent 任务</button>
        </div>
      </div>

      {error ? <div className="io-block danger admin-error">{error}</div> : null}

      <section className="agent-board-directory panel">
        <header className="agent-board-directory-head">
          <div><span className="agent-board-kicker">AGENT WORKSPACE</span><h2>协作团队</h2><p>查看数字员工能力、当前状态与运行记录，选择一个 Agent 管理详情。</p></div>
          <span className="agent-board-total">{agents.length} 个 Agent</span>
        </header>
        {agents.length ? <div className="agent-board-agent-grid">
          {agents.map((agent, index) => {
            const activeRuns = runs.filter((run) => run.agent_id === agent.id && isActiveRunStatus(run.status));
            const latest = runs.find((run) => run.agent_id === agent.id);
            return <button key={agent.id} type="button" className={`agent-board-agent${selectedAgentId === agent.id ? " is-selected" : ""}`} onClick={() => { setSelectedAgentId(agent.id); setDetailTab("overview"); }}>
              <span className={`agent-board-agent-mark tone-${index % 4}`}>{agent.name.slice(0, 1).toUpperCase()}</span>
              <span className="agent-board-agent-copy"><strong>{agent.name}</strong><small>{agent.description || "企业数字员工"}</small></span>
              <span className={`agent-board-agent-state${activeRuns.length ? " is-running" : ""}`}><i />{activeRuns.length ? "运行中" : agent.status === "active" ? "待命" : agent.status}</span>
              <span className="agent-board-agent-meta">{agent.tool_count} 工具 · {agent.skill_count} 技能 · {agent.run_count} 次运行</span>
              <span className="agent-board-agent-last">{latest ? `${statusMeta(latest.status).label} · ${fmtTime(latest.updated_at)}` : "尚无运行记录"}</span>
            </button>;
          })}
        </div> : <EmptyState title="还没有可用 Agent" hint="先在 IPX Web 中创建 Agent 并绑定工具，创建后会显示在这里。" />}
        {selectedAgent ? <div className="agent-board-detail">
          <header className="agent-board-detail-head"><div><span className="agent-board-kicker">AGENT DETAIL</span><h3>{selectedAgent.name}</h3><p>{selectedAgent.description || "未填写 Agent 描述"}</p></div><button className="btn primary" type="button" onClick={() => navigate("workspace")}>开始对话</button></header>
          <nav className="agent-board-detail-tabs" aria-label="Agent 详情标签">{([['overview','概览'],['tools','工具绑定'],['config','执行配置'],['runs','最近运行']] as const).map(([key,label]) => <button key={key} type="button" className={detailTab === key ? "is-active" : ""} onClick={() => setDetailTab(key)}>{label}{key === "tools" ? ` ${agentTools.length}` : key === "runs" ? ` ${agentRuns.length}` : ""}</button>)}</nav>
          {detailTab === "overview" ? <div className="agent-board-detail-grid"><div className="agent-board-detail-metrics"><span><small>状态</small><strong>{statusMeta(selectedAgent.status).label}</strong></span><span><small>工具</small><strong>{selectedAgent.tool_count}</strong></span><span><small>技能</small><strong>{selectedAgent.skill_count}</strong></span><span><small>累计运行</small><strong>{selectedAgent.run_count}</strong></span></div><p className="agent-board-detail-note">每次运行都会保留当时的 Agent 配置快照。选择“执行配置”可以查看或更新后续运行使用的提示词、Harness 和模型。</p></div> : null}
          {detailTab === "tools" ? <div className="agent-board-tool-list">{agentTools.length ? agentTools.map((tool) => <div key={tool.tool_id}><strong>{tool.name}</strong><small>{tool.description || "无描述"}</small><span>{tool.risk_level || "未分级"}{tool.requires_approval ? " · 需审批" : " · 自动执行"}</span></div>) : <p className="muted-box">该 Agent 暂无可用工具绑定。</p>}</div> : null}
          {detailTab === "config" ? agentConfig ? agentConfig.is_builtin ? <div className="agent-board-detail-note">内置 Agent 使用平台托管配置。提示词：{agentConfig.system_prompt || "（无）"}</div> : <form className="agent-board-config" onSubmit={(event) => { event.preventDefault(); void saveAgentConfig(event.currentTarget); }}><label>Harness<select name="harness_id" defaultValue={agentConfig.harness_id ?? ""}><option value="">内置 native（默认）</option>{harnesses.filter((item) => item.enabled).map((item) => <option key={item.id} value={item.id}>{item.name} · {item.kind}</option>)}</select></label><label>模型 Profile<select name="model_profile_id" defaultValue={agentConfig.model_profile_id ?? ""}><option value="">跟随 Harness / 全局默认</option>{profiles.filter((item) => item.enabled).map((item) => <option key={item.id} value={item.id}>{item.name} · {item.model}</option>)}</select></label><label>最大步数<input type="number" min="1" max="32" name="max_steps" defaultValue={agentConfig.max_steps} /></label><label className="span-2">系统提示词<textarea name="system_prompt" rows={4} defaultValue={agentConfig.system_prompt} maxLength={8000} /></label><button className="btn primary" type="submit">保存并生成新版本</button></form> : <p className="muted-box">正在加载执行配置…</p> : null}
          {detailTab === "runs" ? agentRuns.length ? <div className="agent-board-run-list">{agentRuns.map((run) => <button key={run.id} type="button" onClick={() => navigate("task-detail", run.id)}><span><strong>{run.question || "（无问题描述）"}</strong><small>{run.step_count} 步 · {fmtTime(run.updated_at)}</small></span><StatusChip status={run.status} /></button>)}</div> : <p className="muted-box">该 Agent 尚无运行记录。</p> : null}
        </div> : null}
      </section>

      {empty ? (
        <EmptyState
          title={loading ? "正在读取 Agent 运行…" : "还没有 Agent 运行"}
          hint={
            loading ? "从运行列表、审批与工具执行聚合数据" : "先在任务中心发起一次任务，Board 会自动出现卡片"
          }
          action={
            <button className="btn primary" type="button" onClick={() => navigate("tasks")}>
              去任务中心
            </button>
          }
        />
      ) : (
        <>
          <div className="stat-row">
            <div className="stat-cell">
              <span>需要你处理</span>
              <strong>{needsCount}</strong>
            </div>
            <div className="stat-cell">
              <span>运行中</span>
              <strong>{working.length}</strong>
            </div>
            <div className="stat-cell">
              <span>已结束</span>
              <strong>{done.length}</strong>
            </div>
          </div>

          <div className="agent-board">
            <Column
              title="Needs You"
              hint="等待审批、回答或人工介入"
              count={needsCount}
              body={
                needsBody.length > 0 ? (
                  needsBody
                ) : (
                  <EmptyState title="没有需要你处理的事项" hint="审批与待回答会自动出现在这里" />
                )
              }
            />
            <Column
              title="Working"
              hint="排队中与正在执行的 Agent"
              count={working.length}
              body={
                working.length > 0 ? (
                  working.map(cardFor)
                ) : (
                  <EmptyState title="当前没有运行中的 Agent" hint="从工作台发起任务后会出现在这里" />
                )
              }
            />
            <Column
              title="Done"
              hint="最近结束的运行"
              count={done.length}
              body={
                done.length > 0 ? (
                  done.map(cardFor)
                ) : (
                  <EmptyState title="还没有完成的运行" hint="运行成功、失败或取消后会归档到这里" />
                )
              }
            />
          </div>
        </>
      )}

      <p className="table-foot">
        数据来自运行、审批、工具执行与成本记录 · 只读视图 · 更新于{" "}
        {updatedAt ? fmtTime(new Date(updatedAt).toISOString()) : "—"}
      </p>
    </section>
  );
}
