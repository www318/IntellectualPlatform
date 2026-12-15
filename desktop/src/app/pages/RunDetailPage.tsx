import { useEffect, useState } from "react";

import type {
  AgentRunDetail,
  AgentRunStep,
  ChangeSet,
  ChangeSetFile,
  GuidanceFinding,
  GuidanceScanReport,
  RunEventItem,
} from "../../types";
import type { GitFile } from "../../workspace";
import { fmtBytes, fmtDuration, fmtTime, runStatusMeta, statusMeta, toast } from "../../ui";
import { openFileDiff, revertLocalWrite, showRevertConflict } from "../../file-history";
import { client, answerControlTask, cancelControlTask, getControlTask, getControlTaskEvents, resumeControlTask } from "../api";
import type { TaskControlSnapshot } from "../api";
import { CONNECTION_META } from "../realtime/labels";
import { openRunEventStream } from "../realtime/run-events";
import type { RunEventEnvelope as Envelope } from "../realtime/run-events";
import { useRealtimeEvents } from "../realtime/useRealtimeEvents";
import { ErrorState, EventReplayBar, RunStatusChip, TraceFeed, useEventReplay } from "../ui";
import { goBack, useNavigate } from "../router";
import { currentWorkspaceRoot } from "../workspace-root";
import { fetchRunCost, fetchRunEventSummary, fetchRunLineageTree } from "./agent-command-center/api";
import { RunTree } from "./agent-command-center/RunTree";
import type { AgentNode } from "./agent-command-center/types";
import { parseAllowedTools } from "./agent-command-center/allowedTools";
import { parseCapability, summarizeCapabilityTools } from "./agent-command-center/capabilitySnapshot";
import { parseFilesScope, RunFilesScopeValue } from "./agent-command-center/filesScope";
import { effectiveRiskCeiling } from "./agent-command-center/riskPolicy";
import {
  runModelFromDefinition,
  runNameFromDefinition,
  summarizeRunDefinition,
} from "./agent-command-center/runDefinition";
import { verificationSummaryLabel } from "./agent-command-center/verificationSummary";
import { RunDeliveries } from "./RunDeliveries";
import { runDetailTraceEntry } from "./runDetailTrace";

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

/** 运行事件 SSE：按 `after` 续传，非法帧直接丢弃。 */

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
  const navigate = useNavigate();
  const [detail, setDetail] = useState<AgentRunDetail | null>(null);
  const [lineage, setLineage] = useState<AgentNode[] | null | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [changes, setChanges] = useState<ChangeSet | null>(null);
  const [busyFile, setBusyFile] = useState<string | null>(null);
  const [control, setControl] = useState<TaskControlSnapshot | null>(null);
  const [controlBusy, setControlBusy] = useState(false);
  const [answerText, setAnswerText] = useState("");
  const [metrics, setMetrics] = useState<{ tokens: number | null; costUsd: number | null } | null>(null);
  const [metricsLoading, setMetricsLoading] = useState(true);
  const [metricsError, setMetricsError] = useState<string | null>(null);
  const [metricsVersion, setMetricsVersion] = useState(0);

  const runEvents = useRealtimeEvents<RunEventItem, Envelope>({
    key: runId,
    open: (after, signal) => openRunEventStream(runId, after, signal),
    interpret: (envelope, cursor) => {
      const next = Math.max(cursor, envelope.aggregate_version ?? cursor + 1);
      const item = toItem(envelope, next);
      return { item, cursor: next, terminal: item.event_type === "done" };
    },
    keyOf: (item) => item.event_id,
    recover: async (after, signal) => {
      const items: RunEventItem[] = [];
      let cursor = after;
      let terminal = false;
      for (;;) {
        const page = await getControlTaskEvents(runId, cursor, signal);
        const pageStart = cursor;
        terminal = page.terminal;
        cursor = page.next_after ?? cursor;
        items.push(
          ...(page.events as unknown as Envelope[]).map((event, index) =>
            toItem(event, pageStart + index + 1),
          ),
        );
        // terminal 只说明 run 已结束，不代表这一页取完了全部事件。
        // 终态快照继续翻页直到空页；非终态的尾部交给 SSE 从 cursor 续传。
        if (!terminal || page.events.length === 0 || cursor <= pageStart) break;
      }
      return { items, cursor, terminal };
    },
  });
  const events = runEvents.items;
  const connection = runEvents.connection;
  const eventReplay = useEventReplay(events.length, runId);
  const replayActive = eventReplay.replayActive;
  const replayIndex = eventReplay.replayIndex;
  const displayedEvents = replayActive ? events.slice(0, replayIndex + 1) : events;
  // 运行中的用量事件到达后即时更新 Token；快照/账本只负责补齐历史累计。
  let liveTokens: number | null = null;
  for (const event of events) {
    if (event.event_type !== "execution.usage.reported") continue;
    const payload = (event.payload ?? {}) as Record<string, unknown>;
    liveTokens =
      (liveTokens ?? 0) + Number(payload.prompt_tokens ?? 0) + Number(payload.completion_tokens ?? 0);
  }
  // 切换运行后，上一运行的 TaskControl 在下一份快照返回前仍留在 state 中。
  // 只使用属于当前运行的快照，避免旧「恢复运行/取消任务」按钮落到新运行上。
  const currentControl = control?.id === runId ? control : null;

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setDetail(null);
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

  // Token 与成本是只读补充指标：两项各自失败不阻断详情，也不把缺失记成 0。
  useEffect(() => {
    const controller = new AbortController();
    setMetrics(null);
    setMetricsError(null);
    setMetricsLoading(true);
    Promise.allSettled([
      fetchRunEventSummary(runId, { signal: controller.signal }),
      fetchRunCost(runId, { signal: controller.signal }),
    ])
      .then(([eventsResult, costResult]) => {
        if (controller.signal.aborted) return;
        const problems: string[] = [];
        if (eventsResult.status === "rejected") problems.push("Token");
        if (costResult.status === "rejected") problems.push("成本");
        setMetrics({
          tokens: eventsResult.status === "fulfilled" ? eventsResult.value.tokens : null,
          costUsd: costResult.status === "fulfilled" ? costResult.value : null,
        });
        setMetricsError(problems.length ? `部分指标不可用：${problems.join("、")}` : null);
      })
      .finally(() => {
        if (!controller.signal.aborted) setMetricsLoading(false);
      });
    return () => controller.abort();
  }, [runId, metricsVersion]);

  // 血缘只读：子运行要先回到真正根节点才能看到完整 TeamRun 树；失败时隐藏而不是打断详情页。
  useEffect(() => {
    let alive = true;
    setLineage(undefined);
    fetchRunLineageTree(runId)
      .then((tree) => {
        if (alive) setLineage(tree.runs);
      })
      .catch(() => {
        if (alive) setLineage(null);
      });
    return () => {
      alive = false;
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

  /** 拒绝只是审阅结论，真正的内容还原发生在持有文件的这台设备上。 */
  async function revertFileOnDevice(file: ChangeSetFile): Promise<boolean> {
    const root = currentWorkspaceRoot();
    if (!root) {
      toast("先在代码工作台打开这次运行写入的工作区，才能撤销本机上的文件修改", "warn");
      return false;
    }
    if (!file.backup) {
      toast(`「${file.path}」没有修改前备份，无法从本机撤销内容`, "warn");
      return false;
    }
    const result = await revertLocalWrite(root, file.path, file.backup);
    if (result?.conflict || result?.status === "conflict") {
      showRevertConflict(result, file.path);
      return false;
    }
    return true;
  }

  async function decideFile(file: ChangeSetFile, decision: "accepted" | "rejected") {
    if (busyFile) return;
    setBusyFile(file.id);
    try {
      if (decision === "rejected" && !(await revertFileOnDevice(file))) return;
      const result = await client.request<{ change_set: ChangeSet }>(
        `/change-set-files/${encodeURIComponent(file.id)}/decision`,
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
      if (decision === "rejected") {
        // 「全部撤销」也要真正还原设备上的文件。逐个文件先还原、再记录结论：
        // 中途遇到冲突时，已经还原的文件有真实结论，冲突文件保持待决，不会出现
        // “界面已撤销但磁盘仍是新内容”的假状态。
        const pending = changeFiles.filter((file) => file.decision !== "rejected");
        for (const file of pending) {
          if (!(await revertFileOnDevice(file))) return;
          const result = await client.request<{ change_set: ChangeSet }>(
            `/change-set-files/${encodeURIComponent(file.id)}/decision`,
            { method: "POST", body: { decision: "rejected", note: "" } },
          );
          setChanges(result.change_set);
        }
        return;
      }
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
    setMetricsVersion((version) => version + 1);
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
  const meta = runStatusMeta(detail.status);
  const controlStatus = currentControl?.status || detail.status;
  const terminal = ["succeeded", "failed", "cancelled"].includes(controlStatus);
  const title = detail.question?.trim() || "（无问题描述）";
  const agentName = runNameFromDefinition(detail);
  const agentLabel = agentName || detail.agent_id?.trim() || "未提供";
  const agentSubtitle = agentName || (detail.agent_id?.trim() ? detail.agent_id.trim().slice(0, 8) : "未提供");
  const modelLabel =
    detail.model?.trim() || detail.model_profile_name?.trim() || runModelFromDefinition(detail) || "未提供";
  const knowledgeBaseId = detail.knowledge_base_id?.trim() || null;
  const knowledgeBaseSubtitle = knowledgeBaseId ? knowledgeBaseId.slice(0, 8) : "未提供";
  const agentVersionId = detail.agent_version_id?.trim() || null;
  const projectId = detail.project_id?.trim() || null;
  const taskId = detail.task_id?.trim() || null;
  const allowedTools = parseAllowedTools(detail.allowed_tools);
  const allowedToolsMissingTitle =
    detail.allowed_tools == null
      ? "运行详情未提供 allowed_tools"
      : "运行详情 allowed_tools 无法解析";
  const recordedRisk = detail.max_risk_level?.trim().toUpperCase() || null;
  const riskCeiling = effectiveRiskCeiling(detail, null);
  const riskTightened = Boolean(riskCeiling && recordedRisk && riskCeiling !== recordedRisk);
  const riskTightenedBy = detail.permission_mode === "read_only" ? "只读模式" : "restricted 沙箱";
  const sandboxProfile = detail.sandbox_profile?.trim() || null;
  const worktreeId = detail.worktree_id?.trim() || null;
  const deviceId = detail.device_id?.trim() || null;
  const filesScope = parseFilesScope(detail.files_scope);
  const filesScopeMissingTitle =
    detail.files_scope == null ? "运行详情未提供 files_scope" : "运行详情 files_scope 无法解析";
  const leaseGeneration = detail.lease_generation ?? null;
  const resumeOwner = detail.resume_owner?.trim() || null;
  const resumeLeaseExpiresAt = detail.resume_lease_expires_at?.trim() || null;
  const verificationSummary = detail.verification_summary?.trim() || null;
  const capability = parseCapability(detail.capability_snapshot_json);
  const capabilityTools = capability ? summarizeCapabilityTools(capability) : null;
  const capabilityMode = capability?.mode?.trim() || null;
  const capabilityHarness = capability?.harness?.trim() || null;
  const capabilityMissingTitle =
    detail.capability_snapshot_json == null
      ? "运行详情未提供 capability_snapshot_json"
      : "运行详情 capability_snapshot_json 无法解析";
  const definition = summarizeRunDefinition(detail);
  const definitionHasData =
    definition !== null &&
    Boolean(
      definition.name ||
        definition.agentVersion ||
        definition.runModel ||
        definition.description ||
        definition.maxSteps !== null ||
        (definition.tools?.length ?? 0) > 0,
    );
  const definitionMore = definition
    ? definitionHasData
      ? `${definition.name ?? "未命名定义"}${definition.agentVersion ? ` v${definition.agentVersion}` : ""} · ${definition.tools?.length ?? 0} 项工具`
      : "空快照"
    : "未提供";
  const definitionMissingTitle =
    detail.definition_snapshot == null
      ? "运行详情未提供 definition_snapshot"
      : "运行详情 definition_snapshot 无法解析";
  const rootRunId = detail.root_run_id?.trim() || null;
  const parentRunId = detail.parent_run_id?.trim() || null;
  const delegationDepth = detail.delegation_depth ?? null;
  const childSequence = detail.child_sequence ?? null;
  const delegationStepId = detail.delegation_step_id?.trim() || null;
  const connectionMeta = CONNECTION_META[connection];
  const eventsError = error ?? runEvents.error;
  const elapsed = fmtDuration(detail.created_at, detail.updated_at);
  const totalTokens = liveTokens ?? metrics?.tokens ?? null;
  const tokenLabel =
    metricsLoading && liveTokens === null
      ? "…"
      : totalTokens === null
        ? "未提供"
        : totalTokens.toLocaleString("zh-CN");
  const costLabel =
    metricsLoading ? "…" : metrics?.costUsd == null ? "未提供" : `$${metrics.costUsd.toFixed(4)}`;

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
          <p>{`${detail.id.slice(0, 8)} · ${agentSubtitle} · ${knowledgeBaseSubtitle} · ${fmtTime(detail.created_at)}`}</p>
        </div>
        <div className="actions">
          {connection ? (
            <span className={`chip${connectionMeta.tone ? ` ${connectionMeta.tone}` : ""}`}>
              {connectionMeta.label}
            </span>
          ) : null}
          <RunStatusChip status={detail.status} />
          {currentControl?.actions.cancel?.supported && !terminal ? (
            <button
              className="btn sm"
              type="button"
              disabled={controlBusy}
              onClick={() => void runControl("cancel")}
            >
              取消任务
            </button>
          ) : null}
          {currentControl?.actions.resume?.supported && controlStatus === "waiting_approval" ? (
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

      {connection === "failed" ? (
        <ErrorState
          title="事件流连接失败"
          message={runEvents.error || "实时事件订阅已停止，无法接收后续事件。"}
          retry={runEvents.reconnect}
          retryLabel="重新连接"
        />
      ) : null}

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
                <dd title={detail.agent_id ? `Agent ID: ${detail.agent_id}` : undefined}>{agentLabel}</dd>
                <dt>模型</dt>
                <dd>{modelLabel}</dd>
                <dt>知识库</dt>
                <dd className={knowledgeBaseId ? "mono" : undefined}>{knowledgeBaseId || "未提供"}</dd>
                <dt>开始</dt>
                <dd>{fmtTime(detail.created_at)}</dd>
                <dt>更新</dt>
                <dd>{fmtTime(detail.updated_at)}</dd>
                <dt>会话</dt>
                <dd className="mono">{detail.conversation_id || "—"}</dd>
                <dt>权限模式</dt>
                <dd>
                  {PERMISSION_LABEL[String(detail.permission_mode || "default")] ||
                    detail.permission_mode ||
                    "default"}
                </dd>
                <dt>工具白名单</dt>
                <dd>
                  {allowedTools === null ? (
                    <span title={allowedToolsMissingTitle}>未提供</span>
                  ) : allowedTools.length ? (
                    <code title="运行详情中的 allowed_tools">{allowedTools.join("、")}</code>
                  ) : (
                    <span title="运行详情 allowed_tools 为空：不按工具名称设置白名单；仍受风险上限与沙箱约束">
                      未限制（空名单）
                    </span>
                  )}
                </dd>
                <dt>风险天花板</dt>
                <dd>
                  {riskCeiling ? (
                    <span
                      title={`生效上限=${riskCeiling}；运行记录 max_risk_level=${recordedRisk ?? "未提供"}${
                        riskTightened ? `；由${riskTightenedBy}进一步收紧` : ""
                      }`}
                    >
                      {riskCeiling}
                      {riskTightened ? (
                        <small className="acc-kv-hint">
                          由{riskTightenedBy}收紧（记录 {recordedRisk}）
                        </small>
                      ) : null}
                    </span>
                  ) : (
                    <span title="运行详情未提供 max_risk_level">未提供</span>
                  )}
                </dd>
                <dt>沙箱档位</dt>
                <dd>
                  {sandboxProfile ? (
                    <code title="运行详情中的 sandbox_profile">{sandboxProfile}</code>
                  ) : (
                    <span title="运行详情未提供 sandbox_profile">未提供</span>
                  )}
                </dd>
                <dt>审批次数</dt>
                <dd>
                  {detail.approval_count == null ? (
                    <span title="运行详情未提供 approval_count">未提供</span>
                  ) : (
                    <span title="运行详情中的 approval_count">{detail.approval_count}</span>
                  )}
                </dd>
                <dt>续跑次数</dt>
                <dd>
                  {detail.resume_count == null ? (
                    <span title="运行详情未提供 resume_count">未提供</span>
                  ) : (
                    <span title="运行详情中的 resume_count">{detail.resume_count}</span>
                  )}
                </dd>
                <dt>租约代次</dt>
                <dd>
                  {leaseGeneration == null ? (
                    <span title="运行详情未提供 lease_generation">未提供</span>
                  ) : (
                    <span title="运行详情中的 lease_generation">{leaseGeneration}</span>
                  )}
                </dd>
                <dt>租约持有者</dt>
                <dd>
                  {resumeOwner ? (
                    <code title="运行详情中的 resume_owner">{resumeOwner}</code>
                  ) : (
                    <span title="运行详情未提供 resume_owner">未提供</span>
                  )}
                </dd>
                <dt>租约到期</dt>
                <dd>
                  {resumeLeaseExpiresAt ? (
                    <span title="运行详情中的 resume_lease_expires_at">
                      {fmtTime(resumeLeaseExpiresAt)}
                    </span>
                  ) : (
                    <span title="运行详情未提供 resume_lease_expires_at">未提供</span>
                  )}
                </dd>
                <dt>Agent 版本</dt>
                <dd className={agentVersionId ? "mono" : undefined}>
                  {agentVersionId ? (
                    <code title="运行详情中的 agent_version_id">{agentVersionId}</code>
                  ) : (
                    <span title="运行详情未提供 agent_version_id">未提供</span>
                  )}
                </dd>
                <dt>项目</dt>
                <dd className={projectId ? "mono" : undefined}>
                  {projectId ? (
                    <code title="运行详情中的 project_id">{projectId}</code>
                  ) : (
                    <span title="运行详情未提供 project_id">未提供</span>
                  )}
                </dd>
                <dt>任务</dt>
                <dd className={taskId ? "mono" : undefined}>
                  {taskId ? (
                    <code title="运行详情中的 task_id">{taskId}</code>
                  ) : (
                    <span title="运行详情未提供 task_id">未提供</span>
                  )}
                </dd>
                <dt>Worktree</dt>
                <dd className={worktreeId ? "mono" : undefined}>
                  {worktreeId ? (
                    <code title="运行详情中的 worktree_id">{worktreeId}</code>
                  ) : (
                    <span title="运行详情未提供 worktree_id">未提供</span>
                  )}
                </dd>
                <dt>设备</dt>
                <dd className={deviceId ? "mono" : undefined}>
                  {deviceId ? (
                    <code title="运行详情中的 device_id">{deviceId}</code>
                  ) : (
                    <span title="运行详情未提供 device_id">未提供</span>
                  )}
                </dd>
                <dt>Files Scope</dt>
                <dd>
                  <RunFilesScopeValue scope={filesScope} missingTitle={filesScopeMissingTitle} />
                </dd>
                <dt>失败步骤</dt>
                <dd>{failedSteps}</dd>
                <dt>耗时</dt>
                <dd title="创建到最近一次更新的真实时间">{elapsed === "—" ? "未提供" : elapsed}</dd>
                <dt>Token</dt>
                <dd title="该运行全部 execution.usage.reported 的 prompt + completion">{tokenLabel}</dd>
                <dt>成本</dt>
                <dd title="按 execution_id 归集的成本账本">{costLabel}</dd>
                <dt>暂停能力</dt>
                <dd>{currentControl?.actions.pause?.reason || "当前 Harness 不支持运行中暂停"}</dd>
              </dl>
              {metricsError ? (
                <p className="muted-box" role="status">
                  {metricsError}。缺失的指标会明确显示为「未提供」。
                </p>
              ) : null}
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>能力快照</h2>
              <span className="more">
                {capability
                  ? `${capability.tools.length} 项工具 · ${capability.skills.length} 项技能`
                  : "未提供"}
              </span>
            </div>
            <div className="panel-body">
              {capability && capabilityTools ? (
                <dl className="kv two">
                  <dt>能力模式</dt>
                  <dd>
                    {capabilityMode ? (
                      <code title="运行详情中的 capability_snapshot_json.mode">{capabilityMode}</code>
                    ) : (
                      <span title="能力快照未提供 mode">未提供</span>
                    )}
                  </dd>
                  <dt>Harness</dt>
                  <dd>
                    {capabilityHarness ? (
                      <code title="运行详情中的 capability_snapshot_json.harness">{capabilityHarness}</code>
                    ) : (
                      <span title="能力快照未提供 harness">未提供</span>
                    )}
                  </dd>
                  <dt>技能快照</dt>
                  <dd>
                    {capability.skills.length > 0 ? (
                      <span
                        className="acc-skill-list"
                        title="运行详情中的 capability_snapshot_json.skills"
                      >
                        {capability.skills.slice(0, 4).map((skill, index) => (
                          <code key={skill.id ?? skill.name ?? index} title={skill.id ?? undefined}>
                            {skill.name || skill.id || "未命名技能"}
                            {skill.version ? ` v${skill.version}` : ""}
                            {skill.pinned ? " · pinned" : ""}
                          </code>
                        ))}
                        {capability.skills.length > 4 ? (
                          <small>+{capability.skills.length - 4}</small>
                        ) : null}
                      </span>
                    ) : (
                      <span title="能力快照未包含 skills">无技能</span>
                    )}
                  </dd>
                  <dt>工具快照</dt>
                  <dd>
                    <span title="从 capability_snapshot_json.tools 逐项统计；不采用 summary 汇总">
                      {`可用 ${capabilityTools.available} · 需审批 ${capabilityTools.requiresApproval} · 不可用 ${capabilityTools.unavailable} · 未知 ${capabilityTools.unknown}`}
                    </span>
                  </dd>
                </dl>
              ) : (
                <div className="muted-box" title={capabilityMissingTitle}>
                  {capabilityMissingTitle}
                </div>
              )}
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>运行定义</h2>
              <span className="more">{definitionMore}</span>
            </div>
            <div className="panel-body">
              {definition ? (
                <dl className="kv two">
                  <dt>定义名称</dt>
                  <dd>
                    {definition.name ? (
                      <code title="运行详情中的 definition_snapshot.name">{definition.name}</code>
                    ) : (
                      <span title="运行定义快照未提供 name">未提供</span>
                    )}
                  </dd>
                  <dt>定义版本</dt>
                  <dd>
                    {definition.agentVersion ? (
                      <code title="运行详情中的 definition_snapshot.agent_version">
                        {`v${definition.agentVersion}`}
                      </code>
                    ) : (
                      <span title="运行定义快照未提供 agent_version">未提供</span>
                    )}
                  </dd>
                  <dt>定义模型</dt>
                  <dd>
                    {definition.runModel ? (
                      <code title="运行详情中的 definition_snapshot.run_model">
                        {definition.runModel}
                      </code>
                    ) : (
                      <span title="运行定义快照未提供 run_model">未提供</span>
                    )}
                  </dd>
                  <dt>最大步数</dt>
                  <dd>
                    {definition.maxSteps !== null ? (
                      <span title="运行详情中的 definition_snapshot.max_steps">
                        {definition.maxSteps}
                      </span>
                    ) : (
                      <span title="运行定义快照未提供 max_steps">未提供</span>
                    )}
                  </dd>
                  <dt>定义工具</dt>
                  <dd>
                    {definition.tools && definition.tools.length > 0 ? (
                      <span title="运行详情中的 definition_snapshot.tools">
                        {definition.tools.length <= 6
                          ? `${definition.tools.length} 项：${definition.tools.join("、")}`
                          : `${definition.tools.length} 项（显示前 6 项）：${definition.tools.slice(0, 6).join("、")}`}
                      </span>
                    ) : (
                      <span title="运行定义快照未提供 tools">未提供</span>
                    )}
                  </dd>
                  <dt>定义说明</dt>
                  <dd>
                    {definition.description ? (
                      <span title="运行详情中的 definition_snapshot.description">
                        {definition.description}
                      </span>
                    ) : (
                      <span title="运行定义快照未提供 description">未提供</span>
                    )}
                  </dd>
                </dl>
              ) : (
                <div className="muted-box" title={definitionMissingTitle}>
                  {definitionMissingTitle}
                </div>
              )}
            </div>
          </section>

          {currentControl?.pending_question ? (
            <section className="panel">
              <div className="panel-head">
                <h2>等待回答</h2>
                <span className="more">运行已暂停</span>
              </div>
              <div className="panel-body">
                <p>{currentControl.pending_question.question}</p>
                {currentControl.pending_question.options.length > 0 ? (
                  <div className="actions" style={{ flexWrap: "wrap", marginBottom: 8 }}>
                    {currentControl.pending_question.options.map((option) => (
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
                                onClick={() => void decideFile(file, "accepted")}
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
                                  onClick={() => void decideFile(file, "rejected")}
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

          <RunDeliveries runId={detail.id} />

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
              <h2>运行血缘</h2>
              <span className="more">
                {lineage === undefined
                  ? "读取中"
                  : lineage
                    ? `${lineage.length} 个运行`
                    : "不可用"}
              </span>
            </div>
            <div className="panel-body">
              {lineage === undefined ? (
                <div className="muted-box">正在读取运行血缘…</div>
              ) : lineage && lineage.length > 1 ? (
                <RunTree
                  runs={lineage}
                  selectedRunId={runId}
                  onOpen={(id) => {
                    if (id !== runId) navigate("task-detail", id);
                  }}
                />
              ) : (
                <div className="muted-box">该运行没有父/子运行记录。</div>
              )}
              <dl className="kv two detail-block" aria-label="委派元数据">
                <dt>委派层级</dt>
                <dd>
                  {delegationDepth == null ? (
                    <span title="运行详情未提供 delegation_depth">未提供</span>
                  ) : (
                    <span title="运行详情中的 delegation_depth">{delegationDepth}</span>
                  )}
                </dd>
                <dt>子运行序号</dt>
                <dd>
                  {childSequence == null ? (
                    <span title="运行详情未提供 child_sequence">未提供</span>
                  ) : (
                    <span title="运行详情中的 child_sequence">{childSequence}</span>
                  )}
                </dd>
                <dt>根运行</dt>
                <dd>
                  {rootRunId ? (
                    rootRunId === runId ? (
                      <code title="运行详情中的 root_run_id">{rootRunId}</code>
                    ) : (
                      <button
                        type="button"
                        className="linklike"
                        title="运行详情中的 root_run_id"
                        onClick={() => navigate("task-detail", rootRunId)}
                      >
                        {rootRunId}
                      </button>
                    )
                  ) : (
                    <span title="运行详情未提供 root_run_id">未提供</span>
                  )}
                </dd>
                <dt>父运行</dt>
                <dd>
                  {parentRunId ? (
                    parentRunId === runId ? (
                      <code title="运行详情中的 parent_run_id">{parentRunId}</code>
                    ) : (
                      <button
                        type="button"
                        className="linklike"
                        title="运行详情中的 parent_run_id"
                        onClick={() => navigate("task-detail", parentRunId)}
                      >
                        {parentRunId}
                      </button>
                    )
                  ) : (
                    <span title="运行详情中的 parent_run_id 为空">根运行</span>
                  )}
                </dd>
                <dt>委派步骤</dt>
                <dd>
                  {delegationStepId ? (
                    <code title="运行详情中的 delegation_step_id">{delegationStepId}</code>
                  ) : (
                    <span title="运行详情未提供 delegation_step_id">未提供</span>
                  )}
                </dd>
              </dl>
            </div>
          </section>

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
                  <RunStatusChip status={detail.status} />
                </dd>
                <dt>验证摘要</dt>
                <dd>
                  {verificationSummary ? (
                    <span title="运行详情中的 verification_summary">
                      {verificationSummaryLabel(verificationSummary)}
                    </span>
                  ) : (
                    <span title="运行详情未提供 verification_summary">未提供</span>
                  )}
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
                {replayActive
                  ? `${replayIndex + 1} / ${events.length} 条`
                  : events.length > 0
                    ? `${events.length} 条 · #${events[events.length - 1].aggregate_version}`
                    : "无记录"}
              </span>
            </div>
            {events.length > 0 ? (
              <>
                <div className="panel-body run-detail-event-replay">
                  <EventReplayBar
                    active={replayActive}
                    index={replayIndex}
                    playing={eventReplay.replay.playing}
                    speed={eventReplay.replay.speed}
                    total={events.length}
                    hint="按当前事件逐步回放；不会改变运行状态。"
                    onStart={eventReplay.start}
                    onStep={eventReplay.step}
                    onTogglePlay={eventReplay.togglePlay}
                    onSpeedChange={eventReplay.setSpeed}
                    onExit={eventReplay.exit}
                  />
                </div>
                <TraceFeed
                  entries={displayedEvents.slice(-200).map(runDetailTraceEntry)}
                  showSequence
                  scrollable
                  maxHeight={300}
                />
              </>
            ) : (
              <div className="panel-body muted-box">
                {connection === "failed"
                  ? "事件流连接失败；重新连接后会重新读取执行事件。"
                  : eventsError
                    ? eventsError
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
              Token 为 execution.usage.reported 事件中 prompt + completion
              的合计，成本按 execution_id 汇总成本账本；没有记录时显示「未提供」，不按 0
              计算。生成文件来自本轮工具回执与工作区状态。
            </div>
          </section>
        </div>
      </div>
    </section>
  );
}
