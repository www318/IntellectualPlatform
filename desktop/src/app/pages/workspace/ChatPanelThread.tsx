import type { ChatPanelModel } from "./useChatPanelModel";
import { MESSAGE_COLLAPSE_LINES, splitUserMessage, userMessageLineCount } from "./chat-format";
import { ProcessTimeline } from "./chat/ProcessTimeline";
import { ModelCallsSummary } from "./chat/ModelCalls";
import { MarkdownBody } from "./MarkdownBody";
import { PERMISSION_OPTIONS, chatClock, chatDuration, stripContext, turnViewState, inlineApprovalPreview } from "./chat-panel-utils";


/** 从 ChatPanel 原 JSX 原样拆出的ChatPanelThread视图。 */
export function ChatPanelThread({ model }: { model: ChatPanelModel }) {
  const {
    approvalBusyId,
    bases,
    kbId,
    turns,
    busy,
    elapsedSec,
    atBottom,
    activeTurnId,
    editingTurnId,
    editDraft,
    setEditDraft,
    expandedTurns,
    tip,
    setTip,
    logRef,
    editRef,
    openArtifacts,
    navigate,
    workspaceName,
    gitBranch,
    loadApprovalForRun,
    syncRunResult,
    decideInlineApproval,
    answerPendingQuestion,
    regenerate,
    beginEdit,
    cancelEdit,
    toggleTurnExpanded,
    resend,
    submitEdit,
    deleteUserTurn,
    handleScroll,
    scrollToBottom,
    locateTurn,
    showTip,
    copyUserTurn,
    copyAnswer,
    lastAssistantIndex,
  } = model;

  return (
          <div className={`ws-chat-thread${turns.length > 0 ? " has-history" : ""}`}>
            <div
              className={`ws-chat-log chat-scroll${turns.length === 0 ? " is-empty" : ""}`}
              ref={logRef}
              role="log"
              aria-label="对话消息"
              aria-busy={busy}
              data-at-bottom={atBottom}
              onScroll={handleScroll}
            >
              {turns.length === 0 ? (
                <div className="chat-intro">
                  <span className="chat-intro-mark" aria-hidden="true">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} strokeLinecap="round">
                      <path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.8 5.8l2.8 2.8M15.4 15.4l2.8 2.8M18.2 5.8l-2.8 2.8M8.6 15.4l-2.8 2.8" />
                      <circle cx="12" cy="12" r="2.4" />
                    </svg>
                  </span>
                  <strong>今天想一起做什么？</strong>
                  <p>
                    基于当前工作区、知识库和工具回答，并保留可追溯的执行记录。不选知识库时只调用本地与设备工具。
                  </p>
                  <div className="chat-intro-context">
                    {workspaceName ? <span>工作区 · {workspaceName}</span> : null}
                    {gitBranch ? <span>分支 · {gitBranch}</span> : null}
                    <span>
                      知识库 · {kbId ? bases.find((base) => base.id === kbId)?.name ?? "已选择" : "未选择"}
                    </span>
                  </div>
                </div>
              ) : null}
              {turns.map((turn, index) => {
                if (turn.role === "user") {
                  const editing = editingTurnId === turn.id;
                  const blocks = splitUserMessage(turn.text);
                  const lineCount = userMessageLineCount(turn.text);
                  const collapsible = lineCount > MESSAGE_COLLAPSE_LINES;
                  const expanded = expandedTurns.has(turn.id);
                  return (
                    <div className="msg-user" key={turn.id} data-turn-id={turn.id}>
                      <div className="msg-user-line">
                        <div className={`msg-user-text${collapsible && !expanded ? " is-clamped" : ""}`}>
                          {blocks.map((block, blockIndex) =>
                            block.kind === "code" ? (
                              <pre className="msg-user-code" key={blockIndex}>
                                <code>{block.text}</code>
                              </pre>
                            ) : (
                              <p key={blockIndex}>{block.text}</p>
                            ),
                          )}
                        </div>
                      </div>
                      {turn.attachments?.length ? (
                        <div className="msg-attachments">
                          {turn.attachments.map((name) => (
                            <span className="msg-attachment" title={name} key={name}>
                              <span>{name}</span>
                            </span>
                          ))}
                        </div>
                      ) : null}
                      {collapsible ? (
                        <button
                          className="msg-user-more"
                          type="button"
                          aria-expanded={expanded}
                          onClick={() => toggleTurnExpanded(turn.id)}
                        >
                          {expanded ? "收起" : `展开全文 · 共 ${lineCount} 行`}
                        </button>
                      ) : null}
                      {editing ? (
                        <div className="msg-user-edit">
                          <textarea
                            className="msg-user-edit-input"
                            ref={editRef}
                            value={editDraft}
                            placeholder="编辑后按 ⌘Enter 重新发送"
                            onChange={(event) => setEditDraft(event.target.value)}
                            onInput={(event) => {
                              // 随内容自动增高，超过 160px 后改为内部滚动。
                              const el = event.currentTarget;
                              el.style.height = "auto";
                              el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
                            }}
                            onKeyDown={(event) => {
                              if (event.key === "Escape") {
                                event.preventDefault();
                                cancelEdit();
                              } else if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
                                event.preventDefault();
                                submitEdit(turn.id);
                              }
                            }}
                          />
                          <div className="msg-user-edit-actions">
                            <button className="btn sm" type="button" onClick={cancelEdit}>
                              取消
                            </button>
                            <button
                              className="btn sm primary"
                              type="button"
                              disabled={busy || !editDraft.trim()}
                              onClick={() => submitEdit(turn.id)}
                            >
                              保存并发送
                            </button>
                          </div>
                        </div>
                      ) : (
                        <div className="msg-user-foot">
                          {chatClock(turn.createdAt) ? (
                            <span className="msg-time">{chatClock(turn.createdAt)}</span>
                          ) : null}
                          <div className="msg-user-actions">
                            <button
                              className="msg-user-act"
                              type="button"
                              title="编辑"
                              disabled={busy}
                              onClick={() => beginEdit(turn)}
                            >
                              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                <path d="M12 20h9" />
                                <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" />
                              </svg>
                              编辑
                            </button>
                            <button
                              className="msg-user-act"
                              type="button"
                              title="复制"
                              onClick={() => void copyUserTurn(turn)}
                            >
                              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                <rect x="9" y="9" width="11" height="11" rx="2" />
                                <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                              </svg>
                              复制
                            </button>
                            <button
                              className="msg-user-act"
                              type="button"
                              title="重新发送"
                              disabled={busy}
                              onClick={() => resend(turn.id)}
                            >
                              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                <path d="M21 12a9 9 0 1 1-2.6-6.4" />
                                <path d="M21 3v6h-6" />
                              </svg>
                              重发
                            </button>
                            <button
                              className="msg-user-act danger"
                              type="button"
                              title="删除"
                              disabled={busy}
                              onClick={() => void deleteUserTurn(turn.id)}
                            >
                              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                <path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14" />
                              </svg>
                              删除
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                }
                const state = turnViewState(turn);
                const stamp = [chatClock(turn.createdAt), chatDuration(turn.durationMs)]
                  .filter(Boolean)
                  .join(" · ");
                const canRegenerate =
                  !turn.streaming &&
                  !turn.pendingAnswer &&
                  index === lastAssistantIndex;
                return (
                  <div className="msg-agent" key={turn.id} data-turn-id={turn.id}>
                    <span className="ava" aria-hidden="true">
                      AI
                    </span>
                    <div className="msg-body">
                      <div className="msg-meta">
                        <strong>IPX Agent</strong>
                        {turn.agentLabel && turn.agentLabel !== "自动路由" ? (
                          <span className="msg-agent-label">{turn.agentLabel}</span>
                        ) : null}
                        {turn.skills?.length ? (
                          <span className="msg-agent-label" title="本轮实际加载的技能">
                            {turn.skills.map((skill) => `${skill.name} v${skill.version}`).join(" · ")}
                          </span>
                        ) : null}
                        <span className={`msg-state ${state.tone}`}>
                          <i aria-hidden="true" />
                          {state.label}
                        </span>
                        {turn.streaming ? (
                          <span className="typing-dots" aria-label="正在生成">
                            <i />
                            <i />
                            <i />
                          </span>
                        ) : null}
                        {turn.streaming ? <span className="msg-elapsed">{elapsedSec}s</span> : null}
                        {turn.streaming && turn.runId ? (
                          <button
                            className="msg-run-chip"
                            type="button"
                            title="在任务详情中查看这次运行"
                            onClick={() => navigate("task-detail", turn.runId ?? null)}
                          >
                            运行 {turn.runId.slice(0, 8)}
                          </button>
                        ) : null}
                        {!turn.streaming && stamp ? <span className="msg-time">{stamp}</span> : null}
                      </div>

                      <ProcessTimeline
                        steps={turn.process}
                        streaming={turn.streaming}
                        waitingApproval={turn.waitingApproval}
                        usage={turn.usage}
                        agentLabel={turn.agentLabel}
                        modelLabel={turn.modelLabel}
                        permissionLabel={
                          turn.permission
                            ? PERMISSION_OPTIONS.find((option) => option.value === turn.permission)?.label
                            : undefined
                        }
                        onOpenArtifacts={openArtifacts}
                      />
                      <ModelCallsSummary summary={turn.modelCalls} />

                      {turn.waitingApproval ? (() => {
                        const preview = turn.approval ? inlineApprovalPreview(turn.approval) : null;
                        const status = turn.approval?.status ?? "pending";
                        const canDecide = Boolean(turn.approvalId) && status === "pending";
                        return (
                          <section className="ws-chat-approval-card" aria-label="工具调用审批">
                            <div className="ws-chat-approval-head">
                              <span className="ws-chat-approval-icon" aria-hidden="true">
                                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                                  <rect x="4" y="5" width="16" height="14" rx="2" />
                                  <path d="M8 9h2M8 13l2 2 5-5" />
                                </svg>
                              </span>
                              <strong>{preview?.title ?? "允许 Agent 执行此操作？"}</strong>
                              <span className={`ws-chat-approval-status${status === "approved" ? " is-approved" : status !== "pending" ? " is-closed" : ""}`}>
                                {status === "pending" ? "等待审批" : status === "approved" ? "已批准 · 执行中" : status === "rejected" ? "已拒绝" : status}
                              </span>
                            </div>
                            {preview ? (
                              <pre className="ws-chat-approval-code"><code>{preview.body}</code></pre>
                            ) : turn.approvalError ? (
                              <div className="ws-chat-approval-error">
                                <span>{turn.approvalError}</span>
                                <button type="button" onClick={() => turn.runId && void loadApprovalForRun(turn.runId, turn.id)}>重试读取</button>
                              </div>
                            ) : (
                              <p className="ws-chat-approval-note">正在读取待审批操作…</p>
                            )}
                            {preview ? <p className="ws-chat-approval-note">{preview.note}</p> : null}
                            {turn.approvalError && turn.approvalId ? (
                              <p className="ws-chat-approval-error-text">审批未提交：{turn.approvalError}</p>
                            ) : null}
                            <div className="ws-chat-approval-actions">
                              {canDecide ? (
                                <>
                                  <button
                                    className="ws-chat-approval-allow"
                                    type="button"
                                    disabled={approvalBusyId !== null}
                                    onClick={() => void decideInlineApproval(turn, "approved")}
                                  >
                                    {approvalBusyId === turn.approvalId ? "提交中…" : "允许一次"}
                                  </button>
                                  <button
                                    className="ws-chat-approval-reject"
                                    type="button"
                                    disabled={approvalBusyId !== null}
                                    onClick={() => void decideInlineApproval(turn, "rejected")}
                                  >
                                    拒绝
                                  </button>
                                </>
                              ) : null}
                            </div>
                          </section>
                        );
                      })() : null}

                      {turn.streaming && !turn.text ? (
                        <div className="answer thinking-line">
                          <span className="thinking-glyph" aria-hidden="true">
                            ✦
                          </span>
                          {turn.syncing ? "连接中断，正在同步运行结果" : "正在思考"}
                          <span className="typing-dots" aria-hidden="true">
                            <i />
                            <i />
                            <i />
                          </span>
                        </div>
                      ) : null}
                      {turn.text ? (
                        <MarkdownBody text={turn.text} tone={turn.error ? "danger" : undefined} />
                      ) : null}
                      {turn.error ? <p className="answer danger">{turn.error}</p> : null}
                      {turn.questionOptions?.length ? (
                        <div className="ws-question-options">
                          {turn.questionOptions.map((option, optionIndex) => (
                            <button
                              className="ws-question-option"
                              type="button"
                              key={`${turn.id}-q${optionIndex}`}
                              disabled={busy}
                              onClick={() => void answerPendingQuestion(option)}
                            >
                              <span className="ws-question-key">
                                {String.fromCharCode(65 + optionIndex)}
                              </span>
                              <span>{option}</span>
                            </button>
                          ))}
                        </div>
                      ) : turn.pendingAnswer ? (
                        <div className="ws-question-hint">在输入框回复后发送，运行会继续。</div>
                      ) : null}
                      {turn.citations?.length ? (
                        <div className="citation-list">
                          <span className="citation-label">来源 · {turn.citations.length}</span>
                          {turn.citations.slice(0, 5).map((citation, citationIndex) =>
                            citation.document_id ? (
                              <button
                                className="chip"
                                type="button"
                                key={`${turn.id}-c${citationIndex}`}
                                title={citation.text}
                                onClick={() => navigate("knowledge", citation.document_id ?? null)}
                              >
                                <span className="cite-index">{citationIndex + 1}</span>
                                <span className="citation-name">{citation.filename}</span>
                              </button>
                            ) : (
                              <span
                                className="chip"
                                key={`${turn.id}-c${citationIndex}`}
                                title={citation.text}
                              >
                                <span className="cite-index">{citationIndex + 1}</span>
                                <span className="citation-name">{citation.filename}</span>
                              </span>
                            ),
                          )}
                        </div>
                      ) : null}
                      {!turn.streaming ? (
                        <div className="msg-footer">
                          {turn.text ? (
                            <button
                              className="msg-action"
                              type="button"
                              title="复制回答"
                              onClick={(event) => void copyAnswer(turn.text, event.currentTarget)}
                            >
                              复制
                            </button>
                          ) : null}
                          {canRegenerate ? (
                            <button
                              className="msg-action"
                              type="button"
                              title="重新生成"
                              onClick={() => regenerate(turn.id)}
                            >
                              重新生成
                            </button>
                          ) : null}
                          {turn.error && turn.runId ? (
                            <button
                              className="msg-action"
                              type="button"
                              title="从运行记录同步结果，不重发问题"
                              disabled={busy}
                              onClick={() => void syncRunResult(turn)}
                            >
                              同步结果
                            </button>
                          ) : null}
                          {turn.runId ? (
                            <button
                              className="msg-link"
                              type="button"
                              onClick={() => navigate("task-detail", turn.runId ?? null)}
                            >
                              运行 {turn.runId.slice(0, 8)}
                            </button>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                  </div>
                );
              })}
            </div>
            {turns.length > 0 ? (
              <div className="ws-chat-history" aria-label="消息定位">
                {turns.map((turn, turnIndex) => {
                  const state = turn.role === "assistant" ? turnViewState(turn) : null;
                  const tone =
                    state?.tone === "danger"
                      ? " danger"
                      : state?.tone === "warn" || state?.tone === "busy"
                        ? " warn"
                        : "";
                  return (
                    <button
                      className={`ws-chat-hist${turn.role === "user" ? " is-user" : ""}${tone}${turn.id === activeTurnId ? " is-active" : ""}`}
                      type="button"
                      key={`rail-${turn.id}`}
                      title={stripContext(turn.text).slice(0, 60) || "消息"}
                      aria-label={`定位到第 ${turnIndex + 1} 条消息`}
                      onPointerEnter={(event) => showTip(turn, event.currentTarget)}
                      onPointerLeave={() => setTip(null)}
                      onFocus={(event) => showTip(turn, event.currentTarget)}
                      onBlur={() => setTip(null)}
                      onClick={() => locateTurn(turn.id)}
                    />
                  );
                })}
              </div>
            ) : null}
            {tip ? (
              <div className="ws-chat-hist-tip open" style={{ left: tip.x, top: tip.y }}>
                <div className="ws-chat-hist-tip-head">
                  <strong>{tip.label}</strong>
                  <span>{tip.time}</span>
                </div>
                <p>{tip.text}</p>
                <span className="ws-chat-hist-tip-foot">{tip.foot}</span>
              </div>
            ) : null}
            <button
              className="ws-chat-scroll-bottom"
              type="button"
              title="回到最新消息"
              onClick={scrollToBottom}
            >
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M12 5v14M6 13l6 6 6-6" />
              </svg>
              <span>最新</span>
            </button>
          </div>
  );
}
