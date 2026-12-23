import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ApiError } from "@ipx/ui-contract";

import type { RunEventItem, TeamBoard, TeamRunSummary, TeamTask } from "../../types";
import { fmtTime, runStatusMeta, statusMeta } from "../../ui";
import { client } from "../api";
import { useAuth } from "../auth";
import { notifyRecoveryChanged, rememberRecoveryEntry } from "../recovery";
import { openRunEventStream } from "../realtime/run-events";
import type { RunEventEnvelope as Envelope } from "../realtime/run-events";
import { useRealtimeEvents } from "../realtime/useRealtimeEvents";
import { goBack, useNavigate } from "../router";
import { Button, EmptyState, ErrorState, Insight, PageHead, RunStatusChip, StatsRow } from "../ui";
import { CreateTeamRunDialog } from "./CreateTeamRunDialog";
import { RunDeliveries } from "./RunDeliveries";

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

interface TeamReplayState {
  index: number;
  playing: boolean;
  speed: number;
}

const COLUMNS: { key: TeamTask["column"]; label: string; tone: string }[] = [
  { key: "pending", label: "待执行", tone: "" },
  { key: "running", label: "执行中", tone: "brand" },
  { key: "succeeded", label: "已完成", tone: "ok" },
  { key: "failed", label: "失败", tone: "danger" },
];

function replayDelay(speed: number): number {
  return Math.max(200, Math.round(900 / Math.max(1, speed)));
}

/** Keep the run picker in step with a board poll without replacing the whole list. */
export function syncRunSummaryFromBoard(runs: TeamRunSummary[], board: TeamBoard): TeamRunSummary[] {
  let changed = false;
  const next = runs.map((run) => {
    if (run.id !== board.run.id) return run;
    if (
      run.status === board.run.status &&
      run.completed_at === board.run.completed_at &&
      run.task_count === board.stats.total
    ) {
      return run;
    }
    changed = true;
    return {
      ...run,
      status: board.run.status,
      completed_at: board.run.completed_at,
      task_count: board.stats.total,
    };
  });
  return changed ? next : runs;
}

function RunRow({
  run,
  selected,
  onSelect,
}: {
  run: TeamRunSummary;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <button className={`team-run${selected ? " active" : ""}`} type="button" onClick={onSelect}>
      <span className="team-run-top">
        <strong>{run.team_name || "Agent Team"}</strong>
        <RunStatusChip status={run.status} />
      </span>
      <span className="team-run-objective">
        {run.objective.length > 70 ? `${run.objective.slice(0, 70)}…` : run.objective}
      </span>
      <span className="team-run-meta">
        {run.task_count} 个任务 · {fmtTime(run.created_at)}
      </span>
    </button>
  );
}

function TaskCard({
  task,
  highlighted,
  onToggle,
  onOpenChild,
}: {
  task: TeamTask;
  highlighted: boolean;
  onToggle: () => void;
  onOpenChild: () => void;
}) {
  const duration =
    task.started_at && task.completed_at
      ? `${Math.max(
          0,
          Math.round(
            (new Date(task.completed_at).getTime() - new Date(task.started_at).getTime()) / 1000,
          ),
        )}s`
      : "";
  const tone =
    task.column === "failed"
      ? " danger"
      : task.column === "succeeded"
        ? " ok"
        : task.column === "running"
          ? " brand"
          : "";
  return (
    <div
      className={`board-card${highlighted ? " highlight" : ""}`}
      data-task-key={task.task_key}
      onClick={onToggle}
    >
      <div className="board-card-top">
        <span className="board-key">{task.task_key}</span>
        <span className={`chip${tone}`}>{statusMeta(task.status?.toLowerCase()).label}</span>
      </div>
      <strong>{task.title}</strong>
      <div className="board-card-meta">
        {task.agent_name || "未指派"}
        {duration ? ` · ${duration}` : ""}
      </div>
      {task.worktree ? <div className="board-card-meta">{task.worktree.branch} · Worktree {task.worktree.status} · Device {task.worktree.device_id.slice(0, 8)}</div> : null}
      {task.error ? <div className="board-card-error">{task.error.slice(0, 120)}</div> : null}
      {!task.error && task.result_summary ? (
        <div className="board-card-summary">{task.result_summary.slice(0, 100)}</div>
      ) : null}
      {task.child_run_id ? (
        <button
          className="link-btn"
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            onOpenChild();
          }}
        >
          子运行 {task.child_run_id.slice(0, 8)}
        </button>
      ) : null}
    </div>
  );
}

function EventLine({ event, active, onJump }: { event: RunEventItem; active: boolean; onJump: () => void }) {
  const payload = event.payload as Record<string, unknown>;
  const task = payload.task_key ? ` · ${String(payload.task_key)}` : "";
  const detail = payload.title
    ? ` · ${String(payload.title)}`
    : payload.error
      ? ` · ${String(payload.error).slice(0, 60)}`
      : "";
  return (
    <button
      className={`replay-event${active ? " active" : ""}`}
      type="button"
      onClick={onJump}
    >
      <span className="event-seq">#{event.aggregate_version}</span>
      <span className="replay-event-main">
        <strong>{event.event_type.replace(/^execution\./, "")}</strong>
        <small>
          {fmtTime(event.occurred_at)}
          {task}
          {detail}
        </small>
      </span>
    </button>
  );
}

/**
 * 多 Agent 团队看板与回放。
 *
 * 回放按事件序号推进：每一帧把 `payload.task_key` 反映到 `taskFilter`，
 * 看板高亮到"当时正在处理的任务"。播放节奏由 `replayDelay(speed)` 决定。
 */
export function TeamsPage(props: { initialRunId?: string | null }) {
  const { initialRunId = null } = props;
  const navigate = useNavigate();
  const { user } = useAuth();
  const [runs, setRuns] = useState<TeamRunSummary[]>([]);
  const [board, setBoard] = useState<TeamBoard | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(initialRunId);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [replay, setReplay] = useState<TeamReplayState>({ index: 0, playing: false, speed: 1 });
  const [taskFilter, setTaskFilter] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [boardPoll, setBoardPoll] = useState(0);
  const [createOpen, setCreateOpen] = useState(false);

  const runEvents = useRealtimeEvents<RunEventItem, Envelope>(
    selectedRunId
      ? {
          key: selectedRunId,
          open: (after, signal) => openRunEventStream(selectedRunId, after, signal),
          interpret: (envelope, cursor) => {
            const next = cursor + 1;
            const eventType = envelope.event_type ?? "";
            return {
              item: toItem(envelope, next),
              cursor: typeof envelope.aggregate_version === "number" ? envelope.aggregate_version : next,
              terminal: eventType.startsWith("execution.team.succeeded")
                || eventType.startsWith("execution.team.failed")
                || eventType.startsWith("execution.team.cancelled"),
            };
          },
          keyOf: (item) => item.event_id,
          reconnect: true,
          shouldRetry: (cause) => {
            const status = (cause as { status?: unknown } | null)?.status;
            return status === 404 || typeof status !== "number" || status === 408 || status === 429 || status >= 500;
          },
        }
      : null,
  );
  const events = runEvents.items;
  const eventsLoading =
    Boolean(selectedRunId) &&
    (runEvents.connection === "connecting" || runEvents.connection === "live");
  const eventsReconnecting =
    runEvents.connection === "reconnecting" || runEvents.connection === "polling";

  const eventsRef = useRef(events);
  eventsRef.current = events;
  const replayRef = useRef(replay);
  replayRef.current = replay;

  useEffect(() => {
    if (initialRunId) setSelectedRunId(initialRunId);
  }, [initialRunId]);

  // Selecting another run invalidates its board before paint. Keep this keyed
  // to selectedRunId only so manual refresh and polling can retain the current
  // board while their request is in flight.
  useLayoutEffect(() => {
    setBoard(null);
    setError(null);
  }, [selectedRunId]);

  // An active run polls its board; that refresh must not rewind a replay the
  // user is stepping through or clear the task they selected.
  useEffect(() => {
    setReplay({ index: 0, playing: false, speed: replayRef.current.speed });
    setTaskFilter(null);
  }, [selectedRunId, reloadKey]);

  const lastEventSeq = events.reduce(
    (max, event) => Math.max(max, Number(event.aggregate_version) || 0),
    0,
  );

  useEffect(() => {
    if (!board || !user) return;
    rememberRecoveryEntry(
      window.localStorage,
      { tenant_id: user.tenant_id, user_id: user.id },
      {
        project_id: board.run.project_id ?? null,
        run_id: board.run.id,
        view: "teams",
        last_event_seq: lastEventSeq > 0 ? lastEventSeq : null,
        last_status: board.run.status,
      },
    );
    notifyRecoveryChanged();
  }, [board, lastEventSeq, user?.id, user?.tenant_id]);

  const applyIndex = useCallback((next: number) => {
    const list = eventsRef.current;
    if (!list.length) return;
    const index = Math.min(Math.max(next, 0), list.length - 1);
    setReplay((current) => ({ ...current, index }));
    const payload = list[index]?.payload as Record<string, unknown> | undefined;
    setTaskFilter(payload?.task_key ? String(payload.task_key) : null);
  }, []);

  useEffect(() => {
    let live = true;
    setLoading(true);
    client
      .request<TeamRunSummary[]>("/team-runs?limit=30")
      .then((rows) => {
        if (!live) return;
        setRuns(rows);
        setSelectedRunId((current) => current ?? rows[0]?.id ?? null);
        setError(null);
      })
      .catch((cause: unknown) => {
        if (live) setError(cause instanceof Error ? cause.message : String(cause));
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [reloadKey]);

  useEffect(() => {
    if (!selectedRunId) {
      setBoard(null);
      return;
    }
    let live = true;

    client
      .request<TeamBoard>(`/team-runs/${encodeURIComponent(selectedRunId)}/board`)
      .then((payload) => {
        if (live) {
          setBoard(payload);
          setRuns((current) => syncRunSummaryFromBoard(current, payload));
          setError(null);
        }
      })
      .catch((cause: unknown) => {
        if (live && !(cause instanceof ApiError && cause.status === 404)) setError(cause instanceof Error ? cause.message : String(cause));
      });

    return () => {
      live = false;
    };
  }, [selectedRunId, reloadKey, boardPoll]);

  useEffect(() => {
    if (!selectedRunId || (board && ["completed", "partial", "failed", "cancelled"].includes(board.run.status))) return;
    const timer = window.setInterval(() => setBoardPoll((value) => value + 1), 2500);
    return () => window.clearInterval(timer);
  }, [selectedRunId, board?.run.status]);

  // 播放：只依赖 playing/speed，推进时读 ref，避免闭包拿到旧 index。
  useEffect(() => {
    if (!replay.playing) return;
    const delay = replayDelay(replay.speed);
    const timer = window.setInterval(() => {
      const list = eventsRef.current;
      const current = replayRef.current;
      if (!list.length) return;
      if (current.index >= list.length - 1) {
        setReplay({ ...current, playing: false });
        return;
      }
      applyIndex(current.index + 1);
    }, delay);
    return () => window.clearInterval(timer);
  }, [replay.playing, replay.speed, applyIndex]);

  function stopPlayback() {
    setReplay((current) => ({ ...current, playing: false }));
  }

  function togglePlayback() {
    const current = replayRef.current;
    if (current.playing) {
      stopPlayback();
    } else {
      setReplay((state) => ({
        ...state,
        playing: true,
        index: state.index >= eventsRef.current.length - 1 ? 0 : state.index,
      }));
    }
  }

  function toggleTaskFilter(taskKey: string) {
    stopPlayback();
    setTaskFilter((current) => (current === taskKey ? null : taskKey));
  }

  async function cancelSelectedRun() {
    if (!selectedRunId || !window.confirm("取消该 Team Run？正在执行的 Agent 会收到取消信号，尚未启动的任务将停止。")) return;
    try {
      await client.request(`/team-runs/${encodeURIComponent(selectedRunId)}/cancel`, { method: "POST" });
      setBoardPoll((value) => value + 1);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }

  const current = events[replay.index] ?? null;
  const currentTask = current ? String((current.payload as Record<string, unknown>).task_key ?? "") : "";
  const activeTask = taskFilter ?? currentTask;

  return (
    <section className="view active" data-panel="teams">
      <PageHead
        title="Agent Team"
        description="Team Run 与单 Agent 共用同一执行索引与事件流；看板按状态分列，Replay 可按事件序列回放。"
        meta={<span className="admin-scope"><i></i>租户级</span>}
        actions={<>
          <Button onClick={() => goBack("more")}>← 返回</Button>
          <Button variant="primary" onClick={() => setCreateOpen(true)}>创建开发运行</Button>
          <Button onClick={() => setReloadKey((key) => key + 1)}>刷新</Button>
        </>}
      />

      {error ? <ErrorState message={error} retry={() => setReloadKey((key) => key + 1)} /> : null}

      {board ? (
        <StatsRow
          cells={[
            { label: "任务", value: board.stats.total },
            { label: "执行中", value: board.stats.running, tone: board.stats.running > 0 ? "danger" : undefined },
            { label: "已完成", value: board.stats.succeeded, tone: "ok" },
            { label: "失败", value: board.stats.failed, tone: board.stats.failed > 0 ? "danger" : undefined },
          ]}
        />
      ) : null}

      {board ? (
        <Insight
          text={
            board.run.status === "completed"
              ? "本次团队运行全部任务完成；可在下方 Replay 按事件回放执行过程。"
              : board.run.status === "partial"
                ? `本次团队运行部分失败${board.run.error ? `：${board.run.error}` : ""}；失败任务保留在看板最后一列。`
                : `团队运行状态：${runStatusMeta(board.run.status).label}；看板会随任务更新。`
          }
          tone={board.stats.failed > 0 ? "warn" : "ok"}
        />
      ) : (
        <Insight text="从左侧选择 Team Run 查看执行看板与事件回放，也可以在 Desktop 中规划并启动受控开发运行。" />
      )}

      <div className="team-layout">
        <aside className="panel team-rail">
          <div className="chat-rail-head">Team Run</div>
          {loading && runs.length === 0 ? (
            <div className="muted-box">正在读取团队运行…</div>
          ) : runs.length === 0 ? (
            <EmptyState title="还没有 Team Run" description="创建开发运行后，Team DAG、Worktree 和事件会显示在这里" />
          ) : (
            <div className="team-runs">
              {runs.map((run) => (
                <RunRow
                  key={run.id}
                  run={run}
                  selected={run.id === selectedRunId}
                  onSelect={() => {
                    setSelectedRunId(run.id);
                    navigate("teams", run.id);
                  }}
                />
              ))}
            </div>
          )}
        </aside>

        <div className="team-main">
          {board ? (
            <>
              <section className="panel team-board-panel">
                <div className="panel-head">
                  <h2>{board.run.team_name || "Agent Team"}</h2>
                  <div className="team-board-actions">
                    <span className="more">
                      {runStatusMeta(board.run.status).label} · {board.run.total_tokens.toLocaleString()} tokens · ${board.run.total_cost_usd.toFixed(4)} · {fmtTime(board.run.created_at)}
                    </span>
                    {board.run.supervisor_run_id ? <Button size="sm" onClick={() => navigate("agent-command-center", board.run.supervisor_run_id)}>打开指挥中心</Button> : null}
                    {["running", "pending", "queued"].includes(board.run.status.toLowerCase()) ? <Button size="sm" onClick={() => void cancelSelectedRun()}>取消运行</Button> : null}
                  </div>
                </div>
                <div className="panel-body team-board-sub">{board.run.objective}</div>
                {board.run.files_scope ? <div className="team-scope-readonly">
                  <strong>Files Scope</strong>
                  <span>{board.run.files_scope.allowed_paths?.join(", ") || "无允许路径"}</span>
                  <small>Read {board.run.files_scope.read_permissions ? "on" : "off"} · Write {board.run.files_scope.write_permissions ? "on" : "off"} · Delete {board.run.files_scope.delete_permissions ? "on" : "off"}</small>
                </div> : null}
                <div className="board">
                  {COLUMNS.map((column) => (
                    <div key={column.key} className="board-col" data-column={column.key}>
                      <div className="board-col-head">
                        <span>{column.label}</span>
                        <em>{board.stats[column.key]}</em>
                      </div>
                      <div className="board-col-body">
                        {board.tasks.filter((task) => task.column === column.key).length > 0 ? (
                          board.tasks
                            .filter((task) => task.column === column.key)
                            .map((task) => (
                              <TaskCard
                                key={task.id}
                                task={task}
                                highlighted={task.task_key === activeTask}
                                onToggle={() => toggleTaskFilter(task.task_key)}
                                onOpenChild={() => {
                                  if (task.child_run_id) navigate("task-detail", task.child_run_id);
                                }}
                              />
                            ))
                        ) : (
                          <div className="board-empty">—</div>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </section>

              <RunDeliveries
                runId={board.run.id}
                revision={`${board.run.status}:${board.run.completed_at ?? ""}`}
              />

              <section className="panel replay-panel">
                <div className="panel-head">
                  <h2>Replay</h2>
                  <span className="more">
                    {events.length} 个事件 · #{current?.aggregate_version ?? 0}
                  </span>
                </div>
                <div className="panel-body replay-controls">
                  <button
                    className="btn sm"
                    type="button"
                    onClick={() => {
                      stopPlayback();
                      applyIndex(replayRef.current.index - 1);
                    }}
                    disabled={replay.index <= 0}
                  >
                    上一步
                  </button>
                  <button className="btn sm primary" type="button" onClick={togglePlayback}>
                    {replay.playing ? "暂停" : "播放"}
                  </button>
                  <button
                    className="btn sm"
                    type="button"
                    onClick={() => {
                      stopPlayback();
                      applyIndex(replayRef.current.index + 1);
                    }}
                    disabled={replay.index >= events.length - 1}
                  >
                    下一步
                  </button>
                  <span className="spacer"></span>
                  {[1, 2, 4].map((speed) => (
                    <button
                      key={speed}
                      className={`tab${replay.speed === speed ? " active" : ""}`}
                      type="button"
                      onClick={() => setReplay((state) => ({ ...state, speed }))}
                    >
                      {speed}x
                    </button>
                  ))}
                </div>
                {runEvents.connection === "failed" ? (
                  <div className="panel-body">
                    <ErrorState
                      title="事件流连接失败"
                      message={runEvents.error || "实时事件订阅已停止，无法接收后续事件。"}
                      retry={runEvents.reconnect}
                      retryLabel="重新连接"
                    />
                  </div>
                ) : eventsReconnecting ? (
                  <div className="panel-body muted-box" role="status">
                    正在重连事件流
                  </div>
                ) : null}
                {eventsLoading ? (
                  <div className="panel-body muted-box">正在读取事件…</div>
                ) : !eventsReconnecting &&
                  runEvents.connection !== "failed" &&
                  events.length === 0 ? (
                  <div className="panel-body muted-box">该运行没有事件记录（可能是升级前创建的旧运行）</div>
                ) : (
                  events.length > 0 && (
                    <div className="replay-list">
                      {events.map((event, index) => (
                        <EventLine
                          key={`${event.event_id}-${index}`}
                          event={event}
                          active={index === replay.index}
                          onJump={() => {
                            stopPlayback();
                            applyIndex(Number(event.aggregate_version) - 1);
                          }}
                        />
                      ))}
                    </div>
                  )
                )}
              </section>
            </>
          ) : (
            <section className="panel">
              <div className="panel-body">
                <TeamEmpty selected={Boolean(selectedRunId)} />
              </div>
            </section>
          )}
        </div>
      </div>

      <p className="table-foot">Team 事件写入 run_events（execution.team.*）；事件缺失不会阻断团队执行。</p>
      <CreateTeamRunDialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onRun={(runId) => { setCreateOpen(false); setSelectedRunId(runId); navigate("teams", runId); setBoard(null); setBoardPoll((value) => value + 1); }}
        onError={(message) => setError(message)}
        onRefresh={() => { setReloadKey((key) => key + 1); setBoardPoll((value) => value + 1); }}
      />
    </section>
  );
}

function TeamEmpty({ selected }: { selected: boolean }) {
  return (
    <EmptyState
      title={selected ? "正在读取看板…" : "选择一个 Team Run"}
      description={selected ? "任务与事件会随后出现" : "左侧列表展示最近的团队运行"}
    />
  );
}
