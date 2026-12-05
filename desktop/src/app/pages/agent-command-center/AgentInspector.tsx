/**
 * 右侧 Agent 详情面板。
 *
 * 画布只回答「谁在做什么」，这里回答「为什么、用了什么、结果是什么」。
 * 页签分责明确：概览看身份、血缘与真实指标，事件看过程，沙箱看权限，结果看交付。
 *
 * 事件不在这里另开连接：页面已经把根运行与选中子运行的事件合并成唯一数据源，
 * 双订阅只会让同一事件在两条连接上重复到达。
 */

import { useEffect, useMemo, useState } from "react";

import { Button, EmptyState, Tabs } from "../../ui";
import { fmtDuration, fmtTime, statusMeta } from "../../../ui";
import { eventLabel } from "../../event-labels";
import { CONNECTION_META } from "../../realtime/labels";
import type { RealtimeConnection } from "../../realtime/realtime";
import { fetchRunMetrics } from "./api";
import type { AgentNode, RunMetrics, TimelineEntry } from "./types";
import { isFailed } from "./layout";

const TABS = [
  { id: "overview", label: "概览" },
  { id: "events", label: "事件" },
  { id: "sandbox", label: "沙箱" },
  { id: "result", label: "结果" },
] as const;

type Tab = (typeof TABS)[number]["id"];

const PERMISSION_LABEL: Record<string, string> = {
  default: "默认（按策略审批）",
  auto: "自动执行",
  read_only: "只读",
};

interface Props {
  node: AgentNode | null;
  /** 根运行 ID，用于区分根运行与子 Agent 的文案。 */
  rootRunId: string | null;
  /** 页面合并后的时间线事件，已包含选中 Agent 的实时事件。 */
  entries: TimelineEntry[];
  /** 选中 Agent 的事件连接状态。 */
  connection: RealtimeConnection;
  streamError: string | null;
  onOpenRun: (runId: string) => void;
  onOpenTrace: (runId: string) => void;
}

export function AgentInspector({
  node,
  rootRunId,
  entries,
  connection,
  streamError,
  onOpenRun,
  onOpenTrace,
}: Props) {
  const [tab, setTab] = useState<Tab>("overview");
  const [metrics, setMetrics] = useState<RunMetrics | null>(null);
  const [metricsError, setMetricsError] = useState<string | null>(null);
  const [metricsLoading, setMetricsLoading] = useState(false);
  const runId = node?.run_id ?? null;
  const isChild = Boolean(node && node.run_id !== rootRunId);
  const nodeEntries = useMemo(
    () =>
      runId
        ? entries.filter((entry) => entry.run_id === runId || entry.child_run_id === runId)
        : [],
    [entries, runId],
  );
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

  if (!node) {
    return (
      <aside className="acc-inspector" aria-label="Agent 详情">
        <EmptyState
          title="未选中 Agent"
          description="在画布上点击一个节点，这里会显示它的任务、状态与执行记录。"
        />
      </aside>
    );
  }

  const meta = statusMeta(node.status);
  const liveMeta = CONNECTION_META[connection];
  const activeLabel = TABS.find((item) => item.id === tab)?.label ?? "";
  const detail = metrics?.detail ?? null;
  const permission = detail?.permission_mode ? permissionLabel(detail.permission_mode) : null;
  const duration = fmtDuration(node.created_at, node.updated_at);
  const tokens = liveTokens ?? metrics?.tokens ?? null;
  const eventCount = Math.max(metrics?.eventCount ?? 0, nodeEntries.length) || null;
  const tokenValue = metricsLoading && liveTokens == null ? "…" : tokens == null ? "未提供" : formatInt(tokens);
  const costValue = metricsLoading
    ? "…"
    : metrics?.costUsd == null
      ? "未提供"
      : `$${metrics.costUsd.toFixed(4)}`;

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
              ? "成本账本没有记录该 agent_run_id"
              : "按 agent_run_id 归集的真实成本"
          }
        />
        <Metric
          label="权限"
          value={metricsLoading ? "…" : permission ?? "未提供"}
          missing={!metricsLoading && !permission}
          title="运行记录中的 permission_mode"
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
            <dt>执行时长</dt>
            <dd>
              {duration}
              <small className="acc-kv-hint">创建 → 最近更新</small>
            </dd>
            <dt>Token</dt>
            <dd>
              {metricsLoading && liveTokens == null
                ? "…"
                : tokens == null
                  ? <Missing />
                  : formatInt(tokens)}
            </dd>
            <dt>成本</dt>
            <dd>{metricsLoading ? "…" : metrics?.costUsd == null ? <Missing /> : `$${metrics.costUsd.toFixed(4)}`}</dd>
            <dt>权限模式</dt>
            <dd>{metricsLoading ? "…" : permission ?? <Missing />}</dd>
            <dt>运行模型</dt>
            <dd>
              {metricsLoading ? "…" : detail?.model || detail?.model_profile_name || <Missing />}
            </dd>
            <dt>Harness</dt>
            <dd>
              {metricsLoading ? "…" : detail?.harness_id ? (
                <code title={detail.harness_id}>{detail.harness_id}</code>
              ) : (
                <Missing title="运行记录未提供 Harness 信息" />
              )}
            </dd>
            <dt>工作树</dt>
            <dd>
              {metricsLoading ? "…" : <Missing title="运行记录未提供工作树信息" />}
            </dd>
            <dt>Agent ID</dt>
            <dd><code>{node.agent_id ?? "—"}</code></dd>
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
            <dt>委派步骤</dt>
            <dd>{node.delegation_step_id ?? "—"}</dd>
            <dt>子序列</dt>
            <dd>{node.child_sequence}</dd>
            <dt>事件数</dt>
            <dd>{metricsLoading && !nodeEntries.length ? "…" : eventCount == null ? <Missing /> : formatInt(eventCount)}</dd>
            <dt>审批次数</dt>
            <dd>{metricsLoading ? "…" : detail?.approval_count == null ? <Missing /> : detail.approval_count}</dd>
            <dt>续跑次数</dt>
            <dd>{metricsLoading ? "…" : detail?.resume_count == null ? <Missing /> : detail.resume_count}</dd>
            <dt>开始</dt>
            <dd>{fmtTime(node.created_at)}</dd>
            <dt>更新</dt>
            <dd>{fmtTime(node.updated_at)}</dd>
            {node.error ? (
              <>
                <dt>错误</dt>
                <dd className="danger">{node.error}</dd>
              </>
            ) : null}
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
                {nodeEntries.map((entry) => (
                  <li key={`${entry.run_id}-${entry.sequence}`}>
                    <span className="acc-event-type" title={entry.type}>{eventLabel(entry.type)}</span>
                    <span className="acc-event-detail">{entry.detail || entry.tool || ""}</span>
                    {entry.duration_ms ? <span className="acc-event-ms">{entry.duration_ms}ms</span> : null}
                  </li>
                ))}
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

        {tab === "sandbox" ? (
          <dl className="acc-kv">
            <dt>沙箱档位</dt>
            <dd>{node.sandbox_profile || <Missing />}</dd>
            <dt>权限模式</dt>
            <dd>{metricsLoading ? "…" : permission ?? <Missing />}</dd>
            <dt>风险天花板</dt>
            <dd>{node.sandbox_profile === "restricted" ? "MEDIUM" : "CRITICAL"}</dd>
            <dt>需审批工具</dt>
            <dd>{node.sandbox_profile === "restricted" ? "不可见" : "按策略"}</dd>
            <dt>可再委派</dt>
            <dd>{node.sandbox_profile === "restricted" ? "否（工具不可见）" : "是"}</dd>
            <dt>说明</dt>
            <dd>
              子运行的权限是父权限、Agent 自身授权与本次任务授权的交集，
              不会因为被委派就继承父 Agent 的高风险工具。
            </dd>
          </dl>
        ) : null}

        {tab === "result" ? (
          node.answer ? (
            <pre className="acc-answer">{node.answer}</pre>
          ) : (
            <EmptyState
              title={isFailed(node.status) ? "该 Agent 未产出结果" : "尚未产出结果"}
              description="任务完成后，最终交付内容会显示在这里。"
            />
          )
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

function formatInt(value: number): string {
  return value.toLocaleString("zh-CN");
}

function permissionLabel(mode: string): string {
  return PERMISSION_LABEL[mode] ?? mode;
}
