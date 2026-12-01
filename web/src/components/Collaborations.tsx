import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { api } from "../api";
import { formatDateTime, shortId } from "../lib/format";
import type { CollaborationRun, CollaborationRunSummary, CollaborationTask } from "../types";
import {
  AsideCard,
  ContentPanel,
  DataRow,
  EmptyHint,
  FactList,
  FilterTabs,
  PageHeader,
  PrimaryButton,
  StatePill,
  StepCard,
} from "./content";
import type { Tone } from "./content";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";
import "../pages/collaboration.css";

interface Props {
  notify: Notify;
}

const STATUS_LABELS: Record<string, string> = {
  PENDING: "待开始",
  RUNNING: "进行中",
  REVIEWING: "待评审",
  ACCEPTED: "已通过",
  REVISING: "返修中",
  FAILED: "失败",
  CANCELLED: "已取消",
  ASSIGNED: "已分配",
  SUCCEEDED: "已完成",
};

/** 步骤卡上的状态文案（与运行列表的措辞略有差异）。 */
const STEP_LABELS: Record<string, string> = {
  PENDING: "待开始",
  ASSIGNED: "待执行",
  RUNNING: "执行中",
  REVIEWING: "待评审",
  REVISING: "返修中",
  SUCCEEDED: "已完成",
  ACCEPTED: "已通过",
  FAILED: "失败",
  CANCELLED: "已取消",
};

/** 状态 → 徽标颜色。 */
const STATUS_TONES: Record<string, Tone> = {
  PENDING: "warn",
  ASSIGNED: "warn",
  RUNNING: "info",
  REVIEWING: "info",
  REVISING: "warn",
  SUCCEEDED: "ok",
  ACCEPTED: "ok",
  FAILED: "bad",
  CANCELLED: "neutral",
};

/** 兼容接口与演示数据里的小写、历史状态值。 */
const STATUS_ALIASES: Record<string, string> = {
  WAITING_REVIEW: "REVIEWING",
  COMPLETED: "SUCCEEDED",
};

function normalizeStatus(status: string): string {
  const key = String(status ?? "").toUpperCase();
  return STATUS_ALIASES[key] ?? key;
}

function statusLabel(status: string): string {
  return STATUS_LABELS[normalizeStatus(status)] ?? status;
}

function stepStatusLabel(status: string): string {
  return STEP_LABELS[normalizeStatus(status)] ?? status;
}

function statusTone(status: string): Tone {
  return STATUS_TONES[normalizeStatus(status)] ?? "neutral";
}

const MESSAGE_LABELS: Record<string, string> = {
  task_completed: "任务完成",
  task_result: "任务完成",
  review: "评审结论",
  cancelled: "运行取消",
};

/** 运行列表的筛选分组。 */
type RunFilter = "all" | "active" | "review" | "done";

const RUN_FILTERS: { id: RunFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "active", label: "进行中" },
  { id: "review", label: "待评审" },
  { id: "done", label: "已结束" },
];

function runMatchesFilter(status: string, filter: RunFilter): boolean {
  if (filter === "all") return true;
  const key = normalizeStatus(status);
  if (filter === "active") return ["PENDING", "RUNNING", "ASSIGNED", "REVISING"].includes(key);
  if (filter === "review") return key === "REVIEWING";
  return ["ACCEPTED", "SUCCEEDED", "FAILED", "CANCELLED"].includes(key);
}

interface TaskDraft {
  id: string;
  title: string;
  requires: string;
  dependsOn: string;
  budget: string;
}

interface AgentDraft {
  id: string;
  name: string;
  capabilities: string;
  maxParallel: string;
}

/** 逗号、顿号或空白分隔的能力/依赖列表。 */
function splitList(value: string): string[] {
  return value.split(/[,，、\s]+/).map((item) => item.trim()).filter(Boolean);
}

function emptyTask(index: number): TaskDraft {
  return { id: `task-${index}`, title: "", requires: "", dependsOn: "", budget: "2000" };
}

function emptyAgent(index: number): AgentDraft {
  return { id: `agent-${index}`, name: "", capabilities: "", maxParallel: "2" };
}

function resultText(task: CollaborationTask): string {
  if (task.result === null || task.result === undefined) return "";
  return typeof task.result === "string" ? task.result : JSON.stringify(task.result, null, 2);
}

export function Collaborations({ notify }: Props) {
  const [runs, setRuns] = useState<CollaborationRunSummary[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [detail, setDetail] = useState<CollaborationRun | null>(null);
  const [runFilter, setRunFilter] = useState<RunFilter>("all");
  const [selectedTaskId, setSelectedTaskId] = useState("");
  const [busy, setBusy] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [objective, setObjective] = useState("");
  const [maxRevisions, setMaxRevisions] = useState("3");
  const [taskDrafts, setTaskDrafts] = useState<TaskDraft[]>([emptyTask(1)]);
  const [agentDrafts, setAgentDrafts] = useState<AgentDraft[]>([emptyAgent(1)]);
  const [resultTask, setResultTask] = useState<string | null>(null);
  const [resultDraft, setResultDraft] = useState("");
  const [failTask, setFailTask] = useState<string | null>(null);
  const [failDraft, setFailDraft] = useState("");
  const [feedback, setFeedback] = useState("");
  const logRef = useRef<HTMLDivElement | null>(null);

  const load = useCallback(async () => {
    try {
      const loaded = await api.collaborations();
      setRuns(loaded.runs);
      setSelectedId((current) => (loaded.runs.some((run) => run.id === current) ? current : loaded.runs[0]?.id ?? ""));
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载协作运行失败");
    }
  }, [notify]);

  useEffect(() => {
    void load();
  }, [load]);

  const open = useCallback(
    async (runId: string) => {
      if (!runId) {
        setDetail(null);
        return;
      }
      try {
        setDetail(await api.collaboration(runId));
      } catch (error) {
        notify(error instanceof Error ? error.message : "读取协作运行失败");
      }
    },
    [notify],
  );

  useEffect(() => {
    void open(selectedId);
  }, [selectedId, open]);

  const tasks = useMemo(() => (detail ? Object.values(detail.tasks) : []), [detail]);

  // 切换运行时，默认选中第一个任务（步骤卡）。
  useEffect(() => {
    setSelectedTaskId((current) =>
      tasks.some((task) => task.spec.task_id === current) ? current : tasks[0]?.spec.task_id ?? "",
    );
  }, [tasks]);

  const selectedTask = useMemo(
    () => tasks.find((task) => task.spec.task_id === selectedTaskId) ?? tasks[0] ?? null,
    [tasks, selectedTaskId],
  );

  const visibleRuns = useMemo(
    () => runs.filter((run) => runMatchesFilter(run.status, runFilter)),
    [runs, runFilter],
  );

  const apply = useCallback(
    async (action: () => Promise<CollaborationRun>, message: string) => {
      if (!detail) return;
      setBusy(true);
      try {
        const updated = await action();
        setDetail(updated);
        setFeedback("");
        notify(message);
        await load();
      } catch (error) {
        notify(error instanceof Error ? error.message : "操作失败");
      } finally {
        setBusy(false);
      }
    },
    [detail, load, notify],
  );

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const ids = taskDrafts.map((task) => task.id.trim());
    if (new Set(ids).size !== ids.length) {
      notify("任务 ID 不能重复");
      return;
    }
    if (taskDrafts.some((task) => !task.id.trim() || !task.title.trim())) {
      notify("每个任务都需要 ID 与标题");
      return;
    }
    if (agentDrafts.some((agent) => !agent.id.trim())) {
      notify("每个 Agent 都需要 ID");
      return;
    }
    setBusy(true);
    try {
      const created = await api.createCollaboration({
        objective: objective.trim(),
        max_revisions: Number(maxRevisions) || 0,
        tasks: taskDrafts.map((task) => ({
          id: task.id.trim(),
          title: task.title.trim(),
          requires: splitList(task.requires),
          depends_on: splitList(task.dependsOn),
          budget_tokens: Number(task.budget) || 2000,
        })),
        agents: agentDrafts.map((agent) => ({
          id: agent.id.trim(),
          name: agent.name.trim() || agent.id.trim(),
          capabilities: splitList(agent.capabilities),
          max_parallel: Number(agent.maxParallel) || 2,
        })),
      });
      setCreateOpen(false);
      setObjective("");
      setTaskDrafts([emptyTask(1)]);
      setAgentDrafts([emptyAgent(1)]);
      setDetail(created);
      setSelectedId(created.run_id);
      await load();
      notify("协作运行已创建");
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建协作运行失败");
    } finally {
      setBusy(false);
    }
  }

  function updateTask(index: number, patch: Partial<TaskDraft>) {
    setTaskDrafts((previous) => previous.map((task, position) => (position === index ? { ...task, ...patch } : task)));
  }

  function updateAgent(index: number, patch: Partial<AgentDraft>) {
    setAgentDrafts((previous) =>
      previous.map((agent, position) => (position === index ? { ...agent, ...patch } : agent)),
    );
  }

  const reviewable = detail !== null && ["REVIEWING", "REVISING"].includes(normalizeStatus(detail.status));

  /** 右侧「节点详情」里的事实。 */
  const nodeFacts = useMemo(() => {
    if (!selectedTask) return [];
    const spec = selectedTask.spec;
    return [
      { label: "状态", value: <StatePill label={stepStatusLabel(selectedTask.status)} tone={statusTone(selectedTask.status)} /> },
      { label: "执行者", value: selectedTask.assignee ?? "未分配" },
      // 接口没有返回任务的开始/结束时间，只能如实标记为未记录。
      { label: "耗时", value: "未记录" },
      {
        label: "来源与引用",
        value: `依赖 ${spec.depends_on.join("、") || "无"} · 能力 ${spec.requires.join("、") || "不限"}`,
      },
      {
        label: "异常策略",
        value: selectedTask.error
          ? `失败：${selectedTask.error}`
          : `失败后重新排队，返修上限 ${detail?.max_revisions ?? 0} 次`,
      },
      { label: "预算", value: `${spec.budget_tokens} tokens` },
    ];
  }, [selectedTask, detail]);

  return (
    <section id="collaborations" className="cx-collaboration">
      <PageHeader
        title="协作运行"
        subtitle="把目标编译成任务图，按能力分配 Agent，由 Reviewer 裁决是否通过。"
        actions={
          <PrimaryButton onClick={() => setCreateOpen(true)}>
            <Icon name="plus" size={15} />
            发起协作
          </PrimaryButton>
        }
      />

      <ContentPanel
        className="cx-collaboration-board"
        title="协作运行看板"
        detail="从拆解到交付，一眼确认每个 Agent 的责任与进度。"
        actions={
          <button type="button" className="cx-link" onClick={() => void load()}>
            刷新
          </button>
        }
        children={null}
      />

      <div className="cx-layout">
        <div className="cx-stack">
          <ContentPanel
            title="协作运行"
            detail="选择一次运行，执行链路与节点详情会同步切换。"
          >
            <FilterTabs tabs={RUN_FILTERS} active={runFilter} onChange={setRunFilter} />
            {visibleRuns.length > 0 ? (
              <ul className="cx-collaboration-runs">
                {visibleRuns.map((run) => (
                  <li
                    key={run.id}
                    className={run.id === selectedId ? "cx-collaboration-run-active" : undefined}
                  >
                    <DataRow
                      name={run.objective}
                      detail={`运行 ${shortId(run.id)} · 版本 v${run.version} · 返修 ${run.revision}/${run.max_revisions} · ${formatDateTime(run.updated_at)}`}
                      state={statusLabel(run.status)}
                      tone={statusTone(run.status)}
                      onClick={() => setSelectedId(run.id)}
                    />
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyHint>
                {runs.length === 0
                  ? "还没有协作运行。发起一次协作即可拆分任务并分配给 Agent。"
                  : "没有符合当前筛选的协作运行。"}
              </EmptyHint>
            )}
          </ContentPanel>

          <ContentPanel
            title="执行链路"
            detail={
              detail
                ? `当前选择：${detail.objective} · 版本 v${detail.version} · 返修 ${detail.revision}/${detail.max_revisions}`
                : "选择一次协作运行，查看任务链路与执行状态。"
            }
          >
            {!detail ? (
              <EmptyHint>选择或新建一次协作，查看任务图与评审状态。</EmptyHint>
            ) : tasks.length === 0 ? (
              <EmptyHint>这次协作还没有任务。</EmptyHint>
            ) : (
              <>
                <ol className="cx-collaboration-steps">
                  {tasks.map((task, index) => {
                    const stepClass = ["cx-collaboration-step"];
                    if (index % 2 === 1) stepClass.push("cx-collaboration-step-even");
                    if (index % 2 === 1 && index + 2 < tasks.length) stepClass.push("cx-collaboration-step-down");
                    if (index === tasks.length - 1) stepClass.push("cx-collaboration-step-last");
                    const active = task.spec.task_id === selectedTask?.spec.task_id;
                    if (active) stepClass.push("cx-collaboration-step-active");
                    return (
                      <li key={task.spec.task_id} className={stepClass.join(" ")}>
                        <StepCard
                          index={String(index + 1).padStart(2, "0")}
                          title={task.spec.title}
                          detail="已记录输入、输出与执行耗时"
                          state={stepStatusLabel(task.status)}
                          tone={statusTone(task.status)}
                        />
                        <button
                          type="button"
                          className="cx-collaboration-step-hit"
                          aria-label={`选择步骤 ${task.spec.title}`}
                          aria-pressed={active}
                          onClick={() => setSelectedTaskId(task.spec.task_id)}
                        />
                      </li>
                    );
                  })}
                </ol>
              </>
            )}
          </ContentPanel>

          {reviewable && (
            <ContentPanel
              title="评审裁决"
              detail="Reviewer 确认交付是否通过；要求返修会把已完成的任务打回待处理并递增 revision，受上限约束。"
            >
              <div className="cx-collaboration-review">
                <label>
                  评审意见
                  <textarea
                    rows={3}
                    maxLength={2000}
                    placeholder="评审意见（返修时说明需要改什么）"
                    value={feedback}
                    onChange={(event) => setFeedback(event.target.value)}
                  />
                </label>
                <div className="cx-inline-actions">
                  <PrimaryButton
                    disabled={busy}
                    onClick={() =>
                      void apply(
                        () => api.reviewCollaboration(detail.run_id, { verdict: "ACCEPT", feedback }),
                        "已通过评审",
                      )
                    }
                  >
                    通过
                  </PrimaryButton>
                  <button
                    type="button"
                    className="cx-secondary-button"
                    disabled={busy}
                    onClick={() =>
                      void apply(
                        () => api.reviewCollaboration(detail.run_id, { verdict: "REVISE", feedback }),
                        "已要求返修",
                      )
                    }
                  >
                    要求返修
                  </button>
                </div>
              </div>
            </ContentPanel>
          )}

          <div ref={logRef} className="cx-collaboration-log">
            <ContentPanel title="运行记录" detail="消息时间线与 Agent 之间的共享结果。">
              {!detail ? (
                <EmptyHint>选择一次协作运行，查看消息时间线与共享结果。</EmptyHint>
              ) : (
                <div className="cx-collaboration-columns">
                  <div>
                    <h4>消息时间线</h4>
                    <ul className="cx-collaboration-messages">
                      {detail.messages.map((message, index) => (
                        <li key={`${message.type}-${index}`}>
                          <StatePill label={MESSAGE_LABELS[message.type] ?? message.type} tone="neutral" />
                          <span>
                            {message.task_id ? `${message.task_id} · ` : ""}
                            {message.agent_id ? `${message.agent_id} · ` : ""}
                            {message.verdict ? `${message.verdict} ` : ""}
                            {message.feedback ? message.feedback : ""}
                            {message.reason ? message.reason : ""}
                            {message.revision !== undefined ? `（revision ${message.revision}）` : ""}
                          </span>
                        </li>
                      ))}
                      {detail.messages.length === 0 && <li>还没有消息。</li>}
                    </ul>
                  </div>
                  <div>
                    <h4>共享结果</h4>
                    {Object.keys(detail.shared).length === 0 ? (
                      <EmptyHint>Agent 之间还没有共享引用。</EmptyHint>
                    ) : (
                      <dl className="cx-collaboration-shared">
                        {Object.entries(detail.shared).map(([key, value]) => (
                          <div key={key}>
                            <dt>{key}</dt>
                            <dd className="mono">{value}</dd>
                          </div>
                        ))}
                      </dl>
                    )}
                  </div>
                </div>
              )}
            </ContentPanel>
          </div>
        </div>

        <AsideCard
          title="节点详情"
          detail="选中步骤后可查看参数、结果和失败原因。"
          actionLabel="查看运行"
          onAction={() => logRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })}
        >
          {selectedTask ? (
            <>
              <FactList facts={nodeFacts} />
              <small className="cx-collaboration-task-meta">
                <span className="mono">{selectedTask.spec.task_id}</span>
                {selectedTask.attempts > 0 ? ` · 返修 ${selectedTask.attempts} 次` : " · 尚未返修"}
              </small>
              <p className="cx-collaboration-node-note">
                {resultText(selectedTask)
                  ? "该步骤已有输出结果，下面是完整内容。"
                  : "该步骤尚未产出结果，完成后会在此记录输出与引用。"}
              </p>
              {resultText(selectedTask) && (
                <pre className="cx-collaboration-result">{resultText(selectedTask)}</pre>
              )}
              {selectedTask.error && <p className="cx-collaboration-error">{selectedTask.error}</p>}
              <div className="cx-inline-actions cx-collaboration-node-actions">
                <button
                  type="button"
                  className="cx-secondary-button cx-collaboration-button"
                  disabled={busy || normalizeStatus(selectedTask.status) !== "ASSIGNED"}
                  onClick={() =>
                    void apply(
                      () => api.startCollaborationTask(detail!.run_id, selectedTask.spec.task_id),
                      `已开始 ${selectedTask.spec.task_id}`,
                    )
                  }
                >
                  开始
                </button>
                <button
                  type="button"
                  className="cx-secondary-button cx-collaboration-button"
                  disabled={busy || normalizeStatus(selectedTask.status) !== "RUNNING"}
                  onClick={() => {
                    setResultTask(selectedTask.spec.task_id);
                    setResultDraft(resultText(selectedTask));
                  }}
                >
                  提交结果
                </button>
                <button
                  type="button"
                  className="cx-secondary-button cx-collaboration-button"
                  disabled={busy || ["SUCCEEDED", "CANCELLED"].includes(normalizeStatus(selectedTask.status))}
                  onClick={() => {
                    setFailTask(selectedTask.spec.task_id);
                    setFailDraft(selectedTask.error ?? "");
                  }}
                >
                  标记失败
                </button>
              </div>
            </>
          ) : (
            <EmptyHint>在执行链路中选择一个步骤，查看它的参数、结果与失败原因。</EmptyHint>
          )}
        </AsideCard>
      </div>

      {createOpen && (
        <dialog className="detail-dialog collab-dialog" open>
          <form onSubmit={create}>
            <div className="dialog-head">
              <div>
                <span className="eyebrow">新协作</span>
                <h2>拆解目标并分配 Agent</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setCreateOpen(false)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>

            <label>
              目标
              <textarea
                rows={2}
                required
                maxLength={2000}
                placeholder="例如：完成季度经营分析报告并通过评审"
                value={objective}
                onChange={(event) => setObjective(event.target.value)}
              />
            </label>

            <label className="collab-number">
              最大返修次数
              <input
                type="number"
                min={0}
                max={10}
                value={maxRevisions}
                onChange={(event) => setMaxRevisions(event.target.value)}
              />
            </label>

            <fieldset className="collab-fieldset">
              <legend>任务</legend>
              {taskDrafts.map((task, index) => (
                <div className="collab-row" key={index}>
                  <input
                    placeholder="ID"
                    required
                    maxLength={128}
                    value={task.id}
                    onChange={(event) => updateTask(index, { id: event.target.value })}
                  />
                  <input
                    placeholder="标题"
                    required
                    maxLength={300}
                    value={task.title}
                    onChange={(event) => updateTask(index, { title: event.target.value })}
                  />
                  <input
                    placeholder="需要能力（逗号分隔）"
                    value={task.requires}
                    onChange={(event) => updateTask(index, { requires: event.target.value })}
                  />
                  <input
                    placeholder="依赖任务 ID"
                    value={task.dependsOn}
                    onChange={(event) => updateTask(index, { dependsOn: event.target.value })}
                  />
                  <input
                    type="number"
                    min={1}
                    max={200000}
                    value={task.budget}
                    onChange={(event) => updateTask(index, { budget: event.target.value })}
                  />
                  <button
                    className="icon-button"
                    type="button"
                    aria-label="删除任务"
                    disabled={taskDrafts.length === 1}
                    onClick={() => setTaskDrafts((previous) => previous.filter((_, position) => position !== index))}
                  >
                    <Icon name="close" size={14} />
                  </button>
                </div>
              ))}
              <button
                className="button subtle"
                type="button"
                onClick={() => setTaskDrafts((previous) => [...previous, emptyTask(previous.length + 1)])}
              >
                <Icon name="plus" size={14} /> 添加任务
              </button>
            </fieldset>

            <fieldset className="collab-fieldset">
              <legend>Agent</legend>
              {agentDrafts.map((agent, index) => (
                <div className="collab-row" key={index}>
                  <input
                    placeholder="ID"
                    required
                    maxLength={128}
                    value={agent.id}
                    onChange={(event) => updateAgent(index, { id: event.target.value })}
                  />
                  <input
                    placeholder="名称"
                    maxLength={120}
                    value={agent.name}
                    onChange={(event) => updateAgent(index, { name: event.target.value })}
                  />
                  <input
                    placeholder="能力（逗号分隔）"
                    value={agent.capabilities}
                    onChange={(event) => updateAgent(index, { capabilities: event.target.value })}
                  />
                  <input
                    type="number"
                    min={1}
                    max={8}
                    value={agent.maxParallel}
                    onChange={(event) => updateAgent(index, { maxParallel: event.target.value })}
                  />
                  <button
                    className="icon-button"
                    type="button"
                    aria-label="删除 Agent"
                    disabled={agentDrafts.length === 1}
                    onClick={() => setAgentDrafts((previous) => previous.filter((_, position) => position !== index))}
                  >
                    <Icon name="close" size={14} />
                  </button>
                </div>
              ))}
              <button
                className="button subtle"
                type="button"
                onClick={() => setAgentDrafts((previous) => [...previous, emptyAgent(previous.length + 1)])}
              >
                <Icon name="plus" size={14} /> 添加 Agent
              </button>
            </fieldset>

            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setCreateOpen(false)}>
                取消
              </button>
              <button className="button primary" type="submit" disabled={busy || objective.trim().length === 0}>
                创建协作
              </button>
            </div>
          </form>
        </dialog>
      )}

      {detail && resultTask && (
        <dialog className="detail-dialog" open>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              const taskId = resultTask;
              void apply(
                () => api.completeCollaborationTask(detail.run_id, taskId, resultDraft),
                `已提交 ${taskId} 的结果`,
              ).then(() => {
                setResultTask(null);
                setResultDraft("");
              });
            }}
          >
            <div className="dialog-head">
              <div>
                <span className="eyebrow">任务 {resultTask}</span>
                <h2>提交任务结果</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setResultTask(null)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <textarea
              rows={6}
              maxLength={4000}
              placeholder="结果摘要或交付引用"
              value={resultDraft}
              onChange={(event) => setResultDraft(event.target.value)}
            />
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setResultTask(null)}>
                取消
              </button>
              <button className="button primary" type="submit" disabled={busy || resultDraft.trim().length === 0}>
                完成任务
              </button>
            </div>
          </form>
        </dialog>
      )}

      {detail && failTask && (
        <dialog className="detail-dialog" open>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              const taskId = failTask;
              void apply(
                () => api.failCollaborationTask(detail.run_id, taskId, failDraft.trim()),
                `已标记 ${taskId} 失败`,
              ).then(() => {
                setFailTask(null);
                setFailDraft("");
              });
            }}
          >
            <div className="dialog-head">
              <div>
                <span className="eyebrow">任务 {failTask}</span>
                <h2>标记任务失败</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setFailTask(null)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <textarea
              rows={4}
              required
              maxLength={1000}
              placeholder="失败原因，会记录到运行消息与任务上"
              value={failDraft}
              onChange={(event) => setFailDraft(event.target.value)}
            />
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setFailTask(null)}>
                取消
              </button>
              <button className="button primary" type="submit" disabled={busy || failDraft.trim().length === 0}>
                确认失败
              </button>
            </div>
          </form>
        </dialog>
      )}
    </section>
  );
}
