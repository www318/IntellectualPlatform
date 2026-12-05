import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import type {
  AgentDirectoryEntry,
  CollaborationRun,
  CollaborationRunSummary,
  CollaborationTask,
  CollaborationTaskExecution,
} from "../../types";
import { fmtTime, statusMeta, toast } from "../../ui";
import { client } from "../api";
import { Button, DataTable, EmptyState, PageHead } from "../ui";
import { CollaborationGraph } from "./CollaborationGraph";

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function latestExecution(executions: CollaborationTaskExecution[] | undefined, taskId: string) {
  let found: CollaborationTaskExecution | null = null;
  for (const execution of executions ?? []) {
    if (execution.task_id === taskId) found = execution;
  }
  return found;
}

function executionLabel(status: string): string {
  switch (status) {
    case "QUEUED": return "排队中";
    case "CLAIMED": return "已认领";
    case "RUNNING": return "执行中";
    case "SUCCEEDED": return "已完成";
    case "FAILED": return "失败";
    case "UNCERTAIN": return "结果未知";
    default: return status;
  }
}

interface TaskDraft {
  uid: string;
  title: string;
  budget: string;
  requires: string;
  dependsOn: string[];
}

function splitList(raw: string): string[] {
  return raw
    .split(/[,，、\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)
    .slice(0, 20);
}

function clampInt(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, Math.round(value)));
}

function parseJson<T>(raw: string, label: string): T | null {
  if (!raw.trim()) return null;
  try {
    return JSON.parse(raw) as T;
  } catch {
    toast(`${label}不是合法 JSON`, "error");
    return null;
  }
}

export function CollaborationsPage() {
  const [list, setList] = useState<CollaborationRunSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<CollaborationRun | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [reconcileChecks, setReconcileChecks] = useState<Record<string, string>>({});
  const listRequestId = useRef(0);
  const detailRequestId = useRef(0);
  const selectedIdRef = useRef(selectedId);
  selectedIdRef.current = selectedId;

  // 可视化创建表单：成员从 Agent 目录勾选，任务内联编辑，依赖用勾选表达。
  const [objective, setObjective] = useState("");
  const [maxRevisions, setMaxRevisions] = useState(2);
  const [directory, setDirectory] = useState<AgentDirectoryEntry[]>([]);
  const [directoryLoading, setDirectoryLoading] = useState(false);
  const [directoryError, setDirectoryError] = useState<string | null>(null);
  const [memberIds, setMemberIds] = useState<string[]>([]);
  const [memberMeta, setMemberMeta] = useState<Record<string, { capabilities: string; maxParallel: number }>>({});
  const [taskDrafts, setTaskDrafts] = useState<TaskDraft[]>([
    { uid: "task-1", title: "", budget: "2000", requires: "", dependsOn: [] },
  ]);
  const taskSeq = useRef(1);
  const directoryRequest = useRef(0);

  const loadList = useCallback(async () => {
    const request = ++listRequestId.current;
    setLoading(true);
    setError(null);
    try {
      const result = await client.request<{ runs: CollaborationRunSummary[] }>("/collaborations?limit=50");
      if (request !== listRequestId.current) return;
      setList(result.runs);
      const selected = selectedIdRef.current;
      const nextId = selected && result.runs.some((item) => item.id === selected) ? selected : result.runs[0]?.id ?? null;
      setSelectedId(nextId);
      if (!nextId) setDetail(null);
    } catch (cause) {
      if (request === listRequestId.current) setError(messageOf(cause));
    } finally {
      if (request === listRequestId.current) setLoading(false);
    }
  }, []);

  const loadDetail = useCallback(async (runId: string) => {
    const request = ++detailRequestId.current;
    try {
      const value = await client.request<CollaborationRun>(`/collaborations/${encodeURIComponent(runId)}`);
      if (request === detailRequestId.current) setDetail(value);
    } catch (cause) {
      if (request === detailRequestId.current) {
        setDetail(null);
        setError(messageOf(cause));
      }
    }
  }, []);

  useEffect(() => {
    void loadList();
    return () => { listRequestId.current += 1; };
  }, [loadList, refreshKey]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    void loadDetail(selectedId);
    return () => { detailRequestId.current += 1; };
  }, [selectedId, refreshKey, loadDetail]);

  // 自动执行期间后端会连续推进任务；结果未知时停止轮询，等待人工对账。
  const hasUncertain = (detail?.executions ?? []).some((execution) => execution.status === "UNCERTAIN");
  const autoRunning = detail !== null && !detail.terminal && detail.status === "RUNNING" && !hasUncertain;
  useEffect(() => {
    if (!autoRunning || !selectedId) return;
    const timer = window.setInterval(() => { void loadDetail(selectedId); }, 4000);
    return () => window.clearInterval(timer);
  }, [autoRunning, selectedId, loadDetail]);

  const loadDirectory = useCallback(async () => {
    const request = ++directoryRequest.current;
    setDirectoryLoading(true);
    setDirectoryError(null);
    try {
      const list = await client.request<AgentDirectoryEntry[]>("/agents/directory");
      if (request === directoryRequest.current) setDirectory(list);
    } catch (cause) {
      if (request === directoryRequest.current) setDirectoryError(messageOf(cause));
    } finally {
      if (request === directoryRequest.current) setDirectoryLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDirectory();
    return () => { directoryRequest.current += 1; };
  }, [loadDirectory]);

  function toggleMember(id: string): void {
    setMemberIds((current) => current.includes(id) ? current.filter((item) => item !== id) : [...current, id]);
    setMemberMeta((current) => current[id] ? current : { ...current, [id]: { capabilities: "", maxParallel: 2 } });
  }

  function updateMemberMeta(id: string, patch: Partial<{ capabilities: string; maxParallel: number }>): void {
    setMemberMeta((current) => {
      const meta = current[id] ?? { capabilities: "", maxParallel: 2 };
      return { ...current, [id]: { ...meta, ...patch } };
    });
  }

  function addTask(): void {
    taskSeq.current += 1;
    const uid = `task-${taskSeq.current}`;
    setTaskDrafts((current) => [...current, { uid, title: "", budget: "2000", requires: "", dependsOn: [] }]);
  }

  function updateTask(uid: string, patch: Partial<Pick<TaskDraft, "title" | "budget" | "requires">>): void {
    setTaskDrafts((current) => current.map((task) => task.uid === uid ? { ...task, ...patch } : task));
  }

  function removeTask(uid: string): void {
    setTaskDrafts((current) => current
      .filter((task) => task.uid !== uid)
      .map((task) => ({ ...task, dependsOn: task.dependsOn.filter((dep) => dep !== uid) })));
  }

  function toggleDependency(uid: string, dep: string): void {
    setTaskDrafts((current) => current.map((task) => {
      if (task.uid !== uid) return task;
      const exists = task.dependsOn.includes(dep);
      return { ...task, dependsOn: exists ? task.dependsOn.filter((item) => item !== dep) : [...task.dependsOn, dep] };
    }));
  }

  function resetForm(): void {
    setObjective("");
    setMaxRevisions(2);
    setMemberIds([]);
    setMemberMeta({});
    taskSeq.current = 1;
    setTaskDrafts([{ uid: "task-1", title: "", budget: "2000", requires: "", dependsOn: [] }]);
  }

  async function createRun(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const trimmedObjective = objective.trim();
    if (!trimmedObjective) {
      toast("请填写目标", "error");
      return;
    }
    if (memberIds.length === 0) {
      toast("至少选择一个协作成员", "error");
      return;
    }
    const agents = memberIds.map((id) => {
      const entry = directory.find((item) => item.id === id);
      const meta = memberMeta[id];
      return {
        id,
        name: entry?.name || id,
        capabilities: splitList(meta?.capabilities ?? ""),
        max_parallel: clampInt(meta?.maxParallel ?? 2, 1, 8),
      };
    });
    const validTasks = taskDrafts.filter((task) => task.title.trim());
    if (validTasks.length === 0) {
      toast("至少填写一个任务", "error");
      return;
    }
    const tasks = validTasks.map((task) => ({
      id: task.uid.slice(0, 128),
      title: task.title.trim().slice(0, 300),
      requires: splitList(task.requires),
      depends_on: task.dependsOn.filter((dep) => validTasks.some((item) => item.uid === dep)),
      budget_tokens: clampInt(Number(task.budget) || 2000, 1, 200_000),
    }));
    setBusy("创建协作运行");
    setError(null);
    try {
      const run = await client.request<CollaborationRun>("/collaborations", {
        method: "POST",
        body: {
          objective: trimmedObjective.slice(0, 2000),
          max_revisions: clampInt(maxRevisions, 0, 10),
          tasks,
          agents,
        },
      });
      setFormOpen(false);
      resetForm();
      setSelectedId(run.run_id);
      setDetail(run);
      setRefreshKey((current) => current + 1);
      toast("协作运行已创建", "ok");
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  async function startTask(runId: string, taskId: string) {
    if (busy || !runId) return;
    setBusy("启动任务");
    setError(null);
    try {
      await client.request<{ task_id: string; status: string; executing?: boolean }>(
        `/collaborations/${encodeURIComponent(runId)}/tasks/${encodeURIComponent(taskId)}/start?execute=true`,
        { method: "POST" },
      );
      const value = await client.request<CollaborationRun>(`/collaborations/${encodeURIComponent(runId)}`);
      setDetail(value);
      toast("任务已入队，等待 Worker 执行", "ok");
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  async function reconcileExecution(
    taskId: string,
    execution: CollaborationTaskExecution,
    action: "recheck" | "accept" | "mark_failed" | "defer",
  ) {
    if (busy || !selectedId) return;
    let note = "";
    if (action === "defer") {
      note = window.prompt("备注（稍后重查的原因）") ?? "";
      if (!note.trim()) return;
    }
    setBusy("对账");
    setError(null);
    try {
      const value = await client.request<CollaborationRun & { reconciliation?: { recommendation?: string } }>(
        `/collaborations/${encodeURIComponent(selectedId)}/tasks/${encodeURIComponent(taskId)}/executions/${encodeURIComponent(execution.id)}/reconcile`,
        { method: "POST", body: { action, expected_version: execution.reconcile_version, note } },
      );
      setDetail(value);
      setReconcileChecks((current) => {
        const next = { ...current };
        if (action === "recheck") next[execution.id] = value.reconciliation?.recommendation ?? "";
        else delete next[execution.id];
        return next;
      });
      toast(action === "recheck" ? "已重新核对子运行" : "对账结论已保存", "ok");
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  async function completeTask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !selectedId) return;
    const fields = new FormData(event.currentTarget);
    const taskId = String(fields.get("task_id") ?? "").trim();
    if (!taskId) return;
    const raw = String(fields.get("result") ?? "").trim();
    const result = raw ? parseJson<unknown>(raw, "结果") ?? raw : {};
    setBusy("完成任务");
    setError(null);
    try {
      await client.request<{ task_id: string; status: string; run_status: string }>(
        `/collaborations/${encodeURIComponent(selectedId)}/tasks/${encodeURIComponent(taskId)}/complete`,
        { method: "POST", body: { result } },
      );
      const value = await client.request<CollaborationRun>(`/collaborations/${encodeURIComponent(selectedId)}`);
      setDetail(value);
      toast("任务已完成", "ok");
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  async function failTask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !selectedId) return;
    const fields = new FormData(event.currentTarget);
    const taskId = String(fields.get("task_id") ?? "").trim();
    const reason = String(fields.get("error") ?? "").trim();
    if (!taskId || !reason) return;
    setBusy("标记失败");
    setError(null);
    try {
      await client.request<{ task_id: string; status: string; run_status: string }>(
        `/collaborations/${encodeURIComponent(selectedId)}/tasks/${encodeURIComponent(taskId)}/fail`,
        { method: "POST", body: { error: reason } },
      );
      const value = await client.request<CollaborationRun>(`/collaborations/${encodeURIComponent(selectedId)}`);
      setDetail(value);
      toast("任务已标记失败", "ok");
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  async function submitReview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !selectedId) return;
    const fields = new FormData(event.currentTarget);
    const verdict = (String(fields.get("verdict") ?? "") || "ACCEPT") as "ACCEPT" | "REVISE";
    const feedback = String(fields.get("feedback") ?? "").trim();
    setBusy("提交评审");
    setError(null);
    try {
      await client.request<{ verdict: string; status: string; revision: number }>(
        `/collaborations/${encodeURIComponent(selectedId)}/review`,
        { method: "POST", body: { verdict, feedback: feedback || undefined } },
      );
      const value = await client.request<CollaborationRun>(`/collaborations/${encodeURIComponent(selectedId)}`);
      setDetail(value);
      setRefreshKey((current) => current + 1);
      toast("评审已提交", "ok");
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="view active" data-panel="collaborations">
      <PageHead
        title="协作运行"
        description="多 Agent 协作的任务图、共享区与修订评审。"
        actions={<>
          <button className="btn" type="button" onClick={() => setRefreshKey((current) => current + 1)}>刷新</button>
          <button className="btn primary" type="button" onClick={() => setFormOpen((current) => !current)}>
            {formOpen ? "取消创建" : "＋ 新建协作"}
          </button>
        </>}
      />

      {error && <div className="ep-error" role="alert">{error}</div>}
      {busy && <div className="ep-busy" role="status">正在处理：{busy}…</div>}

      {formOpen && (
        <form className="ep-form collab-form" onSubmit={createRun}>
          <div className="ep-grid-2">
            <label className="ep-field">
              <span>目标</span>
              <input value={objective} onChange={(event) => setObjective(event.target.value)} required placeholder="例如：产出季度竞品分析报告" />
            </label>
            <label className="ep-field">
              <span>最大修订次数</span>
              <input type="number" min={0} max={10} value={maxRevisions} onChange={(event) => setMaxRevisions(Number(event.target.value) || 0)} />
            </label>
          </div>

          <div className="collab-section">
            <div className="collab-section-head">
              <strong>协作成员</strong>
              <small>从 Agent 目录选择；能力标签留空表示不限能力</small>
            </div>
            {directoryError ? (
              <div className="collab-hint-error">
                {directoryError}
                <button className="btn sm" type="button" onClick={() => void loadDirectory()}>重试</button>
              </div>
            ) : directoryLoading ? (
              <p className="ep-muted">加载 Agent 目录…</p>
            ) : directory.length === 0 ? (
              <p className="ep-muted">Agent 目录为空，请先在「Agent 协作看板」创建 Agent。</p>
            ) : (
              <div className="collab-members">
                {directory.map((agent) => {
                  const selected = memberIds.includes(agent.id);
                  return (
                    <div key={agent.id} className={`collab-member${selected ? " is-on" : ""}`}>
                      <label className="collab-member-main">
                        <input type="checkbox" checked={selected} onChange={() => toggleMember(agent.id)} />
                        <span>
                          <strong>{agent.name}</strong>
                          <small>{agent.description || agent.id}{agent.is_builtin ? " · 内置" : ""}</small>
                        </span>
                      </label>
                      {selected ? (
                        <div className="collab-member-meta">
                          <input
                            aria-label={`${agent.name} 能力标签`}
                            placeholder="能力标签，逗号分隔（可空）"
                            value={memberMeta[agent.id]?.capabilities ?? ""}
                            onChange={(event) => updateMemberMeta(agent.id, { capabilities: event.target.value })}
                          />
                          <label>
                            并发
                            <input
                              type="number"
                              min={1}
                              max={8}
                              value={memberMeta[agent.id]?.maxParallel ?? 2}
                              onChange={(event) => updateMemberMeta(agent.id, { maxParallel: Number(event.target.value) || 1 })}
                            />
                          </label>
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          <div className="collab-section">
            <div className="collab-section-head">
              <strong>任务</strong>
              <button className="btn sm" type="button" onClick={addTask}>＋ 添加任务</button>
            </div>
            <div className="collab-tasks">
              {taskDrafts.map((task, index) => (
                <div className="collab-task" key={task.uid}>
                  <div className="collab-task-head">
                    <span className="collab-task-index">任务 {index + 1}</span>
                    <button className="btn sm" type="button" onClick={() => removeTask(task.uid)} disabled={taskDrafts.length === 1}>移除</button>
                  </div>
                  <div className="ep-grid-2">
                    <label className="ep-field">
                      <span>标题</span>
                      <input value={task.title} onChange={(event) => updateTask(task.uid, { title: event.target.value })} placeholder="例如：资料检索" />
                    </label>
                    <label className="ep-field">
                      <span>预算 tokens</span>
                      <input type="number" min={1} max={200000} value={task.budget} onChange={(event) => updateTask(task.uid, { budget: event.target.value })} />
                    </label>
                  </div>
                  <label className="ep-field">
                    <span>能力要求（可选，逗号分隔；留空表示任意 Agent）</span>
                    <input value={task.requires} onChange={(event) => updateTask(task.uid, { requires: event.target.value })} placeholder="例如：search, analysis" />
                  </label>
                  <div className="ep-field">
                    <span>依赖任务（可选）</span>
                    {taskDrafts.length <= 1 ? (
                      <small className="ep-muted">暂无可依赖的其他任务</small>
                    ) : (
                      <div className="collab-deps">
                        {taskDrafts.filter((other) => other.uid !== task.uid).map((other) => {
                          const otherIndex = taskDrafts.findIndex((item) => item.uid === other.uid);
                          return (
                            <label key={other.uid} className="collab-dep">
                              <input
                                type="checkbox"
                                checked={task.dependsOn.includes(other.uid)}
                                onChange={() => toggleDependency(task.uid, other.uid)}
                              />
                              {other.title.trim() || `任务 ${otherIndex + 1}`}
                            </label>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="ep-form-actions">
            <button className="btn primary" type="submit" disabled={Boolean(busy)}>创建协作运行</button>
          </div>
        </form>
      )}

      {loading && list.length === 0 ? (
        <section className="panel"><div className="panel-body ep-loading">加载中…</div></section>
      ) : list.length === 0 ? (
        !formOpen ? (
          <section className="panel">
            <div className="panel-body">
              <EmptyState
                title="还没有协作运行"
                description="选择已有 Agent 作为成员，填写任务并设置依赖，即可创建一次多 Agent 协作。"
                action={
                  <Button variant="primary" onClick={() => setFormOpen(true)}>
                    ＋ 新建协作
                  </Button>
                }
              />
            </div>
          </section>
        ) : null
      ) : (
        <div className="ep-split">
          <section className="panel ep-list">
            <div className="panel-head"><h2>协作运行</h2><span className="more">{list.length}</span></div>
            {list.length === 0 ? (
              <div className="panel-body"><EmptyState title="还没有协作运行" description="创建后可以在这里跟进任务与评审" /></div>
            ) : list.map((run) => {
              const meta = statusMeta(run.status);
              return (
                <button
                  key={run.id}
                  className={`ep-row${run.id === selectedId ? " active" : ""}`}
                  type="button"
                  onClick={() => setSelectedId(run.id)}
                >
                  <span className="ep-row-main">
                    <strong>{run.objective || "（无目标）"}</strong>
                    <small>{run.status} · 修订 {run.revision}/{run.max_revisions} · {fmtTime(run.created_at)}</small>
                  </span>
                  <span className="ep-row-side"><span className={"chip" + (meta.tone ? " " + meta.tone : "")}>{meta.label}</span></span>
                </button>
              );
            })}
          </section>
          <section className="panel ep-detail">
            {!detail ? (
              <div className="ep-detail-body ep-muted">选择协作运行查看任务与评审</div>
            ) : (() => {
              const run = detail;
              const tasks = Object.values(run.tasks ?? {});
              const ready = run.ready_tasks ?? [];
              const runMeta = statusMeta(run.status);
              const canReview = !run.terminal && (run.status === "REVIEWING" || run.status === "review");
              const finalReview = [...(run.messages ?? [])].reverse().find((message) => message.type === "review" && message.verdict);
              return (
                <div className="ep-detail-body">
                  <div className="ep-detail-title">
                    <h2>{run.objective}</h2>
                    <span className={"chip" + (runMeta.tone ? " " + runMeta.tone : "")}>{runMeta.label}</span>
                  </div>
                  <div className="ep-meta">运行 {run.run_id} · 修订 {run.revision}/{run.max_revisions} · 版本 {run.version}
                    {!run.terminal && run.status === "RUNNING" && tasks.some((task) => task.status === "RUNNING") && (
                      <span className="ep-muted"> · 自动执行中</span>
                    )}
                  </div>

                  <section className="panel ep-panel">
                    <div className="panel-head"><h2>任务</h2></div>
                    {tasks.length === 0 ? (
                      <p className="ep-muted">暂无任务</p>
                    ) : (
                      <DataTable<CollaborationTask>
                        columns={[
                          {
                            key: "task",
                            header: "任务",
                            render: (task) => (
                              <>
                                <strong>{task.spec.title || task.spec.task_id}</strong>
                                <div className="ep-muted">
                                  {task.spec.task_id} · 预算 {task.spec.budget_tokens} tokens
                                </div>
                              </>
                            ),
                          },
                          {
                            key: "depends_on",
                            header: "依赖",
                            render: (task) => (
                              task.spec.depends_on?.length ? task.spec.depends_on.map((dependency) => {
                                const dependencyTask = run.tasks[dependency];
                                return <span className="ep-dependency-chip" key={dependency}>{dependencyTask?.spec.title || dependency}</span>;
                              }) : <span className="ep-muted">无</span>
                            ),
                          },
                          {
                            key: "status",
                            header: "状态",
                            render: (task) => {
                              const meta = statusMeta(task.status);
                              const execution = latestExecution(run.executions, task.spec.task_id);
                              return (
                                <>
                                  <span className={"chip" + (meta.tone ? " " + meta.tone : "")}>{meta.label}</span>
                                  {execution ? (
                                    <div className="ep-muted">
                                      {executionLabel(execution.status)}
                                      {execution.error ? ` · ${execution.error}` : ""}
                                    </div>
                                  ) : null}
                                  {execution?.status === "UNCERTAIN" ? (
                                    <div>
                                      <div className="ep-muted">
                                        子运行 {execution.child_run_id ?? "—"} · 最后检查 {execution.last_checked_at ? fmtTime(execution.last_checked_at) : "未检查"}
                                        {execution.reconcile_note ? ` · ${execution.reconcile_note}` : ""}
                                      </div>
                                      <div style={{ display: "flex", gap: 6, marginTop: 4, flexWrap: "wrap" }}>
                                        <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void reconcileExecution(task.spec.task_id, execution, "recheck")}>重查</button>
                                        {reconcileChecks[execution.id] === "completed" ? (
                                          <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void reconcileExecution(task.spec.task_id, execution, "accept")}>接受结果</button>
                                        ) : null}
                                        {reconcileChecks[execution.id] === "failed" ? (
                                          <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void reconcileExecution(task.spec.task_id, execution, "mark_failed")}>标记失败</button>
                                        ) : null}
                                        <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void reconcileExecution(task.spec.task_id, execution, "defer")}>稍后处理</button>
                                      </div>
                                    </div>
                                  ) : null}
                                </>
                              );
                            },
                          },
                          { key: "assignee", header: "执行者", render: (task) => task.assignee || "—" },
                          {
                            key: "attempts",
                            header: "尝试",
                            render: (task) => latestExecution(run.executions, task.spec.task_id)?.attempt ?? task.attempts,
                          },
                          {
                            key: "actions",
                            header: "操作",
                            render: (task) => {
                              const id = task.spec.task_id;
                              const startable = (task.status === "pending" || task.status === "ASSIGNED") && ready.includes(id);
                              return startable ? (
                                <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void startTask(run.run_id, id)}>开始执行</button>
                              ) : "—";
                            },
                          },
                        ]}
                        rows={tasks}
                        rowKey={(task) => task.spec.task_id}
                      />
                    )}
                  </section>

                  <section className="panel ep-panel">
                    <div className="panel-head">
                      <h2>任务依赖</h2>
                      <span className="more">{tasks.length} 个任务</span>
                    </div>
                    <div className="panel-body">
                      <div className="collab-graph-scroll">
                        <CollaborationGraph tasks={tasks} />
                      </div>
                    </div>
                  </section>

                  <section className="panel ep-panel">
                    <div className="panel-head"><h2>任务变更</h2></div>
                    <form className="ep-inline-form" onSubmit={completeTask}>
                      <select name="task_id">
                        {tasks.map((task) => (
                          <option key={task.spec.task_id} value={task.spec.task_id}>{task.spec.title || task.spec.task_id}</option>
                        ))}
                      </select>
                      <input name="result" placeholder={'结果 JSON，例如 {"output":"..."}'} />
                      <button className="btn sm" type="submit" disabled={Boolean(busy)}>标记完成</button>
                    </form>
                    <form className="ep-inline-form" onSubmit={failTask}>
                      <select name="task_id">
                        {tasks.map((task) => (
                          <option key={task.spec.task_id} value={task.spec.task_id}>{task.spec.title || task.spec.task_id}</option>
                        ))}
                      </select>
                      <input name="error" required placeholder="失败原因" />
                      <button className="btn sm" type="submit" disabled={Boolean(busy)}>标记失败</button>
                    </form>
                  </section>

                  <section className="panel ep-panel">
                    <div className="panel-head"><h2>评审</h2></div>
                    {canReview ? (
                      <form className="ep-form" onSubmit={submitReview}>
                        <label className="ep-field">
                          <span>结论</span>
                          <select name="verdict" defaultValue="ACCEPT">
                            <option value="ACCEPT">接受</option>
                            <option value="REVISE">要求修订</option>
                          </select>
                        </label>
                        <label className="ep-field">
                          <span>反馈</span>
                          <textarea name="feedback" rows={3} spellCheck={false} placeholder="给协作 Agent 的反馈" />
                        </label>
                        <div className="ep-form-actions">
                          <button className="btn primary" type="submit" disabled={Boolean(busy)}>提交评审</button>
                        </div>
                      </form>
                    ) : finalReview ? (
                      <div className="ep-review-summary">
                        <div className="ep-review-verdict">
                          <span className={`chip${finalReview.verdict === "ACCEPT" ? " ok" : finalReview.verdict === "REVISE" ? " warn" : ""}`}>
                            {finalReview.verdict === "ACCEPT" ? "已接受" : finalReview.verdict === "REVISE" ? "要求修订" : finalReview.verdict}
                          </span>
                          <span className="ep-muted">{finalReview.reviewer ? `评审人 ${finalReview.reviewer}` : "最终评审结论"}</span>
                        </div>
                        <p>{finalReview.feedback?.trim() || "评审已提交，未填写补充反馈。"}</p>
                        {finalReview.revision !== undefined && <small className="ep-muted">评审修订版本 {finalReview.revision}</small>}
                      </div>
                    ) : (
                      <p className="ep-muted">当前状态不可评审（需等待进入 review 阶段）。</p>
                    )}
                  </section>

                  <section className="panel ep-panel">
                    <div className="panel-head"><h2>消息</h2></div>
                    {(run.messages ?? []).length === 0 ? (
                      <p className="ep-muted">暂无消息</p>
                    ) : (
                      <ul className="ep-bullets">
                        {(run.messages ?? []).map((message, index) => (
                          <li key={index}>
                            <strong>{message.type}</strong>
                            {message.task_id ? ` · 任务 ${message.task_id}` : ""}
                            {message.verdict ? ` · ${message.verdict}` : ""}
                            {message.feedback ? <div className="ep-muted">{message.feedback}</div> : null}
                            {message.reason ? <div className="ep-muted">{message.reason}</div> : null}
                          </li>
                        ))}
                      </ul>
                    )}
                  </section>
                </div>
              );
            })()}
          </section>
        </div>
      )}
    </section>
  );
}
