import { fmtTime, toast } from "../ui";
import { Button, EmptyState, ErrorState, LoadingState, PageHead } from "./ui";
import { goBack, useNavigate } from "./router";
import { useDecisionDetail, useDecisionList } from "./hooks/useChangeReviews";
import {
  decodeCompositeId,
  encodeCompositeId,
  resolutionLabel,
  resolutionStatusLabel,
  stageLabel,
  verdictLabel,
} from "./change-reviews-api";
import { ChangeReviewWorkbenchNav } from "./ChangeReviewWorkbenchNav";

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function KV({ label, value }: { label: string; value: string }) {
  return (
    <div className="ep-kpi">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

/**
 * Decision Detail（B3-07-04）。
 *
 * 数据：`GET /api/change-reviews/sessions/{sid}/decisions/{did}`。
 * 一次请求返回 decision / finding / evidence / reviewerExecution /
 * conflictResolutions / humanDecisions / validationHistory / history。
 * 后端不返回 Reviewer 原始响应，本页不展示、也不构造原始响应。
 * PROPOSED 与 VALIDATED 是追加式记录关系：验证通过会追加一条新的
 * VALIDATED 决策行，原 PROPOSED 行保留，本页如实展示 history 的追加顺序。
 */
export function ChangeReviewDecisionPage({ routeId }: { routeId: string | null }) {
  const navigate = useNavigate();
  const parsed = decodeCompositeId(routeId, 2);
  const sessionId = parsed?.[0] ?? null;
  const decisionId = parsed?.[1] ?? null;
  const { data, loading, error, reload } = useDecisionDetail(sessionId, decisionId);
  // 同一 Finding 在同一 Run 下的决策链：验证通过后是**追加**一条 VALIDATED
  // 决策行（新 id），验证运行记录则挂在被验证的 PROPOSED 行上。因此
  // `decision_detail(VALIDATED id).validationHistory` 天然为空——这里用同 Run
  // 列表如实把链条呈现出来，让用户能跳回源决策查看验证过程，而不是让前端
  // 伪造一条验证历史。
  const chain = useDecisionList(sessionId, data?.decision.decisionRunId ?? null);
  const relatedDecisions = (chain.data ?? []).filter(
    (item) => item.findingId === data?.decision.findingId,
  );

  async function onReload() {
    try {
      await reload();
    } catch (cause) {
      toast(message(cause), "error");
    }
  }

  if (!parsed) {
    return (
      <section className="view active" data-panel="change-review-decision">
        <PageHead
          title="决策详情"
          description="缺少 Session ID 或 Decision ID，请从 Decision Explorer 进入。"
        />
        <EmptyState
          title="缺少决策参数"
          description="请从 Decision Explorer 选择一个决策，再查看证据与验证历史。"
          action={<Button onClick={() => navigate("change-review-decisions")}>打开 Decision Explorer</Button>}
        />
      </section>
    );
  }

  return (
    <section className="view active" data-panel="change-review-decision">
      <PageHead
        title="决策详情"
        description={`${decisionId} · Session ${sessionId}`}
        actions={<>
          <Button onClick={() => goBack("change-review-decisions")}>返回</Button>
          <Button onClick={() => void onReload()} disabled={loading}>
            {loading ? "加载中…" : "刷新"}
          </Button>
        </>}
      />

      <ChangeReviewWorkbenchNav sessionId={sessionId} active="decisions" />

      {error && (
        <ErrorState message={error} retry={() => void onReload()} />
      )}

      {loading && !data ? (
        <LoadingState label="正在加载决策详情" rows={4} />
      ) : !data ? (
        <EmptyState title="未找到该决策" description="可能 ID 有误，或该决策属于其他租户 / 会话（服务端逐级校验归属）。" />
      ) : (
        <>
          <div className="ep-kpi-grid">
            <KV label="结论" value={verdictLabel(data.decision.verdict)} />
            <KV label="阶段" value={stageLabel(data.decision.stage)} />
            <KV label="严重度" value={data.decision.severity ?? "—"} />
            <KV
              label="置信度"
              value={data.decision.confidence == null ? "—" : data.decision.confidence.toFixed(2)}
            />
            <KV label="序号" value={`#${data.decision.sequence}`} />
            <KV label="证据" value={`${data.evidence.length} 条`} />
          </div>

          <div className="ep-form">
            <Button
              onClick={() =>
                navigate(
                  "change-review-decisions",
                  encodeCompositeId(sessionId ?? "", data.decision.decisionRunId),
                )
              }
            >
              查看同 Run 的全部决策
            </Button>
            <Button onClick={() => navigate("change-review-session", sessionId)}>
              查看所属会话
            </Button>
          </div>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>1 · Finding</h2>
            </div>
            <p>
              <strong>{data.finding.title}</strong>
            </p>
            <p>{data.finding.description}</p>
            <ul className="ep-bullets">
              <li>
                类别 {data.finding.category} · 严重度 {data.finding.severity} · 验证状态{" "}
                {data.finding.verificationStatus}
              </li>
              <li>
                位置 {data.finding.filePath ?? "未定位文件"}
                {data.finding.startLine != null ? `:${data.finding.startLine}` : ""}
                {data.finding.endLine != null ? `–${data.finding.endLine}` : ""}
              </li>
              {data.finding.quote ? <li>原文：{data.finding.quote}</li> : null}
            </ul>
            {data.decision.reasoningSummary ? (
              <p className="ep-muted">决策理由摘要：{data.decision.reasoningSummary}</p>
            ) : null}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>2 · Evidence（{data.evidence.length}）</h2>
            </div>
            {data.evidence.length === 0 ? (
              <EmptyState
                title="该决策没有关联证据"
                description="证据由 Reviewer 落库与 Validator 验证时写入；只有修复前的历史决策行才是空证据，本页不从文本推断证据。"
              />
            ) : (
              <ul className="ep-bullets">
                {data.evidence.map((item) => (
                  <li key={item.id}>
                    <strong>{item.type}</strong> · {item.validationStatus} ·{" "}
                    {item.filePath ?? "未定位文件"}
                    {item.startLine != null ? `:${item.startLine}` : ""}
                    {item.endLine != null ? `–${item.endLine}` : ""}
                    {item.quote ? ` · ${item.quote}` : ""}
                    {item.filePath ? (
                      <>
                        {" "}
                        <Button
                          size="sm"
                          onClick={() =>
                            navigate(
                              "change-review-session",
                              encodeCompositeId(sessionId ?? "", item.filePath ?? ""),
                            )
                          }
                        >
                          在 Diff 中定位
                        </Button>
                      </>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>3 · Reviewer 执行摘要</h2>
            </div>
            {!data.reviewerExecution ? (
              <EmptyState
                title="没有 Reviewer 执行记录"
                description="该决策可能由非 LLM 路径产生；LLM 路径会记录 Provider、模型、Token 与耗时。"
              />
            ) : (
              <ul className="ep-bullets">
                <li>
                  状态 {data.reviewerExecution.status} · {data.reviewerExecution.provider} /{" "}
                  {data.reviewerExecution.model} · Prompt {data.reviewerExecution.promptVersion}
                </li>
                <li>
                  Token {data.reviewerExecution.promptTokens} +{" "}
                  {data.reviewerExecution.completionTokens} · 耗时{" "}
                  {data.reviewerExecution.latencyMs}ms · 成本 $
                  {data.reviewerExecution.costUsd.toFixed(4)}
                </li>
                <li>上下文指纹 {data.reviewerExecution.contextFingerprint || "—"}</li>
                {data.reviewerExecution.error ? <li>错误：{data.reviewerExecution.error}</li> : null}
              </ul>
            )}
            <p className="ep-muted">后端不返回 Reviewer 原始响应，本页不展示原始响应内容。</p>
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>4 · Conflict Resolution（{data.conflictResolutions.length}）</h2>
            </div>
            {data.conflictResolutions.length === 0 ? (
              <EmptyState
                title="未参与冲突裁决"
                description="该 Finding 没有与其他 Reviewer 结论产生冲突；出现分歧时才会生成裁决记录。"
              />
            ) : (
              data.conflictResolutions.map((resolution) => (
                <div key={resolution.id}>
                  <p>
                    <strong>{resolution.conflictType}</strong> · 裁决{" "}
                    {resolutionLabel(resolution.resolution)} · 状态{" "}
                    {resolutionStatusLabel(resolution.status)}
                  </p>
                  {resolution.rationale ? <p>依据：{resolution.rationale}</p> : null}
                  <ul className="ep-bullets">
                    {resolution.members.map((member) => (
                      <li key={member.findingId}>
                        Finding {member.findingId.slice(0, 8)} · 建议{" "}
                        {verdictLabel(member.suggestedVerdict ?? "")} /{" "}
                        {member.suggestedSeverity ?? "—"}
                        {member.reason ? ` · ${member.reason}` : ""}
                      </li>
                    ))}
                  </ul>
                </div>
              ))
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>5 · Human Decision（{data.humanDecisions.length}）</h2>
            </div>
            {data.humanDecisions.length === 0 ? (
              <EmptyState
                title="暂无人工裁决记录"
                description="正式人工裁决通过 Human Review 工作台提交（创建审核任务 → 提交裁决）；Finding 级 feedback 不是人工裁决，本页不提供以 feedback 冒充人工裁决的操作。"
              />
            ) : (
              <ul className="ep-bullets">
                {data.humanDecisions.map((item) => (
                  <li key={item.id}>
                    #{item.sequence} · {item.action} · {item.previousDecision ?? "—"} →{" "}
                    {item.newDecision ?? "—"} · {item.actorUserId} · {fmtTime(item.createdAt)}
                    {item.reason ? ` · ${item.reason}` : ""}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>6 · Validation History（{data.validationHistory.length}）</h2>
            </div>
            {data.validationHistory.length === 0 ? (
              data.decision.stage === "VALIDATED" && data.sourceDecisionId ? (
                <EmptyState
                  title="验证记录在源决策上"
                  description="本行是验证通过后追加的 VALIDATED 决策，验证运行记录挂在被验证的源决策上，因此这一行没有自己的验证历史。"
                  action={
                    <Button
                      onClick={() =>
                        navigate(
                          "change-review-decision",
                          encodeCompositeId(sessionId ?? "", data.sourceDecisionId ?? ""),
                        )
                      }
                    >
                      查看源决策的验证历史
                    </Button>
                  }
                />
              ) : (
                <EmptyState
                  title="暂无验证运行记录"
                  description="该决策仍处于 PROPOSED 阶段；VALIDATED 需要验证通过后追加新决策行。"
                />
              )
            ) : (
              data.validationHistory.map((run) => (
                <div key={run.id}>
                  <p>
                    <strong>{run.result || run.status}</strong> · Validator {run.validatorVersion} ·{" "}
                    {fmtTime(run.createdAt)}
                    {run.error ? ` · 错误：${run.error}` : ""}
                  </p>
                  <ul className="ep-bullets">
                    {run.checks.map((check, index) => (
                      <li key={`${run.id}-${index}`}>
                        {check.checkCode} · {check.status}
                        {check.failureCode ? ` · ${check.failureCode}` : ""}
                        {check.evidenceRef ? ` · 证据 ${check.evidenceRef}` : ""}
                        {check.details ? ` · ${check.details}` : ""}
                      </li>
                    ))}
                  </ul>
                </div>
              ))
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>同 Finding 决策链（本 Run）</h2>
            </div>
            {chain.error ? (
              <ErrorState
                title="无法加载决策链"
                message={chain.error}
                retry={() => void chain.reload()}
              />
            ) : relatedDecisions.length === 0 ? (
              chain.loading ? (
                <LoadingState label="正在加载决策链" rows={2} />
              ) : (
                <EmptyState
                  title="没有同 Finding 的决策链"
                  description="本 Run 下没有同一 Finding 的其他决策行；验证通过后追加 VALIDATED 行时会出现在这里。"
                />
              )
            ) : (
              <ul className="ep-bullets">
                {relatedDecisions.map((item) => (
                  <li key={item.id}>
                    #{item.sequence} · {stageLabel(item.stage)} · {verdictLabel(item.verdict)} ·{" "}
                    {item.id.slice(0, 8)}{" "}
                    {item.id === data.decision.id ? (
                      <span className="chip brand">当前</span>
                    ) : (
                      <Button
                        onClick={() =>
                          navigate(
                            "change-review-decision",
                            encodeCompositeId(sessionId ?? "", item.id),
                          )
                        }
                      >
                        打开
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            )}
            <p className="ep-muted">
              决策链取自同 Run 决策列表并按 sequence 升序，仅用于在 PROPOSED 与追加的 VALIDATED 行之间导航。
            </p>
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>7 · 追加历史（{data.history.length}）</h2>
            </div>
            {data.history.length === 0 ? (
              <EmptyState
                title="暂无追加历史"
                description="决策创建、验证与人工裁决都会追加历史记录；当前决策还没有这些事件。"
              />
            ) : (
              <ul className="ep-bullets">
                {data.history.map((entry) => (
                  <li key={`${entry.kind}-${entry.sourceId}`}>
                    {entry.kind} · #{entry.sequence} · {fmtTime(entry.createdAt)}
                    {entry.stage ? ` · ${stageLabel(entry.stage)}` : ""}
                    {entry.status ? ` · ${entry.status}` : ""}
                    {entry.createdBy ? ` · ${entry.createdBy}` : ""}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      )}
    </section>
  );
}
