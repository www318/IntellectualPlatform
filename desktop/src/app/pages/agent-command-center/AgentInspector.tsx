/**
 * 右侧 Agent 详情面板。
 *
 * 画布只回答「谁在做什么」，这里回答「为什么、用了什么、结果是什么」。
 * 五个页签分责明确：
 *   概览   身份、血缘与真实指标
 *   事件   过程事件（由页面统一订阅，这里不再另开连接）
 *   执行   工具步骤、变更加文件与错误
 *   上下文 Worktree、Files Scope、权限、技能快照与文件访问审计
 *   结果   最终交付
 *
 * 所有字段都来自真实 API；取不到时显示「未提供」，不用 0 或演示值冒充。
 */

import { useEffect, useMemo, useState } from "react";

import { Button, EmptyState, EventPayloadDetail, Tabs } from "../../ui";
import { fmtDuration, fmtTime, runStatusMeta } from "../../../ui";
import { eventLabel } from "../../event-labels";
import { CONNECTION_META } from "../../realtime/labels";
import type { RealtimeConnection } from "../../realtime/realtime";
import type { TeamBoard } from "../../../types";
import { fetchRunMetrics } from "./api";
import type {
  AgentNode,
  RunCapabilitySnapshot,
  RunContextSnapshotItem,
  RunDetail,
  RunFilesScope,
  RunMetrics,
  RunStep,
  TimelineEntry,
} from "./types";
import { isFailed } from "./layout";
import { runModelFromDefinition } from "./runDefinition";

const TABS = [
  { id: "overview", label: "概览" },
  { id: "events", label: "事件" },
  { id: "execution", label: "执行" },
  { id: "context", label: "上下文" },
  { id: "results", label: "结果" },
] as const;

type Tab = (typeof TABS)[number]["id"];

const PERMISSION_LABEL: Record<string, string> = {
  default: "默认（按策略审批）",
  auto: "自动执行",
  read_only: "只读",
};

const VERIFICATION_SUMMARY_LABEL: Record<string, string> = {
  passed: "通过",
  failed: "未通过",
  mixed: "部分通过",
  not_run: "未运行",
};

const SNAPSHOT_ITEM_STATUS_LABEL: Record<string, string> = {
  included: "已纳入",
  partial: "部分纳入",
  omitted: "已省略",
  blocked: "已拦截",
};

function isMemorySnapshotItem(item: RunContextSnapshotItem): boolean {
  return item.kind === "memory" || item.label === "memories" || item.label === "preferences";
}

const RISK_ORDER: Record<string, number> = {
  LOW: 1,
  MEDIUM: 2,
  HIGH: 3,
  CRITICAL: 4,
};

const TOOL_REASON_LABEL: Record<string, string> = {
  not_bound: "未绑定",
  disabled: "已停用",
  risk_exceeds_policy: "超过风险上限",
  device_offline: "设备离线",
  device_status_unknown: "设备状态未知",
  server_inactive: "服务不可用",
  credential_missing: "凭据缺失",
};

interface Props {
  node: AgentNode | null;
  /** 根运行 ID，用于区分根运行与子 Agent 的文案。 */
  rootRunId: string | null;
  /** 当前根运行树的全部节点；直接子运行由 parent_run_id 得出，不能靠层级或任务绑定猜。 */
  runs: AgentNode[];
  /** 页面合并后的时间线事件，已包含选中 Agent 的实时事件。 */
  entries: TimelineEntry[];
  /** 选中 Agent 的事件连接状态。 */
  connection: RealtimeConnection;
  streamError: string | null;
  /** 当前根运行关联的 Team Run 看板；没有关联时为空。 */
  teamBoard: TeamBoard | null;
  onOpenRun: (runId: string) => void;
  onOpenTrace: (runId: string) => void;
  /** 在指挥中心内选中同树的另一个运行。 */
  onSelectRun: (runId: string) => void;
}

export function AgentInspector({
  node,
  rootRunId,
  runs,
  entries,
  connection,
  streamError,
  teamBoard,
  onOpenRun,
  onOpenTrace,
  onSelectRun,
}: Props) {
  const [tab, setTab] = useState<Tab>("overview");
  const [metrics, setMetrics] = useState<RunMetrics | null>(null);
  const [metricsError, setMetricsError] = useState<string | null>(null);
  const [metricsLoading, setMetricsLoading] = useState(false);
  const [expandedEventKey, setExpandedEventKey] = useState<string | null>(null);
  const runId = node?.run_id ?? null;
  const isChild = Boolean(node && node.run_id !== rootRunId);
  const nodeEntries = useMemo(
    () =>
      runId
        ? entries.filter((entry) => entry.run_id === runId || entry.child_run_id === runId)
        : [],
    [entries, runId],
  );
  useEffect(() => {
    if (
      expandedEventKey &&
      !nodeEntries.some((entry) => `${entry.run_id}-${entry.sequence}` === expandedEventKey)
    ) {
      setExpandedEventKey(null);
    }
  }, [expandedEventKey, nodeEntries]);
  // 运行中也能实时涨 Token：优先用已经收到的事件，快照只作为补齐来源。
  const liveTokens = useMemo(() => {
    let total = 0;
    let reported = false;
    for (const entry of nodeEntries) {
      if (entry.type !== "execution.usage.reported") continue;
      total += Number(entry.raw.prompt_tokens ?? 0) + Number(entry.raw.completion_tokens ?? 0);
      reported = true;
    }
    return reported ? total : null;
  }, [nodeEntries]);

  // 指标按选中的运行读取；切换节点立即丢弃上一份，避免张冠李戴。
  useEffect(() => {
    if (!runId) {
      setMetrics(null);
      setMetricsError(null);
      setMetricsLoading(false);
      return undefined;
    }
    const controller = new AbortController();
    setMetrics(null);
    setMetricsError(null);
    setMetricsLoading(true);
    fetchRunMetrics(runId, controller.signal)
      .then((next) => {
        if (controller.signal.aborted) return;
        setMetrics(next);
        setMetricsError(next.error);
      })
      .catch((cause) => {
        if (controller.signal.aborted) return;
        setMetricsError(cause instanceof Error ? cause.message : "读取运行指标失败");
      })
      .finally(() => {
        if (!controller.signal.aborted) setMetricsLoading(false);
      });
    return () => controller.abort();
  }, [runId]);

  const capability = useMemo(
    () => parseCapability(metrics?.detail?.capability_snapshot_json),
    [metrics],
  );
  const teamTask = useMemo(
    () => teamBoard?.tasks.find((task) => task.child_run_id === node?.run_id) ?? null,
    [node?.run_id, teamBoard],
  );
  const childRuns = useMemo(() => {
    if (!node) return [];
    return runs
      .filter((run) => run.parent_run_id === node.run_id)
      .sort(
        (left, right) =>
          left.child_sequence - right.child_sequence ||
          (left.created_at ?? "").localeCompare(right.created_at ?? ""),
      );
  }, [node, runs]);

  if (!node) {
    return (
      <aside className="acc-inspector" aria-label="Agent 详情">
        <EmptyState
          title="未选中 Agent"
          description="在画布或时间线中选择一个节点，这里会显示它的任务、状态与执行记录。"
        />
      </aside>
    );
  }

  const meta = runStatusMeta(node.status);
  const liveMeta = CONNECTION_META[connection];
  const activeLabel = TABS.find((item) => item.id === tab)?.label ?? "";
  const detail = metrics?.detail ?? null;
  const permission = detail?.permission_mode ? permissionLabel(detail.permission_mode) : null;
  const allowedTools = parseAllowedTools(detail?.allowed_tools);
  const allowedToolsMissingTitle = detail?.allowed_tools == null
    ? "运行详情未提供 allowed_tools"
    : "运行详情 allowed_tools 无法解析";
  const verificationSummary = detail?.verification_summary?.trim() || null;
  const knowledgeBaseId = detail?.knowledge_base_id?.trim() || null;
  const conversationId = detail?.conversation_id?.trim() || null;
  const agentVersionId = detail?.agent_version_id?.trim() || null;
  const runModel =
    detail?.model?.trim() ||
    detail?.model_profile_name?.trim() ||
    runModelFromDefinition(detail);
  const duration = fmtDuration(node.created_at, node.updated_at);
  const tokens = liveTokens ?? metrics?.tokens ?? null;
  const eventCount = Math.max(metrics?.eventCount ?? 0, nodeEntries.length) || null;
  const riskCeiling = effectiveRiskCeiling(detail, node.sandbox_profile);
  const recordedRisk = detail?.max_risk_level?.trim().toUpperCase() || null;
  const riskTightened = Boolean(riskCeiling && recordedRisk && riskCeiling !== recordedRisk);
  const riskTightenedBy =
    detail?.permission_mode === "read_only"
      ? "只读模式"
      : "restricted 沙箱";
  const delegateTool = describeDelegateTool(capability);
  const tokenValue = metricsLoading && liveTokens == null ? "…" : tokens == null ? "未提供" : formatInt(tokens);
  const costValue = metricsLoading
    ? "…"
    : metrics?.costUsd == null
      ? "未提供"
      : `$${metrics.costUsd.toFixed(4)}`;
  const audit = metrics?.filesAudit ?? [];
  const contextSnapshots = metrics?.contextSnapshots ?? null;
  const latestContextSnapshot = contextSnapshots?.length
    ? contextSnapshots[contextSnapshots.length - 1]
    : null;
  const memorySnapshot = latestContextSnapshot?.items?.find(isMemorySnapshotItem) ?? null;
  const memorySnapshotMissingTitle = !contextSnapshots
    ? "上下文快照读取失败"
    : !latestContextSnapshot
      ? "该运行没有已保存的上下文快照"
      : "最新上下文快照未记录偏好与记忆分区";
  const memorySnapshotValue =
    metricsLoading ? (
      "…"
    ) : memorySnapshot && latestContextSnapshot ? (
      <>
        {SNAPSHOT_ITEM_STATUS_LABEL[memorySnapshot.status] ?? memorySnapshot.status}
        <small className="acc-kv-hint">
          上下文快照 · {latestContextSnapshot.phase} · #{latestContextSnapshot.attempt}
        </small>
      </>
    ) : (
      <Missing title={memorySnapshotMissingTitle} />
    );
  const detailScope = parseFilesScope(detail?.files_scope);
  const filesScope = teamBoard?.run.files_scope ?? detailScope;
  const worktree =
    teamTask?.worktree?.branch ??
    uniqueValue(audit.map((item) => item.worktree_id)) ??
    detail?.worktree_id ??
    null;
  const device = uniqueValue(audit.map((item) => item.device_id)) ?? detail?.device_id ?? null;
  const steps = detail?.steps ?? [];
  const blocked = audit.filter((item) => item.decision === "deny");

  return (
    <aside className="acc-inspector" aria-label="Agent 详情">
      <header className="acc-inspector-head">
        <div>
          <h2>{node.agent_name || "未命名 Agent"}</h2>
          <p className="acc-inspector-sub">
            运行 {node.run_id.slice(0, 8)} · 层级 {node.delegation_depth}
          </p>
        </div>
        <span className={`chip ${meta.tone}`}>{meta.label}</span>
      </header>

      <div className="acc-inspector-metrics" aria-label="运行指标">
        <Metric label="耗时" value={duration} title="创建到最近一次更新的真实时间" />
        <Metric
          label="Token"
          value={tokenValue}
          missing={!metricsLoading && tokens == null}
          title={
            tokens == null
              ? "该运行没有上报 execution.usage.reported 用量事件"
              : "该运行全部用量事件的 prompt + completion"
          }
        />
        <Metric
          label="成本"
          value={costValue}
          missing={!metricsLoading && metrics?.costUsd == null}
          title={
            metrics?.costUsd == null
              ? "成本账本没有记录该 execution_id"
              : "按 execution_id 归集的真实成本"
          }
        />
        <Metric
          label="审批"
          value={
            metricsLoading
              ? "…"
              : detail?.approval_count == null
                ? "未提供"
                : `${detail.approval_count}${node.status === "waiting_approval" ? " 待处理" : ""}`
          }
          missing={!metricsLoading && detail?.approval_count == null}
          title="运行详情中的 approval_count"
        />
      </div>

      {metricsError ? (
        <p className="acc-inspector-note danger" role="status">
          {metricsError}。缺失字段会明确显示为「未提供」。
        </p>
      ) : null}

      <Tabs
        items={TABS}
        active={tab}
        onSelect={(id) => setTab(id as Tab)}
        ariaLabel="Agent 详情标签"
        className="acc-tabs"
      />

      <div
        className="acc-inspector-body"
        role="tabpanel"
        aria-label={`${node.agent_name || "Agent"} · ${activeLabel}`}
      >
        {tab === "overview" ? (
          <dl className="acc-kv">
            <dt>任务</dt>
            <dd>{node.question || "—"}</dd>
            <dt>状态</dt>
            <dd>{meta.label}</dd>
            <dt>Run ID</dt>
            <dd><code>{node.run_id}</code></dd>
            <dt>父运行</dt>
            <dd>
              {node.parent_run_id ? (
                <button type="button" className="linklike" onClick={() => onOpenRun(node.parent_run_id!)}>
                  {node.parent_run_id.slice(0, 8)}
                </button>
              ) : (
                "根运行"
              )}
            </dd>
            <dt>执行时长</dt>
            <dd>
              {duration}
              <small className="acc-kv-hint">创建 → 最近更新</small>
            </dd>

            <dt className="acc-kv-section">运行引用</dt>
            <dt>知识库</dt>
            <dd>
              {metricsLoading ? (
                "…"
              ) : knowledgeBaseId ? (
                <code title="运行详情中的 knowledge_base_id">{knowledgeBaseId}</code>
              ) : (
                <Missing title="运行详情未提供 knowledge_base_id" />
              )}
            </dd>
            <dt>会话</dt>
            <dd>
              {metricsLoading ? (
                "…"
              ) : conversationId ? (
                <code title="运行详情中的 conversation_id">{conversationId}</code>
              ) : (
                <Missing title="运行详情未提供 conversation_id" />
              )}
            </dd>
            <dt>Agent 版本</dt>
            <dd>
              {metricsLoading ? (
                "…"
              ) : agentVersionId ? (
                <code title="运行详情中的 agent_version_id">{agentVersionId}</code>
              ) : (
                <Missing title="运行详情未提供 agent_version_id" />
              )}
            </dd>

            <dt className="acc-kv-section">执行环境</dt>
            <dt>Worktree</dt>
            <dd>
              {worktree ? (
                <code>{worktree}</code>
              ) : (
                <Missing title="Team Run、文件审计与运行记录未提供 Worktree" />
              )}
            </dd>
            <dt>Files Scope</dt>
            <dd>{renderScope(filesScope)}</dd>
            <dt>设备</dt>
            <dd>
              {device ? (
                <code>{device}</code>
              ) : (
                <Missing title="文件访问审计与运行记录未记录设备" />
              )}
            </dd>
            <dt>运行模型</dt>
            <dd>{metricsLoading ? "…" : runModel || <Missing />}</dd>
            <dt>Harness</dt>
            <dd>
              {metricsLoading ? "…" : detail?.harness_id || capability?.harness ? (
                <code title={detail?.harness_id ?? capability?.harness ?? ""}>
                  {detail?.harness_id || capability?.harness}
                </code>
              ) : (
                <Missing title="运行记录未提供 Harness 信息" />
              )}
            </dd>
            <dt>权限</dt>
            <dd>{metricsLoading ? "…" : permission ?? <Missing />}</dd>
            <dt>Token</dt>
            <dd>{tokenValue}</dd>
            <dt>成本</dt>
            <dd>{costValue}</dd>
            <dt>Memory</dt>
            <dd>{memorySnapshotValue}</dd>
            <dt>Skill 快照</dt>
            <dd>{renderSkills(capability, metricsLoading)}</dd>
            {node.error ? (
              <>
                <dt>错误</dt>
                <dd className="danger">{node.error}</dd>
              </>
            ) : null}

            <dt className="acc-kv-section">时间</dt>
            <dt>开始</dt>
            <dd>{fmtTime(node.created_at)}</dd>
            <dt>更新</dt>
            <dd>{fmtTime(node.updated_at)}</dd>
          </dl>
        ) : null}

        {tab === "events" ? (
          <>
            <p className="acc-inspector-note">
              <span
                className={`chip${liveMeta.tone ? ` ${liveMeta.tone}` : ""}`}
                role="status"
                aria-live="polite"
              >
                {liveMeta.label}
              </span>
              <span>
                {streamError ||
                  (isChild
                    ? "该 Agent 的事件由页面统一订阅，断线后从 sequence 续传。"
                    : "根运行事件与上方执行时间线一致。")}
              </span>
            </p>
            {nodeEntries.length ? (
              <ol className="acc-event-list">
                {nodeEntries.map((entry) => {
                  const eventKey = `${entry.run_id}-${entry.sequence}`;
                  const expanded = expandedEventKey === eventKey;
                  return (
                    <li key={eventKey} className={expanded ? "has-detail" : undefined}>
                      <span className="acc-event-type" title={entry.type}>{eventLabel(entry.type)}</span>
                      <span className="acc-event-detail">
                        {entry.detail || entry.tool || ""}
                        <button
                          type="button"
                          className="trace-event-toggle"
                          aria-expanded={expanded}
                          aria-label={`${expanded ? "收起" : "查看"} #${entry.sequence} 事件详情`}
                          onClick={() => setExpandedEventKey(expanded ? null : eventKey)}
                        >
                          {expanded ? "收起" : "详情"}
                        </button>
                      </span>
                      {entry.duration_ms ? <span className="acc-event-ms">{entry.duration_ms}ms</span> : null}
                      {expanded ? (
                        <EventPayloadDetail
                          eventId={eventKey}
                          sequence={entry.sequence}
                          type={entry.type}
                          payload={entry.raw}
                        />
                      ) : null}
                    </li>
                  );
                })}
              </ol>
            ) : (
              <EmptyState
                title={
                  ["connecting", "reconnecting", "polling"].includes(connection)
                    ? "正在读取该 Agent 的事件"
                    : "这个 Agent 还没有事件"
                }
                description={
                  isChild
                    ? "事件流连接后，步骤与工具调用会出现在这里。"
                    : "任务开始执行后，步骤与工具调用会出现在这里。"
                }
              />
            )}
          </>
        ) : null}

        {tab === "execution" ? (
          <>
            {metricsLoading && !steps.length ? (
              <p className="acc-inspector-note">正在读取运行步骤…</p>
            ) : null}
            {steps.length ? (
              <ul className="acc-step-list">
                {steps.map((step) => (
                  <StepRow key={`${step.step_index}-${step.step_id}`} step={step} />
                ))}
              </ul>
            ) : !metricsLoading ? (
              <EmptyState
                title="没有工具步骤"
                description="该运行尚未记录 agent_run_steps；事件流中的工具调用仍可在「事件」页签查看。"
              />
            ) : null}
            <dl className="acc-kv acc-kv-spaced">
              <dt>委派子运行</dt>
              <dd>
                {childRuns.length === 0 ? (
                  "0 个直接子运行"
                ) : (
                  <>
                    <span>{childRuns.length} 个直接子运行</span>
                    <span className="acc-child-links">
                      {childRuns.map((child) => (
                        <button
                          key={child.run_id}
                          type="button"
                          className="linklike"
                          title={`选择子运行 ${child.run_id}`}
                          aria-label={`选择子运行 ${child.agent_name || "未命名 Agent"} ${child.run_id.slice(0, 8)}`}
                          onClick={() => onSelectRun(child.run_id)}
                        >
                          {child.agent_name || "未命名 Agent"} · {child.run_id.slice(0, 8)}
                        </button>
                      ))}
                    </span>
                  </>
                )}
              </dd>
              <dt>事件数</dt>
              <dd>{metricsLoading && !nodeEntries.length ? "…" : eventCount == null ? <Missing /> : formatInt(eventCount)}</dd>
              <dt>审批次数</dt>
              <dd>{metricsLoading ? "…" : detail?.approval_count == null ? <Missing /> : detail.approval_count}</dd>
              <dt>续跑次数</dt>
              <dd>{metricsLoading ? "…" : detail?.resume_count == null ? <Missing /> : detail.resume_count}</dd>
              <dt>变更文件</dt>
              <dd>{changedFiles(steps).length ? changedFiles(steps).join("、") : <Missing title="步骤记录未提供 changed_files" />}</dd>
            </dl>
          </>
        ) : null}

        {tab === "context" ? (
          <>
            <dl className="acc-kv">
              <dt>Worktree</dt>
              <dd>
                {worktree ? (
                  <code>{worktree}</code>
                ) : (
                  <Missing title="Team Run、文件审计与运行记录未提供 Worktree" />
                )}
              </dd>
              <dt>设备</dt>
              <dd>
                {device ? (
                  <code>{device}</code>
                ) : (
                  <Missing title="文件访问审计与运行记录未记录设备" />
                )}
              </dd>
              <dt>Files Scope</dt>
              <dd>{renderScope(filesScope)}</dd>
              <dt>沙箱档位</dt>
              <dd>{node.sandbox_profile || <Missing />}</dd>
              <dt>权限模式</dt>
              <dd>{metricsLoading ? "…" : permission ?? <Missing />}</dd>
              <dt>工具白名单</dt>
              <dd>
                {metricsLoading ? (
                  "…"
                ) : allowedTools === null ? (
                  <Missing title={allowedToolsMissingTitle} />
                ) : allowedTools.length ? (
                  <code title="运行详情中的 allowed_tools">{allowedTools.join("、")}</code>
                ) : (
                  <span title="运行详情 allowed_tools 为空：不按工具名称设置白名单；仍受风险上限与沙箱约束">
                    未限制（空名单）
                  </span>
                )}
              </dd>
              <dt>风险天花板</dt>
              <dd
                title={`生效上限=${riskCeiling ?? "未提供"}；运行记录 max_risk_level=${recordedRisk ?? "未提供"}${
                  riskTightened ? `；由${riskTightenedBy}进一步收紧` : ""
                }`}
              >
                {metricsLoading ? (
                  "…"
                ) : riskCeiling ? (
                  <>
                    {riskCeiling}
                    {riskTightened ? (
                      <small className="acc-kv-hint">
                        由{riskTightenedBy}收紧（记录 {recordedRisk}）
                      </small>
                    ) : null}
                  </>
                ) : (
                  <Missing title="运行详情未提供 max_risk_level" />
                )}
              </dd>
              <dt>委派工具</dt>
              <dd title="启动能力快照中的 delegate_to_agent 状态；真实委派还会校验深度、并发与配额上限。">
                {metricsLoading ? (
                  "…"
                ) : delegateTool ? (
                  <>
                    {delegateTool.label}
                    {delegateTool.hint ? (
                      <small className="acc-kv-hint">{delegateTool.hint}</small>
                    ) : null}
                  </>
                ) : (
                  <Missing
                    title={
                      capability
                        ? "该运行的能力快照未包含 delegate_to_agent"
                        : "该运行没有 capability_snapshot_json"
                    }
                  />
                )}
              </dd>
              <dt>Memory 快照</dt>
              <dd>{memorySnapshotValue}</dd>
              <dt>Skill 快照</dt>
              <dd>{renderSkills(capability, metricsLoading)}</dd>
              <dt>能力模式</dt>
              <dd>{capability?.mode ?? <Missing title="该运行没有 capability_snapshot_json" />}</dd>
            </dl>

            <h3 className="acc-subhead">文件访问审计</h3>
            {audit.length ? (
              <>
                <dl className="acc-kv">
                  <dt>访问次数</dt>
                  <dd>{audit.length}</dd>
                  <dt>越权拦截</dt>
                  <dd className={blocked.length ? "danger" : undefined}>{blocked.length}</dd>
                </dl>
                <ul className="acc-audit-list">
                  {audit.slice(-12).reverse().map((item, index) => (
                    <li key={`${item.created_at}-${index}`}>
                      <span className={`acc-audit-decision ${item.decision === "deny" ? "bad" : "ok"}`}>
                        {item.decision === "deny" ? "拒绝" : "允许"}
                      </span>
                      <span className="acc-audit-op">{item.operation}</span>
                      <code title={item.normalized_path}>{item.normalized_path}</code>
                      {item.rejection_reason ? (
                        <span className="acc-audit-reason">{item.rejection_reason}</span>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </>
            ) : (
              <EmptyState
                title="没有文件访问记录"
                description="该运行没有通过受控文件访问产生 file_scope_audit 记录。"
              />
            )}
            <p className="acc-inspector-note">
              子运行的权限是父权限、Agent 自身授权与本次任务授权的交集，
              不会因为被委派就继承父 Agent 的高风险工具。
            </p>
          </>
        ) : null}

        {tab === "results" ? (
          <>
            <dl className="acc-kv">
              <dt>验证摘要</dt>
              <dd title="运行详情中的 verification_summary">
                {metricsLoading ? (
                  "…"
                ) : verificationSummary ? (
                  verificationSummaryLabel(verificationSummary)
                ) : (
                  <Missing title="运行详情未提供 verification_summary" />
                )}
              </dd>
            </dl>
            {node.answer ? (
              <pre className="acc-answer">{node.answer}</pre>
            ) : (
              <EmptyState
                title={isFailed(node.status) ? "该 Agent 未产出结果" : "尚未产出结果"}
                description="任务完成后，最终交付内容会显示在这里。"
              />
            )}
          </>
        ) : null}
      </div>

      <footer className="acc-inspector-foot">
        <Button size="sm" onClick={() => onOpenRun(node.run_id)}>
          打开完整运行
        </Button>
        <Button size="sm" variant="secondary" onClick={() => onOpenTrace(node.run_id)}>
          打开 Trace
        </Button>
      </footer>
    </aside>
  );
}

function StepRow({ step }: { step: RunStep }) {
  const duration = fmtDuration(step.created_at, step.completed_at);
  const failed = step.status === "failed" || Boolean(step.error);
  const files = step.changed_files ?? [];
  return (
    <li className="acc-step">
      <span className="acc-step-index">{step.step_index}</span>
      <span className="acc-step-main">
        <code title={step.tool_name ?? undefined}>{step.tool_name || "未知工具"}</code>
        {step.purpose ? <span className="acc-step-purpose">{step.purpose}</span> : null}
        {step.error ? <span className="acc-step-error">{step.error}</span> : null}
        {files.length ? (
          <span className="acc-step-files">{files.slice(0, 3).join("、")}{files.length > 3 ? ` +${files.length - 3}` : ""}</span>
        ) : null}
      </span>
      <span className={`acc-step-state ${failed ? "bad" : step.status === "completed" ? "ok" : ""}`}>
        {failed ? "失败" : step.status === "completed" ? "完成" : step.status || "—"}
      </span>
      <span className="acc-step-duration">{duration}</span>
    </li>
  );
}

function Metric({
  label,
  value,
  missing = false,
  title,
}: {
  label: string;
  value: string;
  missing?: boolean;
  title?: string;
}) {
  return (
    <div className={`acc-metric${missing ? " is-missing" : ""}`} title={title}>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function Missing({ title = "运行记录未提供该字段" }: { title?: string }) {
  return (
    <span className="acc-missing" title={title}>
      未提供
    </span>
  );
}

function renderScope(scope: RunFilesScope | null) {
  if (!scope) {
    return <Missing title="运行记录与 Team Run 都未配置 Files Scope" />;
  }
  const allowed = scope.allowed_paths?.length ? scope.allowed_paths.join("、") : "无允许路径";
  const denied = scope.denied_paths?.length ? scope.denied_paths.join("、") : "无拒绝路径";
  return (
    <>
      <code>{allowed}</code>
      <small className="acc-kv-hint">
        Read {scope.read_permissions ? "on" : "off"} · Write {scope.write_permissions ? "on" : "off"} · Delete{" "}
        {scope.delete_permissions ? "on" : "off"}
      </small>
      <small className="acc-kv-hint">拒绝 {denied}</small>
    </>
  );
}

function parseFilesScope(raw: RunDetail["files_scope"]): RunFilesScope | null {
  if (!raw) return null;
  if (typeof raw === "string") {
    try {
      const parsed = JSON.parse(raw) as unknown;
      return parsed && typeof parsed === "object" ? (parsed as RunFilesScope) : null;
    } catch {
      return null;
    }
  }
  return typeof raw === "object" ? raw : null;
}

function renderSkills(capability: RunCapabilitySnapshot | null, loading: boolean) {
  if (loading) return "…";
  if (!capability?.skills?.length) {
    return <Missing title="该运行没有 capability_snapshot_json，或快照中没有技能" />;
  }
  return (
    <span className="acc-skill-list">
      {capability.skills.slice(0, 4).map((skill, index) => (
        <code key={`${skill.id ?? skill.name ?? index}`} title={skill.id ?? undefined}>
          {skill.name || skill.id || "未命名技能"}
          {skill.version ? ` v${skill.version}` : ""}
          {skill.pinned ? " · pinned" : ""}
        </code>
      ))}
      {capability.skills.length > 4 ? <small>+{capability.skills.length - 4}</small> : null}
    </span>
  );
}

function parseCapability(raw: string | null | undefined): RunCapabilitySnapshot | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as RunCapabilitySnapshot;
    if (!parsed || typeof parsed !== "object") return null;
    return {
      ...parsed,
      skills: Array.isArray(parsed.skills) ? parsed.skills : [],
      tools: Array.isArray(parsed.tools) ? parsed.tools : [],
    };
  } catch {
    return null;
  }
}

function parseAllowedTools(raw: string | string[] | null | undefined): string[] | null {
  if (raw == null) return null;
  let parsed: unknown = raw;
  if (typeof raw === "string") {
    try {
      parsed = JSON.parse(raw);
    } catch {
      return null;
    }
  }
  if (!Array.isArray(parsed) || parsed.some((name) => typeof name !== "string")) return null;
  return parsed.map((name: string) => name.trim()).filter(Boolean);
}

function uniqueValue(values: Array<string | null | undefined>): string | null {
  const set = new Set(values.filter((value): value is string => Boolean(value)));
  if (set.size !== 1) return null;
  return [...set][0];
}

function changedFiles(steps: RunStep[]): string[] {
  const set = new Set<string>();
  for (const step of steps) {
    for (const file of step.changed_files ?? []) set.add(file);
  }
  return [...set];
}

function formatInt(value: number): string {
  return value.toLocaleString("zh-CN");
}

function permissionLabel(mode: string): string {
  return PERMISSION_LABEL[mode] ?? mode;
}

function verificationSummaryLabel(summary: string): string {
  return VERIFICATION_SUMMARY_LABEL[summary] ?? summary;
}

/**
 * The ceiling the runtime enforces after applying its tightening rules.
 *
 * The stored max_risk_level is the requested policy, not always the effective
 * one: Team Run roots are inserted as restricted with the default CRITICAL
 * value, and read-only runs are clamped to LOW in resolve_policy(). Mirror the
 * deliberate clamping from services/agent_runtime/tool_policy.py here so the
 * Context tab cannot advertise a wider policy than the run actually received.
 */
export function effectiveRiskCeiling(
  detail: Pick<RunDetail, "max_risk_level" | "permission_mode" | "sandbox_profile"> | null,
  fallbackSandboxProfile: string | null,
): string | null {
  const recorded = detail?.max_risk_level?.trim().toUpperCase() || null;
  if (!recorded) return null;
  if (detail?.permission_mode === "read_only") return "LOW";
  const sandbox = (detail?.sandbox_profile ?? fallbackSandboxProfile ?? "").trim().toLowerCase();
  if (sandbox === "restricted" && (RISK_ORDER[recorded] ?? 99) > RISK_ORDER.MEDIUM) {
    return "MEDIUM";
  }
  return recorded;
}

interface DelegateToolView {
  label: string;
  hint: string | null;
}

/**
 * Read delegation availability from the saved capability snapshot instead of
 * guessing from sandbox_profile. The snapshot is historical information: the
 * real delegation call still checks depth, concurrency and quota limits.
 */
export function describeDelegateTool(
  capability: RunCapabilitySnapshot | null,
): DelegateToolView | null {
  const tool = capability?.tools.find((item) => item.name === "delegate_to_agent");
  if (!tool) return null;
  const label =
    tool.status === "available"
      ? "快照可用"
      : tool.status === "requires_approval"
        ? "快照可用 · 需审批"
        : tool.status === "unavailable"
          ? "快照不可用"
          : "快照状态未知";
  const reasons = (tool.reasons ?? []).map((code) => TOOL_REASON_LABEL[code] ?? code);
  const hint = [
    ...reasons,
    ...(tool.status === "available" || tool.status === "requires_approval"
      ? ["仍需校验深度与配额"]
      : []),
  ].join(" · ");
  return { label, hint: hint || null };
}
