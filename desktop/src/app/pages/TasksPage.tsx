import { useCallback, useEffect, useState } from "react";

import type { AgentRunSummary } from "../../types";
import { fmtTime, statusMeta } from "../../ui";
import { cancelControlTask, client, listControlTasks } from "../api";
import type { TaskControlSnapshot } from "../api";
import { useNavigate } from "../router";

/**
 * 任务中心。
 *
 * 标记、class 与状态文案与经典界面保持一致，因此 `style.css` 里的
 * `.page-head / .stat-row / .tabs / .trow` 规则原样生效。
 */
const FILTERS = [
  { key: "all", label: "全部" },
  { key: "running", label: "运行中" },
  { key: "queued", label: "排队中" },
  { key: "completed", label: "已完成" },
  { key: "failed", label: "失败" },
];

const ACTIVE = new Set(["queued", "running", "waiting_approval"]);

function match(run: AgentRunSummary, filter: string): boolean {
  if (filter === "all") return true;
  if (filter === "running") return ACTIVE.has(run.status);
  return run.status === filter;
}

function Empty({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="empty">
      <div className="empty-mark">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
          <path d="M4 6h16M4 12h16M4 18h10" />
        </svg>
      </div>
      <strong>{title}</strong>
      <p>{hint}</p>
    </div>
  );
}

function StatusChip({ status }: { status: string }) {
  const { label, tone } = statusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
}

function TaskRow({ run, onOpen }: { run: AgentRunSummary; onOpen: (id: string) => void }) {
  return (
    <button
      className="trow"
      type="button"
      data-run-id={run.id}
      aria-label={`查看运行 ${run.question || run.id}`}
      onClick={() => onOpen(run.id)}
    >
      <span className="task-glyph">
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2}>
          <path d="M4 6h16M4 12h16M4 18h10" />
        </svg>
      </span>
      <span className="trow-main">
        <span className="task-name">{run.question || "（无问题描述）"}</span>
        <span className="task-sub">{run.id.slice(0, 8)} · {run.step_count} 步</span>
      </span>
      <span className="who">{run.agent_name || "自动路由"}</span>
      <span className="who col-kb">{run.knowledge_base_name || "全部"}</span>
      <span className="who col-steps">{run.step_count}</span>
      <StatusChip status={run.status} />
      <span className="time">{fmtTime(run.created_at)}</span>
    </button>
  );
}

export function TasksPage() {
  const [runs, setRuns] = useState<AgentRunSummary[]>([]);
  const [filter, setFilter] = useState("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [controlRows, setControlRows] = useState<TaskControlSnapshot[]>([]);
  const [controlChildren, setControlChildren] = useState<Record<string, TaskControlSnapshot[]>>({});
  const [controlBusy, setControlBusy] = useState<string | null>(null);
  const navigate = useNavigate();

  const load = useCallback(async (alive: () => boolean) => {
    setLoading(true);
    try {
      const rows = await client.request<AgentRunSummary[]>("/agent/runs?limit=100");
      if (alive()) {
        setRuns(rows);
        setError(null);
      }
    } catch (cause) {
      if (alive()) setError(cause instanceof Error ? cause.message : String(cause));
    }
    try {
      const tasks = await listControlTasks({ limit: 50 });
      if (alive()) setControlRows(tasks.filter((task) => !task.parent_run_id));
    } catch {
      // 统一任务 API 不可用时，保留原有运行列表，不阻塞任务中心。
      if (alive()) setControlRows([]);
    } finally {
      if (alive()) setLoading(false);
    }
  }, []);

  useEffect(() => {
    let live = true;
    void load(() => live);
    return () => {
      live = false;
    };
  }, [load]);

  function refresh() {
    void load(() => true);
  }

  async function toggleChildren(taskId: string) {
    if (controlChildren[taskId]) {
      setControlChildren((previous) => {
        const next = { ...previous };
        delete next[taskId];
        return next;
      });
      return;
    }
    try {
      const children = await listControlTasks({ parent_id: taskId, limit: 100 });
      setControlChildren((previous) => ({ ...previous, [taskId]: children }));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }

  async function cancelTask(taskId: string) {
    if (controlBusy) return;
    setControlBusy(taskId);
    try {
      await cancelControlTask(taskId);
      await load(() => true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setControlBusy(null);
    }
  }

  const running = runs.filter((run) => run.status === "running").length;
  const queued = runs.filter((run) => run.status === "queued").length;
  const completed = runs.filter((run) => run.status === "completed").length;
  const failed = runs.filter((run) => run.status === "failed").length;
  const visible = runs.filter((run) => match(run, filter));

  return (
    <section className="view active" data-panel="tasks" aria-busy={loading}>
      {error ? <p className="form-error" role="alert">{error}</p> : null}

      <div className="page-head">
        <div>
          <h1>任务中心</h1>
          <p>集中查看对话、Agent 与工作流的运行进度、结果和失败原因。</p>
        </div>
        <div className="actions">
          <button className="btn" type="button" data-refresh onClick={refresh}>刷新</button>
          <button className="btn primary" type="button" data-new-chat onClick={() => navigate("workspace")}>
            ＋ 新建任务
          </button>
        </div>
      </div>

      {runs.length > 0 ? (
        <div className="stat-row">
          <div className="stat-cell"><span>运行中</span><strong>{running}</strong></div>
          <div className="stat-cell"><span>排队中</span><strong>{queued}</strong></div>
          <div className="stat-cell"><span>已完成</span><strong>{completed}</strong></div>
          <div className="stat-cell">
            <span>失败</span>
            <strong style={{ color: "var(--danger)" }}>{failed}</strong>
          </div>
        </div>
      ) : null}

      <div className="tabs">
        {FILTERS.map((item) => (
          <button
            key={item.key}
            className={`tab${item.key === filter ? " active" : ""}`}
            type="button"
            data-filter={item.key}
            onClick={() => setFilter(item.key)}
          >
            {item.label}
          </button>
        ))}
      </div>

      <section className="panel task-table">
        {visible.length > 0 ? (
          visible.map((run) => (
            <TaskRow key={run.id} run={run} onOpen={(id) => navigate("task-detail", id)} />
          ))
        ) : (
          <Empty
            title={runs.length === 0 ? "还没有任务记录" : "当前筛选下没有任务"}
            hint={runs.length === 0 ? "点击右上角「新建任务」即可开始" : `共 ${runs.length} 条记录，换一个筛选看看`}
          />
        )}
      </section>

      <section className="panel task-table">
        <div className="panel-head">
          <h2>运行任务树</h2>
          <span className="more">父子任务 · 统一 task_id 与事件游标</span>
        </div>
        <div className="panel-body">
          {controlRows.length > 0 ? (
            controlRows.map((task) => {
              const children = controlChildren[task.id];
              const terminal = ["succeeded", "failed", "cancelled"].includes(task.status);
              return (
                <div key={task.id}>
                  <div
                    className="trow"
                    role="button"
                    tabIndex={0}
                    onClick={() => navigate("task-detail", task.id)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") navigate("task-detail", task.id);
                    }}
                  >
                    <span className="task-glyph">
                      <svg width={12} height={12} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2}>
                        <path d="M4 6h16M4 12h16M4 18h10" />
                      </svg>
                    </span>
                    <span className="trow-main">
                      <span className="task-name">
                        {task.agent?.question || task.question_preview || "（无问题描述）"}
                      </span>
                      <span className="task-sub">
                        {`${task.id.slice(0, 8)} · ${task.kind} · ${task.answer_preview || "等待结果"}`}
                      </span>
                    </span>
                    <span className="who">{task.agent?.agent_name || "自动路由"}</span>
                    <StatusChip status={task.status} />
                    <button
                      className="btn sm"
                      type="button"
                      onClick={(event) => {
                        event.stopPropagation();
                        void toggleChildren(task.id);
                      }}
                    >
                      {children ? "收起" : "子任务"}
                    </button>
                    {task.actions.cancel?.supported && !terminal ? (
                      <button
                        className="btn sm"
                        type="button"
                        disabled={controlBusy === task.id}
                        onClick={(event) => {
                          event.stopPropagation();
                          void cancelTask(task.id);
                        }}
                      >
                        取消
                      </button>
                    ) : null}
                  </div>
                  {(children || []).map((child) => (
                    <div
                      className="trow"
                      key={child.id}
                      role="button"
                      tabIndex={0}
                      style={{ paddingLeft: 36 }}
                      onClick={() => navigate("task-detail", child.id)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") navigate("task-detail", child.id);
                      }}
                    >
                      <span className="task-glyph">↳</span>
                      <span className="trow-main">
                        <span className="task-name">
                          {child.agent?.question || child.question_preview || "（子任务）"}
                        </span>
                        <span className="task-sub">{`${child.id.slice(0, 8)} · ${child.kind}`}</span>
                      </span>
                      <StatusChip status={child.status} />
                    </div>
                  ))}
                </div>
              );
            })
          ) : (
            <div className="muted-box">暂无运行任务。桌面、手机与 CLI 共享同一任务记录。</div>
          )}
        </div>
      </section>

      <p className="table-foot">
        最近 {runs.length} 条记录 · 更新于 {fmtTime(new Date().toISOString())}
      </p>
    </section>
  );
}
