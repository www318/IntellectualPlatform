import { fmtTime, statusMeta } from "../ui";
import { Button, EmptyState, ErrorState, LoadingState, PageHead } from "./ui";
import { useNavigate } from "./router";
import { useChangeReviewDigest } from "./hooks/useChangeReviews";
import { stageLabel } from "./change-reviews-api";
import { ChangeReviewIndexNav } from "./ChangeReviewWorkbenchNav";

/**
 * Dashboard（B3-07-09）。
 *
 * 每个数字都来自 `GET /api/change-reviews/digest` 的 SQL 聚合，前端不做估算，
 * 也不展示没有接口支撑的指标（例如成本趋势、按天活动曲线）。
 */
export function ChangeReviewDashboardPage() {
  const navigate = useNavigate();
  const { data, loading, error, reload } = useChangeReviewDigest();

  return (
    <section className="view active" data-panel="change-review-dashboard">
      <PageHead
        title="变更审查概览"
        description="当前租户的审查会话、决策与验证分布，全部来自服务端聚合。"
        actions={<>
          <Button onClick={() => void reload()} disabled={loading}>
            {loading ? "刷新中…" : "刷新"}
          </Button>
        </>}
      />

      <ChangeReviewIndexNav active="dashboard" />

      {error && (
        <ErrorState message={error} retry={() => void reload()} />
      )}

      {loading && !data ? (
        <LoadingState label="正在加载汇总" rows={3} />
      ) : !data ? (
        <EmptyState title="暂无汇总数据" description="汇总接口没有返回内容。" />
      ) : (
        <>
          <div className="ep-kpi-grid">
            <div className="ep-kpi">
              <span>审查会话</span>
              <strong>{data.sessions}</strong>
              <small>进行中 {data.runningSessions}</small>
            </div>
            <div className="ep-kpi">
              <span>决策</span>
              <strong>{data.decisions.total}</strong>
              <small>
                {stageLabel("PROPOSED")} {data.decisions.proposed} ·{" "}
                {stageLabel("VALIDATED")} {data.decisions.validated}
              </small>
            </div>
            <div className="ep-kpi">
              <span>Finding</span>
              <strong>{data.findings}</strong>
              <small>全部会话累计</small>
            </div>
            <div className="ep-kpi">
              <span>冲突组</span>
              <strong>{data.conflicts}</strong>
              <small>需人工 {data.needsHuman}</small>
            </div>
          </div>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>决策与验证分布</h2>
            </div>
            {data.decisions.total === 0 ? (
              <EmptyState
                title="还没有决策记录"
                description="执行一次 Analysis Batch 后，这里会按 PROPOSED / VALIDATED 展示决策分布。"
              />
            ) : (
              <ul className="ep-bullets">
                <li>
                  {stageLabel("PROPOSED")}：{data.decisions.proposed} 条（模型建议，尚未验证）
                </li>
                <li>
                  {stageLabel("VALIDATED")}：{data.decisions.validated} 条（验证通过后追加）
                </li>
                <li>人工裁决记录：{data.humanDecisions} 条</li>
                <li>标记为需人工的决策：{data.needsHuman} 条</li>
              </ul>
            )}
            <p className="ep-muted">
              PROPOSED 与 VALIDATED 是追加式记录：验证通过会新增一行，原行保留。
            </p>
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>最近会话（{data.recentSessions.length}）</h2>
            </div>
            {data.recentSessions.length === 0 ? (
              <EmptyState
                title="还没有审查会话"
                description="从「新建审查」发起一次代码审查后，最近会话会出现在这里。"
              />
            ) : (
              <div>
                {data.recentSessions.map((session) => (
                  <button
                    key={session.id}
                    className="cr-row"
                    type="button"
                    data-session-id={session.id}
                    onClick={() => navigate("change-review-session", session.id)}
                  >
                    <span className="cr-row-main">
                      <span className="task-name">
                        {session.strategy} · {session.reviewedFiles}/{session.totalFiles} 文件
                      </span>
                      <span className="task-sub">
                        {session.findingCount} 个 Finding · ${session.costUsd.toFixed(4)} ·{" "}
                        {session.id.slice(0, 8)}
                      </span>
                    </span>
                    <span className="chip">{statusMeta(session.status).label}</span>
                    <span className="time">{fmtTime(session.createdAt)}</span>
                  </button>
                ))}
              </div>
            )}
          </section>
        </>
      )}
    </section>
  );
}
