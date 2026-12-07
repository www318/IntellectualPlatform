import { useEffect, useMemo, useState } from "react";

import { fmtTime } from "../ui";
import { Button, EmptyState, ErrorState, Input, LoadingState, Textarea } from "./ui";
import {
  useDeliveryApplies,
  useDeliveryAudit,
  useDeliveryAuthorizations,
  useDeliveryCommits,
  useDeliveryGate,
} from "./hooks/useChangeReviews";
import {
  authorizeDelivery,
  buildDeliveryApplyPlan,
  deliveryBlockerLabel,
  deliveryStageLabel,
  executeDeliveryApply,
  executeDeliveryCleanup,
  executeDeliveryCommit,
  executeDeliveryMerge,
  executeDeliveryRecovery,
  runDeliveryCi,
  type DeliveryApplyPlan,
  type DeliveryApplyResponse,
  type DeliveryAuditStep,
  type DeliveryAuthorizationAction,
} from "./change-reviews-api";
import { ChangeReviewContextBar } from "./ChangeReviewContextBar";
import { ChangeReviewWorkbenchNav } from "./ChangeReviewWorkbenchNav";

type UnknownRecord = Record<string, unknown>;

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function text(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return "";
}

function numberValue(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function summaryCount(record: UnknownRecord | null | undefined, key: string): number {
  if (!record) return 0;
  return numberValue(record[key]);
}

function deliveryTone(status: string): "ok" | "warn" | "bad" | "" {
  switch (status.toLowerCase()) {
    case "verified":
    case "applied":
    case "committed":
    case "merged":
    case "approve":
    case "approved":
    case "resolved":
      return "ok";
    case "failed":
    case "error":
    case "rejected":
    case "reject":
      return "bad";
    case "partial":
    case "pending":
    case "queued":
    case "running":
    case "waive":
    case "waived":
      return "warn";
    default:
      return "";
  }
}

function DeliveryChip({ status, label }: { status: string; label?: string }) {
  const tone = deliveryTone(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label ?? status ?? "—"}</span>;
}

const AUTHORIZATION_LABELS: Record<string, string> = {
  APPROVE: "放行",
  WAIVE: "豁免",
  REJECT: "拒绝",
};

function authorizationLabel(action: string): string {
  return AUTHORIZATION_LABELS[action] ?? action;
}

function short(value: string, size = 10): string {
  return value ? value.slice(0, size) : "—";
}

function stepDetail(step: DeliveryAuditStep): string {
  const record = step.record ?? {};
  switch (step.stage) {
    case "authorization":
      return `${authorizationLabel(text(record.action))} · 指纹 ${short(text(record.gateFingerprint), 12)}`;
    case "apply":
      return `${text(record.status)} · ${numberValue(record.appliedCount)}/${numberValue(
        record.fileCount,
      )} 文件 · ${short(text(record.planHash), 12)}`;
    case "commit":
      return `${short(text(record.commitHash), 12)} · ${text(record.branch)} · ${numberValue(
        record.fileCount,
      )} 文件`;
    case "ci":
      return `${text(record.result)} · ${Array.isArray(record.checks) ? record.checks.length : 0} 项校验`;
    case "merge":
      return `${short(text(record.mergedCommit), 12)} → ${text(record.targetBranch)} · HEAD ${short(
        text(record.headAfter),
        12,
      )}`;
    case "recovery":
      return `${text(record.kind)} · ${text(record.status)}`;
    case "cleanup":
      return `${text(record.status)} · ${text(record.branch)}`;
    default:
      return "";
  }
}

/**
 * 受控交付控制台（UX-27）。
 *
 * 所有状态都由服务端 gate / authorization / apply / commit / ci / merge /
 * audit 记录决定：前端不缓存“已放行”，不推断指纹是否有效，也不把本地内容
 * 校验描述成 GitHub Actions。缺少设备、Worktree 或授权时按钮保持禁用并
 * 说明原因。
 */
export function ChangeReviewDeliveryPage({ sessionId }: { sessionId: string | null }) {
  const gate = useDeliveryGate(sessionId);
  const authorizations = useDeliveryAuthorizations(sessionId);
  const applies = useDeliveryApplies(sessionId);
  const commits = useDeliveryCommits(sessionId);
  const audit = useDeliveryAudit(sessionId);

  const [busy, setBusy] = useState("");
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");
  const [authAction, setAuthAction] = useState<DeliveryAuthorizationAction>("APPROVE");
  const [reason, setReason] = useState("");
  const [waived, setWaived] = useState<string[]>([]);
  const [worktreeId, setWorktreeId] = useState("");
  const [plan, setPlan] = useState<DeliveryApplyPlan | null>(null);
  const [applyResult, setApplyResult] = useState<DeliveryApplyResponse | null>(null);
  const [commitApplyId, setCommitApplyId] = useState("");
  const [commitMessage, setCommitMessage] = useState("chore(change-review): apply reviewed changes");
  const [ciCommitId, setCiCommitId] = useState("");
  const [mergeCommitId, setMergeCommitId] = useState("");
  const [mergeTarget, setMergeTarget] = useState("");
  const [mergeMessage, setMergeMessage] = useState("");
  const [restoreApplyId, setRestoreApplyId] = useState("");
  const [restorePath, setRestorePath] = useState("");

  const auditWorktreeId = useMemo(() => {
    const worktree = audit.data?.worktree as UnknownRecord | null | undefined;
    return worktree ? text(worktree.id) : "";
  }, [audit.data]);

  const commitItems = commits.data?.items ?? [];
  const applyItems = applies.data?.items ?? [];

  useEffect(() => {
    const candidate =
      worktreeId ||
      auditWorktreeId ||
      (applyItems[0] ? text((applyItems[0] as unknown as UnknownRecord).worktreeId) : "");
    if (candidate && candidate !== worktreeId) setWorktreeId(candidate);
  }, [auditWorktreeId, applyItems, worktreeId]);

  useEffect(() => {
    const latestCommit = commitItems.find((item) => text(item.status) === "committed");
    const commitId = latestCommit ? text(latestCommit.id) : "";
    if (commitId) {
      setCiCommitId((prev) => prev || commitId);
      setMergeCommitId((prev) => prev || commitId);
    }
    const latestApply = applyItems.find((item) => text(item.status) === "applied");
    if (latestApply) {
      const applyId = text(latestApply.id);
      setCommitApplyId((prev) => prev || applyId);
      setRestoreApplyId((prev) => prev || applyId);
    }
  }, [commitItems, applyItems]);

  const gateData = gate.data;
  const allowedActions = gateData?.allowedActions ?? [];

  useEffect(() => {
    if (allowedActions.length === 0) return;
    if (!allowedActions.includes(authAction)) {
      setAuthAction(allowedActions[0] as DeliveryAuthorizationAction);
    }
  }, [allowedActions, authAction]);

  const currentAuthorization = gateData?.authorization ?? null;
  const staleAuthorization =
    currentAuthorization != null &&
    gateData != null &&
    currentAuthorization.gateFingerprint !== gateData.fingerprint;
  const deliveryGranted = Boolean(
    gateData?.deliveryGranted && currentAuthorization && !staleAuthorization,
  );
  const canApply = Boolean(deliveryGranted && plan?.ready && currentAuthorization);

  async function reloadAll() {
    await Promise.all([
      gate.reload(),
      authorizations.reload(),
      applies.reload(),
      commits.reload(),
      audit.reload(),
    ]);
  }

  async function run(label: string, action: () => Promise<string>) {
    setBusy(label);
    setActionError("");
    setNotice("");
    try {
      const next = await action();
      setNotice(next);
      await reloadAll();
    } catch (cause) {
      setActionError(message(cause));
    } finally {
      setBusy("");
    }
  }

  if (!sessionId) {
    return (
      <section className="view active" data-panel="change-review-delivery">
        <EmptyState title="缺少 Session ID" description="请从变更审查会话进入交付控制台。" />
      </section>
    );
  }

  const waivableBlockers = (gateData?.blockers ?? []).filter((blocker) => blocker.waivable);

  return (
    <section className="view active" data-panel="change-review-delivery">
      <ChangeReviewContextBar
        title="交付控制台"
        reference={sessionId}
        subtitle={
          <>
            <span>门禁 {gateData?.ready ? "无阻断项" : gateData ? "存在阻断项" : "—"}</span>
            <span className="cr-sep">·</span>
            <span>授权 {deliveryGranted ? "有效" : "未放行"}</span>
            <span className="cr-sep">·</span>
            <span>Worktree {worktreeId || "—"}</span>
          </>
        }
        stats={
          gateData
            ? [
                { label: "文件", value: summaryCount(gateData.summary, "files") },
                { label: "决策", value: summaryCount(gateData.summary, "decisions") },
                {
                  label: "已验证",
                  value: summaryCount(gateData.summary, "validated"),
                  hint: "VALIDATED",
                },
                {
                  label: "阻塞项",
                  value: gateData.blockers.length,
                  tone: gateData.blockers.length > 0 ? "warn" : "ok",
                },
              ]
            : undefined
        }
        actions={
          <Button size="sm" onClick={() => void reloadAll()} disabled={busy !== ""}>
            刷新
          </Button>
        }
      />

      <ChangeReviewWorkbenchNav sessionId={sessionId} active="delivery" />

      {actionError ? (
        <div className="ep-error" role="alert">
          {actionError}
        </div>
      ) : null}
      {notice ? (
        <div className="note ok" role="status">
          {notice}
        </div>
      ) : null}

      {gate.error ? (
        <ErrorState message={`交付门禁加载失败：${gate.error}`} retry={() => void gate.reload()} />
      ) : gate.loading && !gateData ? (
        <LoadingState label="正在加载交付门禁" rows={3} />
      ) : !gateData ? (
        <EmptyState title="没有门禁数据" description="服务端没有返回该会话的交付门禁。" />
      ) : (
        <div className="cr-delivery-grid">
          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>交付门禁</h2>
              <DeliveryChip status={gateData.ready ? "verified" : "pending"} label={gateData.ready ? "无阻断项" : "存在阻断项"} />
            </div>
            <dl className="cr-kv">
              <dt>当前指纹</dt>
              <dd>
                <code>{gateData.fingerprint}</code>
              </dd>
              <dt>评估时间</dt>
              <dd>{fmtTime(gateData.evaluatedAt)}</dd>
              <dt>Decision Run</dt>
              <dd>{gateData.decisionRunId ?? "—"}</dd>
              <dt>未完成审核</dt>
              <dd>{gateData.openAssignmentCount}</dd>
              <dt>可授权</dt>
              <dd>{gateData.canAuthorize ? "是" : "否（需要租户管理员或会话创建者）"}</dd>
            </dl>
            {gateData.blockers.length === 0 ? (
              <p className="cr-insp-note ok">当前没有阻断项。</p>
            ) : (
              <div className="cr-blocker-list">
                {gateData.blockers.map((blocker) => (
                  <div key={blocker.code} className={`cr-blocker${blocker.waivable ? " is-waivable" : ""}`}>
                    <div className="cr-blocker-head">
                      <strong>{deliveryBlockerLabel(blocker.code)}</strong>
                      <code>{blocker.code}</code>
                      <span className="chip">{blocker.count}</span>
                      <span className={`chip${blocker.waivable ? " warn" : " bad"}`}>
                        {blocker.waivable ? "可豁免" : "不可豁免"}
                      </span>
                    </div>
                    <p>{blocker.detail || "服务端未提供说明。"}</p>
                    {blocker.items.length > 0 ? (
                      <div className="cr-blocker-items">
                        {blocker.items.map((item) => (
                          <code key={item}>{item}</code>
                        ))}
                      </div>
                    ) : null}
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>人工授权</h2>
              {currentAuthorization ? (
                <DeliveryChip
                  status={currentAuthorization.action}
                  label={authorizationLabel(currentAuthorization.action)}
                />
              ) : null}
            </div>
            {currentAuthorization ? (
              <>
                <dl className="cr-kv">
                  <dt>授权记录</dt>
                  <dd>
                    <code>{currentAuthorization.id}</code>
                  </dd>
                  <dt>动作</dt>
                  <dd>{authorizationLabel(currentAuthorization.action)}</dd>
                  <dt>绑定指纹</dt>
                  <dd>
                    <code>{currentAuthorization.gateFingerprint}</code>
                  </dd>
                  <dt>操作人</dt>
                  <dd>{currentAuthorization.actorUserId}</dd>
                  <dt>时间</dt>
                  <dd>{fmtTime(currentAuthorization.createdAt)}</dd>
                  <dt>理由</dt>
                  <dd>{currentAuthorization.reason || "—"}</dd>
                </dl>
                {staleAuthorization ? (
                  <p className="cr-insp-note bad">
                    授权已失效：审查状态变化导致门禁指纹从{" "}
                    <code>{short(currentAuthorization.gateFingerprint, 12)}</code> 变为{" "}
                    <code>{short(gateData.fingerprint, 12)}</code>。必须按当前指纹重新授权。
                  </p>
                ) : (
                  <p className="cr-insp-note ok">授权绑定当前门禁指纹，可用于 Apply。</p>
                )}
              </>
            ) : (
              <p className="cr-insp-note">尚无授权记录。放行需要门禁无阻断项；豁免需要逐项列出可豁免阻断项。</p>
            )}

            <div className="cr-form-grid">
              <label className="cr-field">
                <span>动作</span>
                <select
                  className="ui-select"
                  value={authAction}
                  onChange={(event) => setAuthAction(event.target.value as DeliveryAuthorizationAction)}
                  disabled={!gateData.canAuthorize || busy !== ""}
                >
                  {allowedActions.length === 0 ? (
                    <option value="">当前用户不可授权</option>
                  ) : (
                    allowedActions.map((action) => (
                      <option key={action} value={action}>
                        {authorizationLabel(action)}（{action}）
                      </option>
                    ))
                  )}
                </select>
              </label>
              <Textarea
                label="理由"
                value={reason}
                onChange={(event) => setReason(event.target.value)}
                placeholder="记录本次人工放行 / 豁免 / 拒绝的依据"
                rows={2}
                disabled={!gateData.canAuthorize || busy !== ""}
              />
            </div>
            {authAction === "WAIVE" ? (
              <div className="cr-waive-list">
                <span className="cr-field-label">可豁免阻断项</span>
                {waivableBlockers.length === 0 ? (
                  <p className="cr-empty-note">当前没有可豁免的阻断项。</p>
                ) : (
                  waivableBlockers.map((blocker) => (
                    <label key={blocker.code} className="cr-check">
                      <input
                        type="checkbox"
                        checked={waived.includes(blocker.code)}
                        onChange={(event) =>
                          setWaived((prev) =>
                            event.target.checked
                              ? [...prev, blocker.code]
                              : prev.filter((code) => code !== blocker.code),
                          )
                        }
                      />
                      <span>
                        {deliveryBlockerLabel(blocker.code)} <code>{blocker.code}</code>
                      </span>
                    </label>
                  ))
                )}
              </div>
            ) : null}
            <div className="cr-actions">
              <Button
                variant="primary"
                disabled={!gateData.canAuthorize || reason.trim() === "" || busy !== ""}
                onClick={() =>
                  void run("authorize", async () => {
                    const result = await authorizeDelivery(sessionId, {
                      action: authAction,
                      reason: reason.trim(),
                      expectedFingerprint: gateData.fingerprint,
                      waivedBlockers: authAction === "WAIVE" ? waived : [],
                    });
                    setReason("");
                    setWaived([]);
                    return result.reused
                      ? "已复用同一授权请求，没有产生第二条记录。"
                      : `已记录授权：${authorizationLabel(result.authorization.action)}。`;
                  })
                }
              >
                {busy === "authorize" ? "提交中…" : "提交授权"}
              </Button>
              <span className="cr-muted">
                提交时会校验当前指纹；状态变化后旧授权自动失效。
              </span>
            </div>

            <div className="cr-history">
              <h3>授权历史（{(authorizations.data?.items ?? []).length}）</h3>
              {(authorizations.data?.items ?? []).length === 0 ? (
                <p className="cr-empty-note">还没有授权记录。</p>
              ) : (
                (authorizations.data?.items ?? []).map((item) => (
                  <div key={item.id} className="cr-history-row">
                    <DeliveryChip status={item.action} label={authorizationLabel(item.action)} />
                    <span>
                      {short(item.gateFingerprint, 12)} · {item.actorUserId} ·{" "}
                      {fmtTime(item.createdAt)}
                    </span>
                    <span className="cr-muted">{item.reason || "—"}</span>
                  </div>
                ))
              )}
            </div>
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>Apply 计划与执行</h2>
              {plan ? <DeliveryChip status={plan.ready ? "verified" : "pending"} label={plan.ready ? "计划可执行" : "计划有阻断"} /> : null}
            </div>
            <div className="cr-form-row">
              <Input
                label="Worktree ID"
                value={worktreeId}
                onChange={(event) => setWorktreeId(event.target.value)}
                placeholder="来自 Team Run / Worktree 绑定"
                disabled={busy !== ""}
              />
              <Button
                disabled={worktreeId.trim() === "" || busy !== ""}
                onClick={() =>
                  void run("plan", async () => {
                    const next = await buildDeliveryApplyPlan(sessionId, worktreeId.trim());
                    setPlan(next);
                    return `已生成只读计划 ${short(next.planHash, 12)}（未写入任何文件）。`;
                  })
                }
              >
                {busy === "plan" ? "生成中…" : "生成 Apply 计划"}
              </Button>
            </div>
            {plan ? (
              <>
                <dl className="cr-kv">
                  <dt>Plan Hash</dt>
                  <dd>
                    <code>{plan.planHash}</code>
                  </dd>
                  <dt>Worktree 状态</dt>
                  <dd>{plan.worktreeStatus || "—"}</dd>
                  <dt>设备</dt>
                  <dd>{plan.deviceId || "—"}</dd>
                  <dt>评估时间</dt>
                  <dd>{fmtTime(plan.evaluatedAt)}</dd>
                </dl>
                {plan.errors.length > 0 ? (
                  <ul className="ep-bullets">
                    {plan.errors.map((item, index) => (
                      <li key={index}>
                        {text(item.code) || "错误"} · {text(item.message) || text(item.detail) || "—"}
                      </li>
                    ))}
                  </ul>
                ) : null}
                <div className="cr-table-wrap">
                  <table className="cr-table">
                    <thead>
                      <tr>
                        <th>文件</th>
                        <th>状态</th>
                        <th>变更</th>
                        <th>Hunk</th>
                      </tr>
                    </thead>
                    <tbody>
                      {plan.files.map((file) => (
                        <tr key={file.path}>
                          <td>
                            <code>{file.path}</code>
                          </td>
                          <td>
                            {file.state}
                            {file.conflictCode ? ` · ${file.conflictCode}` : ""}
                          </td>
                          <td>
                            {file.changeKind} · +{file.additions} / -{file.deletions}
                          </td>
                          <td>{file.hunks}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="cr-actions">
                  <Button
                    variant="primary"
                    disabled={!canApply || !currentAuthorization || busy !== ""}
                    onClick={() =>
                      void run("apply", async () => {
                        if (!currentAuthorization) throw new Error("缺少有效授权");
                        const result = await executeDeliveryApply(sessionId, {
                          authorizationId: currentAuthorization.id,
                          worktreeId: plan.worktreeId,
                          planHash: plan.planHash,
                        });
                        setApplyResult(result);
                        return `Apply ${result.apply.status}：写入 ${result.apply.appliedCount}，已存在 ${result.apply.alreadyAppliedCount}，失败 ${result.apply.failedCount}。未执行 Commit / CI。`;
                      })
                    }
                  >
                    {busy === "apply" ? "执行中…" : "执行受控 Apply"}
                  </Button>
                  <span className="cr-muted">
                    {canApply
                      ? "将按计划逐文件写入设备；不会自动 commit 或 push。"
                      : "需要有效授权与可执行计划；计划变化后必须重新生成。"}
                  </span>
                </div>
                {applyResult ? (
                  <div className="cr-file-results">
                    {applyResult.files.map((file) => (
                      <div key={file.path} className="cr-file-result">
                        <DeliveryChip
                          status={file.status === "applied" ? "verified" : file.status}
                          label={file.status}
                        />
                        <code>{file.path}</code>
                        <span className={file.error ? "cr-error-text" : "cr-muted"}>
                          {file.error || file.changeKind}
                        </span>
                      </div>
                    ))}
                  </div>
                ) : null}
              </>
            ) : (
              <p className="cr-empty-note">生成计划后才会展示逐文件匹配结果；生成计划不会写入文件。</p>
            )}

            <div className="cr-history">
              <h3>Apply 历史（{applyItems.length}）</h3>
              {applyItems.length === 0 ? (
                <p className="cr-empty-note">还没有 Apply 记录。</p>
              ) : (
                applyItems.map((item) => (
                  <div key={item.id} className="cr-history-row">
                    <DeliveryChip status={item.status} />
                    <span>
                      {short(item.id, 12)} · {item.appliedCount}/{item.fileCount} 文件 ·{" "}
                      {fmtTime(item.createdAt)}
                    </span>
                    <span className={item.error ? "cr-error-text" : "cr-muted"}>
                      {item.error || short(item.planHash, 12)}
                    </span>
                  </div>
                ))
              )}
            </div>
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>Commit / 本地校验 / Merge</h2>
              <span className="chip">本地内容校验 · 非 GitHub Actions</span>
            </div>
            <div className="cr-form-grid">
              <Input
                label="Apply ID"
                value={commitApplyId}
                onChange={(event) => setCommitApplyId(event.target.value)}
                hint="只能引用状态为 applied 的记录"
                disabled={busy !== ""}
              />
              <Input
                label="Commit message"
                value={commitMessage}
                onChange={(event) => setCommitMessage(event.target.value)}
                disabled={busy !== ""}
              />
            </div>
            <div className="cr-actions">
              <Button
                disabled={commitApplyId.trim() === "" || commitMessage.trim() === "" || busy !== ""}
                onClick={() =>
                  void run("commit", async () => {
                    const result = await executeDeliveryCommit(sessionId, {
                      applyId: commitApplyId.trim(),
                      message: commitMessage.trim(),
                    });
                    setCiCommitId(result.commit.id);
                    setMergeCommitId(result.commit.id);
                    return `已提交 ${short(result.commit.commitHash, 12)} 到 ${result.commit.branch}（未 push 远端）。`;
                  })
                }
              >
                {busy === "commit" ? "提交中…" : "执行 Commit"}
              </Button>
            </div>

            <div className="cr-form-row">
              <Input
                label="Commit ID（本地校验）"
                value={ciCommitId}
                onChange={(event) => setCiCommitId(event.target.value)}
                disabled={busy !== ""}
              />
              <Button
                disabled={ciCommitId.trim() === "" || busy !== ""}
                onClick={() =>
                  void run("ci", async () => {
                    const result = await runDeliveryCi(sessionId, ciCommitId.trim());
                    return `本地校验结果：${result.ci.result}（${result.ci.checks.length} 项 SHA-256 对比）。`;
                  })
                }
              >
                {busy === "ci" ? "校验中…" : "运行本地校验"}
              </Button>
            </div>

            <div className="cr-form-grid">
              <Input
                label="Merge Commit ID"
                value={mergeCommitId}
                onChange={(event) => setMergeCommitId(event.target.value)}
                disabled={busy !== ""}
              />
              <Input
                label="目标分支"
                value={mergeTarget}
                onChange={(event) => setMergeTarget(event.target.value)}
                placeholder="例如 main"
                disabled={busy !== ""}
              />
              <Input
                label="Merge message"
                value={mergeMessage}
                onChange={(event) => setMergeMessage(event.target.value)}
                disabled={busy !== ""}
                fieldClassName="cr-span-2"
              />
            </div>
            <div className="cr-actions">
              <Button
                disabled={
                  mergeCommitId.trim() === "" ||
                  mergeTarget.trim() === "" ||
                  mergeMessage.trim() === "" ||
                  busy !== ""
                }
                onClick={() =>
                  void run("merge", async () => {
                    const result = await executeDeliveryMerge(sessionId, {
                      commitId: mergeCommitId.trim(),
                      targetBranch: mergeTarget.trim(),
                      message: mergeMessage.trim(),
                    });
                    return `Merge ${result.merge.status}：${short(result.merge.mergedCommit, 12)} → ${result.merge.targetBranch}（未 push 远端）。`;
                  })
                }
              >
                {busy === "merge" ? "合并中…" : "执行 Merge"}
              </Button>
              <span className="cr-muted">Merge 只能引用本地校验 verified 的 Commit。</span>
            </div>

            <div className="cr-history">
              <h3>Commit / CI / Merge 历史（{commitItems.length}）</h3>
              {commitItems.length === 0 ? (
                <p className="cr-empty-note">还没有 Commit 记录。</p>
              ) : (
                commitItems.map((item) => {
                  const ci = item.ci as UnknownRecord | null | undefined;
                  const merges = Array.isArray(item.merges) ? (item.merges as UnknownRecord[]) : [];
                  return (
                    <div key={text(item.id)} className="cr-commit-row">
                      <div className="cr-commit-head">
                        <DeliveryChip status={text(item.status)} />
                        <code>{short(text(item.commitHash), 12)}</code>
                        <span>{text(item.branch)}</span>
                        <span className="cr-muted">{text(item.message)}</span>
                      </div>
                      <div className="cr-commit-meta">
                        <span>parent {short(text(item.parentHead), 12)}</span>
                        <span>{numberValue(item.fileCount)} 文件</span>
                        {ci ? (
                          <span>
                            校验 <DeliveryChip status={text(ci.result)} />{" "}
                            {Array.isArray(ci.checks) ? ci.checks.length : 0} 项
                          </span>
                        ) : (
                          <span className="cr-muted">未校验</span>
                        )}
                        {merges.length > 0 ? (
                          <span>
                            Merge {short(text(merges[0].mergedCommit), 12)} → {text(merges[0].targetBranch)}
                          </span>
                        ) : null}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </section>

          <section className="panel ep-panel cr-span-2">
            <div className="panel-head">
              <h2>交付审计</h2>
              {audit.data ? (
                <DeliveryChip
                  status={audit.data.consistent ? "verified" : "failed"}
                  label={audit.data.consistent ? "记录一致" : "存在断链"}
                />
              ) : null}
            </div>
            {audit.error ? (
              <ErrorState message={`审计加载失败：${audit.error}`} retry={() => void audit.reload()} />
            ) : audit.loading && !audit.data ? (
              <LoadingState label="正在加载交付审计" rows={3} />
            ) : !audit.data ? (
              <p className="cr-empty-note">没有审计数据。</p>
            ) : (
              <>
                <dl className="cr-kv cr-kv-inline">
                  <dt>Apply</dt>
                  <dd>{audit.data.counts.applies ?? 0}</dd>
                  <dt>Commit</dt>
                  <dd>{audit.data.counts.commits ?? 0}</dd>
                  <dt>Merge</dt>
                  <dd>{audit.data.counts.merges ?? 0}</dd>
                  <dt>恢复</dt>
                  <dd>{audit.data.counts.recoveries ?? 0}</dd>
                  <dt>清理</dt>
                  <dd>{audit.data.counts.cleanups ?? 0}</dd>
                  <dt>Worktree</dt>
                  <dd>
                    {audit.data.worktree
                      ? `${text(audit.data.worktree.id)} · ${text(audit.data.worktree.branch)}`
                      : "—"}
                  </dd>
                </dl>

                {audit.data.consistency.length > 0 ? (
                  <div className="cr-consistency">
                    {audit.data.consistency.map((check) => (
                      <div key={check.code} className={`cr-check-row${check.ok ? "" : " is-bad"}`}>
                        <span className={`chip${check.ok ? " ok" : " bad"}`}>{check.code}</span>
                        <span>{check.detail}</span>
                      </div>
                    ))}
                  </div>
                ) : null}

                <div className="cr-timeline">
                  {audit.data.steps.length === 0 ? (
                    <p className="cr-empty-note">还没有交付步骤。</p>
                  ) : (
                    audit.data.steps.map((step, index) => (
                      <div key={`${step.stage}-${step.at}-${index}`} className="cr-timeline-row">
                        <span className="cr-timeline-stage">{deliveryStageLabel(step.stage)}</span>
                        <DeliveryChip status={step.status} />
                        <span className="cr-timeline-at">{fmtTime(step.at)}</span>
                        <span className="cr-timeline-detail">{stepDetail(step)}</span>
                      </div>
                    ))
                  )}
                </div>

                <div className="cr-recovery">
                  <h3>恢复与清理</h3>
                  {audit.data.recoverable.length === 0 ? (
                    <p className="cr-empty-note">服务端没有建议的恢复动作。</p>
                  ) : (
                    audit.data.recoverable.map((action, index) => (
                      <div key={`${action.action}-${index}`} className="cr-recovery-row">
                        <code>{action.action}</code>
                        <span>{action.reason}</span>
                        <Button
                          size="sm"
                          disabled={busy !== ""}
                          onClick={() => {
                            if (action.action === "ROLLBACK_APPLY" && action.applyId) {
                              void run("recover", async () => {
                                const result = await executeDeliveryRecovery(sessionId, {
                                  action: "ROLLBACK_APPLY",
                                  applyId: action.applyId ?? undefined,
                                });
                                return `回滚记录：${result.recovery?.status ?? "—"}。`;
                              });
                            } else if (action.action === "RETRY_CI" && action.commitId) {
                              void run("recover", async () => {
                                const result = await executeDeliveryRecovery(sessionId, {
                                  action: "RETRY_CI",
                                  commitId: action.commitId ?? undefined,
                                });
                                return `本地校验重跑：${result.ci?.result ?? "—"}。`;
                              });
                            } else if (action.action === "RETRY_MERGE" && action.commitId) {
                              setMergeCommitId(action.commitId);
                              setNotice("已填入 Merge 表单；目标分支需要手动确认。");
                            } else if (action.action === "CLEANUP_WORKTREE" && action.worktreeId) {
                              void run("recover", async () => {
                                const result = await executeDeliveryCleanup(sessionId, action.worktreeId ?? "");
                                return `清理记录：${result.cleanup.status}（目录移除 ${result.cleanup.pathRemoved ? "是" : "否"}，分支移除 ${result.cleanup.branchRemoved ? "是" : "否"}）。`;
                              });
                            }
                          }}
                        >
                          {action.action === "RETRY_MERGE" ? "填入 Merge 表单" : "执行"}
                        </Button>
                      </div>
                    ))
                  )}

                  <div className="cr-form-grid">
                    <Input
                      label="还原 Apply ID"
                      value={restoreApplyId}
                      onChange={(event) => setRestoreApplyId(event.target.value)}
                      disabled={busy !== ""}
                    />
                    <Input
                      label="还原文件路径"
                      value={restorePath}
                      onChange={(event) => setRestorePath(event.target.value)}
                      disabled={busy !== ""}
                    />
                  </div>
                  <div className="cr-actions">
                    <Button
                      disabled={
                        restoreApplyId.trim() === "" || restorePath.trim() === "" || busy !== ""
                      }
                      onClick={() =>
                        void run("restore", async () => {
                          const result = await executeDeliveryRecovery(sessionId, {
                            action: "RESTORE_FILE",
                            applyId: restoreApplyId.trim(),
                            path: restorePath.trim(),
                          });
                          return `还原记录：${result.recovery?.status ?? "—"}。`;
                        })
                      }
                    >
                      {busy === "restore" ? "还原中…" : "还原单个文件"}
                    </Button>
                    <span className="cr-muted">
                      恢复动作会追加记录，不删除历史；不会 push 远端。
                    </span>
                  </div>
                </div>
              </>
            )}
          </section>
        </div>
      )}
    </section>
  );
}
