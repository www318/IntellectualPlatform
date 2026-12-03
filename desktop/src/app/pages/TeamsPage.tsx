import { useCallback, useEffect, useRef, useState } from "react";

import type { RunEventItem, TeamBoard, TeamRunSummary, TeamTask } from "../../types";
import { fmtTime, statusMeta } from "../../ui";
import { client } from "../api";
import { goBack, useNavigate } from "../router";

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

function Spark() {
  return (
    <svg
      width="13"
      height="13"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M11 3.5l1.7 4.6 4.6 1.7-4.6 1.7L11 16.1 9.3 11.5 4.7 9.8l4.6-1.7z" />
      <path d="M18.4 15.2l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7z" />
    </svg>
  );
}

function AdminInsight({ text, tone = "info" }: { text: string; tone?: "info" | "warn" | "ok" }) {
  const label = tone === "warn" ? "需要关注" : tone === "ok" ? "运行良好" : "智能提示";
  return (
    <div className={`admin-insight${tone === "info" ? "" : ` is-${tone}`}`}>
      <span className="admin-insight-glyph">
        <Spark />
      </span>
      <div className="admin-insight-copy">
        <strong>{label}</strong>
        <span>{text}</span>
      </div>
    </div>
  );
}

function AdminStats({
  cells,
}: {
  cells: { label: string; value: string | number; tone?: "danger" | "ok" }[];
}) {
  const hasValue = cells.some((cell) => {
    const numeric = typeof cell.value === "number" ? cell.value : Number.parseFloat(String(cell.value));
    return !Number.isFinite(numeric) || numeric !== 0;
  });
  if (!hasValue) return null;
  return (
    <div className="stat-row admin-stats">
      {cells.map((cell) => (
        <div key={cell.label} className={`stat-cell${cell.tone ? ` is-${cell.tone}` : ""}`}>
          <span>{cell.label}</span>
          <strong style={cell.tone ? { color: `var(--${cell.tone})` } : undefined}>{cell.value}</strong>
        </div>
      ))}
    </div>
  );
}

function EmptyState({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="empty">
      <div className="empty-mark">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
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
        <StatusChip status={run.status} />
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
export function TeamsPage() {
  const navigate = useNavigate();
  const [runs, setRuns] = useState<TeamRunSummary[]>([]);
  const [board, setBoard] = useState<TeamBoard | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [events, setEvents] = useState<RunEventItem[]>([]);
  const [eventsLoading, setEventsLoading] = useState(false);
  const [eventsError, setEventsError] = useState<string | null>(null);
  const [replay, setReplay] = useState<TeamReplayState>({ index: 0, playing: false, speed: 1 });
  const [taskFilter, setTaskFilter] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const eventsRef = useRef(events);
  eventsRef.current = events;
  const replayRef = useRef(replay);
  replayRef.current = replay;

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
      setEvents([]);
      return;
    }
    let live = true;
    setEvents([]);
    setReplay({ index: 0, playing: false, speed: replayRef.current.speed });
    setTaskFilter(null);

    client
      .request<TeamBoard>(`/team-runs/${encodeURIComponent(selectedRunId)}/board`)
      .then((payload) => {
        if (live) setBoard(payload);
      })
      .catch((cause: unknown) => {
        if (live) setError(cause instanceof Error ? cause.message : String(cause));
      });

    setEventsLoading(true);
    const controller = new AbortController();
    void (async () => {
      try {
        let sequence = 0;
        for await (const frame of client.stream(
          `/runs/${encodeURIComponent(selectedRunId)}/events?after=0`,
          { signal: controller.signal },
        )) {
          if (!live) break;
          let envelope: Envelope;
          try {
            envelope = JSON.parse(frame.data) as Envelope;
          } catch {
            continue;
          }
          sequence += 1;
          setEvents((previous) => [...previous, toItem(envelope, sequence)]);
        }
      } catch (cause) {
        if (live && !controller.signal.aborted) {
          setEventsError(cause instanceof Error ? cause.message : String(cause));
        }
      } finally {
        if (live) setEventsLoading(false);
      }
    })();

    return () => {
      live = false;
      controller.abort();
    };
  }, [selectedRunId, reloadKey]);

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

  const current = events[replay.index] ?? null;
  const currentTask = current ? String((current.payload as Record<string, unknown>).task_key ?? "") : "";
  const activeTask = taskFilter ?? currentTask;

  return (
    <section className="view active" data-panel="teams">
      <div className="page-head admin-head">
        <div className="admin-head-main">
          <div className="admin-eyebrow">
            <span className="admin-eyebrow-glyph">
              <Spark />
            </span>
            扩展中心 · 智能管理
          </div>
          <div className="admin-title-line">
            <h1>Agent Team</h1>
            <span className="admin-scope">
              <i></i>租户级
            </span>
          </div>
          <p>Team Run 与单 Agent 共用同一执行索引与事件流；看板按状态分列，Replay 可按事件序列回放。</p>
        </div>
        <div className="actions admin-actions">
          <button className="btn ghost" type="button" onClick={() => goBack("more")}>
            ← 返回
          </button>
          <button className="btn" type="button" onClick={() => setReloadKey((key) => key + 1)}>
            刷新
          </button>
        </div>
      </div>

      {error ? <div className="io-block danger admin-error">{error}</div> : null}

      {board ? (
        <AdminStats
          cells={[
            { label: "任务", value: board.stats.total },
            { label: "执行中", value: board.stats.running, tone: board.stats.running > 0 ? "danger" : undefined },
            { label: "已完成", value: board.stats.succeeded, tone: "ok" },
            { label: "失败", value: board.stats.failed, tone: board.stats.failed > 0 ? "danger" : undefined },
          ]}
        />
      ) : null}

      {board ? (
        <AdminInsight
          text={
            board.run.status === "completed"
              ? "本次团队运行全部任务完成；可在下方 Replay 按事件回放执行过程。"
              : board.run.status === "partial"
                ? `本次团队运行部分失败${board.run.error ? `：${board.run.error}` : ""}；失败任务保留在看板最后一列。`
                : `团队运行状态：${board.run.status}；看板会随任务更新。`
          }
          tone={board.stats.failed > 0 ? "warn" : "ok"}
        />
      ) : (
        <AdminInsight text="从左侧选择一个 Team Run 查看看板与回放；没有运行记录时先到 Web 端发起一次团队运行。" />
      )}

      <div className="team-layout">
        <aside className="panel team-rail">
          <div className="chat-rail-head">Team Run</div>
          {loading && runs.length === 0 ? (
            <div className="muted-box">正在读取团队运行…</div>
          ) : runs.length === 0 ? (
            <EmptyState title="还没有 Team Run" hint="在 Web 端「团队」中发起一次运行后，这里会出现记录" />
          ) : (
            <div className="team-runs">
              {runs.map((run) => (
                <RunRow
                  key={run.id}
                  run={run}
                  selected={run.id === selectedRunId}
                  onSelect={() => setSelectedRunId(run.id)}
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
                  <span className="more">
                    {board.run.status} · {fmtTime(board.run.created_at)}
                  </span>
                </div>
                <div className="panel-body team-board-sub">{board.run.objective}</div>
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
                {eventsError ? (
                  <div className="panel-body muted-box">{eventsError}</div>
                ) : eventsLoading ? (
                  <div className="panel-body muted-box">正在读取事件…</div>
                ) : events.length === 0 ? (
                  <div className="panel-body muted-box">该运行没有事件记录（可能是升级前创建的旧运行）</div>
                ) : (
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
    </section>
  );
}

function TeamEmpty({ selected }: { selected: boolean }) {
  return (
    <EmptyState
      title={selected ? "正在读取看板…" : "选择一个 Team Run"}
      hint={selected ? "任务与事件会随后出现" : "左侧列表展示最近的团队运行"}
    />
  );
}
