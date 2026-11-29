import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../api";
import { formatDateTime } from "../lib/format";
import type { AgentSummary, AgentTeam, KnowledgeBase, TeamRun, TeamRunSummary } from "../types";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";

interface Props {
  knowledgeBases: KnowledgeBase[];
  isAdmin: boolean;
  notify: Notify;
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

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeTeamId || !kbId || objective.trim().length < 2) return;
    setRunning(true);
    setResult(null);
    try {
      const run = await api.runTeam(activeTeamId, { knowledge_base_id: kbId, objective: objective.trim() });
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
      setResult(await api.teamRun(runId));
    } catch (error) {
      notify(error instanceof Error ? error.message : "无法打开团队运行");
    }
  }

  function memberName(agentId: string | null): string {
    if (!agentId) return "未分配";
    return activeTeam?.members.find((member) => member.agent_id === agentId)?.name ?? "Agent";
  }

  return (
    <section id="teams">
      <div className="workspace-hero">
        <div className="hero-copy">
          <span className="hero-kicker">Agent 团队</span>
          <h2>一个目标，拆给多位数字员工。</h2>
          <p>Supervisor 先拆任务，成员在受限子运行里并行执行，结果按依赖汇总成一份交付。</p>
          {isAdmin && (
            <div className="hero-actions">
              <button className="button hero-primary" type="button" onClick={() => setOpen(true)}>
                <Icon name="plus" size={15} /> 组建团队
              </button>
            </div>
          )}
        </div>
        <div className="hero-evidence">
          <span className="evidence-label">协作规模</span>
          <strong>{teams.length} 个团队</strong>
          <small>任务数、并发与运行时长都有硬上限</small>
        </div>
      </div>

      <div className="team-layout">
        <section className="panel">
          <div className="panel-head">
            <div>
              <h3>发起团队任务</h3>
              <p>描述总体目标，IPX 负责拆解与派发</p>
            </div>
          </div>
          <form className="team-form" onSubmit={start}>
            <label>
              团队
              <select value={activeTeamId} onChange={(event) => setActiveTeamId(event.target.value)}>
                {teams.length === 0 && <option value="">还没有团队</option>}
                {teams.map((team) => <option key={team.id} value={team.id}>{team.name}</option>)}
              </select>
            </label>
            <label>
              知识库
              <select value={kbId} onChange={(event) => setKbId(event.target.value)}>
                {knowledgeBases.map((kb) => <option key={kb.id} value={kb.id}>{kb.name}</option>)}
              </select>
            </label>
            <label className="full">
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
              <div className="team-roster">
                {activeTeam.members.map((member) => (
                  <span key={member.agent_id} className="chip">
                    {member.name}{member.agent_id === activeTeam.supervisor_agent_id ? " · Supervisor" : ""}
                  </span>
                ))}
                <small>最多 {activeTeam.max_tasks} 个任务 · 并行 {activeTeam.max_parallel}</small>
              </div>
            )}
            <button className="button primary" type="submit" disabled={running || !activeTeamId || !kbId}>
              <Icon name="spark" size={15} />
              {running ? "团队执行中…" : "启动团队任务"}
            </button>
          </form>
        </section>

        <section className="panel">
          <div className="panel-head">
            <div>
              <h3>最近团队运行</h3>
              <p>点击查看任务时间线</p>
            </div>
            <button className="button subtle" type="button" onClick={() => void load()}>刷新</button>
          </div>
          <div className="run-list">
            {runs.map((run) => (
              <button key={run.id} type="button" className="run-row" onClick={() => void openRun(run.id)}>
                <span className="run-question">{run.objective}</span>
                <span className="run-meta">
                  <span className={`run-status ${run.status}`}>{run.status}</span>
                  <small>{run.team_name} · {run.task_count} 个任务 · {formatDateTime(run.created_at)}</small>
                </span>
              </button>
            ))}
            {runs.length === 0 && <p className="muted">还没有团队运行记录。</p>}
          </div>
        </section>
      </div>

      {result && (
        <section className="panel team-result">
          <div className="panel-head">
            <div>
              <h3>{result.objective}</h3>
              <p>{result.status === "completed" ? "全部子任务完成" : result.error || "部分子任务未完成"} · 监督运行 {result.supervisor_run_id?.slice(0, 8)}</p>
            </div>
            <span className={`run-status ${result.status}`}>{result.status}</span>
          </div>
          <ol className="team-timeline">
            {result.tasks.map((task) => (
              <li key={task.id} className={`team-task ${task.status.toLowerCase()}`}>
                <div className="team-task-head">
                  <strong>{task.title}</strong>
                  <span className={`run-status ${task.status}`}>{task.status}</span>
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
        </section>
      )}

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
