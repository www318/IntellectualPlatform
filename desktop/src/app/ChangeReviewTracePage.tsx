import { fmtTime, statusMeta } from "../ui";
import { Button, EmptyState, ErrorState, LoadingState, PageHead, TraceFeed } from "./ui";
import { CONNECTION_META } from "./realtime/labels";
import { useNavigate } from "./router";
import { useChangeReviewSession, useDecisionRuns } from "./hooks/useChangeReviews";
import { encodeCompositeId } from "./change-reviews-api";
import {
  eventLabel,
  summarizeEvents,
  useChangeReviewEventStream,
} from "./change-review-events";
import { ChangeReviewWorkbenchNav } from "./ChangeReviewWorkbenchNav";

/**
 * Reviewer Execution Trace：实时执行工作台。
 *
 * 数据：`GET .../sessions/{sid}/agents`、`.../findings`、`.../decision-runs`，
 * 以及 `GET .../sessions/{sid}/events`（SSE，按 sequence 断点续传）。
 *
 * 执行关系只用服务端返回的事实描述：Reviewer → 它产生的 Finding → 该会话的
 * Decision Run。不按页面顺序推测因果，也不声称 Finding 一定进入了某个 Run
 * （后端没有 Finding 与 Run 的直接外键）。图用纯 CSS 排版，避免为了关系图
 * 引入新渲染依赖。事件流去重、断线重连与终态收敛由 change-review-events 负责。
 */
export function ChangeReviewTracePage({ sessionId }: { sessionId: string | null }) {
  const navigate = useNavigate();
  const { data, loading, error, reload } = useChangeReviewSession(sessionId);
  const runs = useDecisionRuns(sessionId);
  const stream = useChangeReviewEventStream(sessionId, {
    onSettled: () => {
      void reload();
      void runs.reload();
    },
  });
  const summary = summarizeEvents(stream.events);

  if (!sessionId) {
    return (
      <section className="view active" data-panel="change-review-trace">
        <PageHead
          title="执行轨迹"
          description="请从变更审查列表进入。"
        />
        <EmptyState
          title="缺少 Session ID"
          description="请从变更审查列表选择一次会话，再查看执行轨迹。"
          action={<Button onClick={() => navigate("change-reviews")}>返回列表</Button>}
        />
      </section>
    );
  }

  const connection = CONNECTION_META[stream.connection === "error" ? "failed" : stream.connection];
  const agents = data?.agents ?? [];
  const findings = data?.findings ?? [];
  const succeeded = agents.filter((agent) => agent.status === "succeeded").length;
  const failed = agents.filter((agent) => agent.status === "failed").length;
  const maxLatency = Math.max(1, ...agents.map((agent) => agent.latency_ms ?? 0));
  const orderedAgents = [...agents].sort(
    (a, b) => (a.completedAt || "").localeCompare(b.completedAt || "") || a.role.localeCompare(b.role),
  );

  function findingsOf(role: string) {
    return findings.filter(
      (finding) => (finding.sourceAgentRole ?? "") === role || (finding.sourceAgentId ?? "") === role,
    );
  }

  return (
    <section className="view active" data-panel="change-review-trace">
      <PageHead
        title="Reviewer 执行轨迹"
        description={`Session ${sessionId}`}
        actions={<>
          <Button onClick={() => void reload()} disabled={loading}>
            {loading ? "加载中…" : "刷新"}
          </Button>
        </>}
      />

      <ChangeReviewWorkbenchNav
        sessionId={sessionId}
        active="trace"
        status={data?.session.status}
      />

      {error && (
        <ErrorState message={error} retry={() => void reload()} />
      )}

      <section className="panel ep-panel">
        <div className="panel-head">
          <h2>实时事件（{stream.events.length}）</h2>
          <span
            className={`chip${connection.tone ? ` ${connection.tone}` : ""}`}
            role="status"
            aria-live="polite"
          >
            {connection.label}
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
              description="会话尚未启动，或事件已归档；启动审查后会在这里实时显示执行事件。"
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
          <>
            <TraceFeed
              entries={stream.events.slice(-200).map((event) => ({
                id: String(event.sequence),
                sequence: event.sequence,
                timestamp: event.createdAt,
                type: event.type,
                detail: reviewEventDetail(event.payload),
              }))}
              labelOf={eventLabel}
              showSequence
              scrollable
              maxHeight={280}
            />
            {stream.events.length > 200 ? (
              <p className="ep-muted" role="status">
                仅显示最近 200 条事件；更早的 {stream.events.length - 200} 条已折叠，完整序号范围见会话事件流。
              </p>
            ) : null}
          </>
        )}
        <p className="ep-muted">
          进行中任务 {summary.runningTasks.length} · 已完成 {summary.finishedTasks.length} · 失败{" "}
          {summary.failedTasks.length} · 用量 {summary.promptTokens} + {summary.completionTokens}{" "}
          tokens
        </p>
        <p className="ep-muted">
          事件按服务端 sequence 去重；断线后从已收到的最大 sequence 续传，不会重复显示。
        </p>
      </section>

      {loading && !data ? (
        <LoadingState label="正在加载执行轨迹" rows={4} />
      ) : agents.length === 0 ? (
        <EmptyState title="该会话没有 Reviewer 执行记录" description="多 Agent 审查尚未开始，或执行记录已被清理。" />
      ) : (
        <>
          <div className="ep-kpi-grid">
            <div className="ep-kpi">
              <span>Reviewer</span>
              <strong>{agents.length}</strong>
              <small>成功 {succeeded} · 失败 {failed}</small>
            </div>
            <div className="ep-kpi">
              <span>Finding</span>
              <strong>{findings.length}</strong>
              <small>全部 Reviewer 产出</small>
            </div>
            <div className="ep-kpi">
              <span>Decision Run</span>
              <strong>{(runs.data ?? []).length}</strong>
              <small>Reviewer 决策执行次数</small>
            </div>
            <div className="ep-kpi">
              <span>决策</span>
              <strong>{(runs.data ?? []).reduce((sum, run) => sum + run.decisionCount, 0)}</strong>
              <small>含 PROPOSED 与 VALIDATED</small>
            </div>
          </div>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>执行关系</h2>
            </div>
            <p className="ep-muted">
              Session → {agents.map((agent) => agent.role).join(" / ")} → Findings → Decision Runs。
              连线仅表达归属，不代表执行先后。
            </p>
            <ul className="ep-bullets">
              <li>Review Session {sessionId.slice(0, 8)}</li>
              {agents.map((agent) => (
                <li key={`node-${agent.id}`}>
                  ├─ {agent.role} · {statusMeta(agent.status).label} · {findingsOf(agent.role).length}{" "}
                  个 Finding
                </li>
              ))}
              <li>└─ Decision Runs {(runs.data ?? []).length} 次</li>
            </ul>
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>Reviewer 并行泳道</h2>
              <span className="more">{agents.length} 个角色</span>
            </div>
            <p className="ep-muted">
              同一次审查会话内的 Reviewer 并行执行；条长按各自 latency_ms 相对展示。
              Finding 归属只表示来源角色，不代表执行先后。
            </p>
            <div className="cr-lanes">
              {orderedAgents.map((agent) => {
                const own = findingsOf(agent.role);
                const meta = statusMeta(agent.status);
                const latency = agent.latency_ms ?? 0;
                const width = Math.max(4, Math.round((latency / maxLatency) * 100));
                const tokens = (agent.prompt_tokens ?? 0) + (agent.completion_tokens ?? 0);
                return (
                  <div key={agent.id} className="cr-lane" data-agent-id={agent.id}>
                    <div className="cr-lane-head">
                      <span className="task-name">{agent.role}</span>
                      <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>
                      <span className="cr-lane-meta">
                        {latency}ms · {tokens} tokens · ${agent.costUsd.toFixed(4)}
                      </span>
                      <span className="time">{fmtTime(agent.completedAt)}</span>
                    </div>
                    <div className="cr-lane-track" aria-hidden="true">
                      <span
                        className={`cr-lane-bar${meta.tone ? ` is-${meta.tone}` : ""}`}
                        style={{ width: `${width}%` }}
                      />
                    </div>
                    <div className="cr-lane-findings">
                      <span className="cr-lane-count">{own.length} 个 Finding</span>
                      {own.map((finding) => (
                        <span
                          key={finding.id}
                          className="cr-finding-chip"
                          title={`${finding.severity} · ${finding.title}`}
                        >
                          {finding.severity} · {finding.title}
                          {finding.filePath ? ` · ${finding.filePath}` : ""}
                        </span>
                      ))}
                      {agent.error ? (
                        <span className="cr-lane-error">错误：{agent.error}</span>
                      ) : null}
                      {agent.skip_reason ? (
                        <span className="cr-lane-error">跳过：{agent.skip_reason}</span>
                      ) : null}
                    </div>
                  </div>
                );
              })}
            </div>
          </section>

          {(runs.data ?? []).length > 0 ? (
            <section className="panel ep-panel">
              <div className="panel-head">
                <h2>Decision Run</h2>
              </div>
              <div>
                {(runs.data ?? []).map((run) => (
                  <button
                    key={run.id}
                    className="cr-row"
                    type="button"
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
                        {run.needsHumanCount} · {fmtTime(run.createdAt)}
                      </span>
                    </span>
                    <span className="who">{run.id.slice(0, 8)}</span>
                  </button>
                ))}
              </div>
            </section>
          ) : null}
        </>
      )}
    </section>
  );
}

function reviewEventDetail(payload: Record<string, unknown>): string {
  return [
    payload.tool ? String(payload.tool) : "",
    payload.step_id ? `步骤 ${String(payload.step_id)}` : "",
    typeof payload.latency_ms === "number" ? `${payload.latency_ms} ms` : "",
    payload.error ? String(payload.error).slice(0, 80) : "",
  ]
    .filter(Boolean)
    .join(" · ");
}
