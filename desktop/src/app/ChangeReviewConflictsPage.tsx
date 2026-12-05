import { useEffect, useRef, useState } from "react";

import { fmtTime, toast } from "../ui";
import {
  Button,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHead,
  Select,
  Textarea,
} from "./ui";
import { useNavigate } from "./router";
import { useChangeReviewSession, useConflictDetail } from "./hooks/useChangeReviews";
import { connectionLabel, useChangeReviewEventStream } from "./change-review-events";
import {
  arbitrateConflict,
  arbitrationLabel,
  conflictStatusLabel,
  decodeCompositeId,
  encodeCompositeId,
  resolutionLabel,
  resolutionStatusLabel,
  stageLabel,
  verdictLabel,
  type ConflictArbitrationAction,
} from "./change-reviews-api";
import { ChangeReviewWorkbenchNav } from "./ChangeReviewWorkbenchNav";
import {
  allowedConflictActions,
  isConflictResolved,
  validateArbitration,
} from "./conflict-actions";

/**
 * Conflict Resolution Workspace（CR-16）。
 *
 * 左：冲突分组；中：成员 Finding / 各自 Decision / Evidence；右：人工裁决与历史。
 *
 * 约束：
 * - 裁决结论只展示服务端状态，前端不计算谁更正确；
 * - 成员 Finding 属于其他会话时接口只返回 ID，界面如实显示「不可见」；
 * - 人工裁决走独立的 `/arbitrations` 端点（不是 Human Review 的提交接口），
 *   冲突组版本用乐观锁推进，409 时必须重新读取；
 * - 已终结（resolved）的冲突组必须先 REOPEN 才能再次裁决，规则由服务端判定。
 */

const ACTIONS: Array<{ value: ConflictArbitrationAction; label: string; hint: string }> = [
  { value: "KEEP_MEMBER", label: "保留该成员", hint: "指定一个成员 Finding 作为规范结论" },
  { value: "KEEP_ALL", label: "全部保留", hint: "成员各自成立，不合并" },
  { value: "REJECT_ALL", label: "全部驳回", hint: "该冲突不成立" },
  { value: "ESCALATE", label: "升级人工", hint: "交回人工队列，冲突保持未终结" },
  { value: "REOPEN", label: "重新打开", hint: "仅用于已终结的冲突组" },
];

function message(cause: unknown): string {
  if (!(cause instanceof Error)) return String(cause);
  try {
    const parsed = JSON.parse(cause.message) as { message?: unknown; detail?: unknown };
    if (typeof parsed.message === "string") return parsed.message;
    if (typeof parsed.detail === "string") return parsed.detail;
    if (parsed.detail && typeof parsed.detail === "object" && "message" in parsed.detail) {
      const nested = (parsed.detail as { message?: unknown }).message;
      if (typeof nested === "string") return nested;
    }
  } catch {
    // 普通文本错误，直接使用原文。
  }
  return cause.message;
}

function statusOf(error: unknown): number | undefined {
  return typeof error === "object" && error !== null && "status" in error
    ? Number((error as { status: unknown }).status)
    : undefined;
}

function conflictDetail(error: unknown): { message: string; version?: number } {
  const fallback = { message: "冲突组版本已变化" };
  if (typeof error !== "object" || error === null) return fallback;
  const raw = (error as { detail?: unknown; message?: unknown }).detail;
  if (raw && typeof raw === "object") {
    const detail = raw as { message?: string; latest?: { version?: number } };
    return { message: detail.message ?? fallback.message, version: detail.latest?.version };
  }
  const text = String((error as { message?: unknown }).message ?? "");
  try {
    const parsed = JSON.parse(text) as { message?: string; latest?: { version?: number } };
    return {
      message: parsed.message ?? (text || fallback.message),
      version: parsed.latest?.version,
    };
  } catch {
    return { message: text || fallback.message };
  }
}

export function ChangeReviewConflictsPage({ sessionId }: { sessionId: string | null }) {
  const navigate = useNavigate();
  // 路由允许两种形态：只有 Session，或 Session + 冲突组（从会话页「打开冲突」进入）。
  const parsed = decodeCompositeId(sessionId, 2);
  const activeSessionId = parsed?.[0] ?? sessionId;
  const initialConflictId = parsed?.[1] ?? null;
  const [selected, setSelected] = useState<string | null>(initialConflictId);
  const [action, setAction] = useState<ConflictArbitrationAction>("KEEP_MEMBER");
  const [canonicalFindingId, setCanonicalFindingId] = useState("");
  const [rationale, setRationale] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState("");
  const [conflict, setConflict] = useState<{ message: string; version?: number } | null>(null);
  const session = useChangeReviewSession(activeSessionId);
  const detail = useConflictDetail(activeSessionId, selected);
  const stream = useChangeReviewEventStream(activeSessionId);
  const refreshedFor = useRef<string | null>(null);

  useEffect(() => {
    setSubmitError("");
    setConflict(null);
    setRationale("");
    setCanonicalFindingId("");
    setAction("KEEP_MEMBER");
  }, [selected]);

  // 会话事件流进入终态后刷新一次：Reviewer 执行结束往往才出现新的冲突组，
  // 多次事件回调只刷新一次，避免历史回放造成请求风暴。
  useEffect(() => {
    if (!stream.terminal) {
      refreshedFor.current = null;
      return;
    }
    if (refreshedFor.current === activeSessionId) return;
    refreshedFor.current = activeSessionId;
    void session.reload();
    if (selected) void detail.reload();
  }, [stream.terminal, activeSessionId, selected, session.reload, detail.reload]);

  const active = detail.data;
  const resolved = active ? isConflictResolved(active.status) : false;

  // 状态变化后把动作收敛到服务端允许的集合，避免提交必然 422 的组合。
  useEffect(() => {
    if (!active) return;
    const allowed = allowedConflictActions(active.status);
    setAction((current) => (allowed.includes(current) ? current : allowed[0]));
    setCanonicalFindingId((current) =>
      active.members.some((member) => member.findingId === current) ? current : "",
    );
  }, [selected, active?.id, active?.status]);

  if (!activeSessionId) {
    return (
      <section className="view active" data-panel="change-review-conflicts">
        <PageHead
          title="冲突裁决"
          description="请从变更审查列表进入。"
        />
        <EmptyState
          title="缺少 Session ID"
          description="请从变更审查列表选择一次会话，再进入冲突工作台。"
          action={<Button onClick={() => navigate("change-reviews")}>返回列表</Button>}
        />
      </section>
    );
  }

  async function onArbitrate() {
    if (!activeSessionId || !selected || !detail.data) return;
    const validation = validateArbitration({
      status: detail.data.status,
      action,
      rationale,
      canonicalFindingId,
      memberFindingIds: detail.data.members.map((member) => member.findingId),
    });
    if (validation) {
      setSubmitError(validation);
      return;
    }
    setSubmitting(true);
    setSubmitError("");
    setConflict(null);
    try {
      await arbitrateConflict(activeSessionId, selected, {
        action,
        rationale: rationale.trim(),
        expectedVersion: detail.data.version,
        canonicalFindingId: action === "KEEP_MEMBER" ? canonicalFindingId : null,
      });
      setRationale("");
      await Promise.all([detail.reload(), session.reload()]);
      toast("已提交冲突裁决", "ok");
    } catch (error) {
      if (statusOf(error) === 409) {
        setConflict(conflictDetail(error));
      } else {
        setSubmitError(message(error));
        // 422 表示状态机已变化：重新读取最新状态，避免继续用旧 version 提交。
        if (statusOf(error) === 422) void detail.reload();
      }
    } finally {
      setSubmitting(false);
    }
  }

  const groups = session.data?.conflicts ?? [];
  const availableActions = ACTIONS.filter((item) =>
    active ? allowedConflictActions(active.status).includes(item.value) : true,
  );

  return (
    <section className="view active" data-panel="change-review-conflicts">
      <PageHead
        title="冲突工作台"
        description={`Session ${activeSessionId}`}
        actions={<>
          <span className="chip" role="status" aria-live="polite">
            {connectionLabel(stream.connection)}
          </span>
          <Button
            onClick={() => void session.reload()}
            disabled={session.loading}
          >
            {session.loading ? "加载中…" : "刷新"}
          </Button>
        </>}
      />

      <ChangeReviewWorkbenchNav
        sessionId={activeSessionId}
        active="conflicts"
        status={session.data?.session.status}
      />

      {session.error && (
        <ErrorState message={session.error} retry={() => void session.reload()} />
      )}

      {session.loading && !session.data ? (
        <LoadingState label="正在加载冲突分组" rows={3} />
      ) : groups.length === 0 ? (
        <EmptyState title="该会话没有冲突组" description="多个 Reviewer 结论一致时不会产生冲突分组。" />
      ) : (
        <div className="ep-grid-2">
          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>冲突分组（{groups.length}）</h2>
            </div>
            <div>
              {groups.map((group) => (
                <button
                  key={group.id}
                  className={selected === group.id ? "cr-row is-active" : "cr-row"}
                  type="button"
                  data-conflict-id={group.id}
                  aria-pressed={selected === group.id}
                  onClick={() => setSelected(group.id)}
                >
                  <span className="cr-row-main">
                    <span className="task-name">{group.conflictType}</span>
                    <span className="task-sub">
                      {group.members.length} 个成员 · v{group.version} · {group.id.slice(0, 8)} ·{" "}
                      {fmtTime(group.createdAt)}
                    </span>
                  </span>
                  <span className="chip">{conflictStatusLabel(group.status)}</span>
                  <span className="time">{resolutionLabel(group.resolution ?? "")}</span>
                </button>
              ))}
            </div>
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>冲突详情</h2>
            </div>
            {!selected ? (
              <EmptyState
                title="尚未选择冲突组"
                description="从左侧选择一个冲突组，查看成员、证据与裁决历史。"
              />
            ) : detail.loading && !active ? (
              <LoadingState label="正在加载冲突详情" rows={3} />
            ) : detail.error ? (
              <ErrorState message={detail.error} retry={() => void detail.reload()} />
            ) : !active ? (
              <EmptyState
                title="未找到该冲突组"
                description="可能已被删除，或属于其他会话；请刷新冲突分组后重试。"
              />
            ) : (
              <>
                <ul className="ep-bullets">
                  <li>
                    类型 {active.conflictType} · 状态 {conflictStatusLabel(active.status)} · 成员{" "}
                    {active.memberCount} · 版本 v{active.version}
                  </li>
                  <li>当前裁决 {resolutionLabel(active.resolution)}</li>
                  <li>
                    规范 Finding：{active.canonicalFindingId?.slice(0, 8) ?? "未归一"} · 创建于{" "}
                    {fmtTime(active.createdAt)}
                  </li>
                </ul>
                {active.resolutionReason ? (
                  <p className="ep-muted">依据：{active.resolutionReason}</p>
                ) : (
                  <p className="ep-muted">该冲突组没有裁决依据文本。</p>
                )}

                <p>
                  <strong>成员对比（{active.members.length}）</strong>
                </p>
                {active.members.map((member) => (
                  <div key={`${member.role}-${member.findingId}`} className="ep-note">
                    <p>
                      <strong>{member.role}</strong> · Finding {member.findingId.slice(0, 8)} ·{" "}
                      {member.finding?.severity ?? "不可见"}
                    </p>
                    {member.finding ? (
                      <ul className="ep-bullets">
                        <li>{member.finding.title}</li>
                        <li>
                          {member.finding.filePath ?? "未定位文件"}
                          {member.finding.startLine != null ? `:${member.finding.startLine}` : ""} ·{" "}
                          {member.finding.verificationStatus}
                        </li>
                        {member.finding.quote ? <li>原文：{member.finding.quote}</li> : null}
                      </ul>
                    ) : (
                      <p className="ep-muted">
                        该成员 Finding 不属于当前会话，接口不返回其内容。
                      </p>
                    )}
                    {member.decisions.length > 0 ? (
                      <ul className="ep-bullets">
                        {member.decisions.map((decision) => (
                          <li key={decision.id}>
                            #{decision.sequence} · {verdictLabel(decision.verdict)} ·{" "}
                            {decision.severity} · {stageLabel(decision.stage)}
                            <Button
                              size="sm"
                              onClick={() =>
                                navigate(
                                  "change-review-decision",
                                  encodeCompositeId(activeSessionId, decision.id),
                                )
                              }
                            >
                              打开决策
                            </Button>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="ep-muted">该 Finding 没有关联决策。</p>
                    )}
                    <p className="ep-muted">证据 {member.evidence.length} 条</p>
                    {member.evidence.length === 0 ? (
                      <p className="ep-muted">无证据记录。</p>
                    ) : (
                      <ul className="ep-bullets">
                        {member.evidence.map((item) => (
                          <li key={item.id}>
                            {item.type} · {item.validationStatus} · {item.filePath ?? "未定位"}
                            {item.startLine != null ? `:${item.startLine}` : ""}
                            {item.quote ? ` · ${item.quote}` : ""}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                ))}

                <p>
                  <strong>确定性裁决历史（{active.resolutionHistory.length}）</strong>
                </p>
                {active.resolutionHistory.length === 0 ? (
                  <p className="ep-muted">尚无 Resolver 裁决记录。</p>
                ) : (
                  active.resolutionHistory.map((resolution) => (
                    <div key={resolution.id} className="ep-note">
                      <p>
                        <strong>{resolutionLabel(resolution.resolution)}</strong> ·{" "}
                        {resolutionStatusLabel(resolution.status)} · Resolver{" "}
                        {resolution.resolverVersion || "—"} · {fmtTime(resolution.createdAt)}
                      </p>
                      {resolution.rationale ? <p>依据：{resolution.rationale}</p> : null}
                      <ul className="ep-bullets">
                        {resolution.members.map((member) => (
                          <li key={`${resolution.id}-${member.findingId}`}>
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

                <p>
                  <strong>人工裁决（{active.arbitrations.length}）</strong>
                </p>
                {active.arbitrations.length === 0 ? (
                  <p className="ep-muted">尚无人工裁决记录。</p>
                ) : (
                  <ul className="ep-bullets">
                    {active.arbitrations.map((item) => (
                      <li key={item.id}>
                        {arbitrationLabel(item.action)} · {conflictStatusLabel(item.status)} · v
                        {item.previousVersion} → v{item.newVersion} · {item.actorUserId} ·{" "}
                        {fmtTime(item.createdAt)}
                        {item.rationale ? ` · ${item.rationale}` : ""}
                      </li>
                    ))}
                  </ul>
                )}

                <div className="ep-form">
                  <Select
                    label="裁决动作"
                    value={action}
                    options={availableActions.map((item) => ({
                      value: item.value,
                      label: `${item.label}（${item.hint}）`,
                    }))}
                    onChange={(event) =>
                      setAction(event.target.value as ConflictArbitrationAction)
                    }
                  />
                  {action === "KEEP_MEMBER" ? (
                    <Select
                      label="规范 Finding"
                      value={canonicalFindingId}
                      placeholder="选择一个成员 Finding"
                      options={active.members.map((member) => ({
                        value: member.findingId,
                        label: `${member.role} · ${member.findingId.slice(0, 8)} · ${
                          member.finding?.title ?? "不可见"
                        }`,
                      }))}
                      onChange={(event) => setCanonicalFindingId(event.target.value)}
                    />
                  ) : null}
                  <Textarea
                    label="裁决理由（必填，≤2000 字）"
                    value={rationale}
                    rows={3}
                    maxLength={2000}
                    placeholder="说明你依据哪些证据做出该裁决"
                    onChange={(event) => setRationale(event.target.value)}
                  />
                  <div className="ep-form-actions">
                    <Button
                      variant="primary"
                      disabled={submitting}
                      onClick={() => void onArbitrate()}
                    >
                      {submitting ? "提交中…" : "提交裁决"}
                    </Button>
                    <span className="ep-muted">
                      {resolved
                        ? "该冲突组已终结：只能提交 REOPEN，重新打开后才能再次裁决。"
                        : `提交会推进冲突组版本（当前 v${active.version}）。`}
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
                    <Button onClick={() => void detail.reload()}>重新读取</Button>
                  </div>
                ) : null}

                <p className="ep-muted">
                  裁决权限、状态迁移与并发保护全部由服务端判定；前端不计算谁更正确，
                  也不伪造裁决成功。
                </p>
              </>
            )}
          </section>
        </div>
      )}
    </section>
  );
}
