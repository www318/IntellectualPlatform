import { useEffect, useState } from "react";

import type {
  AgentRunDetail,
  AgentRunStep,
  ChangeSet,
  ChangeSetFile,
  GuidanceFinding,
  GuidanceScanReport,
  RunEventConnection,
  RunEventItem,
} from "../../types";
import type { GitFile } from "../../workspace";
import { fmtBytes, fmtDuration, fmtTime, statusMeta, toast } from "../../ui";
import { openFileDiff } from "../../file-history";
import { client, answerControlTask, cancelControlTask, getControlTask, getControlTaskEvents, resumeControlTask } from "../api";
import type { TaskControlSnapshot } from "../api";
import { goBack } from "../router";
import { currentWorkspaceRoot } from "../workspace-root";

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

function toItem(envelope: Envelope, fallbackVersion: number): RunEventItem {
  return {
    event_id: envelope.event_id ?? `local-${fallbackVersion}`,
    event_type: envelope.event_type ?? "event",
    tenant_id: envelope.tenant_id ?? "",
    source: envelope.source ?? "ipx.execution",
    aggregate_id: envelope.aggregate_id ?? "",
    aggregate_version: envelope.aggregate_version ?? fallbackVersion,
    occurred_at: envelope.occurred_at ?? "",
    payload: envelope.payload ?? {},
  };
}

function stepDurationLabel(step: AgentRunStep, events: RunEventItem[]): string {
  if (step.step_id) {
    let durationMs: number | undefined;
    for (const event of events) {
      const payload = event.payload ?? {};
      if (String(payload.step_id ?? "") !== step.step_id) continue;
      if (![
        "execution.step.succeeded",
        "execution.step.failed",
        "execution.step.waiting_approval",
        "execution.step.waiting_input",
      ].includes(event.event_type)) continue;
      if (typeof payload.latency_ms === "number" && Number.isFinite(payload.latency_ms)) {
        durationMs = Math.max(0, payload.latency_ms);
      }
    }
    if (durationMs !== undefined) {
      if (durationMs < 1000) return `${Math.round(durationMs)}ms`;
      if (durationMs < 60_000) return `${(durationMs / 1000).toFixed(1)}s`;
      const minutes = Math.floor(durationMs / 60_000);
      const seconds = Math.round((durationMs % 60_000) / 1000);
      return `${minutes}m${String(seconds).padStart(2, "0")}s`;
    }
  }
  // 升级前的旧事件没有 step_id/latency_ms，继续用历史时间戳降级显示。
  return fmtDuration(step.created_at, step.completed_at);
}

const CONNECTION_LABEL: Record<RunEventConnection, { label: string; tone: string }> = {
  idle: { label: "未连接", tone: "" },
  connecting: { label: "连接事件流…", tone: "brand" },
  live: { label: "实时", tone: "ok" },
  reconnecting: { label: "断线重连…", tone: "warn" },
  polling: { label: "轮询兜底", tone: "warn" },
  closed: { label: "已结束", tone: "" },
};

const PERMISSION_LABEL: Record<string, string> = {
  default: "默认审批",
  auto: "自动执行",
  read_only: "只读",
};

const WORKSPACE_STATUS_LABEL: Record<string, string> = {
  untracked: "未跟踪",
  modified: "修改",
  added: "新增",
  deleted: "删除",
  renamed: "重命名",
  copied: "复制",
  conflicted: "冲突",
  changed: "修改",
};

function eventTitle(type: string): string {
  return type.startsWith("execution.") ? type.slice("execution.".length) : type;
}

function preview(value: unknown, limit = 120): string {
  if (value === null || value === undefined) return "";
  const text = typeof value === "string" ? value : JSON.stringify(value);
  if (!text) return "";
  return text.length > limit ? `${text.slice(0, limit)}…` : text;
}

function stepStatusClass(status: string): string {
  if (status === "failed" || status === "error") return " failed";
  // 结果未知不等于失败：动作可能已生效，不能画成红点诱导用户重跑。
  if (status === "uncertain") return " uncertain";
  if (status === "completed" || status === "ok" || status === "succeeded") return " done";
  return "";
}

function stepDone(status: string): boolean {
  return ["completed", "ok", "succeeded", "failed", "error", "uncertain", "skipped"].includes(status);
}

/** 只有真正拿到成功回执的步骤才算成功；uncertain 不算。 */
function stepSucceeded(status: string): boolean {
  return ["completed", "ok", "succeeded"].includes(status);
}

interface ChangedFile {
  path: string;
  created: boolean;
  bytes: number;
  backup: string | null;
  undo_basis: "backup" | "git" | "none";
}

/** 本轮 Agent 写过的本地文件：直接读工具调用结果，不依赖 git 工作区状态。 */
function collectChangedFiles(steps: AgentRunStep[]): ChangedFile[] {
  const files = new Map<string, ChangedFile>();
  for (const step of steps) {
    if (step.tool_name !== "local_write_file" && step.tool_name !== "local_apply_patch") continue;
    if (!["completed", "ok", "succeeded"].includes(step.status)) continue;
    const result = (step.result ?? {}) as Record<string, unknown>;
    const path = typeof result.path === "string" ? result.path : String(step.arguments?.path ?? "");
    if (!path) continue;
    const backup = typeof result.backup === "string" && result.backup ? result.backup : null;
    const changed = Array.isArray(step.changed_files)
      ? step.changed_files.find((item) => item.path === path)
      : undefined;
    files.set(path, {
      path,
      created: result.created === true,
      bytes: typeof result.bytes === "number" ? result.bytes : 0,
      backup,
      undo_basis: backup ? "backup" : changed?.undo_basis ?? "none",
    });
  }
  return [...files.values()];
}

function StatusChip({ status }: { status: string }) {
  const { label, tone } = statusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
}

function GuidanceVerify({ events }: { events: RunEventItem[] }) {
  const verifyEvents = events.filter((event) => event.event_type === "guidance.verify");
  if (verifyEvents.length === 0) return null;

  const findings: GuidanceFinding[] = [];
  let limits = "";
  for (const event of verifyEvents) {
    const payload = (event.payload ?? {}) as Partial<GuidanceScanReport>;
    if (Array.isArray(payload.findings)) {
      for (const item of payload.findings) {
        if (item && typeof item === "object") findings.push(item as GuidanceFinding);
      }
    }
    if (typeof payload.limits === "string" && payload.limits) limits = payload.limits;
  }

  const severityTone = (severity: string): string => {
    if (severity === "error") return " danger";
    if (severity === "warning") return " warn";
    return "";
  };

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>规范检查</h2>
        <span className="more">
          {findings.length} 条发现 · {verifyEvents.length} 次检查
        </span>
      </div>
      <div className="panel-body">
        {findings.length === 0 ? (
          <div className="muted-box">已完成规范检查，未发现规则包中的确定性问题。</div>
        ) : (
          <table className="tbl guidance-findings">
            <thead>
              <tr>
                <th>规则</th>
                <th>级别</th>
                <th>位置</th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              {findings.map((finding, index) => (
                <tr key={`${finding.rule_id}-${index}`}>
                  <td className="mono">{finding.rule_id}</td>
                  <td>
                    <span className={`chip${severityTone(finding.severity)}`}>{finding.severity}</span>
                  </td>
                  <td className="mono">
                    {`${finding.file ?? "—"}${typeof finding.line === "number" ? `:${finding.line}` : ""}`}
                  </td>
                  <td>
                    {finding.message ?? ""}
                    {finding.fix_hint ? <span className="guidance-fix">建议：{finding.fix_hint}</span> : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="table-foot">
          {limits || "静态启发式检查，仅覆盖规则包中的确定性模式，不是完整代码审计"}
        </p>
      </div>
    </section>
  );
}

/**
 * 运行详情。
 *
 * 布局、时间线、工具调用与状态徽标与经典界面保持一致，全部用 JSX 重写；
 * React 负责拉详情、订阅事件流、把断线状态映射成 `RunEventConnection`，
 * 所有交互都走具名处理函数。
 */
export function RunDetailPage({ runId }: { runId: string }) {
  const [detail, setDetail] = useState<AgentRunDetail | null>(null);
  const [events, setEvents] = useState<RunEventItem[]>([]);
  const [connection, setConnection] = useState<RunEventConnection>("connecting");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [changes, setChanges] = useState<ChangeSet | null>(null);
  const [busyFile, setBusyFile] = useState<string | null>(null);
  const [control, setControl] = useState<TaskControlSnapshot | null>(null);
  const [controlBusy, setControlBusy] = useState(false);
  const [answerText, setAnswerText] = useState("");

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setDetail(null);
    setEvents([]);
    setChanges(null);
    setError(null);
    client
      .request<AgentRunDetail>(`/agent/runs/${encodeURIComponent(runId)}`)
      .then((row) => {
        if (alive) setDetail(row);
      })
      .catch((cause: unknown) => {
        if (alive) setError(cause instanceof Error ? cause.message : String(cause));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [runId]);

  useEffect(() => {
    const controller = new AbortController();
    let alive = true;
    let cursor = 0;
    setConnection("connecting");

    function append(items: RunEventItem[]) {
      if (!items.length) return;
      setEvents((previous) => {
        const seen = new Set(previous.map((item) => item.event_id));
        return [...previous, ...items.filter((item) => !seen.has(item.event_id))];
      });
    }

    function catchUp(page: { events: Envelope[]; next_after: number | null; terminal: boolean }): boolean {
      const items = (page.events || []).map((event) => toItem(event, cursor + 1));
      append(items);
      if (page.next_after !== null && page.next_after !== undefined) cursor = page.next_after;
      if (page.terminal) {
        setConnection("closed");
        return true;
      }
      return false;
    }

    void (async () => {
      while (alive) {
        try {
          for await (const frame of client.stream(
            `/runs/${encodeURIComponent(runId)}/events?after=${cursor}`,
            { signal: controller.signal },
          )) {
            if (!alive) return;
            let envelope: Envelope;
            try {
              envelope = JSON.parse(frame.data) as Envelope;
            } catch {
              continue;
            }
            cursor = Math.max(cursor, envelope.aggregate_version ?? cursor + 1);
            const item = toItem(envelope, cursor);
            setConnection("live");
            setError(null);
            append([item]);
            if (item.event_type === "done") setConnection("closed");
          }
          if (!alive) return;
          setConnection("polling");
        } catch (cause) {
          if (!alive || controller.signal.aborted) return;
          setConnection("reconnecting");
          setError(cause instanceof Error ? cause.message : String(cause));
        }
        // 流断开后按 sequence 补齐；补齐到终态就不再重连。
        try {
          const page = await getControlTaskEvents(runId, cursor);
          if (!alive) return;
          if (catchUp(page as unknown as { events: Envelope[]; next_after: number | null; terminal: boolean })) {
            return;
          }
        } catch {
          // 事件补齐也失败时保留当前游标，3 秒后重试，不重复创建任务。
        }
        await new Promise((resolve) => setTimeout(resolve, 3000));
      }
    })();
    return () => {
      alive = false;
      controller.abort();
    };
  }, [runId]);

  // 变更集只在运行有写入时存在；404 视为"没有可审阅的变更"，不是错误。
  useEffect(() => {
    let alive = true;
    client
      .request<ChangeSet>(`/runs/${encodeURIComponent(runId)}/changes`)
      .then((set) => {
        if (alive) setChanges(set);
      })
      .catch(() => {
        if (alive) setChanges(null);
      });
    return () => {
      alive = false;
    };
  }, [runId]);

  async function decideFile(fileId: string, decision: "accepted" | "rejected") {
    if (busyFile) return;
    setBusyFile(fileId);
    try {
      const result = await client.request<{ change_set: ChangeSet }>(
        `/change-set-files/${encodeURIComponent(fileId)}/decision`,
        { method: "POST", body: { decision, note: "" } },
      );
      setChanges(result.change_set);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusyFile(null);
    }
  }

  async function decideRun(decision: "accepted" | "rejected") {
    if (busyFile) return;
    setBusyFile(runId);
    try {
      const result = await client.request<{ change_set: ChangeSet }>(
        `/runs/${encodeURIComponent(runId)}/changes/decision`,
        { method: "POST", body: { decision, note: "" } },
      );
      setChanges(result.change_set);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusyFile(null);
    }
  }

  useEffect(() => {
    let alive = true;
    getControlTask(runId)
      .then((snapshot) => {
        if (alive) setControl(snapshot);
      })
      .catch(() => {
        // 旧运行可能没有统一索引；页面仍可只读展示 Agent 详情。
        if (alive) setControl(null);
      });
    return () => {
      alive = false;
    };
  }, [runId]);

  async function refreshControl() {
    try {
      setControl(await getControlTask(runId));
    } catch {
      setControl(null);
    }
  }

  async function runControl(action: "cancel" | "resume") {
    if (controlBusy) return;
    setControlBusy(true);
    try {
      if (action === "cancel") await cancelControlTask(runId);
      else await resumeControlTask(runId);
      await refreshControl();
      refreshDetail();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setControlBusy(false);
    }
  }

  async function submitAnswer() {
    const answer = answerText.trim();
    if (!answer || controlBusy) return;
    setControlBusy(true);
    try {
      await answerControlTask(runId, answer);
      setAnswerText("");
      await refreshControl();
      refreshDetail();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setControlBusy(false);
    }
  }

  function refreshDetail() {
    setLoading(true);
    client
      .request<AgentRunDetail>(`/agent/runs/${encodeURIComponent(runId)}`)
      .then((row) => {
        setDetail(row);
        setError(null);
      })
      .catch((cause: unknown) => setError(cause instanceof Error ? cause.message : String(cause)))
      .finally(() => setLoading(false));
  }

  async function openDiff(file: ChangeSetFile) {
    const root = currentWorkspaceRoot();
    if (!root) {
      toast("先在代码工作台打开这次运行写入的工作区，才能读取逐行差异", "warn");
      return;
    }
    if (!file.backup && !file.created) {
      toast("这个文件没有修改前备份，无法生成逐行差异", "warn");
      return;
    }
    await openFileDiff({
      workspace: root,
      path: file.path,
      created: file.created,
      bytes: file.bytes,
      backup: file.backup || null,
    });
  }

  function back() {
    goBack("tasks");
  }

  if (loading) {
    return (
      <section className="view active" data-panel="task-detail">
        <div className="detail-head">
          <button className="btn sm" type="button" onClick={back}>
            返回
          </button>
          <div>
            <h1>读取运行详情…</h1>
            <p>
              正在请求 <code>{"GET /api/agent/runs/{id}"}</code>
            </p>
          </div>
        </div>
        <section className="panel">
          <div className="panel-body muted-box">加载中</div>
        </section>
      </section>
    );
  }

  if (!detail) {
    return (
      <section className="view active" data-panel="task-detail">
        <div className="detail-head">
          <button className="btn sm" type="button" onClick={back}>
            返回
          </button>
          <div>
            <h1>运行详情不可用</h1>
            <p>该任务可能已被删除或无权访问</p>
          </div>
        </div>
      </section>
    );
  }

  const steps = [...detail.steps].sort((a, b) => a.step_index - b.step_index);
  const failedSteps = steps.filter((step) => step.status === "failed" || Boolean(step.error)).length;
  // 结果未知必须单独计数：并进「成功」会让用户以为动作已生效，并进「失败」会诱发重跑。
  const uncertainSteps = steps.filter((step) => step.status === "uncertain" && !step.error).length;
  const edits = collectChangedFiles(steps);
  const changeFiles = changes?.files ?? [];
  const workspaceChanges: GitFile[] = [];
  const workspaceFiles = workspaceChanges.filter(
    (file) => !changeFiles.some((change) => change.path === file.path),
  );
  const meta = statusMeta(detail.status);
  const controlStatus = control?.status || detail.status;
  const terminal = ["succeeded", "failed", "cancelled"].includes(controlStatus);
  const title = detail.question?.trim() || "（无问题描述）";
  const connectionMeta = CONNECTION_LABEL[connection];

  return (
    <section className="view active" data-panel="task-detail">
      <div className="detail-head">
        <button className="btn sm" type="button" onClick={back}>
          <svg width={12} height={12} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2}>
            <path d="m15 6-6 6 6 6" />
          </svg>
          返回
        </button>
        <div style={{ minWidth: 0 }}>
          <h1>{title.length > 72 ? `${title.slice(0, 72)}…` : title}</h1>
          <p>{`${detail.id.slice(0, 8)} · 自动路由 · 全部知识库 · ${fmtTime(null)}`}</p>
        </div>
        <div className="actions">
          {connection ? (
            <span className={`chip${connectionMeta.tone ? ` ${connectionMeta.tone}` : ""}`}>
              {connectionMeta.label}
            </span>
          ) : null}
          <StatusChip status={detail.status} />
          {control?.actions.cancel?.supported && !terminal ? (
            <button
              className="btn sm"
              type="button"
              disabled={controlBusy}
              onClick={() => void runControl("cancel")}
            >
              取消任务
            </button>
          ) : null}
          {control?.actions.resume?.supported && controlStatus === "waiting_approval" ? (
            <button
              className="btn sm primary"
              type="button"
              disabled={controlBusy}
              onClick={() => void runControl("resume")}
            >
              恢复运行
            </button>
          ) : null}
          <button className="btn sm" type="button" onClick={refreshDetail}>
            刷新
          </button>
        </div>
      </div>

      <div className="detail-grid">
        <div className="detail-col">
          <section className="panel">
            <div className="panel-head">
              <h2>基本信息</h2>
              <span className="more">{meta.label}</span>
            </div>
            <div className="panel-body">
              <dl className="kv two">
                <dt>运行 ID</dt>
                <dd className="mono">{detail.id}</dd>
                <dt>步骤数</dt>
                <dd>{steps.length}</dd>
                <dt>Agent</dt>
                <dd>自动路由</dd>
                <dt>模型</dt>
                <dd title="">平台默认模型</dd>
                <dt>知识库</dt>
                <dd>—</dd>
                <dt>开始</dt>
                <dd>{fmtTime(null)}</dd>
                <dt>更新</dt>
                <dd>{fmtTime(null)}</dd>
                <dt>会话</dt>
                <dd className="mono">{detail.conversation_id || "—"}</dd>
                <dt>权限模式</dt>
                <dd>
                  {PERMISSION_LABEL[String(detail.permission_mode || "default")] ||
                    detail.permission_mode ||
                    "default"}
                </dd>
                <dt>失败步骤</dt>
                <dd>{failedSteps}</dd>
                <dt>暂停能力</dt>
                <dd>{control?.actions.pause?.reason || "当前 Harness 不支持运行中暂停"}</dd>
              </dl>
            </div>
          </section>

          {control?.pending_question ? (
            <section className="panel">
              <div className="panel-head">
                <h2>等待回答</h2>
                <span className="more">运行已暂停</span>
              </div>
              <div className="panel-body">
                <p>{control.pending_question.question}</p>
                {control.pending_question.options.length > 0 ? (
                  <div className="actions" style={{ flexWrap: "wrap", marginBottom: 8 }}>
                    {control.pending_question.options.map((option) => (
                      <button
                        className="btn sm"
                        type="button"
                        key={option}
                        onClick={() => setAnswerText(option)}
                      >
                        {option}
                      </button>
                    ))}
                  </div>
                ) : null}
                <div className="actions">
                  <input
                    className="input"
                    value={answerText}
                    onChange={(event) => setAnswerText(event.target.value)}
                    placeholder="输入回答后继续运行"
                  />
                  <button
                    className="btn sm primary"
                    type="button"
                    disabled={controlBusy || !answerText.trim()}
                    onClick={() => void submitAnswer()}
                  >
                    提交回答
                  </button>
                </div>
              </div>
            </section>
          ) : null}

          <section className="panel">
            <div className="panel-head">
              <h2>本轮改动的文件</h2>
              <div className="panel-actions">
                <span className="more">{changeFiles.length || edits.length} 个</span>
                {changeFiles.length > 0 ? (
                  <>
                    <button className="btn sm primary" type="button" onClick={() => void decideRun("accepted")}>
                      全部保留
                    </button>
                    <button className="btn sm" type="button" onClick={() => void decideRun("rejected")}>
                      全部撤销
                    </button>
                  </>
                ) : null}
              </div>
            </div>
            <div className="panel-body">
              {changeFiles.length > 0 ? (
                <div className="admin-list">
                  {changeFiles.map((file) => (
                    <div className="admin-block" key={file.id}>
                      <div className="admin-row">
                        <div className="admin-row-main">
                          <div className="task-name mono">{file.path}</div>
                          <div className="task-sub">
                            {`${file.created ? "新建" : "修改"}${file.bytes ? ` · ${fmtBytes(file.bytes)}` : ""}${
                              file.undo_basis === "none"
                                ? " · 无恢复依据（shell 直接写入/二进制/超出备份阈值），只能记录审阅结论"
                                : file.backup
                                  ? " · 有修改前备份"
                                  : file.created
                                    ? ""
                                    : " · 无修改前备份"
                            }${file.note ? ` · 拒绝原因：${file.note}` : ""}`}
                          </div>
                        </div>
                        <div className="admin-row-actions">
                          {file.backup || file.created ? (
                            <button className="btn sm" type="button" onClick={() => void openDiff(file)}>
                              查看差异
                            </button>
                          ) : (
                            <button className="btn sm" type="button">
                              查看差异
                            </button>
                          )}
                          {file.decision === "accepted" ? (
                            <span className="chip ok">已接受</span>
                          ) : file.decision === "rejected" ? (
                            <span className="chip danger">已拒绝</span>
                          ) : (
                            <>
                              <button
                                className="btn sm primary"
                                type="button"
                                onClick={() => void decideFile(file.id, "accepted")}
                              >
                                接受
                              </button>
                              {file.undo_basis === "none" ? (
                                <button
                                  className="btn sm"
                                  type="button"
                                  disabled
                                  title="无恢复依据，只能记录审阅结论"
                                >
                                  撤销
                                </button>
                              ) : (
                                <button
                                  className="btn sm"
                                  type="button"
                                  onClick={() => void decideFile(file.id, "rejected")}
                                >
                                  撤销
                                </button>
                              )}
                            </>
                          )}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              ) : edits.length > 0 ? (
                <div className="admin-list">
                  {edits.map((file) => (
                    <div className="admin-block" key={file.path}>
                      <div className="admin-row">
                        <div className="admin-row-main">
                          <div className="task-name mono">{file.path}</div>
                          <div className="task-sub">
                            {`${file.created ? "新建" : "修改"}${file.bytes ? ` · ${fmtBytes(file.bytes)}` : ""}${
                              file.undo_basis === "none"
                                ? " · 无恢复依据，只能记录审阅结论"
                                : file.backup
                                  ? " · 保存了修改前备份"
                                  : ""
                            }`}
                          </div>
                        </div>
                        <div className="admin-row-actions">
                          {file.backup || file.created ? (
                            <button className="btn sm" type="button">
                              查看差异
                            </button>
                          ) : null}
                          <span className={`chip${file.created ? " ok" : ""}`}>
                            {file.created ? "新建" : "已写入"}
                          </span>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="muted-box">
                  本轮没有修改本地文件。Agent 调用 local_write_file 或 local_apply_patch 后会在这里列出。
                </div>
              )}
              <p className="table-foot">
                接受/拒绝会记录为本轮审阅结论；拒绝时在已打开的工作区里还原文件，新建文件会被删除。命令写入的文件没有备份，按工作区 Git 状态还原。没有备份或工作区未打开时只记录结论。逐行差异可直接点「查看差异」。
              </p>
            </div>
          </section>

          {workspaceFiles.length > 0 ? (
            <section className="panel">
              <div className="panel-head">
                <h2>工作区未提交变更</h2>
                <span className="more">{workspaceFiles.length} 个</span>
              </div>
              <div className="panel-body">
                <div className="admin-list">
                  {workspaceFiles.map((file) => (
                    <div className="admin-block" key={file.path}>
                      <div className="admin-row">
                        <div className="admin-row-main">
                          <div className="task-name mono">{file.path}</div>
                          <div className="task-sub">
                            {`${WORKSPACE_STATUS_LABEL[file.status] ?? file.status}${file.staged ? " · 已暂存" : ""}${
                              file.untracked ? " · 未跟踪" : ""
                            }`}
                          </div>
                        </div>
                        <div className="admin-row-actions">
                          <button className="btn sm" type="button">
                            查看差异
                          </button>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
                <p className="table-foot">
                  当前工作区的全部未提交改动，包含 Agent 用命令写入、没有进入本轮审阅记录的文件；不保证都由本轮产生。逐行差异按 HEAD 与工作区对比。
                </p>
              </div>
            </section>
          ) : null}

          <section className="panel">
            <div className="panel-head">
              <h2>执行时间线</h2>
              <span className="more">{steps.length} 步</span>
            </div>
            <div className="panel-body">
              {steps.length > 0 ? (
                <div className="timeline">
                  {steps.map((step) => (
                    <div className={`tl-item${stepStatusClass(step.status)}`} key={step.step_index}>
                      <strong>
                        {step.tool_name}
                        <span className="dur">{stepDurationLabel(step, events)}</span>
                      </strong>
                      <small>
                        {`第 ${step.step_index} 步 · ${statusMeta(step.status).label}${
                          step.error ? ` · ${preview(step.error, 80)}` : ""
                        }`}
                      </small>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="muted-box">该运行没有记录工具步骤（可能仍在规划阶段）</div>
              )}
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>工具调用</h2>
              <span className="more">
                {steps.length} 次 · 失败 {failedSteps}
              </span>
            </div>
            {steps.length > 0 ? (
              <table className="tbl">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>工具</th>
                    <th>状态</th>
                    <th>参数</th>
                    <th style={{ textAlign: "right" }}>耗时</th>
                  </tr>
                </thead>
                <tbody>
                  {steps.map((step) => (
                    <tr key={step.step_index}>
                      <td className="mono">{step.step_index}</td>
                      <td className="mono">{step.tool_name}</td>
                      <td>
                        <StatusChip status={step.status} />
                      </td>
                      <td className="mono">{preview(step.arguments, 90) || "—"}</td>
                      <td className="mono" style={{ textAlign: "right" }}>
                        {stepDurationLabel(step, events)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <div className="muted-box">暂无工具调用记录</div>
            )}
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>输出</h2>
              <span className="more">{detail.answer ? `${detail.answer.length} 字` : "未产出"}</span>
            </div>
            <div className="panel-body">
              {detail.answer ? (
                <div className="answer">
                  {detail.answer
                    .split(/\n{1,}/)
                    .filter(Boolean)
                    .map((line, index) => (
                      <p key={index}>{line}</p>
                    ))}
                </div>
              ) : (
                <div className="muted-box">
                  {detail.status === "failed" ? "运行失败，没有答案" : "运行尚未产出答案"}
                </div>
              )}
            </div>
          </section>
        </div>

        <div className="detail-col">
          <section className="panel">
            <div className="panel-head">
              <h2>输入</h2>
            </div>
            <div className="panel-body">
              <div className="io-block">{title}</div>
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>状态分布</h2>
            </div>
            <div className="panel-body">
              <dl className="kv">
                <dt>运行状态</dt>
                <dd>
                  <StatusChip status={detail.status} />
                </dd>
                <dt>成功步骤</dt>
                <dd>{steps.filter((step) => stepSucceeded(step.status) && !step.error).length}</dd>
                <dt>失败步骤</dt>
                <dd>{failedSteps}</dd>
                <dt>结果未知</dt>
                <dd>{uncertainSteps}</dd>
                <dt>未完成</dt>
                <dd>{steps.filter((step) => !stepDone(step.status)).length}</dd>
              </dl>
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>执行事件</h2>
              <span className="more">
                {events.length > 0
                  ? `${events.length} 条 · #${events[events.length - 1].aggregate_version}`
                  : "无记录"}
              </span>
            </div>
            {events.length > 0 ? (
              <div className="admin-list run-events event-timeline">
                {events.slice(-40).map((event) => {
                  const payload = event.payload as Record<string, unknown>;
                  const detailLine = [
                    payload.tool ? String(payload.tool) : "",
                    payload.step_id ? `步骤 ${String(payload.step_id)}` : "",
                    typeof payload.latency_ms === "number" ? `${payload.latency_ms} ms` : "",
                    payload.error ? String(payload.error).slice(0, 80) : "",
                  ]
                    .filter(Boolean)
                    .join(" · ");
                  return (
                    <div
                      className="admin-row run-event"
                      key={`${event.event_id}-${event.aggregate_version}`}
                    >
                      <span className="event-seq">#{event.aggregate_version}</span>
                      <div className="admin-row-main">
                        <div className="task-name">{eventTitle(event.event_type)}</div>
                        <div className="task-sub">
                          {`${fmtTime(event.occurred_at)}${detailLine ? ` · ${detailLine}` : ""}`}
                        </div>
                      </div>
                      {typeof payload.status === "string" ? <StatusChip status={payload.status} /> : null}
                    </div>
                  );
                })}
              </div>
            ) : (
              <div className="panel-body muted-box">
                {error
                  ? error
                  : connection === "connecting"
                    ? "正在读取持久化事件…"
                    : detail.status === "queued" ||
                        detail.status === "running" ||
                        detail.status === "waiting_approval"
                      ? "事件尚未产生，运行中会自动刷新"
                      : "该运行没有事件记录（可能是升级前创建的旧运行）"}
              </div>
            )}
          </section>

          <GuidanceVerify events={events} />

          {detail.error ? (
            <section className="panel">
              <div className="panel-head">
                <h2>失败原因</h2>
              </div>
              <div className="panel-body">
                <div className="io-block danger">{detail.error}</div>
              </div>
            </section>
          ) : null}

          <section className="panel">
            <div className="panel-head">
              <h2>说明</h2>
            </div>
            <div className="panel-body muted-box">
              Token、成本与生成文件需要运行明细接口提供额外字段，当前先展示已有数据。
            </div>
          </section>
        </div>
      </div>
    </section>
  );
}
