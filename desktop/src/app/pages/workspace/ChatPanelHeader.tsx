import type { ChatPanelModel } from "./useChatPanelModel";
import { chatDuration, stripContext, historyTime, turnViewState } from "./chat-panel-utils";


/** 从 ChatPanel 原 JSX 原样拆出的ChatPanelHeader视图。 */
export function ChatPanelHeader({ model }: { model: ChatPanelModel }) {
  const {
    sideMenuOpen,
    setSideMenuOpen,
    tab,
    setTab,
    turns,
    activeConversationId,
    historyOpen,
    outlineOpen,
    history,
    historyLoading,
    historyError,
    historyNextOffset,
    historyLoadingMore,
    historyMoreError,
    historyDeletingId,
    activeTurnId,
    onClose,
    side,
    onSideChange,
    activePath,
    workspaceName,
    workspaceRoot,
    gitBranch,
    dirty,
    newSession,
    fetchHistory,
    loadMoreHistory,
    deleteHistoryItem,
    toggleHistory,
    toggleOutline,
    loadConversation,
    locateTurn,
    outlineItems,
    contextLabels,
    activeFileName,
  } = model;

  return (
    <>
      <div className="chat-top">
        <span className="ws-chat-title">AI 对话</span>
        <div className="ws-insp-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={tab === "chat"}
            className={tab === "chat" ? "on" : ""}
            onClick={() => setTab("chat")}
          >
            对话
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "context"}
            className={tab === "context" ? "on" : ""}
            onClick={() => setTab("context")}
          >
            上下文
          </button>
        </div>
        <span className="spacer" />
        <div className="ws-insp-actions">
          <button
            className="ws-main-icon"
            type="button"
            title="历史对话"
            aria-label="历史对话"
            aria-haspopup="menu"
            aria-expanded={historyOpen}
            data-chat-menu-trigger
            onClick={toggleHistory}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
              <circle cx="12" cy="12" r="8.5" />
              <path d="M12 7.5V12l3 1.8" />
            </svg>
          </button>
          {turns.length > 0 ? (
            <button
              className="ws-main-icon"
              type="button"
              title="本会话消息"
              aria-label="本会话消息"
              aria-haspopup="menu"
              aria-expanded={outlineOpen}
              data-chat-menu-trigger
              onClick={toggleOutline}
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
                <path d="M9 6h11M9 12h11M9 18h11" />
                <path d="M4.5 6h.01M4.5 12h.01M4.5 18h.01" />
              </svg>
            </button>
          ) : null}
          <button
            className="ws-main-icon"
            type="button"
            title="对话框位置"
            aria-label="对话框位置"
            aria-haspopup="menu"
            aria-expanded={sideMenuOpen}
            onClick={() => setSideMenuOpen((open) => !open)}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
              <rect x="3" y="4" width="18" height="16" rx="2" />
              <path d="M9 4v16" />
            </svg>
          </button>
          {sideMenuOpen ? (
            <div className="insp-side-menu">
              {(
                [
                  ["left", "左侧"],
                  ["center", "居中"],
                  ["right", "右侧"],
                ] as const
              ).map(([id, label]) => (
                <button
                  className={`insp-side-item${side === id ? " active" : ""}`}
                  type="button"
                  key={id}
                  onClick={() => {
                    onSideChange(id);
                    setSideMenuOpen(false);
                  }}
                >
                  <span>{label}</span>
                  {side === id ? <span>✓</span> : null}
                </button>
              ))}
            </div>
          ) : null}
          <button className="ws-main-icon" type="button" title="新对话" aria-label="新建对话" onClick={newSession}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round">
              <path d="M12 5v14M5 12h14" />
            </svg>
          </button>
          <button className="ws-main-icon" type="button" title="关闭对话" aria-label="关闭对话" onClick={onClose}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>

        {historyOpen ? (
          <div className="ws-chat-history-menu" role="menu" aria-label="历史对话">
            <div className="ws-chat-history-menu-head">
              <strong>历史对话</strong>
              <span>{history.length} 条</span>
            </div>
            {historyLoading ? (
              <div className="ws-chat-history-state">读取中……</div>
            ) : historyError ? (
              <>
                <div className="ws-chat-history-state danger">{historyError}</div>
                <button className="ws-chat-history-retry" type="button" onClick={() => void fetchHistory()}>
                  重试
                </button>
              </>
            ) : history.length === 0 ? (
              <div className="ws-chat-history-state">还没有历史对话。发送第一条消息后会自动记录。</div>
            ) : (
              <>
                <div className="ws-chat-history-list">
                  {history.map((item) => {
                    const title = stripContext(item.title || item.last_message || "") || "未命名对话";
                    const deleting = historyDeletingId === item.id;
                    return (
                      <div
                        className={`ws-chat-history-row${item.id === activeConversationId ? " is-current" : ""}`}
                        key={item.id}
                      >
                        <button
                          className={`ws-chat-history-item${item.id === activeConversationId ? " is-current" : ""}`}
                          type="button"
                          title={item.title || item.last_message || "未命名对话"}
                          onClick={() => void loadConversation(item.id)}
                        >
                          <span className="ws-chat-history-title">{title}</span>
                          <span className="ws-chat-history-meta">
                            {[
                              historyTime(item.updated_at),
                              `${item.message_count} 条`,
                              item.knowledge_base_name,
                            ]
                              .filter(Boolean)
                              .join(" · ")}
                          </span>
                        </button>
                        <button
                          className="ws-chat-history-delete"
                          type="button"
                          disabled={deleting}
                          title={deleting ? "删除中…" : "删除这条历史对话"}
                          aria-label={`删除历史对话「${title}」`}
                          onClick={() => void deleteHistoryItem(item)}
                        >
                          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                            <path d="M4 7h16M9 7V5h6v2M7 7l1 13h8l1-13" />
                          </svg>
                        </button>
                      </div>
                    );
                  })}
                </div>
                {historyNextOffset !== null || historyMoreError ? (
                  <div className="ws-chat-history-more">
                    {historyMoreError ? (
                      <div className="ws-chat-history-state danger" role="alert">
                        {historyMoreError}
                      </div>
                    ) : null}
                    {historyNextOffset !== null ? (
                      <button
                        className="ws-chat-history-retry"
                        type="button"
                        disabled={historyLoadingMore}
                        onClick={() => void loadMoreHistory()}
                      >
                        {historyLoadingMore ? "正在加载更多……" : "加载更多历史对话"}
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </>
            )}
          </div>
        ) : null}

        {outlineOpen ? (
          <div className="ws-chat-history-menu" role="menu" aria-label="本会话消息">
            <div className="ws-chat-history-menu-head">
              <strong>本会话消息</strong>
              <span>{outlineItems.length} 条提问</span>
            </div>
            {outlineItems.length === 0 ? (
              <div className="ws-chat-history-state">还没有消息。</div>
            ) : (
              <div className="ws-chat-history-list">
                {outlineItems.map((item, index) => {
                  const state = item.assistant ? turnViewState(item.assistant) : null;
                  const tone =
                    state?.tone === "danger"
                      ? " is-danger"
                      : state?.tone === "warn" || state?.tone === "busy"
                        ? " is-warn"
                        : "";
                  return (
                    <button
                      className={`ws-chat-history-item ws-chat-outline-item${item.user.id === activeTurnId ? " is-active" : ""}${tone}`}
                      type="button"
                      key={item.user.id}
                      onClick={() => locateTurn(item.user.id)}
                    >
                      <span className="ws-chat-outline-no">{index + 1}</span>
                      <span className="ws-chat-outline-body">
                        <span className="ws-chat-history-title">
                          {stripContext(item.user.text).slice(0, 80) || "（空消息）"}
                        </span>
                        <span className="ws-chat-history-meta">
                          {state
                            ? [state.label, chatDuration(item.assistant?.durationMs)]
                                .filter(Boolean)
                                .join(" · ")
                            : "提问"}
                        </span>
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        ) : null}
      </div>

      <div className="chat-contextbar" aria-label="对话上下文">
        <span className="chat-ctx" title={workspaceRoot ? `项目根目录 ${workspaceRoot}` : "还没有打开项目"}>
          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
            <path d="M3 7h7l2 2h9v10H3z" />
          </svg>
          {workspaceName ?? "未打开项目"}
        </span>
        {gitBranch ? (
          <span className="chat-ctx" title={`当前分支 ${gitBranch}`}>
            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
              <circle cx="6" cy="6" r="2" />
              <circle cx="6" cy="18" r="2" />
              <circle cx="18" cy="12" r="2" />
              <path d="M6 8v8M8 6h4a6 6 0 0 1 6 6" />
            </svg>
            {gitBranch}
          </span>
        ) : null}
        {activeFileName ? (
          <span className="chat-ctx" title={activePath ?? undefined}>
            {activeFileName}
            {dirty ? <span className="chat-ctx-dirty" title="有未保存的修改" /> : null}
          </span>
        ) : null}
        <span className="chat-ctx-spacer" />
        <span
          className="chat-ctx chat-ctx-model"
          title={`Agent：${contextLabels.agentLabel}；模型：${contextLabels.modelLabel || "自动选择"}`}
        >
          {contextLabels.agentLabel}
          {contextLabels.modelLabel ? ` · ${contextLabels.modelLabel}` : null}
        </span>
      </div>
    </>
  );
}
