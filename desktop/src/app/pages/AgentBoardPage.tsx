import { Fragment, useCallback, useEffect, useState, type ReactNode } from "react";

import type { AgentConfig, AgentDirectoryEntry, AgentRunSummary, AgentTool, CostEntry, Harness, ModelProfile, ToolApproval, ToolExecution } from "../../types";
import { fmtTime, runStatusMeta, statusMeta, toast } from "../../ui";
import { client } from "../api";
import { useNavigate } from "../router";
import { Button, EmptyState, ErrorState, Input, LoadingState, PageHead, RunStatusChip, Select, Tabs } from "../ui";

/** 看板是"当前正在发生什么"，所以保持与经典界面一致的轮询节奏。 */
const REFRESH_MS = 20_000;

type DetailTab = "overview" | "tools" | "config" | "runs";

const NEEDS_STATUSES = new Set(["waiting_approval", "waiting_input", "paused"]);
const WORKING_STATUSES = new Set(["queued", "running", "in_progress"]);
const DONE_STATUSES = new Set(["completed", "succeeded", "failed", "cancelled", "canceled", "partial"]);

function isActiveRunStatus(status: string | null | undefined): boolean {
  if (!status) return false;
  return NEEDS_STATUSES.has(status) || WORKING_STATUSES.has(status);
}

/** Agent 目录状态与运行状态不是同一套枚举，单独映射，避免详情直接显示 `active`。 */
function agentStatusLabel(status: string): string {
  if (status === "active") return "待命";
  if (status === "inactive" || status === "disabled") return "已停用";
  return statusMeta(status).label;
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
    if (!entry.execution_id) continue;
    const current = totals.get(entry.execution_id) ?? { amount: 0, currency: entry.currency || "" };
    current.amount += Number(entry.amount) || 0;
    if (!current.currency && entry.currency) current.currency = entry.currency;
    totals.set(entry.execution_id, current);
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

function RiskChip({ level }: { level?: string | null }) {
  const meta = RISK[(level ?? "").toUpperCase()];
  if (!meta) return <span className="chip">{level || "未分级"}</span>;
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
}

function riskLabel(level?: string | null): string {
  const meta = RISK[(level ?? "").toUpperCase()];
  return meta?.label ?? level ?? "未分级";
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
  return runStatusMeta(run.status).label;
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
    run.agent_name?.trim() || run.agent_id?.trim() || "未提供",
    run.knowledge_base_name?.trim() || run.knowledge_base_id?.trim() || "未提供",
    run.model?.trim() || run.model_profile_name?.trim() || "未提供",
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
          <RunStatusChip status={run.status} />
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
            <Button size="sm" onClick={onApproval}>
              去审批
            </Button>
          ) : null}
          <Button size="sm" onClick={onDetail}>
            详情
          </Button>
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
          <Button size="sm" onClick={onApproval}>
            去审批
          </Button>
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
        <span className="agent-col-count" aria-label={`${count} 项`}>
          {count}
        </span>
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
  const [detailTab, setDetailTab] = useState<DetailTab>("overview");
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailNonce, setDetailNonce] = useState(0);
  const [saving, setSaving] = useState(false);
  const [runs, setRuns] = useState<AgentRunSummary[]>([]);
  const [approvals, setApprovals] = useState<ToolApproval[]>([]);
  const [executions, setExecutions] = useState<ToolExecution[]>([]);
  const [costs, setCosts] = useState<CostEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<number | null>(null);

  const load = useCallback(async (alive: () => boolean, silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [runList, pending, ledger, directory, harnessList, profileList] = await Promise.all([
        client.request<AgentRunSummary[]>("/agent/runs?limit=50"),
        client.request<ToolApproval[]>("/tool-approvals"),
        client.request<ToolExecution[]>("/tool-executions?limit=50"),
        client.request<AgentDirectoryEntry[]>("/agents/directory"),
        client.request<Harness[]>("/harnesses"),
        client.request<ModelProfile[]>("/model-profiles"),
      ]);
      // The ledger has no cursor; ask for each loaded run by its execution_id so
      // cards are not limited to the tenant's latest 100 ledger entries.
      const spendByRun = await Promise.all(
        runList.map((run) =>
          client.request<CostEntry[]>(
            `/costs?execution_id=${encodeURIComponent(run.id)}&limit=500`,
          ),
        ),
      );
      const spend = spendByRun.flat();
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
    const timer = window.setInterval(() => void load(() => live, true), REFRESH_MS);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, [load]);

  useEffect(() => {
    if (!selectedAgentId) {
      setAgentTools([]);
      setAgentConfig(null);
      setDetailError(null);
      setDetailLoading(false);
      return;
    }
    let live = true;
    setAgentTools([]);
    setAgentConfig(null);
    setDetailError(null);
    setDetailLoading(true);
    void Promise.all([
      client.request<AgentTool[]>(`/agents/${encodeURIComponent(selectedAgentId)}/tools`),
      client.request<AgentConfig>(`/agents/${encodeURIComponent(selectedAgentId)}/config`),
    ])
      .then(([tools, config]) => {
        if (!live) return;
        setAgentTools(tools);
        setAgentConfig(config);
      })
      .catch((cause: unknown) => {
        if (live) setDetailError(cause instanceof Error ? cause.message : String(cause));
      })
      .finally(() => {
        if (live) setDetailLoading(false);
      });
    return () => {
      live = false;
    };
  }, [selectedAgentId, detailNonce]);

  async function saveAgentConfig(form: HTMLFormElement) {
    const data = new FormData(form);
    if (!selectedAgentId || saving) return;
    setSaving(true);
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
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    } finally {
      setSaving(false);
    }
  }

  const { needsRuns, standaloneApprovals, working, done } = groupRuns(runs, approvals, executions);
  const pendingByRun = pendingApprovalsByRun(approvals, executions);
  const latestByRun = latestExecutionByRun(executions);
  const costByRunId = costByRun(costs);
  const needsCount = needsRuns.length + standaloneApprovals.length;
  const runningCount = working.filter((run) => run.status === "running" || run.status === "in_progress").length;
  const queuedCount = working.filter((run) => run.status === "queued").length;
  const empty = runs.length === 0 && approvals.length === 0;
  const selectedAgent = agents.find((agent) => agent.id === selectedAgentId) ?? null;
  const agentRuns = selectedAgent ? runs.filter((run) => run.agent_id === selectedAgent.id).slice(0, 6) : [];
  const harnessOptions = harnesses
    .filter((item) => item.enabled)
    .map((item) => ({ value: item.id, label: `${item.name} · ${item.kind}` }));
  const profileOptions = profiles
    .filter((item) => item.enabled)
    .map((item) => ({ value: item.id, label: `${item.name} · ${item.model}` }));
  const detailTabs = [
    { id: "overview", label: "概览" },
    { id: "tools", label: `工具绑定 ${agentTools.length}` },
    { id: "config", label: "执行配置" },
    { id: "runs", label: `最近运行 ${agentRuns.length}` },
  ];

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
      <PageHead
        title="Agent 目录与协作看板"
        description="统一管理 Agent 能力、执行配置、工具绑定与运行状态。"
        actions={<>
          <Button onClick={() => void load(() => true, true)}>刷新</Button>
          <Button onClick={() => navigate("tasks")}>所有任务</Button>
          <Button variant="primary" onClick={() => navigate("workspace")}>新建 Agent 任务</Button>
        </>}
      />

      {error && !empty ? (
        <div className="agent-board-error" role="alert">
          <span>{error}</span>
          <Button size="sm" onClick={() => void load(() => true, true)}>重试</Button>
        </div>
      ) : null}

      <section className="agent-board-directory panel">
        <header className="agent-board-directory-head">
          <div><span className="agent-board-kicker">AGENT WORKSPACE</span><h2>协作团队</h2><p>查看数字员工能力、当前状态与运行记录，选择一个 Agent 管理详情。</p></div>
          <span className="agent-board-total">{agents.length} 个 Agent</span>
        </header>
        {agents.length ? <div className="agent-board-agent-grid" role="group" aria-label="Agent 目录">
          {agents.map((agent) => {
            const activeRuns = runs.filter((run) => run.agent_id === agent.id && isActiveRunStatus(run.status));
            const lastRun = runs.find((run) => run.agent_id === agent.id);
            const lastStatus = agent.last_run_status ?? lastRun?.status ?? null;
            const lastAt = agent.last_run_at ?? lastRun?.updated_at ?? null;
            const selected = selectedAgentId === agent.id;
            return <button key={agent.id} type="button" className={`agent-board-agent${selected ? " is-selected" : ""}`} aria-pressed={selected} onClick={() => { setSelectedAgentId(agent.id); setDetailTab("overview"); }}>
              <span className="agent-board-agent-mark" aria-hidden="true">{agent.name.slice(0, 1).toUpperCase()}</span>
              <span className="agent-board-agent-copy"><strong>{agent.name}</strong><small>{agent.description || "企业数字员工"}</small></span>
              <span className={`agent-board-agent-state${activeRuns.length ? " is-running" : ""}`}><i aria-hidden="true" />{activeRuns.length ? "运行中" : agentStatusLabel(agent.status)}</span>
              <span className="agent-board-agent-meta">{agent.tool_count} 工具 · {agent.skill_count} 技能 · {agent.run_count} 次运行</span>
              <span className="agent-board-agent-last">{lastStatus ? `${runStatusMeta(lastStatus).label} · ${fmtTime(lastAt)}` : "尚无运行记录"}</span>
            </button>;
          })}
        </div> : error ? <p className="agent-board-inline-hint">Agent 目录暂时不可用，稍后重试。</p> : loading ? <LoadingState rows={2} label="正在读取 Agent 目录" /> : <EmptyState title="还没有可用 Agent" description="先在 IPX Web 中创建 Agent 并绑定工具，创建后会显示在这里。" />}
        {selectedAgent ? <div className="agent-board-detail">
          <header className="agent-board-detail-head"><div><span className="agent-board-kicker">AGENT DETAIL</span><h3>{selectedAgent.name}</h3><p>{selectedAgent.description || "未填写 Agent 描述"}</p></div><Button variant="primary" onClick={() => navigate("workspace")}>开始对话</Button></header>
          <Tabs
            items={detailTabs}
            active={detailTab}
            onSelect={(id) => setDetailTab(id as DetailTab)}
            ariaLabel="Agent 详情标签"
            className="agent-board-detail-tabs"
          />
          <div className="agent-board-detail-panel" role="tabpanel" aria-label={`${selectedAgent.name} 详情`}>
            {detailTab === "overview" ? <div className="agent-board-detail-grid"><div className="agent-board-detail-metrics"><span><small>状态</small><strong>{agentStatusLabel(selectedAgent.status)}</strong></span><span><small>工具</small><strong>{selectedAgent.tool_count}</strong></span><span><small>技能</small><strong>{selectedAgent.skill_count}</strong></span><span><small>累计运行</small><strong>{selectedAgent.run_count}</strong></span></div><p className="agent-board-detail-note">每次运行都会保留当时的 Agent 配置快照。选择“执行配置”可以查看或更新后续运行使用的提示词、Harness 和模型。</p></div> : null}
            {detailTab === "tools" ? (
              detailLoading ? <LoadingState rows={2} label="正在加载工具绑定" />
                : detailError ? <ErrorState title="工具绑定加载失败" message={detailError} retry={() => setDetailNonce((value) => value + 1)} />
                  : agentTools.length ? <div className="agent-board-tool-list">{agentTools.map((tool) => <div key={tool.tool_id}><strong>{tool.name}</strong><small>{tool.description || "无描述"}</small><span>{riskLabel(tool.risk_level)}{tool.requires_approval ? " · 需审批" : " · 自动执行"}</span></div>)}</div>
                    : <EmptyState title="该 Agent 暂无可用工具绑定" description="在 IPX Web 的 Agent 设置中绑定工具后，这里会显示工具名、风险等级与审批要求。" />
            ) : null}
            {detailTab === "config" ? (
              agentConfig ? (agentConfig.is_builtin
                ? <div className="agent-board-detail-note">内置 Agent 使用平台托管配置。提示词：{agentConfig.system_prompt || "（无）"}</div>
                : <form className="agent-board-config" onSubmit={(event) => { event.preventDefault(); void saveAgentConfig(event.currentTarget); }}>
                    <Select
                      label="Harness"
                      name="harness_id"
                      defaultValue={agentConfig.harness_id ?? ""}
                      placeholder="内置 native（默认）"
                      options={harnessOptions}
                    />
                    <Select
                      label="模型 Profile"
                      name="model_profile_id"
                      defaultValue={agentConfig.model_profile_id ?? ""}
                      placeholder="跟随 Harness / 全局默认"
                      options={profileOptions}
                    />
                    <Input
                      label="最大步数"
                      type="number"
                      min="1"
                      max="32"
                      name="max_steps"
                      defaultValue={agentConfig.max_steps}
                    />
                    <label className="agent-board-config-prompt span-2">系统提示词<textarea name="system_prompt" rows={4} defaultValue={agentConfig.system_prompt} maxLength={8000} /></label>
                    <div className="agent-board-config-actions span-2"><Button type="submit" variant="primary" loading={saving}>保存并生成新版本</Button></div>
                  </form>)
                : detailLoading ? <LoadingState rows={3} label="正在加载执行配置" />
                  : detailError ? <ErrorState title="执行配置加载失败" message={detailError} retry={() => setDetailNonce((value) => value + 1)} />
                    : <EmptyState title="执行配置不可用" description="请稍后重试，或切换到其他 Agent。" />
            ) : null}
            {detailTab === "runs" ? (
              agentRuns.length ? <div className="agent-board-run-list">{agentRuns.map((run) => <button key={run.id} type="button" onClick={() => navigate("task-detail", run.id)}><span><strong>{run.question || "（无问题描述）"}</strong><small>{run.step_count} 步 · {fmtTime(run.updated_at)}</small></span><RunStatusChip status={run.status} /></button>)}</div>
                : <EmptyState title="该 Agent 尚无运行记录" description="从工作台发起一次任务后，运行记录会出现在这里。" action={<Button size="sm" onClick={() => navigate("workspace")}>发起任务</Button>} />
            ) : null}
          </div>
        </div> : null}
      </section>

      {empty ? (
        loading ? (
          <LoadingState rows={4} label="正在读取 Agent 运行" />
        ) : error ? (
          <ErrorState title="无法读取 Agent 运行" message={error} retry={() => void load(() => true)} />
        ) : (
          <EmptyState
            title="还没有 Agent 运行"
            description="先在任务中心发起一次任务，Board 会自动出现卡片"
            action={
              <Button variant="primary" onClick={() => navigate("tasks")}>
                去任务中心
              </Button>
            }
          />
        )
      ) : (
        <>
          <div className="stat-row">
            <div className="stat-cell">
              <span>需要你处理</span>
              <strong>{needsCount}</strong>
            </div>
            <div className="stat-cell">
              <span>运行中</span>
              <strong>{runningCount}</strong>
            </div>
            <div className="stat-cell">
              <span>排队中</span>
              <strong>{queuedCount}</strong>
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
                  <EmptyState title="没有需要你处理的事项" description="审批与待回答会自动出现在这里" />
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
                  <EmptyState
                    title="当前没有运行中的 Agent"
                    description="从工作台发起任务后会出现在这里"
                    action={<Button size="sm" onClick={() => navigate("workspace")}>去工作台</Button>}
                  />
                )
              }
            />
            <Column
              title="Done"
              hint="最近结束的运行（最多 20 条）"
              count={done.length}
              body={
                done.length > 0 ? (
                  done.map(cardFor)
                ) : (
                  <EmptyState
                    title="还没有完成的运行"
                    description="运行成功、失败或取消后会归档到这里"
                    action={<Button size="sm" onClick={() => navigate("tasks")}>查看所有任务</Button>}
                  />
                )
              }
            />
          </div>
        </>
      )}

      <p className="agent-board-foot">
        数据来自运行、审批、工具执行与成本记录 · 只读视图 · 更新于{" "}
        {updatedAt ? fmtTime(new Date(updatedAt).toISOString()) : "—"}
      </p>
    </section>
  );
}
