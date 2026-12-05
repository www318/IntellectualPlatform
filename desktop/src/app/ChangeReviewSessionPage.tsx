import { useState } from "react";

import { fmtTime, statusMeta, toast } from "../ui";
import { Button, EmptyState, ErrorState, LoadingState, PageHead } from "./ui";
import { goBack, useNavigate } from "./router";
import { useChangeReviewSession, useDecisionRuns } from "./hooks/useChangeReviews";
import {
  conflictStatusLabel,
  createAnalysisBatch,
  decodeCompositeId,
  encodeCompositeId,
  executeAnalysisBatch,
  resolveBatchConflicts,
  startSession,
  stageLabel,
  verdictLabel,
  type AnalysisBatchCreated,
} from "./change-reviews-api";
import {
  connectionLabel,
  eventLabel,
  summarizeEvents,
  useChangeReviewEventStream,
} from "./change-review-events";
import { ChangeReviewDiffPanel } from "./ChangeReviewDiffPanel";
import { ChangeReviewWorkbenchNav } from "./ChangeReviewWorkbenchNav";

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function StatusChip({ status }: { status: string }) {
  const { label, tone } = statusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
}

/**
 * Session Detail：一次审查的完整执行过程。
 *
 * 数据全部来自已实现端点：会话 / Agents / Findings / Conflicts / Costs /
 * Decision Runs / Diff，并订阅 `GET .../sessions/{sid}/events` 观察实时执行。
 *
 * 写操作（启动会话、创建与执行 Analysis Batch、冲突确定性裁决）都对应真实
 * 端点，且服务端幂等：重复点击不会产生第二个批次。
 */
export function ChangeReviewSessionPage({ sessionId: routeId }: { sessionId: string | null }) {
  // 路由允许两种形态：只有 Session，或 Session + 文件路径（证据跨页定位）。
  const parsedRoute = decodeCompositeId(routeId, 2);
  const sessionId = parsedRoute?.[0] ?? routeId;
  const focusPath = parsedRoute?.[1] ?? null;
  const { data, loading, error, reload } = useChangeReviewSession(sessionId);
  const runs = useDecisionRuns(sessionId);
  const navigate = useNavigate();
  const [busy, setBusy] = useState("");
  const [batch, setBatch] = useState<AnalysisBatchCreated | null>(null);
  const [actionError, setActionError] = useState("");

  const stream = useChangeReviewEventStream(sessionId, {
    onSettled: () => {
      void reload();
      void runs.reload();
    },
  });
  const summary = summarizeEvents(stream.events);

  if (!sessionId) {
    return (
      <section className="view active" data-panel="change-review-session">
        <PageHead
          title="审查会话"
          description="请从变更审查列表进入。"
        />
        <EmptyState
          title="缺少 Session ID"
          description="请从变更审查列表选择一次会话，或通过新建审查创建会话后再进入。"
          action={<Button onClick={() => navigate("change-reviews")}>返回列表</Button>}
        />
      </section>
    );
  }

  async function onReload() {
    try {
      await reload();
    } catch (cause) {
      toast(message(cause), "error");
    }
  }

  async function run(label: string, action: () => Promise<void>) {
    setBusy(label);
    setActionError("");
    try {
      await action();
    } catch (cause) {
      setActionError(message(cause));
    } finally {
      setBusy("");
    }
  }

  const status = data?.session.status ?? "";
  const canStart = status === "prepared" || status === "pending";
  const canBatch = status === "completed" || status === "partially_completed";

  return (
    <section className="view active" data-panel="change-review-session">
      <PageHead
        title="审查会话"
        description={`${sessionId}`}
        actions={<>
          <Button onClick={() => goBack("change-reviews")}>返回</Button>
          <Button onClick={() => void onReload()} disabled={loading}>
            {loading ? "加载中…" : "刷新"}
          </Button>
        </>}
      />

      <ChangeReviewWorkbenchNav
        sessionId={sessionId}
        active="session"
        status={data?.session.status}
      />

      {error && (
        <ErrorState message={error} retry={() => void onReload()} />
      )}

      {actionError ? (
        <div className="ep-error" role="alert">
          {actionError}
        </div>
      ) : null}

      {loading && !data ? (
        <LoadingState label="正在加载会话详情" rows={4} />
      ) : !data ? (
        <EmptyState title="未找到该审查会话" description="可能已被删除，或属于其他租户（服务端按租户隔离返回 404）。" />
      ) : (
        <>
          <div className="ep-kpi-grid">
            <div className="ep-kpi">
              <span>状态</span>
              <strong>{statusMeta(data.session.status).label}</strong>
              <small>{data.session.strategy}</small>
            </div>
            <div className="ep-kpi">
              <span>文件</span>
              <strong>
                {data.session.reviewedFiles}/{data.session.totalFiles}
              </strong>
              <small>已审查 / 总数</small>
            </div>
            <div className="ep-kpi">
              <span>Finding</span>
              <strong>{data.session.findingCount}</strong>
              <small>会话统计</small>
            </div>
            <div className="ep-kpi">
              <span>预估成本</span>
              <strong>${data.session.costUsd.toFixed(4)}</strong>
              <small>创建于 {fmtTime(data.session.createdAt)}</small>
            </div>
          </div>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>执行控制</h2>
            </div>
            <div className="ep-form-actions">
              <Button
                variant="primary"
                disabled={!canStart || busy !== ""}
                onClick={() =>
                  void run("start", async () => {
                    await startSession(sessionId);
                    await onReload();
                  })
                }
              >
                {busy === "start" ? "启动中…" : "启动审查"}
              </Button>
              <Button
                disabled={!canBatch || busy !== ""}
                onClick={() =>
                  void run("batch", async () => {
                    const created = await createAnalysisBatch(sessionId);
                    setBatch(created);
                    await runs.reload();
                  })
                }
              >
                {busy === "batch" ? "创建中…" : "创建 Analysis Batch"}
              </Button>
              <Button
                disabled={!batch || busy !== ""}
                onClick={() =>
                  void run("execute", async () => {
                    if (!batch) return;
                    await executeAnalysisBatch(sessionId, batch.decisionRunId);
                    await runs.reload();
                  })
                }
              >
                {busy === "execute" ? "执行中…" : "执行 Reviewer"}
              </Button>
              <Button
                disabled={!batch || busy !== ""}
                onClick={() =>
                  void run("resolve", async () => {
                    if (!batch) return;
                    await resolveBatchConflicts(sessionId, batch.decisionRunId);
                    await onReload();
                  })
                }
              >
                {busy === "resolve" ? "裁决中…" : "运行冲突裁决"}
              </Button>
            </div>
            <p className="ep-muted">
              {canStart
                ? "会话输入已冻结，尚未执行。启动后可在下方实时事件与「执行轨迹」页观察进度。"
                : canBatch
                  ? "Analysis Batch 会冻结当前 Finding / 冲突 / Diff 摘录作为 Reviewer 输入；同一输入重复创建复用同一个批次。"
                  : "当前状态没有可执行的写操作。"}
            </p>
            {batch ? (
              <ul className="ep-bullets">
                <li>
                  批次 {batch.decisionRunId.slice(0, 8)} · {batch.created ? "新建" : "复用已有批次"} ·
                  状态 {batch.status}
                </li>
                <li>
                  输入：Finding {batch.findings} · 冲突 {batch.conflicts} · 预算裁剪{" "}
                  {batch.omittedFindings} · 估算 {batch.estimatedTokens} tokens
                </li>
                <li>上下文指纹 {batch.contextFingerprint.slice(0, 16)}…</li>
              </ul>
            ) : null}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>实时事件（{stream.events.length}）</h2>
              <span className="chip" role="status" aria-live="polite">
                {connectionLabel(stream.connection)}
              </span>
            </div>
            {stream.error ? (
              <ErrorState
                title="事件流中断"
                message={stream.error}
                retry={stream.reconnect}
                retryLabel="重新连接"
              />
            ) : null}
            {stream.events.length === 0 ? (
              stream.connection === "closed" ? (
                <EmptyState
                  title="没有可回放的事件"
                  description="会话可能尚未启动，或事件已归档；启动审查后会在这里实时显示执行事件。"
                />
              ) : stream.connection === "error" ? (
                <EmptyState
                  title="事件流已停止"
                  description="没有收到可显示的事件；可以点击上方「重新连接」从断点继续。"
                />
              ) : (
                <LoadingState label="正在等待事件" />
              )
            ) : (
              <ul className="ep-bullets">
                {stream.events.slice(-20).map((event) => (
                  <li key={event.sequence}>
                    #{event.sequence} · {eventLabel(event.type)} · {event.type} ·{" "}
                    {fmtTime(event.createdAt)}
                  </li>
                ))}
              </ul>
            )}
            {stream.events.length > 20 ? (
              <p className="ep-muted" role="status">
                仅显示最近 20 条事件；完整事件流见「执行轨迹」页。
              </p>
            ) : null}
            <p className="ep-muted">
              进行中任务 {summary.runningTasks.length} · 已完成任务 {summary.finishedTasks.length} ·
              失败 {summary.failedTasks.length} · 用量 {summary.promptTokens} +{" "}
              {summary.completionTokens} tokens
            </p>
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>Reviewer 执行（{data.agents.length}）</h2>
            </div>
            {data.agents.length === 0 ? (
              <EmptyState
                title="暂无 Reviewer 执行记录"
                description="启动审查后，每个 Reviewer 的执行状态、Token 与耗时都会记录在这里。"
              />
            ) : (
              <div>
                {data.agents.map((agent) => (
                  <div key={agent.id} className="cr-row" data-agent-id={agent.id}>
                    <span className="cr-row-main">
                      <span className="task-name">{agent.role}</span>
                      <span className="task-sub">
                        {agent.findings_count ?? 0} 个 Finding ·{" "}
                        {agent.prompt_tokens ?? 0} + {agent.completion_tokens ?? 0} tokens ·{" "}
                        {agent.latency_ms ?? 0}ms · ${agent.costUsd.toFixed(4)}
                        {agent.error ? ` · 错误：${agent.error}` : ""}
                        {agent.skip_reason ? ` · 跳过：${agent.skip_reason}` : ""}
                      </span>
                    </span>
                    <StatusChip status={agent.status} />
                    <span className="time">{fmtTime(agent.completedAt)}</span>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>Decision Runs（{(runs.data ?? []).length}）</h2>
            </div>
            {runs.error ? (
              <ErrorState
                title="Run 列表加载失败"
                message={runs.error}
                retry={() => void runs.reload()}
              />
            ) : runs.loading && !runs.data ? (
              <LoadingState label="正在加载 Decision Run" rows={2} />
            ) : (runs.data ?? []).length === 0 ? (
              <EmptyState
                title="还没有 Decision Run"
                description="创建并执行 Analysis Batch 后，Reviewer 的决策执行记录会出现在这里。"
              />
            ) : (
              <div>
                {(runs.data ?? []).map((run) => (
                  <button
                    key={run.id}
                    className="cr-row"
                    type="button"
                    data-run-id={run.id}
                    onClick={() =>
                      navigate("change-review-decisions", encodeCompositeId(sessionId, run.id))
                    }
                  >
                    <span className="cr-row-main">
                      <span className="task-name">
                        {run.status} · {run.decisionCount} 决策
                      </span>
                      <span className="task-sub">
                        确认 {run.confirmedCount} · 驳回 {run.rejectedCount} · 需人工{" "}
                        {run.needsHumanCount} · 创建于 {fmtTime(run.createdAt)}
                      </span>
                    </span>
                    <span className="who">{run.id.slice(0, 8)}</span>
                    <StatusChip status={run.status} />
                  </button>
                ))}
              </div>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>Findings（{data.findings.length}）</h2>
            </div>
            {data.findings.length === 0 ? (
              <EmptyState
                title="暂无 Finding"
                description="Reviewer 执行完成前不会产生 Finding；执行后可在「执行轨迹」查看来源。"
              />
            ) : (
              <div>
                {data.findings.map((finding) => (
                  <div key={finding.id} className="cr-row" data-finding-id={finding.id}>
                    <span className="cr-row-main">
                      <span className="task-name">{finding.title}</span>
                      <span className="task-sub">
                        {finding.category} · {finding.severity} ·{" "}
                        {finding.filePath ?? "未定位文件"}
                        {finding.startLine != null ? `:${finding.startLine}` : ""} ·{" "}
                        {finding.sourceAgentRole ?? "未知 Reviewer"} · 置信度{" "}
                        {finding.confidence.toFixed(2)} · 验证 {finding.verificationStatus}
                        {finding.reviewerDecision
                          ? ` · Reviewer 结论：${verdictLabel(finding.reviewerDecision)}`
                          : ""}
                      </span>
                    </span>
                    <span className="who">v{finding.version}</span>
                    <StatusChip status={finding.status} />
                  </div>
                ))}
              </div>
            )}
          </section>

          <ChangeReviewDiffPanel sessionId={sessionId} focusPath={focusPath} />

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>冲突组（{data.conflicts.length}）</h2>
            </div>
            {data.conflicts.length === 0 ? (
              <EmptyState
                title="暂无冲突组"
                description="多个 Reviewer 结论一致时不会产生冲突；出现分歧后会在这里列出，可进入冲突工作台裁决。"
              />
            ) : (
              <ul className="ep-bullets">
                {data.conflicts.map((group) => (
                  <li key={group.id}>
                    {group.conflictType} · {conflictStatusLabel(group.status)} · 成员{" "}
                    {group.members.length} · v
                    {group.version} · ID {group.id.slice(0, 8)}{" "}
                    <Button
                      size="sm"
                      onClick={() =>
                        navigate(
                          "change-review-conflicts",
                          encodeCompositeId(sessionId, group.id),
                        )
                      }
                    >
                      打开冲突
                    </Button>
                  </li>
                ))}
              </ul>
            )}
            <p className="ep-muted">
              阶段说明：{stageLabel("PROPOSED")} 是模型建议，{stageLabel("VALIDATED")}{" "}
              是验证通过后追加的决策行；两者是不同的决策记录，不是同一行的状态翻转。
            </p>
          </section>
        </>
      )}
    </section>
  );
}
