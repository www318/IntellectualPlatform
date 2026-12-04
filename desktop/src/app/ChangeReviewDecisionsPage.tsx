import { useMemo, useState, type FormEvent } from "react";

import { fmtTime, toast } from "../ui";
import { EmptyState, PageHead } from "./ui";
import { goBack, useNavigate } from "./router";
import { useDecisionList, useDecisionRuns } from "./hooks/useChangeReviews";
import {
  countDecisionsByStage,
  decodeCompositeId,
  encodeCompositeId,
  filterDecisions,
  stageLabel,
  verdictLabel,
  type DecisionStageFilter,
} from "./change-reviews-api";
import { ChangeReviewWorkbenchNav } from "./ChangeReviewWorkbenchNav";

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

/**
 * Decision Explorer（B3-07-03）。
 *
 * 数据：
 * - `GET /api/change-reviews/sessions/{sid}/decision-runs`（选 Run）
 * - `GET /api/change-reviews/sessions/{sid}/decision-runs/{rid}/decisions`
 *   服务端按数据库 sequence 排序，返回数组（无分页信封）。
 *
 * 仍如实说明的限制：列表接口不返回 Finding 标题/摘要，只有 findingId、
 * verdict、severity、stage、confidence、sequence；标题在 Decision Detail 里
 * 才有。本地筛选只作用于已加载的本 Run 数据，不是全库筛选。
 */
export function ChangeReviewDecisionsPage({ routeId }: { routeId: string | null }) {
  const navigate = useNavigate();
  // 路由允许两种形态：只有 Session（先选 Run）与 Session + Run（直接看决策）。
  const parsedTwo = decodeCompositeId(routeId, 2);
  const parsedOne = decodeCompositeId(routeId, 1);
  const routeSessionId = parsedTwo?.[0] ?? parsedOne?.[0] ?? null;
  const routeRunId = parsedTwo?.[1] ?? null;
  const [sessionId, setSessionId] = useState(routeSessionId ?? "");
  const [stage, setStage] = useState<DecisionStageFilter>("ALL");
  const [query, setQuery] = useState("");

  const activeSessionId = routeSessionId;
  const activeRunId = routeRunId;
  const runs = useDecisionRuns(activeSessionId);
  const { data, loading, error, reload } = useDecisionList(activeSessionId, activeRunId);

  const decisions = useMemo(
    () => filterDecisions(data ?? [], stage, query),
    [data, stage, query],
  );
  const counts = useMemo(() => countDecisionsByStage(data ?? []), [data]);

  function openSession(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const sid = sessionId.trim();
    if (!sid) {
      toast("请先填写 Session ID", "error");
      return;
    }
    navigate("change-review-decisions", sid);
  }

  function selectRun(runId: string) {
    if (!runId || !activeSessionId) return;
    navigate("change-review-decisions", encodeCompositeId(activeSessionId, runId));
  }

  async function onReload() {
    try {
      await reload();
    } catch (cause) {
      toast(message(cause), "error");
    }
  }

  return (
    <section className="view active" data-panel="change-review-decisions">
      <PageHead
        title="Decision Explorer"
        description="按 Decision Run 浏览全部决策：结论、严重度、阶段与序号均来自服务端。"
        actions={<>
          <button className="btn" type="button" onClick={() => goBack("change-reviews")}>
            返回
          </button>
        </>}
      />

      <ChangeReviewWorkbenchNav sessionId={routeSessionId} active="decisions" />

      <form className="ep-form" onSubmit={openSession}>
        <div className="ep-grid-2">
          <label className="ep-field">
            <span>Session ID</span>
            <input
              value={sessionId}
              spellCheck={false}
              placeholder="审查会话 ID"
              onChange={(event) => setSessionId(event.target.value)}
            />
          </label>
          <label className="ep-field">
            <span>Decision Run</span>
            <select
              value={activeRunId ?? ""}
              disabled={!activeSessionId || runs.loading}
              onChange={(event) => selectRun(event.target.value)}
            >
              <option value="">
                {runs.loading
                  ? "正在加载 Run…"
                  : activeSessionId
                    ? "选择一个 Decision Run"
                    : "先加载 Session 的 Run 列表"}
              </option>
              {(runs.data ?? []).map((run) => (
                <option key={run.id} value={run.id}>
                  {run.status} · {run.decisionCount} 决策 · {fmtTime(run.createdAt)}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="ep-form-actions">
          <button className="btn primary" type="submit">
            加载 Run 列表
          </button>
        </div>
        {runs.error ? (
          <p className="ep-error" role="alert">
            Run 列表加载失败：{runs.error}
          </p>
        ) : activeSessionId && !runs.loading && (runs.data ?? []).length === 0 ? (
          <p className="ep-muted">该会话下还没有 Decision Run。</p>
        ) : null}
      </form>

      {!routeSessionId ? (
        <EmptyState
          title="尚未加载任何 Decision Run"
          description="先填写 Session ID 并加载该会话的 Run 列表，再从下拉框选择一次 Reviewer 执行；也可以从 Session 详情直接进入。"
        />
      ) : !activeRunId ? (
        <EmptyState
          title="请选择一个 Decision Run"
          description={`该会话共有 ${(runs.data ?? []).length} 次 Reviewer 执行，选择后即可查看决策列表。`}
        />
      ) : (
        <>
          <div className="ep-kpi-grid">
            <div className="ep-kpi">
              <span>全部决策</span>
              <strong>{counts.total}</strong>
              <small>本 Run · 按 sequence 排序</small>
            </div>
            <div className="ep-kpi">
              <span>{stageLabel("PROPOSED")}</span>
              <strong>{counts.proposed}</strong>
              <small>模型建议</small>
            </div>
            <div className="ep-kpi">
              <span>{stageLabel("VALIDATED")}</span>
              <strong>{counts.validated}</strong>
              <small>验证通过后追加</small>
            </div>
          </div>

          {error && (
            <div className="ep-error" role="alert">
              {error}
              <button className="btn" type="button" onClick={() => void onReload()}>
                重试
              </button>
            </div>
          )}

          <div className="ep-form">
            <div className="ep-grid-2">
              <label className="ep-field">
                <span>阶段（本地筛选，仅限已加载的本 Run 数据）</span>
                <select
                  value={stage}
                  onChange={(event) => setStage(event.target.value as DecisionStageFilter)}
                >
                  <option value="ALL">全部阶段</option>
                  <option value="PROPOSED">{stageLabel("PROPOSED")}</option>
                  <option value="VALIDATED">{stageLabel("VALIDATED")}</option>
                </select>
              </label>
              <label className="ep-field">
                <span>搜索（Decision / Finding / 结论）</span>
                <input
                  type="search"
                  value={query}
                  placeholder="输入 ID 或结论…"
                  onChange={(event) => setQuery(event.target.value)}
                />
              </label>
            </div>
          </div>

          {loading && !data ? (
            <p className="ep-muted">正在加载决策列表…</p>
          ) : decisions.length === 0 ? (
            <EmptyState title="没有符合条件的决策" description="本 Run 下暂无决策，或当前筛选排除了全部记录；换个阶段或清空搜索再试。" />
          ) : (
            <section className="panel ep-panel">
              <div className="panel-head">
                <h2>决策（{decisions.length}）</h2>
              </div>
              <div>
                {decisions.map((decision) => (
                  <button
                    key={decision.id}
                    className="trow"
                    type="button"
                    data-decision-id={decision.id}
                    aria-label={`查看决策 ${decision.id}`}
                    onClick={() =>
                      navigate(
                        "change-review-decision",
                        encodeCompositeId(activeSessionId ?? "", decision.id),
                      )
                    }
                  >
                    <span className="trow-main">
                      <span className="task-name">
                        #{decision.sequence} · {verdictLabel(decision.verdict)} · {decision.severity}
                      </span>
                      <span className="task-sub">
                        Decision {decision.id.slice(0, 8)} · Finding {decision.findingId.slice(0, 8)} ·
                        置信度 {decision.confidence == null ? "—" : decision.confidence.toFixed(2)}
                        {decision.reasoningSummary ? ` · ${decision.reasoningSummary}` : ""}
                      </span>
                    </span>
                    <span className="who">{decision.canonicalFindingId?.slice(0, 8) ?? "—"}</span>
                    <span className={`chip${decision.stage === "VALIDATED" ? " ok" : " brand"}`}>
                      {stageLabel(decision.stage)}
                    </span>
                    <span className="time">{fmtTime(decision.createdAt)}</span>
                  </button>
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </section>
  );
}
