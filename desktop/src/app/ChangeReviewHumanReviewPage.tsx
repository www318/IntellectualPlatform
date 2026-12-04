import { useEffect, useRef, useState } from "react";

import { fmtTime, toast } from "../ui";
import { goBack, useNavigate } from "./router";
import {
  useHumanReviewDetail,
  useHumanReviewHistory,
  useHumanReviewQueue,
} from "./hooks/useChangeReviews";
import {
  createHumanReview,
  encodeCompositeId,
  stageLabel,
  submitHumanVerdict,
  verdictLabel,
  withdrawHumanReview,
  type HumanVerdict,
  type SubmitVerdictResponse,
} from "./change-reviews-api";

const VERDICTS: Array<{ value: HumanVerdict; label: string; hint: string }> = [
  { value: "ACCEPT", label: "接受", hint: "进入正式验证流程（不等于已验证）" },
  { value: "REJECT", label: "驳回", hint: "记录驳回结论，不触发验证" },
  { value: "REQUEST_REVISION", label: "要求修订", hint: "任务转为 NEEDS_CHANGES" },
];

function statusOf(error: unknown): number | undefined {
  return typeof error === "object" && error !== null && "status" in error
    ? Number((error as { status: unknown }).status)
    : undefined;
}

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

/**
 * 409 冲突体：服务端返回 `{detail: {message, latest}}`，而传输层把 detail
 * 序列化进 ApiError.message。这里解析回结构，避免丢失最新版本号。
 */
function conflictDetail(error: unknown): { message: string; version?: number } {
  const fallback = { message: "审核任务版本已变化" };
  if (typeof error !== "object" || error === null) return fallback;
  const raw = (error as { detail?: unknown; message?: unknown }).detail;
  if (raw && typeof raw === "object") {
    const detail = raw as { message?: string; latest?: { version?: number } };
    return {
      message: detail.message ?? fallback.message,
      version: detail.latest?.version,
    };
  }
  const text = String((error as { message?: unknown }).message ?? "");
  try {
    const parsed = JSON.parse(text) as { message?: string; latest?: { version?: number } };
    return {
      message: parsed.message ?? text ?? fallback.message,
      version: parsed.latest?.version,
    };
  } catch {
    return { message: text || fallback.message };
  }
}

/**
 * Human Review：可提交裁决、可撤回、可查看审计历史的工作台。
 *
 * 数据与写入：
 * - 队列 `GET .../human-reviews`
 * - 详情 `GET .../human-reviews/{hid}`
 * - 历史 `GET .../human-reviews/{hid}/history`（版本链 + 审计，来自后端）
 * - 提交 `POST .../human-reviews/{hid}/decisions`（Idempotency-Key + expectedVersion）
 * - 撤回 `POST .../human-reviews/{hid}/withdraw`（expectedVersion + 原因）
 *
 * 四条硬约束：
 * 1. 人工 ACCEPT 只是审核意见，界面绝不把「提交成功」显示成 VALIDATED；
 * 2. 409 表示版本已被他人推进，保留用户输入并要求重新读取；
 * 3. 每个用户操作复用同一个 Idempotency-Key，重试不会产生第二条裁决；
 * 4. 撤回权限、是否允许撤回、并发修改一律由服务端判定，前端不自行判断。
 */
export function ChangeReviewHumanReviewPage({ sessionId }: { sessionId: string | null }) {
  const navigate = useNavigate();
  const [status, setStatus] = useState("PENDING");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [verdict, setVerdict] = useState<HumanVerdict>("ACCEPT");
  const [reason, setReason] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState("");
  const [conflict, setConflict] = useState<{ message: string; version?: number } | null>(null);
  const [result, setResult] = useState<SubmitVerdictResponse | null>(null);
  const [newDecisionId, setNewDecisionId] = useState("");
  const [withdrawReason, setWithdrawReason] = useState("");
  const [withdrawing, setWithdrawing] = useState(false);
  const [withdrawError, setWithdrawError] = useState("");
  const [withdrawConflict, setWithdrawConflict] = useState<{
    message: string;
    version?: number;
  } | null>(null);
  const [withdrawn, setWithdrawn] = useState(false);
  const idempotencyKey = useRef<string>(crypto.randomUUID());

  const queue = useHumanReviewQueue(sessionId, status);
  const detail = useHumanReviewDetail(sessionId, selectedId);
  const history = useHumanReviewHistory(sessionId, selectedId);

  useEffect(() => {
    setResult(null);
    setSubmitError("");
    setConflict(null);
    setWithdrawError("");
    setWithdrawConflict(null);
    setWithdrawn(false);
    setWithdrawReason("");
  }, [selectedId]);

  if (!sessionId) {
    return (
      <section className="view active" data-panel="change-review-human-review">
        <div className="page-head">
          <div>
            <h1>人工审核</h1>
            <p>缺少 Session ID，请从变更审查列表进入。</p>
          </div>
        </div>
        <button className="btn" type="button" onClick={() => navigate("change-reviews")}>
          返回列表
        </button>
      </section>
    );
  }

  async function refreshAll() {
    await Promise.all([queue.reload(), detail.reload(), history.reload()]);
  }

  async function onSubmit() {
    if (!sessionId || !selectedId || !detail.data) return;
    if (reason.trim().length === 0) {
      setSubmitError("审核理由不能为空");
      return;
    }
    setSubmitting(true);
    setSubmitError("");
    setConflict(null);
    try {
      const response = await submitHumanVerdict(
        sessionId,
        selectedId,
        {
          verdict,
          reason: reason.trim(),
          expectedVersion: detail.data.assignment.version,
        },
        idempotencyKey.current,
      );
      setResult(response);
      // 本次操作已结束；下一次提交属于新的用户动作，换新的幂等键。
      idempotencyKey.current = crypto.randomUUID();
      setReason("");
      await refreshAll();
    } catch (error) {
      const code = statusOf(error);
      if (code === 409) {
        setConflict(conflictDetail(error));
      } else {
        setSubmitError(message(error));
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function onWithdraw() {
    if (!sessionId || !selectedId || !detail.data) return;
    if (withdrawReason.trim().length === 0) {
      setWithdrawError("撤回原因不能为空");
      return;
    }
    setWithdrawing(true);
    setWithdrawError("");
    setWithdrawConflict(null);
    try {
      await withdrawHumanReview(sessionId, selectedId, {
        expectedVersion: detail.data.assignment.version,
        reason: withdrawReason.trim(),
      });
      setWithdrawn(true);
      setWithdrawReason("");
      await refreshAll();
    } catch (error) {
      const code = statusOf(error);
      if (code === 409) {
        setWithdrawConflict(conflictDetail(error));
      } else {
        setWithdrawError(message(error));
      }
    } finally {
      setWithdrawing(false);
    }
  }

  async function onCreateAssignment() {
    if (!sessionId || !newDecisionId.trim()) {
      toast("请填写 Decision ID", "error");
      return;
    }
    try {
      const assignment = await createHumanReview(sessionId, newDecisionId.trim());
      setNewDecisionId("");
      setSelectedId(assignment.id);
      await queue.reload();
    } catch (error) {
      toast(message(error), "error");
    }
  }

  const items = queue.data?.items ?? [];
  const current = detail.data;
  const canSubmit = Boolean(current?.canSubmit) && !submitting;
  // 是否允许撤回由服务端状态机决定：前端只在可提交状态下提供入口，
  // 真正的校验（权限 / 状态 / 并发）仍在服务端。
  const canWithdraw = Boolean(current?.canSubmit) && !withdrawing;
  const historyData = history.data;

  return (
    <section className="view active" data-panel="change-review-human-review">
      <div className="page-head">
        <div>
          <h1>人工审核工作台</h1>
          <p>Session {sessionId}</p>
        </div>
        <div>
          <button
            className="btn"
            type="button"
            onClick={() => goBack("change-review-session", sessionId)}
          >
            返回会话
          </button>{" "}
          <button className="btn" type="button" onClick={() => void refreshAll()} disabled={queue.loading}>
            {queue.loading ? "加载中…" : "刷新"}
          </button>
        </div>
      </div>

      {queue.error && (
        <div className="ep-error" role="alert">
          队列加载失败：{queue.error}
          <button className="btn" type="button" onClick={() => void queue.reload()}>
            重试
          </button>
        </div>
      )}

      <div className="ep-grid-2">
        <section className="panel ep-panel">
          <div className="panel-head">
            <h2>审核队列（{items.length}）</h2>
          </div>
          <div className="ep-form">
            <label className="ep-field">
              <span>状态筛选</span>
              <select value={status} onChange={(event) => setStatus(event.target.value)}>
                <option value="PENDING">待处理</option>
                <option value="IN_REVIEW">审核中</option>
                <option value="NEEDS_CHANGES">需修订</option>
                <option value="APPROVED">已接受</option>
                <option value="REJECTED">已驳回</option>
                <option value="ALL">全部</option>
              </select>
            </label>
            <div className="ep-form-actions">
              <input
                value={newDecisionId}
                spellCheck={false}
                placeholder="Decision ID（为它创建审核任务）"
                onChange={(event) => setNewDecisionId(event.target.value)}
              />{" "}
              <button className="btn" type="button" onClick={() => void onCreateAssignment()}>
                创建审核任务
              </button>
            </div>
          </div>

          {queue.loading && !queue.data ? (
            <p className="ep-muted">正在加载审核队列…</p>
          ) : items.length === 0 ? (
            <div className="empty">
              <strong>没有符合条件的审核任务</strong>
              <p>换个状态筛选，或为某个 Decision 创建审核任务。</p>
            </div>
          ) : (
            <div>
              {items.map((item) => (
                <button
                  key={item.id}
                  className="trow"
                  type="button"
                  data-assignment-id={item.id}
                  onClick={() => setSelectedId(item.id)}
                >
                  <span className="trow-main">
                    <span className="task-name">
                      #{item.decisionId.slice(0, 8)} · {item.findingTitle || "（无标题）"}
                    </span>
                    <span className="task-sub">
                      {item.status} · {verdictLabel(item.decisionVerdict ?? "")} · v{item.version} ·{" "}
                      {fmtTime(item.createdAt)}
                      {item.latestHumanDecision
                        ? ` · 最近裁决 ${item.latestHumanDecision.verdict ?? "—"}`
                        : ""}
                    </span>
                  </span>
                  <span className="chip">{item.status}</span>
                </button>
              ))}
            </div>
          )}
        </section>

        <section className="panel ep-panel">
          <div className="panel-head">
            <h2>审核详情</h2>
          </div>
          {!selectedId ? (
            <p className="ep-muted">从左侧选择一个审核任务。</p>
          ) : detail.loading && !current ? (
            <p className="ep-muted">正在加载审核详情…</p>
          ) : detail.error ? (
            <p className="ep-error" role="alert">
              {detail.error}
              <button className="btn" type="button" onClick={() => void detail.reload()}>
                重试
              </button>
            </p>
          ) : !current ? (
            <p className="ep-muted">未找到该审核任务。</p>
          ) : (
            <>
              <ul className="ep-bullets">
                <li>
                  任务 {current.assignment.id.slice(0, 8)} · 状态 {current.assignment.status} · 版本{" "}
                  {current.assignment.version}
                </li>
                <li>
                  审核人：{current.assignment.assignedUserId ?? "未指派（本租户成员均可审核）"} ·
                  创建人 {current.assignment.createdBy}
                </li>
                <li>
                  创建 {fmtTime(current.assignment.createdAt)} · 更新{" "}
                  {fmtTime(current.assignment.updatedAt)}
                </li>
                <li>
                  决策 #{current.decision.sequence} · {verdictLabel(current.decision.verdict)} ·{" "}
                  {stageLabel(current.decision.stage)} · 置信度{" "}
                  {current.decision.confidence == null
                    ? "—"
                    : current.decision.confidence.toFixed(2)}
                </li>
                <li>
                  Finding：{current.finding?.title ?? "—"} · {current.finding?.filePath ?? "未定位"}
                  {current.finding?.startLine != null ? `:${current.finding.startLine}` : ""}
                </li>
              </ul>

              <p>
                <strong>证据（{current.evidence.length}）</strong>
              </p>
              {current.evidence.length === 0 ? (
                <p className="ep-muted">该决策没有证据记录。</p>
              ) : (
                <ul className="ep-bullets">
                  {current.evidence.map((item) => (
                    <li key={item.id}>
                      {item.type} · {item.validationStatus} · {item.filePath ?? "未定位"}
                      {item.startLine != null ? `:${item.startLine}` : ""}
                      {item.quote ? ` · ${item.quote}` : ""}
                    </li>
                  ))}
                </ul>
              )}

              {current.conflictResolutions.length > 0 ? (
                <>
                  <p>
                    <strong>冲突裁决（{current.conflictResolutions.length}）</strong>
                  </p>
                  <ul className="ep-bullets">
                    {current.conflictResolutions.map((item) => (
                      <li key={item.id}>
                        {item.conflictType} · {item.resolution} · {item.status}
                        {item.rationale ? ` · ${item.rationale}` : ""}
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}

              <div className="ep-form">
                <label className="ep-field">
                  <span>裁决</span>
                  <select
                    value={verdict}
                    disabled={!current.canSubmit}
                    onChange={(event) => setVerdict(event.target.value as HumanVerdict)}
                  >
                    {VERDICTS.map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.label}（{item.hint}）
                      </option>
                    ))}
                  </select>
                </label>
                <label className="ep-field">
                  <span>审核理由（必填，≤2000 字）</span>
                  <textarea
                    value={reason}
                    rows={4}
                    maxLength={2000}
                    disabled={!current.canSubmit}
                    placeholder="说明你依据哪些证据做出该结论"
                    onChange={(event) => setReason(event.target.value)}
                  />
                </label>
                <div className="ep-form-actions">
                  <button
                    className="btn primary"
                    type="button"
                    disabled={!canSubmit}
                    onClick={() => void onSubmit()}
                  >
                    {submitting ? "提交中…" : "提交裁决"}
                  </button>
                  <span className="ep-muted">
                    {current.canSubmit ? "" : "当前状态不允许提交"}
                  </span>
                </div>
              </div>

              {submitError ? (
                <p className="ep-error" role="alert">
                  {submitError}
                </p>
              ) : null}

              {conflict ? (
                <div className="ep-error" role="alert">
                  {conflict.message}
                  {conflict.version ? `（最新版本 ${conflict.version}）` : ""}——你的输入已保留。
                  <button className="btn" type="button" onClick={() => void detail.reload()}>
                    重新读取
                  </button>
                </div>
              ) : null}

              {result ? (
                <div className="ep-note">
                  <p>
                    已提交：{result.humanDecision.verdict} · 任务状态{" "}
                    {result.assignment.status} · 版本 {result.assignment.version}
                    {result.replayed ? "（幂等重放，未产生新记录）" : ""}
                  </p>
                  <p className="ep-muted">
                    人工裁决不等于验证通过。验证结果：
                    {result.validation?.status === "COMPLETED"
                      ? ` ${result.validation.result ?? "—"}${
                          result.validation.validatedDecisionId
                            ? `（已追加 VALIDATED 决策 ${result.validation.validatedDecisionId.slice(0, 8)}）`
                            : ""
                        }`
                      : result.validation?.status === "NOT_TRIGGERED"
                        ? ` 未触发（${result.validation.reason ?? "仅 ACCEPT 触发"}）`
                        : result.validation?.status === "SKIPPED"
                          ? ` 跳过（${result.validation.reason ?? ""}）`
                          : result.validation?.status === "FAILED"
                            ? ` 失败：${result.validation.error ?? ""}`
                            : " 未知"}
                  </p>
                </div>
              ) : null}

              <p className="ep-muted">
                人工裁决记录{" "}
                <button
                  className="btn"
                  type="button"
                  onClick={() =>
                    navigate(
                      "change-review-decision",
                      encodeCompositeId(sessionId, current.decision.id),
                    )
                  }
                >
                  查看关联决策
                </button>
              </p>

              <div className="ep-form">
                <label className="ep-field">
                  <span>撤回原因（必填，≤500 字）</span>
                  <textarea
                    value={withdrawReason}
                    rows={2}
                    maxLength={500}
                    disabled={!canWithdraw}
                    placeholder="说明为什么撤回这个审核任务"
                    onChange={(event) => setWithdrawReason(event.target.value)}
                  />
                </label>
                <div className="ep-form-actions">
                  <button
                    className="btn"
                    type="button"
                    disabled={!canWithdraw}
                    onClick={() => void onWithdraw()}
                  >
                    {withdrawing ? "撤回中…" : "撤回任务"}
                  </button>
                  <span className="ep-muted">
                    {current.canSubmit
                      ? "撤回后任务转为 WITHDRAWN，不能覆盖已提交的裁决。"
                      : "当前状态不允许撤回（服务端状态机判定）。"}
                  </span>
                </div>
              </div>

              {withdrawError ? (
                <p className="ep-error" role="alert">
                  {withdrawError}
                </p>
              ) : null}

              {withdrawConflict ? (
                <div className="ep-error" role="alert">
                  {withdrawConflict.message}
                  {withdrawConflict.version ? `（最新版本 ${withdrawConflict.version}）` : ""}
                  ——撤回没有生效，请重新读取后再试。
                  <button className="btn" type="button" onClick={() => void refreshAll()}>
                    重新读取
                  </button>
                </div>
              ) : null}

              {withdrawn ? (
                <div className="ep-note">
                  <p>已撤回该审核任务。撤回记录已写入审计历史。</p>
                </div>
              ) : null}

              <p>
                <strong>审核历史</strong>
              </p>
              {history.loading && !historyData ? (
                <p className="ep-muted">正在加载审核历史…</p>
              ) : history.error ? (
                <p className="ep-error" role="alert">
                  历史加载失败：{history.error}
                  <button className="btn" type="button" onClick={() => void history.reload()}>
                    重试
                  </button>
                </p>
              ) : !historyData ? (
                <p className="ep-muted">暂无历史记录。</p>
              ) : (
                <>
                  <p className="ep-muted">
                    版本链（{historyData.history.length}）· 人工裁决（{historyData.humanDecisions.length}）·
                    审计（{historyData.audit.length}），全部来自后端审计数据。
                  </p>
                  <ul className="ep-bullets">
                    {historyData.history.map((entry) => (
                      <li key={entry.id}>
                        v{entry.previousVersion ?? "—"} → v{entry.newVersion} ·{" "}
                        {entry.previousVerdict ?? "—"} → {entry.newVerdict} · {entry.changedBy} ·{" "}
                        {fmtTime(entry.changedAt)}
                        {entry.changeReason ? ` · ${entry.changeReason}` : ""}
                      </li>
                    ))}
                    {historyData.audit.map((entry) => (
                      <li key={`audit-${entry.id}`}>
                        {fmtTime(entry.createdAt)} · {entry.action} · {entry.previousStatus ?? "—"} →{" "}
                        {entry.newStatus ?? "—"} · v{entry.version ?? "—"}
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </>
          )}
        </section>
      </div>
    </section>
  );
}
