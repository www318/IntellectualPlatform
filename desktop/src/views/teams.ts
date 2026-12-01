import type { RunEventItem, TeamBoard, TeamRunSummary, TeamTask } from "../types";
import { emptyState, esc, fmtTime, statusChip, statusMeta } from "../ui";
import { adminHead, adminInsight, adminStats } from "./admin";

export interface TeamReplayState {
  index: number;
  playing: boolean;
  speed: number;
}

export interface TeamsInput {
  runs: TeamRunSummary[];
  board: TeamBoard | null;
  selectedRunId: string | null;
  loading: boolean;
  error: string | null;
  events: RunEventItem[];
  eventsLoading: boolean;
  eventsError: string | null;
  replay: TeamReplayState;
  taskFilter: string | null;
}

const COLUMNS: { key: TeamTask["column"]; label: string; tone: string }[] = [
  { key: "pending", label: "待执行", tone: "" },
  { key: "running", label: "执行中", tone: "brand" },
  { key: "succeeded", label: "已完成", tone: "ok" },
  { key: "failed", label: "失败", tone: "danger" },
];

function runRow(run: TeamRunSummary, selected: boolean): string {
  return `<button class="team-run${selected ? " active" : ""}" type="button" data-team-run="${esc(run.id)}">
    <span class="team-run-top">
      <strong>${esc(run.team_name || "Agent Team")}</strong>
      ${statusChip(run.status)}
    </span>
    <span class="team-run-objective">${esc(run.objective.length > 70 ? `${run.objective.slice(0, 70)}…` : run.objective)}</span>
    <span class="team-run-meta">${run.task_count} 个任务 · ${esc(fmtTime(run.created_at))}</span>
  </button>`;
}

function taskCard(task: TeamTask, highlighted: boolean): string {
  const duration = task.started_at && task.completed_at
    ? `${Math.max(0, Math.round((new Date(task.completed_at).getTime() - new Date(task.started_at).getTime()) / 1000))}s`
    : "";
  return `<div class="board-card${highlighted ? " highlight" : ""}" data-task-key="${esc(task.task_key)}">
    <div class="board-card-top">
      <span class="board-key">${esc(task.task_key)}</span>
      <span class="chip${task.column === "failed" ? " danger" : task.column === "succeeded" ? " ok" : task.column === "running" ? " brand" : ""}">${esc(statusMeta(task.status?.toLowerCase()).label)}</span>
    </div>
    <strong>${esc(task.title)}</strong>
    <div class="board-card-meta">${esc(task.agent_name || "未指派")}${duration ? ` · ${duration}` : ""}</div>
    ${task.error ? `<div class="board-card-error">${esc(task.error.slice(0, 120))}</div>` : ""}
    ${!task.error && task.result_summary ? `<div class="board-card-summary">${esc(task.result_summary.slice(0, 100))}</div>` : ""}
    ${task.child_run_id ? `<button class="link-btn" type="button" data-inbox-open="${esc(task.child_run_id)}">子运行 ${esc(task.child_run_id.slice(0, 8))}</button>` : ""}
  </div>`;
}

function eventLine(event: RunEventItem, active: boolean): string {
  const payload = event.payload as Record<string, unknown>;
  const task = payload.task_key ? ` · ${String(payload.task_key)}` : "";
  const detail = payload.title ? ` · ${String(payload.title)}` : payload.error ? ` · ${String(payload.error).slice(0, 60)}` : "";
  return `<button class="replay-event${active ? " active" : ""}" type="button" data-replay-jump="${event.aggregate_version}">
    <span class="event-seq">#${event.aggregate_version}</span>
    <span class="replay-event-main">
      <strong>${esc(event.event_type.replace(/^execution\./, ""))}</strong>
      <small>${esc(fmtTime(event.occurred_at))}${esc(task)}${esc(detail)}</small>
    </span>
  </button>`;
}

export function renderTeams(input: TeamsInput): string {
  const board = input.board;
  const current = input.events[input.replay.index] ?? null;
  const currentTask = current ? String((current.payload as Record<string, unknown>).task_key ?? "") : "";
  const activeTask = input.taskFilter ?? currentTask;

  return `${adminHead(
    "Agent Team",
    "Team Run 与单 Agent 共用同一执行索引与事件流；看板按状态分列，Replay 可按事件序列回放。",
    `<button class="btn" type="button" data-refresh>刷新</button>`,
  )}

  ${input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}

  ${
    board
      ? adminStats([
          { label: "任务", value: board.stats.total },
          { label: "执行中", value: board.stats.running, tone: board.stats.running > 0 ? "danger" : undefined },
          { label: "已完成", value: board.stats.succeeded, tone: "ok" },
          { label: "失败", value: board.stats.failed, tone: board.stats.failed > 0 ? "danger" : undefined },
        ])
      : ""
  }

  ${
    board
      ? adminInsight(
          board.run.status === "completed"
            ? "本次团队运行全部任务完成；可在下方 Replay 按事件回放执行过程。"
            : board.run.status === "partial"
              ? `本次团队运行部分失败${board.run.error ? `：${board.run.error}` : ""}；失败任务保留在看板最后一列。`
              : `团队运行状态：${board.run.status}；看板会随任务更新。`,
          board.stats.failed > 0 ? "warn" : "ok",
        )
      : adminInsight("从左侧选择一个 Team Run 查看看板与回放；没有运行记录时先到 Web 端发起一次团队运行。")
  }

  <div class="team-layout">
    <aside class="panel team-rail">
      <div class="chat-rail-head">Team Run</div>
      ${
        input.loading && input.runs.length === 0
          ? `<div class="muted-box">正在读取团队运行…</div>`
          : input.runs.length === 0
            ? emptyState("还没有 Team Run", "在 Web 端「团队」中发起一次运行后，这里会出现记录")
            : `<div class="team-runs">${input.runs.map((run) => runRow(run, run.id === input.selectedRunId)).join("")}</div>`
      }
    </aside>

    <div class="team-main">
      ${
        board
          ? `<section class="panel team-board-panel">
              <div class="panel-head">
                <h2>${esc(board.run.team_name || "Agent Team")}</h2>
                <span class="more">${esc(board.run.status)} · ${esc(fmtTime(board.run.created_at))}</span>
              </div>
              <div class="panel-body team-board-sub">${esc(board.run.objective)}</div>
              <div class="board">
                ${COLUMNS.map(
                  (column) => `<div class="board-col" data-column="${column.key}">
                    <div class="board-col-head"><span>${column.label}</span><em>${board.stats[column.key]}</em></div>
                    <div class="board-col-body">
                      ${
                        board.tasks.filter((task) => task.column === column.key).length > 0
                          ? board.tasks
                              .filter((task) => task.column === column.key)
                              .map((task) => taskCard(task, task.task_key === activeTask))
                              .join("")
                          : `<div class="board-empty">—</div>`
                      }
                    </div>
                  </div>`,
                ).join("")}
              </div>
            </section>

            <section class="panel replay-panel">
              <div class="panel-head">
                <h2>Replay</h2>
                <span class="more">${input.events.length} 个事件 · #${current?.aggregate_version ?? 0}</span>
              </div>
              <div class="panel-body replay-controls">
                <button class="btn sm" type="button" data-replay-prev ${input.replay.index <= 0 ? "disabled" : ""}>上一步</button>
                <button class="btn sm primary" type="button" data-replay-play>${input.replay.playing ? "暂停" : "播放"}</button>
                <button class="btn sm" type="button" data-replay-next ${input.replay.index >= input.events.length - 1 ? "disabled" : ""}>下一步</button>
                <span class="spacer"></span>
                ${[1, 2, 4]
                  .map(
                    (speed) =>
                      `<button class="tab${input.replay.speed === speed ? " active" : ""}" type="button" data-replay-speed="${speed}">${speed}x</button>`,
                  )
                  .join("")}
              </div>
              ${
                input.eventsError
                  ? `<div class="panel-body muted-box">${esc(input.eventsError)}</div>`
                  : input.eventsLoading
                    ? `<div class="panel-body muted-box">正在读取事件…</div>`
                    : input.events.length === 0
                      ? `<div class="panel-body muted-box">该运行没有事件记录（可能是升级前创建的旧运行）</div>`
                      : `<div class="replay-list">${input.events
                          .map((event, index) => eventLine(event, index === input.replay.index))
                          .join("")}</div>`
              }
            </section>`
          : `<section class="panel"><div class="panel-body">${emptyState(
              input.selectedRunId ? "正在读取看板…" : "选择一个 Team Run",
              input.selectedRunId ? "任务与事件会随后出现" : "左侧列表展示最近的团队运行",
            )}</div></section>`
      }
    </div>
  </div>

  <p class="table-foot">Team 事件写入 run_events（execution.team.*）；事件缺失不会阻断团队执行。</p>`;
}

export function replayDelay(speed: number): number {
  return Math.max(200, Math.round(900 / Math.max(1, speed)));
}
