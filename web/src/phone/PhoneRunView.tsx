import type { PhoneConsoleModel } from "./usePhoneConsole";
import { ACTIVE_RUN_STATUSES, elapsedLabel, statusMeta } from "./phone-utils";
import { BackIcon, ChevronIcon, NoteIcon, SendIcon } from "./phone-icons";
import { ApprovalSheet, RunApprovalCard, RunQuestionCard, RunTimeline } from "./phone-components";

/** 任务运行页：时间线、追问、审批底部弹层与续问输入。从 PhoneConsole 原样拆出。 */
export function PhoneRunView({ model }: { model: PhoneConsoleModel }) {
  const {
    approval, approvalError, answerQuestion, answering, backHome, cancelBusy,
    cancelRun, decideApproval, decideApprovalInline, deciding, followUp, inlineBusyId, openApproval, pendingApprovals,
    queued, questionAnswer, questionError, runApproval, runDetail, runError, runLoading, runQuestion,
    sending, setApproval, setFollowUp, setQuestionAnswer, setQueued, setStepsOpen, stepsOpen, submitFollowUp,
  } = model;
  const meta = runDetail ? statusMeta(runDetail.status) : { label: "加载中", tone: "muted" };
  const active = runDetail ? ACTIVE_RUN_STATUSES.has(runDetail.status) : true;
  const completed = runDetail?.status === "completed";
  return (
    <main className={`phone-shell ph-run-shell${active ? " with-actions" : ""}`}>
      <header className="ph-run-head">
        <button className="ph-round-btn" type="button" onClick={backHome} aria-label="返回">
          <BackIcon />
        </button>
        <div className="ph-run-heading">
          <strong>{runDetail?.question ?? "加载任务…"}</strong>
          <span>{runDetail?.agent_id ? "Agent 任务" : "远程任务"} · {runDetail?.knowledge_base_id ? "知识库" : "—"}</span>
        </div>
        <span className={`ph-status ${meta.tone}`}>{meta.label}</span>
      </header>

      {runError && <p className="ph-note danger">{runError}</p>}

      {runLoading && !runDetail ? (
        <div className="ph-skeleton" />
      ) : runDetail ? (
        completed ? (
          <section className="ph-chat">
            <div className="ph-bubble user">{runDetail.question}</div>
            <div className="ph-chat-meta">
              {elapsedLabel(runDetail.created_at, runDetail.updated_at)}
              <span>{runDetail.agent_id ? "Agent" : "远程任务"}</span>
            </div>
            <div className="ph-answer">{runDetail.answer || "任务已完成，但没有返回文本结果。"}</div>
            <button className="ph-steps-toggle" type="button" onClick={() => setStepsOpen((open) => !open)}>
              执行步骤 {runDetail.steps.length} <span>{stepsOpen ? "收起" : "展开"}</span>
            </button>
            {stepsOpen && <RunTimeline detail={runDetail} />}
          </section>
        ) : (
          <section className="ph-chat">
            <div className="ph-bubble user">{runDetail.question}</div>
            <div className="ph-chat-meta">
              {elapsedLabel(runDetail.created_at)}
              <span>{meta.label}</span>
            </div>
            {runApproval && (
              <RunApprovalCard
                approval={runApproval}
                busy={inlineBusyId === runApproval.id}
                onOpen={() => openApproval(runApproval)}
                onAllow={() => void decideApprovalInline(runApproval, "approved")}
              />
            )}
            {runDetail.status === "waiting_input" && runQuestion && (
              <RunQuestionCard
                question={runQuestion}
                value={questionAnswer}
                busy={answering}
                error={questionError}
                onChange={setQuestionAnswer}
                onSubmit={() => void answerQuestion()}
              />
            )}
            <RunTimeline detail={runDetail} />
            {runDetail.error && <p className="ph-note danger">{runDetail.error}</p>}
          </section>
        )
      ) : null}

      {pendingApprovals.some((item) => item.run_id !== runDetail?.id) && (
        <button className="ph-approval-banner" type="button" onClick={backHome}>
          <span className="ph-status-icon warn"><NoteIcon /></span>
          <span>
            <strong>其他任务还有 {pendingApprovals.filter((item) => item.run_id !== runDetail?.id).length} 个待审批</strong>
            <span>回到首页处理，不会影响当前任务</span>
          </span>
          <ChevronIcon />
        </button>
      )}

      <div className="ph-run-footer">
        {active && (
          <button className="ph-stop" type="button" onClick={() => void cancelRun()} disabled={cancelBusy}>
            {cancelBusy ? "正在停止…" : "停止整个任务"}
          </button>
        )}
        {queued && queued.runId === runDetail?.id ? (
          <div className="ph-queue-hint">
            <span>已排队：{queued.text}</span>
            <button type="button" onClick={() => setQueued(null)}>
              取消
            </button>
          </div>
        ) : active ? (
          <div className="ph-queue-hint">
            <span>任务还在运行，发送会排在当前任务之后</span>
          </div>
        ) : null}
        <form className="ph-composer run" onSubmit={submitFollowUp}>
          <input
            value={followUp}
            onChange={(event) => setFollowUp(event.target.value)}
            placeholder={active ? "先排队，任务结束后自动发送…" : "接着说…"}
            disabled={sending}
          />
          <button className="ph-send" type="submit" disabled={sending || !followUp.trim()} aria-label={active ? "排队发送" : "发送"}>
            <SendIcon />
          </button>
        </form>
      </div>

      {approval && (
        <ApprovalSheet
          approval={approval}
          busy={deciding}
          error={approvalError}
          onClose={() => setApproval(null)}
          onDecide={(decision, reason) => void decideApproval(decision, reason)}
        />
      )}
    </main>
  );
}

export type { PhoneConsoleModel };
