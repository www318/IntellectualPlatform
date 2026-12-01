import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../api";
import { formatDateTime } from "../lib/format";
import type { AgentSummary, AgentTeam, KnowledgeBase, TeamRun, TeamRunSummary } from "../types";
import {
  AsideCard,
  ContentPanel,
  DataRow,
  EmptyHint,
  FilterTabs,
  InsightBanner,
  PageHeader,
  PrimaryButton,
  SearchField,
} from "./content";
import type { Tone } from "./content";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";
import "../pages/directory.css";

interface Props {
  knowledgeBases: KnowledgeBase[];
  isAdmin: boolean;
  notify: Notify;
}

type TeamFilter = "all" | "available" | "running" | "attention";
type TeamStatus = Exclude<TeamFilter, "all">;

/** 设计稿的筛选标签：全部 / 可用 / 运行中 / 需处理。 */
const FILTERS: { id: TeamFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "available", label: "可用" },
  { id: "running", label: "运行中" },
  { id: "attention", label: "需处理" },
];

const STATUS: Record<TeamStatus, { label: string; tone: Tone }> = {
  available: { label: "可用", tone: "ok" },
  running: { label: "运行中", tone: "warn" },
  attention: { label: "需处理", tone: "bad" },
};

/** 运行记录的状态文案（未知状态原样显示）。 */
const RUN_LABELS: Record<string, string> = {
  completed: "已完成",
  succeeded: "已完成",
  running: "运行中",
  partial: "部分完成",
  failed: "失败",
  cancelled: "已取消",
  waiting_approval: "待审批",
  pending: "等待中",
  budget_exceeded: "超出预算",
};

function runLabel(status: string): string {
  return RUN_LABELS[status] ?? status;
}

/** 运行记录的状态配色。 */
function runTone(status: string): Tone {
  if (status === "completed" || status === "succeeded") return "ok";
  if (status === "failed" || status === "cancelled") return "bad";
  if (status === "running" || status === "partial") return "warn";
  return "neutral";
}

/** 没有成员的团队无法执行，标为需处理；正在跑的任务标为运行中。 */
function teamStatus(team: AgentTeam, runningTeamIds: Set<string>): TeamStatus {
  if (team.members.length === 0) return "attention";
  if (runningTeamIds.has(team.id)) return "running";
  return "available";
}

/** 行内说明：主管 + 成员数 · 最多任务数。 */
function teamDetail(team: AgentTeam): string {
  const supervisor = team.members.find((member) => member.agent_id === team.supervisor_agent_id);
  const others = supervisor ? team.members.length - 1 : team.members.length;
  return `${supervisor ? `${supervisor.name} + ` : ""}${others} 位成员 · 最多 ${team.max_tasks} 个任务`;
}

export function Teams({ knowledgeBases, isAdmin, notify }: Props) {
  const [teams, setTeams] = useState<AgentTeam[]>([]);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [runs, setRuns] = useState<TeamRunSummary[]>([]);
  const [activeTeamId, setActiveTeamId] = useState("");
  const [kbId, setKbId] = useState(knowledgeBases[0]?.id ?? "");
  const [objective, setObjective] = useState("");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<TeamRun | null>(null);
  const [open, setOpen] = useState(false);
  const [memberIds, setMemberIds] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<TeamFilter>("all");

  const load = useCallback(async () => {
    try {
      const [loadedTeams, loadedRuns] = await Promise.all([api.teams(), api.teamRuns(8)]);
      setTeams(loadedTeams);
      setRuns(loadedRuns);
      setActiveTeamId((current) => current || loadedTeams[0]?.id || "");
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载团队失败");
    }
  }, [notify]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!kbId && knowledgeBases.length > 0) setKbId(knowledgeBases[0].id);
  }, [kbId, knowledgeBases]);

  useEffect(() => {
    if (!isAdmin) return;
    void api.agents().then(setAgents).catch(() => setAgents([]));
  }, [isAdmin]);

  const activeTeam = teams.find((team) => team.id === activeTeamId) ?? null;
  const runningTeamIds = new Set(runs.filter((run) => run.status === "running").map((run) => run.team_id));

  const visibleTeams = teams.filter((team) => {
    const keyword = query.trim().toLocaleLowerCase();
    const haystack = `${team.name} ${team.description} ${team.members.map((member) => member.name).join(" ")}`.toLocaleLowerCase();
    const matchesQuery = keyword.length === 0 || haystack.includes(keyword);
    return matchesQuery && (filter === "all" || teamStatus(team, runningTeamIds) === filter);
  });

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeTeamId || !kbId || objective.trim().length < 2) return;
    setRunning(true);
    setResult(null);
    try {
      const run = await api.runTeam(activeTeamId, { knowledge_base_id: kbId, objective: objective.trim() });
      if (!Array.isArray(run.tasks)) {
        notify("团队任务返回结果异常，请查看运行记录");
        return;
      }
      setResult(run);
      await load();
      if (run.status === "completed") notify("团队任务已完成");
      else if (run.status === "partial") notify("部分子任务未完成，请查看时间线");
      else notify("团队任务失败，请查看任务明细");
    } catch (error) {
      notify(error instanceof Error ? error.message : "团队任务执行失败");
    } finally {
      setRunning(false);
    }
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    if (memberIds.length === 0) {
      notify("至少选择一个成员 Agent");
      return;
    }
    try {
      const team = await api.createTeam({
        name: String(data.get("name") ?? "").trim(),
        description: String(data.get("description") ?? "").trim(),
        supervisor_agent_id: String(data.get("supervisor") ?? "") || memberIds[0],
        member_ids: memberIds,
        max_tasks: Number(data.get("max_tasks") ?? 6),
      });
      setOpen(false);
      setMemberIds([]);
      await load();
      setActiveTeamId(team.id);
      notify(`已创建团队：${team.name}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建团队失败");
    }
  }

  async function openRun(runId: string) {
    try {
      const run = await api.teamRun(runId);
      if (!Array.isArray(run.tasks)) {
        notify("无法打开团队运行");
        return;
      }
      setResult(run);
    } catch (error) {
      notify(error instanceof Error ? error.message : "无法打开团队运行");
    }
  }

  function memberName(agentId: string | null): string {
    if (!agentId) return "未分配";
    return activeTeam?.members.find((member) => member.agent_id === agentId)?.name ?? "Agent";
  }

  const kbName = knowledgeBases.find((kb) => kb.id === kbId)?.name ?? "未选择知识库";
  const sideFacts = [
    `团队：${activeTeam?.name ?? "未选择"}`,
    `目标：${objective.trim() || "未填写目标"}`,
    `知识范围：${kbName}`,
  ];

  return (
    <section id="teams" className="cx-directory">
      <PageHeader
        title="Agent 团队"
        subtitle="把总体目标交给一个 Agent 团队：拆解、并行执行、结果汇总。"
        actions={isAdmin ? (
          <PrimaryButton onClick={() => setOpen(true)}>
            <Icon name="plus" size={15} />
            组建团队
          </PrimaryButton>
        ) : undefined}
      />
      <InsightBanner
        heading="智能推荐"
        body="根据当前任务和权限，为你推荐合适的团队。"
        action="查看规则"
        onAction={() => notify("推荐规则：按团队成员覆盖度、最近运行状态和可拆解任务数排序。")}
      />

      <div className="cx-layout">
        <div className="cx-stack">
          <ContentPanel
            title="团队目录"
            detail="选择协作团队，查看成员分工与交付能力。"
            actions={<span className="cx-directory-count">显示 {visibleTeams.length} / {teams.length} 个</span>}
          >
            <SearchField value={query} onChange={setQuery} placeholder="搜索团队或成员" />
            <FilterTabs tabs={FILTERS} active={filter} onChange={setFilter} />
            {visibleTeams.length > 0 ? (
              <ul className="cx-directory-list">
                {visibleTeams.map((team) => {
                  const status = STATUS[teamStatus(team, runningTeamIds)];
                  const active = activeTeam?.id === team.id;
                  return (
                    <li key={team.id} className={active ? "cx-directory-item-active" : undefined}>
                      <DataRow
                        name={team.name}
                        detail={teamDetail(team)}
                        state={status.label}
                        tone={status.tone}
                        action="选择"
                        onAction={() => setActiveTeamId(team.id)}
                      />
                    </li>
                  );
                })}
              </ul>
            ) : (
              <div className="cx-directory-empty">
                <EmptyHint>
                  {teams.length === 0
                    ? "还没有可运行的团队，管理员先组建团队并选择成员，之后就能发起协作任务。"
                    : "没有符合条件的团队，试试其他名称或切换筛选。"}
                </EmptyHint>
                {teams.length === 0 && isAdmin && (
                  <PrimaryButton onClick={() => setOpen(true)}>组建第一个团队</PrimaryButton>
                )}
              </div>
            )}
          </ContentPanel>

          <ContentPanel
            title="最近团队运行"
            detail="选择记录查看任务时间线与交付结果"
            actions={
              <button type="button" className="cx-secondary-button" onClick={() => void load()}>刷新</button>
            }
          >
            {runs.length > 0 ? (
              <ul className="cx-directory-list">
                {runs.map((run) => (
                  <li key={run.id}>
                    <DataRow
                      name={run.objective}
                      detail={`${run.team_name} · ${run.task_count} 个任务 · ${formatDateTime(run.created_at)}`}
                      state={runLabel(run.status)}
                      tone={runTone(run.status)}
                      action="查看"
                      onAction={() => void openRun(run.id)}
                    />
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyHint>还没有团队运行记录。</EmptyHint>
            )}
          </ContentPanel>

          {result && (
            <ContentPanel
              title={result.objective}
              detail={result.status === "completed" ? "全部子任务完成" : result.error || "部分子任务未完成"}
              actions={<span className={`run-status ${result.status}`}>{runLabel(result.status)}</span>}
            >
              <ol className="team-timeline">
                {result.tasks.map((task) => (
                  <li key={task.id} className={`team-task ${task.status.toLowerCase()}`}>
                    <div className="team-task-head">
                      <strong>{task.title}</strong>
                      <span className={`run-status ${task.status}`}>{runLabel(task.status)}</span>
                    </div>
                    <small>{memberName(task.agent_id)}{task.depends_on.length > 0 ? ` · 依赖 ${task.depends_on.join("、")}` : ""}{task.child_run_id ? ` · 运行 ${task.child_run_id.slice(0, 8)}` : ""}</small>
                    {task.result_summary && <p>{task.result_summary}</p>}
                    {task.error && <p className="muted">{task.error}</p>}
                  </li>
                ))}
              </ol>
              {result.final_answer && (
                <div className="answer-box team-answer">
                  <strong>汇总交付</strong>
                  <p>{result.final_answer}</p>
                </div>
              )}
            </ContentPanel>
          )}
        </div>

        <div className="cx-stack">
          <AsideCard title="团队任务" detail="先查看能力与边界，再启动操作。" facts={sideFacts}>
            {teams.length > 0 ? (
              <form className="cx-directory-form" onSubmit={start}>
                <label>
                  团队
                  <select value={activeTeamId} onChange={(event) => setActiveTeamId(event.target.value)}>
                    {teams.map((team) => <option key={team.id} value={team.id}>{team.name}</option>)}
                  </select>
                </label>
                <label>
                  知识库
                  <select value={kbId} onChange={(event) => setKbId(event.target.value)}>
                    {knowledgeBases.map((kb) => <option key={kb.id} value={kb.id}>{kb.name}</option>)}
                  </select>
                </label>
                <label>
                  目标
                  <textarea
                    rows={3}
                    required
                    maxLength={2000}
                    placeholder="例如：分析本项目所有模块的未实现功能与安全风险，输出下一阶段计划"
                    value={objective}
                    onChange={(event) => setObjective(event.target.value)}
                  />
                </label>
                {activeTeam && (
                  <ul className="cx-directory-tags">
                    {activeTeam.members.map((member) => (
                      <li key={member.agent_id}>
                        {member.name}{member.agent_id === activeTeam.supervisor_agent_id ? " · Supervisor" : ""}
                      </li>
                    ))}
                    <li className="cx-directory-tag-muted">最多 {activeTeam.max_tasks} 个任务 · 并行 {activeTeam.max_parallel}</li>
                  </ul>
                )}
                <button
                  type="submit"
                  className="cx-directory-action"
                  disabled={running || !activeTeamId || !kbId}
                >
                  <span>{running ? "协作执行中…" : "启动协作"}</span>
                  <span aria-hidden="true">→</span>
                </button>
              </form>
            ) : (
              <EmptyHint>
                {isAdmin
                  ? "还没有团队，先组建团队并选择成员，之后就能在这里发起协作任务。"
                  : "还没有可运行的团队，请联系管理员组建。"}
              </EmptyHint>
            )}
          </AsideCard>
        </div>
      </div>

      {open && (
        <dialog className="detail-dialog employee-dialog" open>
          <form onSubmit={create}>
            <div className="dialog-head">
              <div>
                <span className="eyebrow">新团队</span>
                <h2>组建 Agent 团队</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setOpen(false)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <label>
              团队名称
              <input name="name" required maxLength={120} placeholder="例如：研发分析小组" />
            </label>
            <label>
              说明
              <textarea name="description" rows={2} maxLength={500} placeholder="这个团队负责什么" />
            </label>
            <fieldset className="tool-picker">
              <legend>成员 Agent</legend>
              {agents.map((agent) => (
                <label key={agent.id} className="tool-choice">
                  <input
                    type="checkbox"
                    checked={memberIds.includes(agent.id)}
                    onChange={() => setMemberIds((previous) => previous.includes(agent.id)
                      ? previous.filter((item) => item !== agent.id)
                      : [...previous, agent.id])}
                  />
                  <span><strong>{agent.name}</strong><small>{agent.description || "无说明"}</small></span>
                </label>
              ))}
            </fieldset>
            <label>
              Supervisor
              <select name="supervisor" defaultValue="">
                <option value="">由第一位成员担任</option>
                {agents.filter((agent) => memberIds.includes(agent.id)).map((agent) => (
                  <option key={agent.id} value={agent.id}>{agent.name}</option>
                ))}
              </select>
            </label>
            <label>
              最多任务数
              <input name="max_tasks" type="number" min={1} max={12} defaultValue={6} />
            </label>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setOpen(false)}>取消</button>
              <button className="button primary" type="submit">创建团队</button>
            </div>
          </form>
        </dialog>
      )}
    </section>
  );
}
