import { fmtTime, statusMeta } from "../ui";
import { goBack, useNavigate } from "./router";
import { useChangeReviewSession, useDecisionRuns } from "./hooks/useChangeReviews";
import { encodeCompositeId } from "./change-reviews-api";
import {
  connectionLabel,
  eventLabel,
  summarizeEvents,
  useChangeReviewEventStream,
} from "./change-review-events";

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
        <div className="page-head">
          <div>
            <h1>执行轨迹</h1>
            <p>缺少 Session ID，请从变更审查列表进入。</p>
          </div>
        </div>
        <button className="btn" type="button" onClick={() => navigate("change-reviews")}>
          返回列表
        </button>
      </section>
    );
  }

  const agents = data?.agents ?? [];
  const findings = data?.findings ?? [];
  const succeeded = agents.filter((agent) => agent.status === "succeeded").length;
  const failed = agents.filter((agent) => agent.status === "failed").length;

  function findingsOf(role: string) {
    return findings.filter(
      (finding) => (finding.sourceAgentRole ?? "") === role || (finding.sourceAgentId ?? "") === role,
    );
  }

  return (
    <section className="view active" data-panel="change-review-trace">
      <div className="page-head">
        <div>
          <h1>Reviewer 执行轨迹</h1>
          <p>Session {sessionId}</p>
        </div>
        <div>
          <button className="btn" type="button" onClick={() => goBack("change-review-session", sessionId)}>
            返回会话
          </button>{" "}
          <button className="btn" type="button" onClick={() => void reload()} disabled={loading}>
            {loading ? "加载中…" : "刷新"}
          </button>
        </div>
      </div>

      {error && (
        <div className="ep-error" role="alert">
          {error}
          <button className="btn" type="button" onClick={() => void reload()}>
            重试
          </button>
        </div>
      )}

      <section className="panel ep-panel">
        <div className="panel-head">
          <h2>实时事件（{stream.events.length}）</h2>
          <span className="chip">{connectionLabel(stream.connection)}</span>
        </div>
        {stream.error ? (
          <p className="ep-error" role="alert">
            事件流中断：{stream.error}
            <button className="btn" type="button" onClick={stream.reconnect}>
              重新连接
            </button>
          </p>
        ) : null}
        {stream.events.length === 0 ? (
          <p className="ep-muted">
            {stream.connection === "closed"
              ? "没有可回放的事件：会话尚未启动，或事件已归档。"
              : "正在等待事件…"}
          </p>
        ) : (
          <ul className="ep-bullets">
            {stream.events.map((event) => (
              <li key={event.sequence}>
                #{event.sequence} · {eventLabel(event.type)} · {event.type} ·{" "}
                {fmtTime(event.createdAt)}
              </li>
            ))}
          </ul>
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
        <p className="ep-muted">正在加载执行轨迹…</p>
      ) : agents.length === 0 ? (
        <div className="empty">
          <strong>该会话没有 Reviewer 执行记录</strong>
          <p>多 Agent 审查尚未开始，或执行记录已被清理。</p>
        </div>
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
              <h2>Reviewer（{agents.length}）</h2>
            </div>
            <div>
              {agents.map((agent) => {
                const own = findingsOf(agent.role);
                return (
                  <div key={agent.id} className="trow" data-agent-id={agent.id}>
                    <span className="trow-main">
                      <span className="task-name">{agent.role}</span>
                      <span className="task-sub">
                        {own.length} 个 Finding · {agent.prompt_tokens ?? 0} +{" "}
                        {agent.completion_tokens ?? 0} tokens · {agent.latency_ms ?? 0}ms · $
                        {agent.costUsd.toFixed(4)}
                        {agent.error ? ` · 错误：${agent.error}` : ""}
                        {agent.skip_reason ?? agent.skipReason
                          ? ` · 跳过：${agent.skip_reason ?? agent.skipReason}`
                          : ""}
                      </span>
                    </span>
                    <span className="chip">{statusMeta(agent.status).label}</span>
                    <span className="time">{fmtTime(agent.completedAt)}</span>
                  </div>
                );
              })}
            </div>
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>Reviewer 产出的 Finding</h2>
            </div>
            {agents.every((agent) => findingsOf(agent.role).length === 0) ? (
              <p className="ep-muted">没有按 Reviewer 归属的 Finding。</p>
            ) : (
              <ul className="ep-bullets">
                {agents.flatMap((agent) =>
                  findingsOf(agent.role).map((finding) => (
                    <li key={`${agent.id}-${finding.id}`}>
                      {agent.role} · {finding.severity} · {finding.title}
                      {finding.filePath ? ` · ${finding.filePath}` : ""}
                      {finding.startLine != null ? `:${finding.startLine}` : ""}
                    </li>
                  )),
                )}
              </ul>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>执行时间线</h2>
            </div>
            <ul className="ep-bullets">
              {[...agents]
                .sort((a, b) => (a.completedAt || "").localeCompare(b.completedAt || ""))
                .map((agent) => (
                  <li key={`time-${agent.id}`}>
                    {fmtTime(agent.completedAt)} · {agent.role} ·{" "}
                    {statusMeta(agent.status).label}
                  </li>
                ))}
            </ul>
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
                    className="trow"
                    type="button"
                    onClick={() =>
                      navigate("change-review-decisions", encodeCompositeId(sessionId, run.id))
                    }
                  >
                    <span className="trow-main">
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
