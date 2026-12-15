import { useEffect, useState } from "react";
import { ApiError } from "@ipx/ui-contract";

import type { Project, TeamBoard, TeamTask } from "../types";
import { fmtTime, statusMeta } from "../ui";
import { client } from "./api";
import type { RecoveryEntry, RecoveryPhase } from "./recovery";
import {
  deliveryFileCount,
  latestDeliveryAttempt,
  latestPassedDeliveryAttempt,
  recoveryPhase,
} from "./recovery";
import { Button, Dialog } from "./ui";
import type { RunDeliveryAttempt } from "./pages/RunDeliveries";
import { deliveryBuildText, deliveryStatusLabel } from "./pages/RunDeliveries";

interface RecoveryData {
  board: TeamBoard;
  attempts: RunDeliveryAttempt[];
  projectName: string | null;
  deliveriesUnavailable: boolean;
}

type RecoveryErrorKind = "not-found" | "forbidden" | "connection";

interface RecoveryError {
  kind: RecoveryErrorKind;
  message: string;
}

const PHASE_TITLE: Record<RecoveryPhase, string> = {
  completed: "上次交付已通过",
  running: "原任务仍在后台运行",
  "needs-decision": "需要决定：上次操作可能已经执行",
};

const PHASE_HINT: Record<RecoveryPhase, string> = {
  completed: "服务端交付记录为通过；本页只读核对，尚未检查本地文件。查看原交付与证据后，再由你决定下一步。",
  running: "已连接到原任务并读到最新状态。请先查看进度与日志；这里不会新建运行或重复执行步骤。",
  "needs-decision": "最新状态不足以把本轮视为通过。请查看结果并核对；页面不会自动重试已提交的步骤，也不会把历史通过当作本轮通过。",
};

const PHASE_ACTION: Record<RecoveryPhase, string> = {
  completed: "查看交付与证据",
  running: "查看当前进度与日志",
  "needs-decision": "查看结果，必要时转人工处理",
};

function latestSucceededTask(tasks: TeamTask[]): TeamTask | null {
  const finished = tasks.filter((task) => task.column === "succeeded");
  finished.sort((a, b) => {
    const aTime = Date.parse(a.completed_at ?? a.started_at ?? "");
    const bTime = Date.parse(b.completed_at ?? b.started_at ?? "");
    return (Number.isFinite(bTime) ? bTime : 0) - (Number.isFinite(aTime) ? aTime : 0);
  });
  return finished[0] ?? null;
}

function classifyError(cause: unknown): RecoveryError {
  const status = cause instanceof ApiError
    ? cause.status
    : typeof (cause as { status?: unknown } | null)?.status === "number"
      ? (cause as { status: number }).status
      : null;
  if (status === 404) {
    return {
      kind: "not-found",
      message: "找不到原 Team Run 或项目。它可能已被清理，也可能不在当前账号的可见范围内；不会创建同名空项目。",
    };
  }
  if (status === 403 || status === 401) {
    return {
      kind: "forbidden",
      message: "当前账号无权读取原 Team Run。请确认身份与租户后再试；不会切换账号或绕过权限。",
    };
  }
  return {
    kind: "connection",
    message: cause instanceof Error ? cause.message : String(cause || "无法连接服务"),
  };
}

/**
 * R01 只读恢复卡片。
 *
 * 它只调用团队看板、交付和项目名称的读取接口。是否续跑不在这个组件里决定；
 * 页面展示服务端的当前事实，并把是否继续交给用户。
 */
export function RecoveryResume({
  open,
  entries,
  onClose,
  onDismiss,
  onOpenRun,
}: {
  open: boolean;
  entries: RecoveryEntry[];
  onClose: () => void;
  onDismiss: () => void;
  onOpenRun: (runId: string) => void;
}) {
  const [selectedRunId, setSelectedRunId] = useState<string | null>(entries[0]?.run_id ?? null);
  const [data, setData] = useState<RecoveryData | null>(null);
  const [error, setError] = useState<RecoveryError | null>(null);
  const [loading, setLoading] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    if (!entries.some((entry) => entry.run_id === selectedRunId)) {
      setSelectedRunId(entries[0]?.run_id ?? null);
    }
  }, [entries, selectedRunId]);

  const selected = entries.find((entry) => entry.run_id === selectedRunId) ?? entries[0] ?? null;

  useEffect(() => {
    if (!open || !selected) {
      setData(null);
      setError(null);
      setLoading(false);
      return;
    }
    let alive = true;
    setData(null);
    setError(null);
    setLoading(true);
    void (async () => {
      try {
        const board = await client.request<TeamBoard>(
          `/team-runs/${encodeURIComponent(selected.run_id)}/board`,
        );
        let attempts: RunDeliveryAttempt[] = [];
        let deliveriesUnavailable = false;
        try {
          const rows = await client.request<RunDeliveryAttempt[]>(
            `/runs/${encodeURIComponent(selected.run_id)}/deliveries`,
          );
          attempts = Array.isArray(rows) ? rows : [];
        } catch {
          deliveriesUnavailable = true;
        }
        let projectName: string | null = null;
        const projectId = board.run.project_id ?? selected.project_id;
        if (projectId) {
          try {
            const project = await client.request<Pick<Project, "id" | "name">>(
              `/projects/${encodeURIComponent(projectId)}`,
            );
            projectName = project.name || null;
          } catch {
            // 项目名只是辅助信息；名称读不到不影响运行与交付的核对。
          }
        }
        if (!alive) return;
        setData({ board, attempts, projectName, deliveriesUnavailable });
        setLoading(false);
      } catch (cause) {
        if (!alive) return;
        setData(null);
        setError(classifyError(cause));
        setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, [open, selected, refreshKey]);

  const phase = data ? recoveryPhase(data.board, data.attempts) : null;
  const latest = data ? latestDeliveryAttempt(data.attempts) : null;
  const latestPassed = data ? latestPassedDeliveryAttempt(data.attempts) : null;
  const lastTask = data ? latestSucceededTask(data.board.tasks) : null;
  const lastTaskTitle = lastTask ? lastTask.title || lastTask.task_key : "尚无已完成步骤";
  const branch = data?.board.tasks.find((task) => task.worktree?.branch)?.worktree?.branch ?? null;
  const projectId = data?.board.run.project_id ?? selected?.project_id ?? null;
  const projectLabel = data?.projectName
    ?? (projectId ? `项目 ${projectId.slice(0, 8)}…` : "未关联项目");
  const stateLabel = data ? statusMeta(String(data.board.run.status ?? "").toLowerCase()).label : "";
  const fileCount = deliveryFileCount(latest);

  let primaryLabel = "重新验证";
  let primaryAction = () => setRefreshKey((key) => key + 1);
  if (phase) {
    primaryLabel = PHASE_ACTION[phase];
    primaryAction = () => {
      if (selected) onOpenRun(selected.run_id);
    };
  } else if (!error) {
    primaryLabel = "正在核对…";
    primaryAction = () => undefined;
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="恢复上次工作"
      size="md"
      cardClassName="recovery-dialog"
      footer={
        <>
          <Button onClick={onDismiss}>暂不恢复</Button>
          <Button
            variant="primary"
            loading={loading && !data}
            disabled={loading && !data}
            onClick={primaryAction}
          >
            {primaryLabel}
          </Button>
        </>
      }
    >
      {entries.length > 1 ? (
        <div className="recovery-choices" aria-label="最近的恢复任务">
          <span className="recovery-label">最近的恢复任务</span>
          <div className="recovery-choices-list">
            {entries.map((entry) => (
              <button
                key={entry.run_id}
                className={`recovery-choice${entry.run_id === selected?.run_id ? " active" : ""}`}
                type="button"
                aria-pressed={entry.run_id === selected?.run_id}
                onClick={() => setSelectedRunId(entry.run_id)}
              >
                <span className="mono">{entry.run_id.slice(0, 8)}…</span>
                <small>{fmtTime(entry.last_synced_at)}</small>
              </button>
            ))}
          </div>
        </div>
      ) : null}

      {!data && loading ? (
        <p className="recovery-loading" role="status">正在只读核对原任务的最新状态…</p>
      ) : null}

      {!data && error ? (
        <div className="recovery-error" role="alert">
          <strong>
            {error.kind === "not-found"
              ? "原运行已不可用"
              : error.kind === "forbidden"
                ? "当前账号无权查看这条运行"
                : "服务暂不可达，未确认原任务状态"}
          </strong>
          <p>{error.message}</p>
          <p className="recovery-sync">
            上次同步：{selected ? fmtTime(selected.last_synced_at) : "—"}。恢复只读核对，不会创建空运行或重复执行步骤。
          </p>
        </div>
      ) : null}

      {data ? (
        <div className="recovery-card" aria-live="polite">
          <div className="recovery-meta">
            <span className="recovery-project" title={projectId ?? undefined}>{projectLabel}</span>
            <span aria-hidden="true">·</span>
            <span className="mono">{branch ?? "未记录分支"}</span>
            <span aria-hidden="true">·</span>
            <span>{stateLabel}</span>
            <span aria-hidden="true">·</span>
            <span>上次同步 {selected ? fmtTime(selected.last_synced_at) : "—"}</span>
          </div>
          <div className="recovery-state">
            <strong>{PHASE_TITLE[phase ?? "needs-decision"]}</strong>
            <p>{PHASE_HINT[phase ?? "needs-decision"]}</p>
          </div>
          <dl className="recovery-facts">
            <div>
              <dt>最后完成步骤</dt>
              <dd>{lastTaskTitle}</dd>
            </div>
            <div>
              <dt>待处理动作</dt>
              <dd>{PHASE_ACTION[phase ?? "needs-decision"]}</dd>
            </div>
            <div>
              <dt>运行编号</dt>
              <dd className="mono" title={data.board.run.id}>{data.board.run.id.slice(0, 8)}…</dd>
            </div>
          </dl>
          <div className="recovery-delivery">
            <span className="recovery-label">交付核对</span>
            {latest ? (
              <p>
                {`最新尝试 ${latest.attempt_no} · ${deliveryStatusLabel(latest.status)} · ${deliveryBuildText(latest.build)}`}
                {fileCount > 0 ? ` · ${fileCount} 个文件` : ""}
              </p>
            ) : (
              <p>尚未读取到交付尝试记录。</p>
            )}
            {latestPassed && latest && latestPassed.attempt_no < latest.attempt_no ? (
              <p className="recovery-note">
                {`最近通过为尝试 ${latestPassed.attempt_no}，但最新尝试 ${latest.attempt_no} 未通过；不会把旧通过当作本轮结果。`}
              </p>
            ) : null}
            {data.deliveriesUnavailable ? (
              <p className="recovery-note">交付记录读取失败，无法确认最新尝试；请重新核对。</p>
            ) : null}
          </div>
        </div>
      ) : null}
    </Dialog>
  );
}
