import { createPortal } from "react-dom";
import type { CSSProperties } from "react";

import { toast } from "../../../ui";
import { nativeWorkspace, workspaceApi } from "../../../workspace";
import { forgetRecentRoot, readRecentRoots } from "../workspace-prefs";
import type { WorkspacePageModel } from "../workspace-page-model";
import { BrowserWorkspace } from "./BrowserWorkspace";
import { ChatPanel } from "./ChatPanel";
import { messageOf } from "./errors";
import { BROWSER_IDLE } from "./pane-state";
import { EditorPanel, FilePanel, GitPanel, TerminalPanel, WorkspaceContextMenu } from "./panels";
import { WorkspaceToolbar } from "./WorkspaceToolbar";
import { languageLabelOf } from "./workspace-utils";

/** 工作区主界面：工具栏、文件/Git 侧栏、编辑器/终端/浏览器、对话与状态栏。 */
export function WorkspaceMainView({ model }: { model: WorkspacePageModel }) {
  const { hidden, files, service, navigate } = model;
  const {
    abortMerge, abortRebase, bindTerminalRun, blame, blameError, blameLoading,
    blamePath, branchError, branches, browser, cancelCreate, cancelRename,
    changeChatSide, changeToolbarPosition, chatOpen, chatSide, chatWidth, checkpointCreating,
    checkpointMessage, checkpointRestoring, checkpoints, chromeHost, clearTerminal, closeAllTerminals,
    closeBlame, closeCommitDetail, closeContextMenu, closeDiff, closeEditorTab, closeFileHistory,
    closeStash, closeTerminalTab, commitChanges, commitDetail, commitDetailError, commitDetailHash,
    commitDetailLoading, commitMessage, committing, continueRebase, copyRelativePath, copyTerminal,
    copyText, createCheckpoint, createDraft, createTag, createWorktree, creating,
    ctxMenu, currentEditorSelection, currentTerminalSelection, deleteNode, deleteTag, diff,
    diffCommit, diffError, diffLoading, diffMode, diffOrigin, diffPath,
    diffStats, discardFile, dockMenuOpen, dropStash, editorCursor, fetchRemote,
    fileHistory, fileHistoryError, fileHistoryLoading, fileHistoryPath, filePanelOpen, filesWidth,
    git, gitActionBusy, gitBusyPath, gitError, gitLoading, gitSectionsOpen,
    handleContextMenu, handleOpenFile, handleTerminalResizeStart, hasEditorContent, mainVisible, monacoHostRef,
    history,
    newTerminal, openBlame, openCommit, openCommitFile, openDirectory, openFileHistory,
    openFileHistoryCommit, openGitDiff, openSearch, openSearchResult, pasteTerminal, popStash,
    pullRemote, pushRemote, pushStash, recentRoots, refreshGit, relativeToRoot,
    remote, removeWorktree, renameDraft, renamePath, resetLayout, resolveConflict,
    restoreCheckpoint, retryBlame, retryCommitDetail, retryDiff, retryFileHistory, review,
    searchOpen, searchQuery, searchResults, searching, selectTerminalTab, setBrowser,
    setChatOpen, setCheckpointMessage, setCommitMessage, setCreateDir, setCreateDraft, setCreating,
    setCtxMenu, setDockMenuOpen, setFilePanelOpen, setRecentRoots, setRenameDraft, setRenamePath,
    setSearchOpen, setSearchQuery, setSidebarTab, setStashMessage, setSwitchMenuOpen, setTagDraft,
    setTagMessageDraft, setTerminalMaximized, setWorktreeBranch, setWorktreePath, sidebarTab, stageAll,
    stageFile, startChatResize, startFilesResize, stashBusy, stashMessage, stashPushing,
    stashView, stashViewError, stashViewLoading, stashes, submitCreate, submitRename,
    suggestCommit, switchBranch, switchMenuOpen, switchToWorktree, switchWorkspace, switchingBranch,
    tagBusy, tagDraft, tagMessageDraft, tags, term, terminalHeight,
    terminalHostRef, terminalMaximized, terminalRuns, toggleBrowser, toggleFilePanel, toggleGitSection,
    toggleTerminal, toolError, toolbarPosition, unstageAll, unstageFile, viewStash,
    worktreeBranch, worktreeCreating, worktreePath, worktreeRemoving, worktrees,
  } = model;

  const info = files.info;
  if (!info) return null;

  const changed = git?.files.length ?? 0;
  const activeTermTab = term.tabs.find((tab) => tab.id === term.activeId) ?? null;
  const activeRun = activeTermTab?.agentRunId
    ? terminalRuns.find((run) => run.id === activeTermTab.agentRunId) ?? null
    : null;
  const branch = git?.branch ?? info.git?.branch ?? null;
  const enabledReviewModels = (review.models ?? []).filter((profile) => profile.enabled);
  const reviewBlockReason = !changed
    ? "没有可审阅的未提交变更"
    : review.phase === "preparing"
      ? "正在准备审阅范围…"
      : review.phase === "running"
        ? "审阅进行中"
        : review.models === null
          ? "正在读取模型配置…"
          : review.modelsError
            ? "模型配置读取失败，点上方「刷新」重试"
            : enabledReviewModels.length === 0
              ? "未配置启用的 Model Profile"
              : "";

  const toolbar = (
    <WorkspaceToolbar
      info={info}
      browser={browser}
      term={term}
      toolbarPosition={toolbarPosition}
      chatOpen={chatOpen}
      filePanelOpen={filePanelOpen}
      searchOpen={searchOpen}
      switchMenuOpen={switchMenuOpen}
      dockMenuOpen={dockMenuOpen}
      recentRoots={recentRoots}
      setChatOpen={setChatOpen}
      setDockMenuOpen={setDockMenuOpen}
      setSwitchMenuOpen={setSwitchMenuOpen}
      setRecentRoots={setRecentRoots}
      openDirectory={openDirectory}
      openSearch={openSearch}
      switchWorkspace={switchWorkspace}
      toggleBrowser={toggleBrowser}
      toggleFilePanel={toggleFilePanel}
      toggleTerminal={toggleTerminal}
      changeToolbarPosition={changeToolbarPosition}
      onResetLayout={resetLayout}
      readRecentRoots={readRecentRoots}
      forgetRecentRoot={forgetRecentRoot}
    />
  );
  return (
    <div className="view active" data-panel="workspace" hidden={hidden} onClick={closeContextMenu}>
      <div className="ws-page ws-ide">
        {chromeHost ? (
          createPortal(toolbar, chromeHost)
        ) : (
          <div className="ws-toolbar-dock" role="toolbar" aria-label="工作区工具栏">
            {toolbar}
          </div>
        )}
        {service.state === "offline" ? (
          <div className="ws-offline-banner" role="alert">
            <span className="ws-offline-dot" aria-hidden="true" />
            <span className="ws-offline-text">{service.detail}</span>
            <button className="ws-offline-retry" type="button" onClick={service.retry}>
              重新连接
            </button>
          </div>
        ) : null}
        <div
          className={`ws-body${filePanelOpen ? " with-files" : ""}${mainVisible ? "" : " no-main"}${chatOpen ? ` with-chat chat-${chatSide}` : ""}`}
          style={
            {
              "--chat-width": `${chatWidth}px`,
              "--files-width": `${filesWidth}px`,
            } as CSSProperties
          }
        >
          {!filePanelOpen ? null : sidebarTab === "git" ? (
            <GitPanel
              info={info}
              git={git}
              gitLoading={gitLoading}
              gitError={gitError}
              branches={branches}
              history={history}
              switchingBranch={switchingBranch}
              commitMessage={commitMessage}
              committing={committing}
              gitBusyPath={gitBusyPath}
              diffPath={diffPath}
              diffMode={diffMode}
              tags={tags ?? []}
              stashes={stashes ?? []}
              commitDetailHash={commitDetailHash}
              tagBusy={tagBusy}
              stashBusy={stashBusy}
              sections={gitSectionsOpen}
              tagDraft={tagDraft}
              tagMessageDraft={tagMessageDraft}
              stashMessage={stashMessage}
              stashPushing={stashPushing}
              changed={changed}
              onSelectTab={setSidebarTab}
              onClosePanel={() => setFilePanelOpen(false)}
              onResizeStart={startFilesResize}
              onRefresh={refreshGit}
              remoteCount={remote.remoteCount}
              toolError={toolError}
              branchError={branchError}
              remotes={remote.remotes}
              remoteError={remote.remoteError}
              remoteNameDraft={remote.nameDraft}
              remoteUrlDraft={remote.urlDraft}
              remoteFormError={remote.formError}
              remoteBusy={remote.busy}
              prBase={remote.prBase}
              prPreview={remote.prPreview}
              prLoading={remote.prLoading}
              prError={remote.prError}
              onRemoteNameChange={remote.setNameDraft}
              onRemoteUrlChange={remote.setUrlDraft}
              onRemoteAdd={remote.add}
              onRemoteRemove={(target) => void remote.remove(target)}
              onRemoteRefresh={refreshGit}
              onPrBaseChange={remote.setPrBase}
              onPrPreview={remote.preview}
              onPrOpen={() => void remote.openPr()}
              reviewOpen={review.open}
              reviewPhase={review.phase}
              reviewPrep={review.prep}
              reviewBatches={review.batches}
              reviewBatchIndex={review.batchIndex}
              onReviewBatchChange={review.setBatchIndex}
              reviewBatchRun={review.batchRun}
              reviewCombined={review.combined}
              onReviewRunAll={review.runAll}
              onReviewStopRun={review.stopRun}
              onReviewRetryBatch={(index) => void review.retryBatch(index)}
              reviewHistory={review.history}
              reviewHistoryLoading={review.historyLoading}
              reviewHistoryError={review.historyError}
              reviewHistoryDetail={review.historyDetail}
              reviewHistoryCoverage={review.historyCoverage}
              onRefreshReviewHistory={() => void review.loadHistory()}
              onOpenReviewHistory={(entry) => void review.openHistory(entry)}
              onRetryReviewHistory={(item) => void review.retryHistory(item)}
              onDeleteReviewHistory={(entry) => void review.deleteHistory(entry)}
              reviewResult={review.result}
              reviewError={review.error}
              reviewStale={review.stale}
              reviewModels={review.models}
              reviewModelsError={review.modelsError}
              reviewModelId={review.modelId}
              reviewBlockReason={reviewBlockReason}
              onToggleReview={review.toggle}
              onReviewModelChange={review.setModelId}
              onReloadReviewModels={() => void review.loadModels()}
              onReviewPrepare={() => void review.prepare()}
              onReviewStart={() => void review.start()}
              onOpenReviewFile={review.openFile}
              onToggleSection={toggleGitSection}
              onOpenDiff={openGitDiff}
              onStage={stageFile}
              onUnstage={unstageFile}
              onStageAll={stageAll}
              onUnstageAll={unstageAll}
              onDiscard={discardFile}
              onCommit={commitChanges}
              onCommitMessageChange={setCommitMessage}
              onBranchSwitch={switchBranch}
              onCommitOpen={openCommit}
              onTagDelete={deleteTag}
              onTagDraftChange={setTagDraft}
              onTagMessageChange={setTagMessageDraft}
              onTagCreate={createTag}
              onStashView={viewStash}
              onStashPop={popStash}
              onStashDrop={dropStash}
              onStashMessageChange={setStashMessage}
              onStashPush={pushStash}
              worktrees={worktrees ?? []}
              checkpoints={checkpoints ?? []}
              worktreePath={worktreePath}
              worktreeBranch={worktreeBranch}
              worktreeBusy={worktreeCreating}
              worktreeRemoving={worktreeRemoving}
              checkpointMessage={checkpointMessage}
              checkpointBusy={checkpointCreating}
              checkpointRestoring={checkpointRestoring}
              onWorktreePathChange={setWorktreePath}
              onWorktreeBranchChange={setWorktreeBranch}
              onWorktreeCreate={createWorktree}
              onWorktreeRemove={removeWorktree}
              onCheckpointMessageChange={setCheckpointMessage}
              onCheckpointCreate={createCheckpoint}
              onCheckpointRestore={restoreCheckpoint}
              gitActionBusy={gitActionBusy}
              hasRemote={remote.hasRemote}
              onFetch={fetchRemote}
              onPull={pullRemote}
              onPush={pushRemote}
              onResolveConflict={resolveConflict}
              onAbortMerge={abortMerge}
              onAbortRebase={abortRebase}
              onContinueRebase={continueRebase}
              onSuggestCommit={suggestCommit}
            />
          ) : (
            <FilePanel
              root={info.root}
              tree={files.tree}
              expanded={files.expanded}
              creating={creating}
              createDraft={createDraft}
              renamePath={renamePath}
              renameDraft={renameDraft}
              changed={changed}
              branch={branch}
              worktrees={worktrees}
              worktreeError={gitError}
              changes={git?.files ?? []}
              onOpenChangedFile={(path) => openGitDiff(path, "worktree")}
              onSwitchWorktree={(path) => void switchToWorktree(path)}
              onSelectTab={setSidebarTab}
              onClosePanel={() => setFilePanelOpen(false)}
              onResizeStart={startFilesResize}
              onCreateDraftChange={setCreateDraft}
              onRenameDraftChange={setRenameDraft}
              onSubmitCreate={() => void submitCreate()}
              onCancelCreate={cancelCreate}
              onSubmitRename={() => void submitRename()}
              onCancelRename={cancelRename}
              onToggleDir={(path) => void files.toggle(path)}
              onOpenFile={handleOpenFile}
              onContextMenu={handleContextMenu}
            />
          )}
          {mainVisible ? (
            <div className="ws-main">
              {browser.open ? (
                <BrowserWorkspace
                  hidden={hidden}
                  onClose={() => setBrowser(BROWSER_IDLE)}
                />
              ) : hasEditorContent || !term.open ? (
                <EditorPanel
                  info={info}
                  activePath={files.activePath}
                  file={files.file}
                  fileLoading={files.fileLoading}
                  fileError={files.fileError}
                  git={git}
                  history={history}
                  diff={diff}
                  diffPath={diffPath}
                  diffMode={diffMode}
                  diffCommit={diffCommit}
                  diffOrigin={diffOrigin}
                  diffLoading={diffLoading}
                  diffError={diffError}
                  diffStats={diffStats}
                  stashView={stashView}
                  stashViewLoading={stashViewLoading}
                  stashViewError={stashViewError}
                  commitDetail={commitDetail}
                  commitDetailHash={commitDetailHash}
                  commitDetailLoading={commitDetailLoading}
                  commitDetailError={commitDetailError}
                  onRetryCommitDetail={retryCommitDetail}
                  onRetryDiff={retryDiff}
                  fileHistory={fileHistory}
                  fileHistoryPath={fileHistoryPath}
                  fileHistoryLoading={fileHistoryLoading}
                  fileHistoryError={fileHistoryError}
                  blame={blame}
                  blamePath={blamePath}
                  blameLoading={blameLoading}
                  blameError={blameError}
                  monacoHostRef={monacoHostRef}
                  onCloseTab={closeEditorTab}
                  onCloseDiff={closeDiff}
                  onCloseStash={closeStash}
                  onCloseCommitDetail={closeCommitDetail}
                  onOpenCommitFile={openCommitFile}
                  onOpenFileHistory={openFileHistory}
                  onCloseFileHistory={closeFileHistory}
                  onRetryFileHistory={retryFileHistory}
                  onOpenFileHistoryCommit={openFileHistoryCommit}
                  onOpenBlame={openBlame}
                  onCloseBlame={closeBlame}
                  onRetryBlame={retryBlame}
                />
              ) : null}
              {term.open ? (
                <TerminalPanel
                  tabs={term.tabs}
                  activeId={term.activeId}
                  starting={term.starting}
                  error={term.error}
                  height={terminalHeight}
                  maximized={terminalMaximized}
                  hostRef={terminalHostRef}
                  runs={terminalRuns}
                  onToggleOpen={toggleTerminal}
                  onCloseAll={closeAllTerminals}
                  onNew={newTerminal}
                  onSelectTab={selectTerminalTab}
                  onCloseTab={closeTerminalTab}
                  onClear={clearTerminal}
                  onCopy={copyTerminal}
                  onPaste={pasteTerminal}
                  onBindRun={bindTerminalRun}
                  onOpenRun={(runId) => navigate("task-detail", runId)}
                  onToggleMax={() => setTerminalMaximized((current) => !current)}
                  onResizeStart={handleTerminalResizeStart}
                />
              ) : null}
            </div>
          ) : null}
          {chatOpen ? (
            <ChatPanel
              onClose={() => setChatOpen(false)}
              side={chatSide}
              onSideChange={changeChatSide}
              activePath={files.activePath}
              activeContent={!files.file?.binary ? files.file?.content ?? null : null}
              activeBinary={Boolean(files.file?.binary)}
              onResizeStart={startChatResize}
              workspaceName={files.info?.name ?? null}
              workspaceRoot={files.info?.root ?? null}
              gitBranch={git?.branch ?? files.info?.git?.branch ?? null}
              changedFiles={git?.files.map((file) => ({ path: file.path, status: file.status })) ?? []}
              dirty={Boolean(files.file?.dirty)}
              onOpenChangedFile={(path) => openGitDiff(path, "worktree")}
              onShowGit={() => setSidebarTab("git")}
              readEditorSelection={currentEditorSelection}
              readTerminalSelection={currentTerminalSelection}
            />
          ) : null}
        </div>
        <div className="ws-statusbar" aria-label="工作区状态">
          <div className="ws-status-group">
            <span className="ws-status-item" title={branch ? `当前分支 ${branch}` : "未检测到 Git 分支"}>
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
                <circle cx="6" cy="6" r="2.2" />
                <circle cx="6" cy="18" r="2.2" />
                <circle cx="18" cy="12" r="2.2" />
                <path d="M6 8.2v7.6M8.2 6H14a4 4 0 0 1 4 4v.2" />
              </svg>
              {branch ?? "未连接 Git"}
            </span>
            <span className="ws-status-item" title="未提交的变更文件数">
              {git ? `${changed} 个变更` : "Git 不可用"}
            </span>
            {files.file?.dirty ? (
              <span className="ws-status-item is-warn" title="编辑器里有未保存的修改">
                未保存
              </span>
            ) : null}
          </div>
          <div className="ws-status-file" title={files.activePath ?? undefined}>
            {files.activePath ? relativeToRoot(files.activePath) : "未打开文件"}
          </div>
          {activeRun ? (
            <button
              className="ws-status-run"
              type="button"
              title="打开终端关联的 Agent Run"
              onClick={() => navigate("task-detail", activeRun.id)}
            >
              Run · {activeRun.question.slice(0, 24) || activeRun.id.slice(0, 8)} · {activeRun.status}
            </button>
          ) : null}
          <div className="ws-status-right">
            {files.activePath && !files.file?.binary ? (
              <>
                <span className="ws-status-item" title="编辑器光标位置">
                  {editorCursor ? `Ln ${editorCursor.line}, Col ${editorCursor.column}` : "Ln —, Col —"}
                </span>
                <span className="ws-status-item" title="当前文件语言">
                  {languageLabelOf(files.activePath)}
                </span>
                <span className="ws-status-item" title="文本文件按 UTF-8 读取与保存">
                  UTF-8
                </span>
              </>
            ) : null}
            <span
              className={`ws-status-item ws-status-device${nativeWorkspace ? "" : " is-warn"}`}
              title={
                nativeWorkspace
                  ? "文件、Git 与终端由本机设备执行"
                  : "浏览器预览模式，无法访问本机文件与终端"
              }
            >
              <i className={`ws-status-device-dot${service.state === "offline" ? " is-off" : ""}`} aria-hidden="true" />
              {nativeWorkspace ? "本机设备" : "浏览器模式"}
            </span>
          </div>
          <div className="ws-status-hints" aria-hidden="true">
            <span><kbd>⌘P</kbd> 快速打开</span>
            <span><kbd>⌘B</kbd> 文件</span>
            <span><kbd>⌘J</kbd> 终端</span>
          </div>
        </div>
        {ctxMenu ? (
          <WorkspaceContextMenu
            menu={ctxMenu}
            onOpen={() => {
              const path = ctxMenu.path;
              setCtxMenu(null);
              handleOpenFile(path);
            }}
            onNewFile={() => {
              setCreateDir(ctxMenu.path);
              setCreateDraft("");
              setCreating("file");
              setCtxMenu(null);
            }}
            onNewDir={() => {
              setCreateDir(ctxMenu.path);
              setCreateDraft("");
              setCreating("dir");
              setCtxMenu(null);
            }}
            onRename={() => {
              const path = ctxMenu.path;
              setRenamePath(path);
              setRenameDraft(path.split(/[\\/]/).filter(Boolean).pop() ?? "");
              setCtxMenu(null);
            }}
            onDelete={() => deleteNode(ctxMenu.path)}
            onCopyRelative={() => {
              const path = ctxMenu.path;
              setCtxMenu(null);
              copyRelativePath(path);
            }}
            onCopyAbsolute={() => {
              const path = ctxMenu.path;
              setCtxMenu(null);
              copyText(path);
            }}
            onReveal={() => {
              const path = ctxMenu.path;
              setCtxMenu(null);
              void workspaceApi
                .reveal(path)
                .catch((cause: unknown) => toast(messageOf(cause), "error"));
            }}
          />
        ) : null}
        {searchOpen ? (
          <div
            className="palette-mask open"
            onPointerDown={(event) => {
              if (event.target === event.currentTarget) setSearchOpen(false);
            }}
          >
            <div className="palette" role="dialog" aria-label="搜索工作区文件">
              <input
                autoFocus
                spellCheck={false}
                placeholder="搜索工作区文件…"
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && searchResults?.[0]) {
                    event.preventDefault();
                    openSearchResult(searchResults[0]);
                  }
                }}
              />
              <div className="palette-list">
                {!searchQuery.trim() ? (
                  <div className="palette-empty">输入文件名开始搜索</div>
                ) : searching ? (
                  <div className="palette-empty">搜索中…</div>
                ) : searchResults && searchResults.length > 0 ? (
                  searchResults.map((hit) => (
                    <button
                      className="palette-item"
                      type="button"
                      key={hit.path}
                      title={hit.path}
                      onClick={() => openSearchResult(hit)}
                    >
                      <span className="palette-ico">
                        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
                          {hit.kind === "dir" ? (
                            <path d="M3 6h7l2 2h9v11H3z" />
                          ) : (
                            <>
                              <path d="M6 3h8l4 4v14H6z" />
                              <path d="M14 3v4h4" />
                            </>
                          )}
                        </svg>
                      </span>
                      <span className="palette-label">{hit.name}</span>
                      <span className="tag">{relativeToRoot(hit.path)}</span>
                    </button>
                  ))
                ) : (
                  <div className="palette-empty">没有匹配的文件</div>
                )}
              </div>
              <div className="palette-foot">
                <span>
                  <kbd>↵</kbd> 打开
                </span>
                <span>
                  <kbd>Esc</kbd> 关闭
                </span>
              </div>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
