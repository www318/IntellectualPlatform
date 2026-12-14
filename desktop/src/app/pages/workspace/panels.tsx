import { Fragment, useState, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent as ReactMouseEvent, type PointerEvent as ReactPointerEvent, type RefObject } from "react";

import type {
  ChangeDigestDetail,
  ChangeDigestRecord,
  ChangeReviewCoverage,
  ChangeReviewRecord,
  CodeReviewResult,
  ModelProfile,
} from "../../../types";
import type {
  GitBlame,
  GitBranch,
  GitCheckpoint,
  GitCommit,
  GitCommitDetail,
  GitDiff,
  GitFile,
  GitPullRequest,
  GitRemote,
  GitStash,
  GitStatus,
  GitTag,
  GitWorktree,
  WorkspaceInfo,
} from "../../../workspace";
import { ReviewView } from "./ReviewView";
import type { ReviewBatch, ReviewFailure, ReviewInput, ReviewPhase } from "./review";
import {
  BrowserAgentPage,
  BrowserBookmarksPage,
  BrowserDownloadsPage,
  BrowserEgressPage,
  BrowserHistoryPage,
  BrowserNavIntegrity,
  BrowserNewTab,
  BrowserSettingsPage,
  BrowserTasksPage,
} from "./BrowserPages";
import type {
  BrowserAuditEntry,
  BrowserBookmark,
  BrowserDownload,
  BrowserHistoryEntry,
  BrowserSettings,
  BrowserSnapshot,
  BrowserTabView,
  BrowserTaskSummary,
  BrowserTaskView,
  BrowserView,
  EgressLogEntry,
  NavIntegrity,
} from "../../../browser";
import { displayUrl } from "../../../browser";
import { BlamePanel, CommitDetailPanel, FileHistoryPanel } from "./panels/git-detail";
import { BranchSelect, ConflictBlock, GitFileRow, RemoteBar } from "./panels/git-controls";
import {
  BranchesBody,
  CheckpointsBody,
  GIT_TOOL_GROUPS,
  GIT_TOOL_LABELS,
  GIT_TOOL_UNITS,
  GIT_TOOLS,
  HistoryBody,
  TagsBody,
  WorktreesBody,
} from "./panels/git-history";
import { RemoteBody, StashBody } from "./panels/git-remote";
import { Button, EmptyState, ErrorState, LoadingState } from "../../ui";
import {
  BinaryDiffBody,
  BinaryFileBody,
  GitChip,
  SidePanelHead,
  type DiffStats,
  type GitSectionKey,
  type OpenFileState,
  type TerminalTabState,
} from "./panels/shared";

export * from "./panels/shared";
export * from "./panels/files";
export * from "./panels/git-history";
export * from "./panels/git-remote";
export * from "./panels/git-controls";
export * from "./panels/git-detail";
export interface GitPanelProps {
  info: WorkspaceInfo;
  git: GitStatus | null;
  gitLoading: boolean;
  gitError: string | null;
  branches: GitBranch[] | null;
  history: GitCommit[];
  switchingBranch: boolean;
  commitMessage: string;
  committing: boolean;
  gitBusyPath: string | null;
  diffPath: string | null;
  diffMode: "head" | "worktree" | "staged" | "commit";
  tags: GitTag[];
  stashes: GitStash[];
  commitDetailHash: string | null;
  tagBusy: string | null;
  stashBusy: number | null;
  sections: Record<GitSectionKey, boolean>;
  tagDraft: string;
  tagMessageDraft: string;
  stashMessage: string;
  stashPushing: boolean;
  changed: number;
  onSelectTab(tab: "files" | "git"): void;
  onResizeStart(event: ReactMouseEvent<HTMLButtonElement>): void;
  onRefresh(): void;
  remoteCount: number;
  toolError: string | null;
  branchError: string | null;
  remotes: GitRemote[];
  remoteError: string | null;
  remoteNameDraft: string;
  remoteUrlDraft: string;
  remoteFormError: string | null;
  remoteBusy: string | null;
  prBase: string;
  prPreview: GitPullRequest | null;
  prLoading: boolean;
  prError: string | null;
  onRemoteNameChange(value: string): void;
  onRemoteUrlChange(value: string): void;
  onRemoteAdd(): void;
  onRemoteRemove(remote: GitRemote): void;
  onRemoteRefresh(): void;
  onPrBaseChange(value: string): void;
  onPrPreview(): void;
  onPrOpen(): void;
  reviewOpen: boolean;
  reviewPhase: ReviewPhase;
  reviewPrep: ReviewInput | null;
  reviewBatches: ReviewBatch[];
  reviewBatchIndex: number;
  onReviewBatchChange(index: number): void;
  reviewBatchRun: { done: number; total: number } | null;
  reviewCombined: CodeReviewResult | null;
  onReviewRunAll(): void;
  onReviewStopRun(): void;
  onReviewRetryBatch(index: number): void;
  reviewHistory: ChangeDigestRecord[];
  reviewHistoryLoading: boolean;
  reviewHistoryError: string | null;
  reviewHistoryDetail: ChangeDigestDetail | null;
  reviewHistoryCoverage: ChangeReviewCoverage | null;
  onRefreshReviewHistory(): void;
  onOpenReviewHistory(entry: ChangeDigestRecord): void;
  onRetryReviewHistory(review: ChangeReviewRecord): void;
  onDeleteReviewHistory(entry: ChangeDigestRecord): void;
  reviewResult: CodeReviewResult | null;
  reviewError: ReviewFailure | null;
  reviewStale: boolean;
  reviewModels: ModelProfile[] | null;
  reviewModelsError: string | null;
  reviewModelId: string;
  reviewBlockReason: string;
  onToggleReview(): void;
  onReviewModelChange(value: string): void;
  onReloadReviewModels(): void;
  onReviewPrepare(): void;
  onReviewStart(): void;
  onOpenReviewFile(path: string): void;
  onToggleSection(key: GitSectionKey): void;
  onClosePanel?(): void;
  onOpenDiff(path: string, mode: "head" | "worktree" | "staged"): void;
  onStage(path: string): void;
  onUnstage(path: string): void;
  onStageAll(): void;
  onUnstageAll(): void;
  onDiscard(file: GitFile): void;
  onCommit(): void;
  onCommitMessageChange(value: string): void;
  onBranchSwitch(name: string): void;
  onCommitOpen(hash: string): void;
  onTagDelete(name: string): void;
  onTagDraftChange(value: string): void;
  onTagMessageChange(value: string): void;
  onTagCreate(): void;
  onStashView(index: number): void;
  onStashPop(index: number): void;
  onStashDrop(index: number): void;
  onStashMessageChange(value: string): void;
  onStashPush(): void;
  worktrees: GitWorktree[];
  checkpoints: GitCheckpoint[];
  worktreePath: string;
  worktreeBranch: string;
  worktreeBusy: boolean;
  worktreeRemoving: string | null;
  checkpointMessage: string;
  checkpointBusy: boolean;
  checkpointRestoring: string | null;
  onWorktreePathChange(value: string): void;
  onWorktreeBranchChange(value: string): void;
  onWorktreeCreate(): void;
  onWorktreeRemove(worktree: GitWorktree): void;
  onCheckpointMessageChange(value: string): void;
  onCheckpointCreate(): void;
  onCheckpointRestore(checkpoint: GitCheckpoint): void;
  /** 同步 / 冲突 / 变基动作的忙碌键，同一时刻只允许一个。 */
  gitActionBusy: string | null;
  hasRemote: boolean;
  onFetch(): void;
  onPull(): void;
  onPush(): void;
  onResolveConflict(path: string, side: "ours" | "theirs" | "mark"): void;
  onAbortMerge(): void;
  onAbortRebase(): void;
  onContinueRebase(): void;
  onSuggestCommit(): void;
}

export function GitPanel(props: GitPanelProps) {
  const files = props.git?.files ?? [];
  const conflicts = props.git?.conflicts ?? [];
  const staged = files.filter((file) => file.staged && !file.conflicted);
  const unstaged = files.filter(
    (file) => !file.conflicted && (file.unstaged || file.untracked),
  );
  const merging = props.git?.merging ?? false;
  const rebasing = props.git?.rebasing ?? false;
  const branches = props.branches ?? [];
  const currentBranch = props.git?.branch || props.info.git?.branch || "";
  const canCommit =
    !props.committing && !rebasing && conflicts.length === 0 && (staged.length > 0 || merging);
  const counts: Record<GitSectionKey, number> = {
    history: props.history.length,
    branches: branches.length,
    tags: props.tags.length,
    remote: props.remoteCount,
    stash: props.stashes.length,
    worktrees: props.worktrees.length,
    checkpoints: props.checkpoints.length,
  };
  const openTool = GIT_TOOLS.find((tool) => props.sections[tool.key])?.key ?? null;

  let body;
  if (!props.info.git) {
    body = (
      <EmptyState
        title="当前工作区不是 Git 仓库"
        description="Git 操作已禁用。打开一个包含 .git 的目录后，这里会显示变更、分支与历史。"
      />
    );
  } else if (props.gitLoading && !props.git) {
    body = <LoadingState label="正在读取变更" rows={3} />;
  } else if (props.gitError) {
    body = <ErrorState message={props.gitError} retry={props.onRefresh} retryLabel="重新读取" />;
  } else if (files.length === 0) {
    body = merging ? (
      <EmptyState title="合并冲突已全部解决" description="冲突文件都已处理，可以直接完成合并提交。" />
    ) : (
      <EmptyState title="工作区干净" description="没有未提交的变更。修改文件后，变更会出现在这里。" />
    );
  } else {
    body = (
      <>
        <ConflictBlock
          conflicts={conflicts}
          rebasing={rebasing}
          busy={props.gitActionBusy}
          onResolve={props.onResolveConflict}
          onAbortMerge={props.onAbortMerge}
        />
        <div className="ws-git-group">
          <div className="ws-git-group-head">
            已暂存<span>{staged.length}</span>
            {staged.length ? (
              <button
                className="ws-git-group-action"
                type="button"
                disabled={Boolean(props.gitBusyPath)}
                onClick={props.onUnstageAll}
              >
                全部取消暂存
              </button>
            ) : null}
          </div>
          {staged.length ? (
            staged.map((file) => (
              <GitFileRow
                key={`staged:${file.path}`}
                file={file}
                side="index"
                active={props.diffPath === file.path && props.diffMode === "staged"}
                busy={props.gitBusyPath === file.path}
                onOpen={props.onOpenDiff}
                onStage={props.onStage}
                onUnstage={props.onUnstage}
                onDiscard={props.onDiscard}
              />
            ))
          ) : (
            <div className="ws-git-group-empty">暂无已暂存文件</div>
          )}
        </div>
        <div className="ws-git-group">
          <div className="ws-git-group-head">
            未暂存<span>{unstaged.length}</span>
            {unstaged.length ? (
              <button
                className="ws-git-group-action"
                type="button"
                disabled={Boolean(props.gitBusyPath)}
                onClick={props.onStageAll}
              >
                全部暂存
              </button>
            ) : null}
          </div>
          {unstaged.length ? (
            unstaged.map((file) => (
              <GitFileRow
                key={`worktree:${file.path}`}
                file={file}
                side="worktree"
                active={props.diffPath === file.path && props.diffMode === "worktree"}
                busy={props.gitBusyPath === file.path}
                onOpen={props.onOpenDiff}
                onStage={props.onStage}
                onUnstage={props.onUnstage}
                onDiscard={props.onDiscard}
              />
            ))
          ) : (
            <div className="ws-git-group-empty">暂无未暂存文件</div>
          )}
        </div>
      </>
    );
  }

  let toolBody = null;
  if (openTool === "history") {
    toolBody = (
      <HistoryBody
        history={props.history}
        commitDetailHash={props.commitDetailHash}
        onOpen={props.onCommitOpen}
      />
    );
  } else if (openTool === "branches") {
    toolBody = (
      <BranchesBody
        branches={branches}
        switchingBranch={props.switchingBranch}
        rebasing={rebasing}
        onSwitch={props.onBranchSwitch}
      />
    );
  } else if (openTool === "tags") {
    toolBody = (
      <TagsBody
        tags={props.tags}
        tagBusy={props.tagBusy}
        tagDraft={props.tagDraft}
        tagMessageDraft={props.tagMessageDraft}
        onDraftChange={props.onTagDraftChange}
        onMessageChange={props.onTagMessageChange}
        onCreate={props.onTagCreate}
        onDelete={props.onTagDelete}
      />
    );
  } else if (openTool === "remote") {
    toolBody = (
      <RemoteBody
        remotes={props.remotes}
        remoteError={props.remoteError}
        nameDraft={props.remoteNameDraft}
        urlDraft={props.remoteUrlDraft}
        busy={props.remoteBusy}
        formError={props.remoteFormError}
        prBase={props.prBase}
        branches={branches}
        prPreview={props.prPreview}
        prLoading={props.prLoading}
        prError={props.prError}
        onNameChange={props.onRemoteNameChange}
        onUrlChange={props.onRemoteUrlChange}
        onAdd={props.onRemoteAdd}
        onRemove={props.onRemoteRemove}
        onRefresh={props.onRemoteRefresh}
        onPrBaseChange={props.onPrBaseChange}
        onPrPreview={props.onPrPreview}
        onPrOpen={props.onPrOpen}
      />
    );
  } else if (openTool === "stash") {
    toolBody = (
      <StashBody
        stashes={props.stashes}
        stashBusy={props.stashBusy}
        stashMessage={props.stashMessage}
        stashPushing={props.stashPushing}
        onView={props.onStashView}
        onPop={props.onStashPop}
        onDrop={props.onStashDrop}
        onMessageChange={props.onStashMessageChange}
        onPush={props.onStashPush}
      />
    );
  } else if (openTool === "worktrees") {
    toolBody = (
      <WorktreesBody
        worktrees={props.worktrees}
        pathDraft={props.worktreePath}
        branchDraft={props.worktreeBranch}
        busy={props.worktreeBusy}
        removing={props.worktreeRemoving}
        onPathChange={props.onWorktreePathChange}
        onBranchChange={props.onWorktreeBranchChange}
        onCreate={props.onWorktreeCreate}
        onRemove={props.onWorktreeRemove}
      />
    );
  } else if (openTool === "checkpoints") {
    toolBody = (
      <CheckpointsBody
        checkpoints={props.checkpoints}
        message={props.checkpointMessage}
        busy={props.checkpointBusy}
        restoring={props.checkpointRestoring}
        onMessageChange={props.onCheckpointMessageChange}
        onCreate={props.onCheckpointCreate}
        onRestore={props.onCheckpointRestore}
      />
    );
  }

  const commitNote = conflicts.length
    ? "先解决合并冲突再提交"
    : merging
      ? "合并提交会包含当前合并结果"
      : staged.length === 0
        ? "提交只包含已暂存内容，先暂存文件再提交"
        : `提交只包含已暂存的 ${staged.length} 个文件`;

  return (
    <aside className="ws-file-panel">
      <SidePanelHead
        active="git"
        changed={props.changed}
        onSelectTab={props.onSelectTab}
        onClosePanel={props.onClosePanel}
      />
      <div className="ws-git-head">
        {props.info.git ? (
          <BranchSelect
            branches={branches}
            currentBranch={currentBranch}
            switchingBranch={props.switchingBranch}
            error={props.branchError}
            onSwitch={props.onBranchSwitch}
          />
        ) : (
          <span className="ws-git-branch" title="当前工作区没有 Git 仓库">
            不是 Git 仓库
          </span>
        )}
        <span className="ws-git-count">
          {props.info.git ? `${files.length} 个变更` : "Git 不可用"}
        </span>
        <button
          className="ws-git-head-btn"
          type="button"
          disabled={props.gitLoading || !props.info.git}
          title="刷新 Git 状态、分支和工具列表"
          onClick={props.onRefresh}
        >
          {props.gitLoading ? "刷新中…" : "刷新"}
        </button>
        <button
          className={`ws-git-head-btn ws-git-review${props.reviewOpen ? " active" : ""}`}
          type="button"
          disabled={!props.reviewOpen && Boolean(props.reviewBlockReason)}
          title={
            props.reviewOpen
              ? "返回变更列表"
              : props.reviewBlockReason || "审阅当前未提交的变更"
          }
          onClick={props.onToggleReview}
        >
          AI 审阅
        </button>
      </div>
      {props.info.git ? (
        <>
          <div className="ws-git-tools">
            {GIT_TOOL_GROUPS.map((group) => (
              <div className="ws-git-tool-group" key={group.label}>
                <span className="ws-git-tool-group-label">{group.label}</span>
                {group.keys.map((key) => (
                  <button
                    key={key}
                    className={`ws-git-tool${openTool === key ? " active" : ""}`}
                    type="button"
                    title={`${counts[key]} ${GIT_TOOL_UNITS[key]}`}
                    onClick={() => props.onToggleSection(key)}
                  >
                    {GIT_TOOL_LABELS[key]}
                    <span>{counts[key]}</span>
                  </button>
                ))}
              </div>
            ))}
          </div>
          {props.reviewOpen ? (
            <ReviewView
              phase={props.reviewPhase}
              prep={props.reviewPrep}
              batches={props.reviewBatches}
              batchIndex={props.reviewBatchIndex}
              onBatchChange={props.onReviewBatchChange}
              batchRun={props.reviewBatchRun}
              combined={props.reviewCombined}
              onRunAll={props.onReviewRunAll}
              onStopRun={props.onReviewStopRun}
              onRetryBatch={props.onReviewRetryBatch}
              history={props.reviewHistory}
              historyLoading={props.reviewHistoryLoading}
              historyError={props.reviewHistoryError}
              historyDetail={props.reviewHistoryDetail}
              historyCoverage={props.reviewHistoryCoverage}
              onRefreshHistory={props.onRefreshReviewHistory}
              onOpenHistory={props.onOpenReviewHistory}
              onRetryHistory={props.onRetryReviewHistory}
              onDeleteHistory={props.onDeleteReviewHistory}
              result={props.reviewResult}
              error={props.reviewError}
              stale={props.reviewStale}
              models={props.reviewModels}
              modelsError={props.reviewModelsError}
              modelId={props.reviewModelId}
              onModelChange={props.onReviewModelChange}
              onReloadModels={props.onReloadReviewModels}
              onPrepare={props.onReviewPrepare}
              onStart={props.onReviewStart}
              onOpenFile={props.onOpenReviewFile}
              onClose={props.onToggleReview}
            />
          ) : openTool ? (
            <div className="ws-git-tool-view">
              <div className="ws-git-tool-view-head">
                <strong>{GIT_TOOL_LABELS[openTool]}</strong>
                <button
                  className="ws-git-back"
                  type="button"
                  onClick={() => props.onToggleSection(openTool)}
                >
                  ← 返回变更
                </button>
              </div>
              {props.gitLoading ? (
                <div className="ws-git-tool-status">正在刷新 Git 数据…</div>
              ) : null}
              {props.gitError ? (
                <div className="ws-git-tool-error">
                  读取失败：{props.gitError}
                </div>
              ) : null}
              {props.toolError ? (
                <div className="ws-git-tool-error">
                  读取失败：{props.toolError}
                </div>
              ) : null}
              {openTool === "branches" && props.branchError ? (
                <div className="ws-git-tool-error">
                  分支列表读取失败：{props.branchError}；点上方「刷新」重试。
                </div>
              ) : null}
              <div className="ws-git-tool-panel">{toolBody}</div>
            </div>
          ) : (
            <>
              {rebasing ? (
                <div className="ws-git-rebase">
                  <span>
                    变基进行中{conflicts.length ? `，还有 ${conflicts.length} 个文件待解决` : ""}。
                  </span>
                  <button
                    className="ws-git-op"
                    type="button"
                    disabled={conflicts.length > 0 || Boolean(props.gitActionBusy)}
                    onClick={props.onContinueRebase}
                  >
                    {props.gitActionBusy === "rebase-continue" ? "继续中…" : "继续变基"}
                  </button>
                  <button
                    className="ws-git-op danger"
                    type="button"
                    disabled={Boolean(props.gitActionBusy)}
                    onClick={props.onAbortRebase}
                  >
                    中止变基
                  </button>
                </div>
              ) : null}
              <div className="ws-git-files">{body}</div>
              {props.git ? (
                <RemoteBar
                  git={props.git}
                  hasRemote={props.hasRemote}
                  remoteError={props.remoteError}
                  busy={props.gitActionBusy}
                  onFetch={props.onFetch}
                  onPull={props.onPull}
                  onPush={props.onPush}
                />
              ) : null}
              {props.git ? (
                rebasing ? (
                  <div className="ws-git-commit">
                    <div className="ws-git-commit-note">变基进行中，提交由「继续变基」完成。</div>
                  </div>
                ) : (
                  <div className="ws-git-commit">
                    <div className="ws-git-commit-note">{commitNote}</div>
                    <div className="ws-git-commit-head">
                      <span>提交说明</span>
                      <button
                        className="ws-git-suggest"
                        type="button"
                        disabled={staged.length === 0 || Boolean(props.gitActionBusy)}
                        onClick={props.onSuggestCommit}
                        title="按仓库规范从暂存内容生成提交说明"
                      >
                        {props.gitActionBusy === "suggest" ? "生成中…" : "按规范生成"}
                      </button>
                    </div>
                    <textarea
                      className="ws-git-commit-input"
                      rows={2}
                      placeholder="提交说明（⌘Enter 提交）"
                      spellCheck={false}
                      value={props.commitMessage}
                      onChange={(event) => props.onCommitMessageChange(event.target.value)}
                      onKeyDown={(event) => {
                        if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
                          event.preventDefault();
                          props.onCommit();
                        }
                      }}
                    />
                    <button
                      className="ws-git-commit-btn"
                      type="button"
                      disabled={!canCommit}
                      onClick={props.onCommit}
                    >
                      {props.committing
                        ? "提交中…"
                        : staged.length
                          ? `提交 ${staged.length} 个文件`
                          : merging
                            ? "完成合并提交"
                            : "提交"}
                    </button>
                  </div>
                )
              ) : null}
            </>
          )}
        </>
      ) : (
        <div className="ws-git-files">{body}</div>
      )}
      <button
        className="ws-file-resize"
        type="button"
        data-resize="files"
        title="拖动调整目录宽度"
        aria-label="调整目录宽度"
        onMouseDown={props.onResizeStart}
      />
    </aside>
  );
}

/* ---------------- 编辑器 ---------------- */


export interface EditorPanelProps {
  info: WorkspaceInfo;
  activePath: string | null;
  file: OpenFileState | null;
  fileLoading: boolean;
  fileError: string | null;
  git: GitStatus | null;
  history: GitCommit[];
  diff: GitDiff | null;
  diffPath: string | null;
  diffMode: "head" | "worktree" | "staged" | "commit";
  diffCommit: string | null;
  diffLoading: boolean;
  diffError: string | null;
  diffStats: DiffStats | null;
  stashView: { index: number; text: string } | null;
  stashViewLoading: boolean;
  stashViewError: string | null;
  commitDetail: GitCommitDetail | null;
  commitDetailHash: string | null;
  commitDetailLoading: boolean;
  commitDetailError: string | null;
  onRetryCommitDetail(): void;
  diffOrigin: "detail" | "fileHistory";
  onRetryDiff(): void;
  fileHistory: GitCommit[] | null;
  fileHistoryPath: string | null;
  fileHistoryLoading: boolean;
  fileHistoryError: string | null;
  blame: GitBlame | null;
  blamePath: string | null;
  blameLoading: boolean;
  blameError: string | null;
  monacoHostRef: RefObject<HTMLDivElement | null>;
  onCloseTab(): void;
  onCloseDiff(): void;
  onCloseStash(): void;
  onCloseCommitDetail(): void;
  onOpenCommitFile(path: string): void;
  onOpenFileHistory(path: string): void;
  onCloseFileHistory(): void;
  onRetryFileHistory(): void;
  onOpenFileHistoryCommit(hash: string): void;
  onOpenBlame(path: string): void;
  onCloseBlame(): void;
  onRetryBlame(): void;
}

export function EditorPanel(props: EditorPanelProps) {
  const stashMode =
    props.stashView !== null || props.stashViewLoading || props.stashViewError !== null;
  const diffMode = props.diffPath !== null;
  if (!diffMode && !stashMode && props.commitDetailHash !== null) {
    return (
      <CommitDetailPanel
        detail={props.commitDetail}
        hash={props.commitDetailHash}
        loading={props.commitDetailLoading}
        error={props.commitDetailError}
        onClose={props.onCloseCommitDetail}
        onOpenFile={props.onOpenCommitFile}
        onRetry={props.onRetryCommitDetail}
      />
    );
  }
  if (!diffMode && !stashMode && props.fileHistoryPath !== null) {
    const path = props.fileHistoryPath;
    return <FileHistoryPanel path={path} commits={props.fileHistory} loading={props.fileHistoryLoading} error={props.fileHistoryError} onClose={props.onCloseFileHistory} onRetry={props.onRetryFileHistory} onOpenCommit={props.onOpenFileHistoryCommit} onOpenBlame={() => props.onOpenBlame(path)} />;
  }
  if (!diffMode && !stashMode && props.blamePath !== null) {
    const path = props.blamePath;
    return <BlamePanel path={path} blame={props.blame} loading={props.blameLoading} error={props.blameError} onClose={props.onCloseBlame} onRetry={props.onRetryBlame} onOpenHistory={() => props.onOpenFileHistory(path)} />;
  }

  const path = stashMode
    ? `stash@{${props.stashView?.index ?? 0}}`
    : diffMode
      ? props.diffPath
      : props.activePath;
  const dirty = !diffMode && !stashMode && props.file?.dirty === true;
  const diffStatus = diffMode
    ? props.diff?.status ??
      props.git?.files.find((file) => file.path === props.diffPath)?.status ??
      null
    : null;
  const diffCommitShort =
    props.diffMode === "commit" && props.diffCommit
      ? props.history.find((commit) => commit.hash === props.diffCommit)?.short ??
        props.diffCommit.slice(0, 8)
      : "";
  const commitInfo = props.diffCommit
    ? props.history.find((commit) => commit.hash === props.diffCommit) ?? props.commitDetail?.commit ?? null
    : null;
  const diffBase = commitInfo?.parents[0]?.slice(0, 8) ?? "空树";
  const diffLabel =
    props.diffMode === "staged"
      ? "已暂存的更改"
      : props.diffMode === "commit"
        ? `提交 ${diffCommitShort} · 基线 ${diffBase}`
        : props.diffMode === "head"
          ? "未提交的更改（相对 HEAD）"
          : "未暂存的更改";

  const fileName = path ? (path.split("/").filter(Boolean).pop() ?? path) : "";
  const rootName = props.info.root.split("/").filter(Boolean).pop() ?? "";
  const segments = path ? path.split("/").filter(Boolean) : [];
  if (rootName) segments.unshift(rootName);
  const crumbs = segments.map((part, index, parts) => {
    const last = index === parts.length - 1;
    return (
      <Fragment key={`${part}-${index}`}>
        {index > 0 ? <span className="ws-crumb-sep">&gt;</span> : null}
        <span className={`ws-crumb${last ? " file" : ""}`}>{part}</span>
      </Fragment>
    );
  });

  let actions = null;
  if (stashMode) {
    actions = (
      <button className="btn sm" type="button" title="返回编辑（Esc）" onClick={props.onCloseStash}>
        返回编辑
      </button>
    );
  } else if (diffMode) {
    actions = (
      <button className="btn sm" type="button" title="关闭 Diff（Esc）" onClick={props.onCloseDiff}>
        {props.diffMode === "commit" ? (props.diffOrigin === "fileHistory" ? "返回文件历史" : "返回提交详情") : "返回编辑"}
      </button>
    );
  } else if (props.info.git && props.activePath) {
    actions = (
      <>
        <button className="btn sm" type="button" title="查看该文件的提交历史" onClick={() => props.onOpenFileHistory(props.activePath!)}>
          历史
        </button>
        <button className="btn sm" type="button" title="逐行查看提交与作者" onClick={() => props.onOpenBlame(props.activePath!)}>
          Blame
        </button>
      </>
    );
  }

  let body;
  if (stashMode) {
    if (props.stashViewLoading) {
      body = <div className="ws-placeholder"><LoadingState label="正在读取暂存内容" rows={5} /></div>;
    } else if (props.stashViewError) {
      body = (
        <div className="ws-placeholder">
          <ErrorState message={props.stashViewError} />
        </div>
      );
    } else {
      body = <div className="ws-monaco" ref={props.monacoHostRef} />;
    }
  } else if (diffMode) {
    const chars = props.diff ? props.diff.original.length + props.diff.modified.length : 0;
    if (props.diffLoading) {
      body = <div className="ws-placeholder"><LoadingState label="正在读取差异" rows={5} /></div>;
    } else if (props.diffError) {
      body = (
        <div className="ws-placeholder">
          <ErrorState message={props.diffError} retry={props.onRetryDiff} retryLabel="重新读取差异" />
        </div>
      );
    } else if (props.diff?.binary) {
      body = <BinaryDiffBody diff={props.diff} />;
    } else if (chars > 4_000_000) {
      body = (
        <div className="ws-placeholder">
          <EmptyState
            title="差异内容过大"
            description="原始与当前内容合计超过 400 万字符，已跳过 Diff 渲染以避免界面卡顿。"
          />
        </div>
      );
    } else {
      body = <div className="ws-monaco" ref={props.monacoHostRef} />;
    }
  } else if (props.fileLoading) {
    body = <div className="ws-placeholder"><LoadingState label="正在读取文件" rows={6} /></div>;
  } else if (props.fileError) {
    body = (
      <div className="ws-placeholder">
        <ErrorState title="无法打开文件" message={props.fileError} />
      </div>
    );
  } else if (!props.activePath) {
    body = (
      <div className="ws-placeholder">
        <EmptyState
          title="选择一个文件开始"
          description="从左侧文件树或搜索结果打开文件；⌘P 快速打开，⌘S 保存到本地工作区。"
        />
      </div>
    );
  } else if (props.file?.binary) {
    body = (
      <div className="ws-placeholder">
        <BinaryFileBody file={props.file} path={props.activePath} />
      </div>
    );
  } else if (props.file) {
    body = <div className="ws-monaco" ref={props.monacoHostRef} />;
  } else {
    body = (
      <div className="ws-placeholder">
        <EmptyState title="没有可编辑的内容" description="重新从左侧文件树选择一个文本文件；二进制文件只提供预览。" />
      </div>
    );
  }

  return (
    <section className="panel ws-editor">
      <div className="ws-editor-head">
        {path ? (
          <div className="ws-file-tabs">
            <div className="ws-file-tab" title={path}>
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} aria-hidden="true">
                <path d="M6 3h8l4 4v14H6z" />
                <path d="M14 3v4h4" />
              </svg>
              <span className="ws-file-tab-name">{fileName}</span>
              {dirty ? <span className="ws-dirty" title="有未保存的修改" /> : null}
              <button
                className="ws-file-tab-close"
                type="button"
                title="关闭"
                aria-label={`关闭 ${fileName}`}
                onClick={props.onCloseTab}
              >
                ×
              </button>
            </div>
          </div>
        ) : null}
        <div className="ws-editor-bar">
          <div className="ws-editor-title">
            {path ? (
              <span className="ws-crumbs" title={path}>
                {crumbs}
              </span>
            ) : null}
            {stashMode ? (
              <span className="chip brand">Stash 补丁</span>
            ) : diffMode ? (
              <>
                <span className="chip">{diffLabel}</span>
                {diffStatus ? <GitChip status={diffStatus} /> : null}
                {props.diffMode === "commit" && diffStatus === "deleted" ? <span className="ws-diff-note">此文件在所选提交中已删除，当前侧为空。</span> : null}
                {props.diffMode === "commit" && diffStatus === "renamed" ? <span className="ws-diff-note">重命名提交：比较旧路径与新路径内容。</span> : null}
                {!props.diff?.binary ? (
                  <>
                    <span className="ws-diff-stats">
                      {props.diffStats ? (
                        <>
                          <span className="add">+{props.diffStats.added}</span>
                          <span className="del">−{props.diffStats.removed}</span>
                        </>
                      ) : (
                        "统计中…"
                      )}
                    </span>
                    <span className="ws-diff-hunks">
                      {props.diffStats ? `${props.diffStats.hunks} 处` : ""}
                    </span>
                  </>
                ) : null}
              </>
            ) : null}
          </div>
          <div className="ws-editor-actions">
            {!stashMode && !diffMode && props.file && !props.file.binary && !props.fileLoading && !props.fileError && (
              <div className="ws-file-commands" role="group" aria-label="编辑文件">
                {([["selectAll", "全选", "全选"], ["undo", "撤销", "↶"], ["redo", "重做", "↷"]] as const)
                  .map(([command, label, icon]) => (
                    <button key={command} type="button" className="btn sm" aria-label={label} title={label}
                      onClick={async () => {
                        const host = props.monacoHostRef.current;
                        if (host) (await import("../../../editor")).runFileCommand(host, command);
                      }}>
                      {icon}
                    </button>
                  ))}
              </div>
            )}
            {actions}
          </div>
        </div>
      </div>
      <div className="ws-editor-body">{body}</div>
    </section>
  );
}

/* ---------------- 内嵌浏览器 ---------------- */

export interface BrowserPanelProps {
  tabs: BrowserTabView[];
  activeTab: BrowserTabView | null;
  closedCount: number;
  view: BrowserView;
  draft: string;
  loading: boolean;
  error: string | null;
  blocked: string | null;
  bookmarked: boolean;
  hostRef: RefObject<HTMLDivElement | null>;
  historyEntries: BrowserHistoryEntry[];
  historyQuery: string;
  historyLoading: boolean;
  bookmarks: BrowserBookmark[];
  downloads: BrowserDownload[];
  settings: BrowserSettings | null;
  settingsSaving: boolean;
  settingsSaved: boolean;
  snapshot: BrowserSnapshot | null;
  snapshotLoading: boolean;
  audit: BrowserAuditEntry[];
  tasks: BrowserTaskSummary[];
  activeTaskCount: number;
  selectedTaskId: string | null;
  taskDetail: BrowserTaskView | null;
  taskError: string | null;
  onSelectTask(id: string): void;
  onRefreshTasks(): void;
  onPauseTask(id: string): void;
  onResumeTask(id: string, acceptUncertain: boolean): void;
  onCancelTask(id: string): void;
  onApproveTask(id: string, decision: "approve" | "deny"): void;
  egressPort: number | null;
  egressEntries: EgressLogEntry[];
  egressError: string | null;
  onRefreshEgress(): void;
  navIntegrity: NavIntegrity | null;
  onRefreshNavIntegrity(): void;
  onDraftChange(value: string): void;
  onOpen(): void;
  onBack(): void;
  onForward(): void;
  onHome(): void;
  onReload(): void;
  onStop(): void;
  onNewTab(): void;
  onCloseTab(tabId: string): void;
  onReopenTab(): void;
  onSelectTab(tabId: string): void;
  onTogglePin(tabId: string): void;
  onMoveTab(from: number, to: number): void;
  onShowView(view: BrowserView): void;
  onClose(): void;
  onBookmarkToggle(): void;
  onHistoryQueryChange(value: string): void;
  onOpenHistory(url: string): void;
  onDeleteHistory(id: string): void;
  onClearHistory(): void;
  onRemoveBookmark(id: string): void;
  onCancelDownload(id: string): void;
  onRetryDownload(id: string): void;
  onSettingsChange(settings: BrowserSettings): void;
  onSaveSettings(): void;
  onRefreshSnapshot(): void;
  onRefreshAudit(): void;
  onDevtools(): void;
  onDismissError(): void;
  onDismissBlocked(): void;
}

const BROWSER_VIEWS: { key: BrowserView; label: string }[] = [
  { key: "history", label: "历史" },
  { key: "bookmarks", label: "书签" },
  { key: "downloads", label: "下载" },
  { key: "tasks", label: "任务" },
  { key: "egress", label: "网络出口" },
  { key: "settings", label: "设置" },
  { key: "agent", label: "Agent" },
];

export function BrowserPanel(props: BrowserPanelProps) {
  const activeUrl = props.activeTab?.url ?? "";
  const canBack = Boolean(props.activeTab?.canGoBack);
  const canForward = Boolean(props.activeTab?.canGoForward);
  const webVisible = props.view === "page" && Boolean(activeUrl);

  let body;
  if (webVisible) {
    body = <div className="ws-browser-host" ref={props.hostRef} />;
  } else if (props.view === "history") {
    body = (
      <BrowserHistoryPage
        entries={props.historyEntries}
        query={props.historyQuery}
        loading={props.historyLoading}
        onQueryChange={props.onHistoryQueryChange}
        onOpen={props.onOpenHistory}
        onDelete={props.onDeleteHistory}
        onClear={props.onClearHistory}
      />
    );
  } else if (props.view === "bookmarks") {
    body = (
      <BrowserBookmarksPage
        items={props.bookmarks}
        onOpen={props.onOpenHistory}
        onRemove={props.onRemoveBookmark}
      />
    );
  } else if (props.view === "downloads") {
    body = <BrowserDownloadsPage items={props.downloads} onCancel={props.onCancelDownload} onRetry={props.onRetryDownload} />;
  } else if (props.view === "tasks") {
    body = (
      <BrowserTasksPage
        tasks={props.tasks}
        activeCount={props.activeTaskCount}
        selectedId={props.selectedTaskId}
        detail={props.taskDetail}
        error={props.taskError}
        onSelect={props.onSelectTask}
        onRefresh={props.onRefreshTasks}
        onPause={props.onPauseTask}
        onResume={props.onResumeTask}
        onCancel={props.onCancelTask}
        onApprove={props.onApproveTask}
      />
    );
  } else if (props.view === "egress") {
    body = (
      <BrowserEgressPage
        port={props.egressPort}
        entries={props.egressEntries}
        error={props.egressError}
        onRefresh={props.onRefreshEgress}
      />
    );
  } else if (props.view === "settings") {
    body = (
      <BrowserSettingsPage
        settings={props.settings}
        saving={props.settingsSaving}
        saved={props.settingsSaved}
        onChange={props.onSettingsChange}
        onSave={props.onSaveSettings}
      />
    );
  } else if (props.view === "agent") {
    body = (
      <>
        <BrowserAgentPage
          tab={props.activeTab}
          snapshot={props.snapshot}
          snapshotLoading={props.snapshotLoading}
          audit={props.audit}
          error={props.error}
          onRefreshSnapshot={props.onRefreshSnapshot}
          onRefreshAudit={props.onRefreshAudit}
          onDevtools={props.onDevtools}
        />
        <BrowserNavIntegrity
          integrity={props.navIntegrity}
          onRefresh={props.onRefreshNavIntegrity}
        />
      </>
    );
  } else {
    body = (
      <BrowserNewTab
        draft={props.draft}
        onDraftChange={props.onDraftChange}
        onSearch={props.onOpen}
        recent={props.historyEntries}
        bookmarks={props.bookmarks}
        onOpen={props.onOpenHistory}
      />
    );
  }

  const tabStrip = (
    <div className="ws-browser-tabs">
      {props.tabs.map((tab, index) => (
        <div
          key={tab.id}
          className={`ws-browser-tab${tab.id === props.activeTab?.id ? " active" : ""}${
            tab.isPinned ? " pinned" : ""
          }`}
          title={tab.title || tab.url || "新标签页"}
          draggable
          onDragStart={(event) => event.dataTransfer.setData("text/plain", String(index))}
          onDragOver={(event) => event.preventDefault()}
          onDrop={(event) => {
            event.preventDefault();
            const from = Number(event.dataTransfer.getData("text/plain"));
            if (Number.isFinite(from)) props.onMoveTab(from, index);
          }}
          onClick={() => props.onSelectTab(tab.id)}
          onAuxClick={(event) => {
            if (event.button === 1) props.onCloseTab(tab.id);
          }}
        >
          {tab.loading ? (
            <span className="ws-browser-tab-spinner" aria-hidden="true" />
          ) : (
            <span className="ws-browser-tab-dot" aria-hidden="true" />
          )}
          <span className="ws-browser-tab-title">
            {tab.title || displayUrl(tab.url) || "新标签页"}
          </span>
          <button
            className="ws-browser-tab-pin"
            type="button"
            title={tab.isPinned ? "取消固定" : "固定标签页"}
            aria-label={tab.isPinned ? "取消固定标签页" : "固定标签页"}
            aria-pressed={tab.isPinned}
            onClick={(event) => {
              event.stopPropagation();
              props.onTogglePin(tab.id);
            }}
          >
            {tab.isPinned ? "•" : "◦"}
          </button>
          <button
            className="ws-browser-tab-close"
            type="button"
            title="关闭标签页"
            aria-label={`关闭标签页 ${tab.title || displayUrl(tab.url) || "新标签页"}`}
            onClick={(event) => {
              event.stopPropagation();
              props.onCloseTab(tab.id);
            }}
          >
            ×
          </button>
        </div>
      ))}
      <button className="ws-browser-tab-new" type="button" title="新建标签页" aria-label="新建标签页" onClick={props.onNewTab}>
        ＋
      </button>
      {props.closedCount > 0 ? (
        <button
          className="ws-browser-tab-new"
          type="button"
          title="恢复关闭的标签页"
          aria-label="恢复关闭的标签页"
          onClick={props.onReopenTab}
        >
          ↺
        </button>
      ) : null}
    </div>
  );

  return (
    <section className="panel ws-browser">
      {tabStrip}
      <div className="ws-browser-head">
        <button className="ws-browser-icon" type="button" title="后退" aria-label="后退" disabled={!canBack} onClick={props.onBack}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9}>
            <path d="M15 6l-6 6 6 6" />
          </svg>
        </button>
        <button
          className="ws-browser-icon"
          type="button"
          title="前进"
          aria-label="前进"
          disabled={!canForward}
          onClick={props.onForward}
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9}>
            <path d="M9 6l6 6-6 6" />
          </svg>
        </button>
        <button
          className="ws-browser-icon"
          type="button"
          title="主页"
          aria-label="主页"
          onClick={props.onHome}
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9}>
            <path d="M4 11l8-6 8 6" />
            <path d="M6 10v9h12v-9" />
          </svg>
        </button>
        <button
          className="ws-browser-icon"
          type="button"
          title="刷新当前页面"
          aria-label="刷新当前页面"
          disabled={!activeUrl}
          onClick={props.onReload}
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9}>
            <path d="M20 12a8 8 0 1 1-2.3-5.6" />
            <path d="M20 4v5h-5" />
          </svg>
        </button>
        <button
          className="ws-browser-icon"
          type="button"
          title="停止加载"
          aria-label="停止加载"
          disabled={!props.loading}
          onClick={props.onStop}
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9}>
            <path d="M6 6h12v12H6z" />
          </svg>
        </button>
        <input
          className="ws-browser-url"
          spellCheck={false}
          autoFocus
          aria-label="网址或搜索内容"
          placeholder="搜索或输入网址，例如 localhost:5173"
          value={props.draft}
          onChange={(event) => props.onDraftChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && props.draft.trim()) {
              event.preventDefault();
              props.onOpen();
            }
          }}
        />
        <button
          className="ws-browser-icon"
          type="button"
          title="打开（回车）"
          aria-label="打开网址"
          disabled={!props.draft.trim()}
          onClick={props.onOpen}
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9}>
            <path d="M5 12h14M13 6l6 6-6 6" />
          </svg>
        </button>
        <button
          className={`ws-browser-icon${props.bookmarked ? " on" : ""}`}
          type="button"
          title={props.bookmarked ? "取消收藏" : "收藏当前页面"}
          aria-label={props.bookmarked ? "取消收藏当前页面" : "收藏当前页面"}
          aria-pressed={props.bookmarked}
          disabled={!activeUrl}
          onClick={props.onBookmarkToggle}
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill={props.bookmarked ? "currentColor" : "none"} stroke="currentColor" strokeWidth={1.8}>
            <path d="M12 3.6l2.6 5.3 5.8.8-4.2 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8L3.6 9.7l5.8-.8z" />
          </svg>
        </button>
        <div className="ws-browser-views">
          {BROWSER_VIEWS.map((item) => (
            <button
              key={item.key}
              className={`ws-browser-view-btn${props.view === item.key ? " active" : ""}`}
              type="button"
              title={item.key === "agent" ? "AI 页面操作 · 需审批" : undefined}
              aria-pressed={props.view === item.key}
              onClick={() =>
                props.onShowView(
                  props.view === item.key ? (activeUrl ? "page" : "newtab") : item.key,
                )
              }
            >
              {item.label}
            </button>
          ))}
        </div>
        <button className="ws-browser-icon" type="button" title="关闭浏览器面板" aria-label="关闭浏览器面板" onClick={props.onClose}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9}>
            <path d="M6 6l12 12M18 6 6 18" />
          </svg>
        </button>
      </div>
      <div className="ws-browser-body">
        {props.error ? (
          <div className="ws-browser-banner danger" role="alert">
            <span>{props.error}</span>
            <button type="button" aria-label="关闭错误提示" onClick={props.onDismissError}>
              关闭
            </button>
          </div>
        ) : null}
        {props.blocked ? (
          <div className="ws-browser-banner warn" role="status">
            <span>已拦截：{props.blocked}</span>
            <button type="button" aria-label="关闭拦截提示" onClick={props.onDismissBlocked}>
              关闭
            </button>
          </div>
        ) : null}
        {body}
      </div>
    </section>
  );
}

/* ---------------- 终端 ---------------- */

export interface TerminalPanelProps {
  tabs: TerminalTabState[];
  activeId: string | null;
  starting: boolean;
  error: string | null;
  height: number;
  maximized: boolean;
  hostRef: RefObject<HTMLDivElement | null>;
  runs: { id: string; question: string; status: string }[];
  onToggleOpen(): void;
  onCloseAll(): void;
  onNew(): void;
  onSelectTab(id: string): void;
  onCloseTab(id: string): void;
  onClear(): void;
  onCopy(): void;
  onPaste(): void;
  onBindRun(runId: string | null): void;
  onOpenRun(runId: string): void;
  onToggleMax(): void;
  onResizeStart(event: ReactPointerEvent<HTMLDivElement>): void;
}

export function TerminalPanel(props: TerminalPanelProps) {
  const activeTab = props.tabs.find((tab) => tab.id === props.activeId) ?? null;
  const [view, setView] = useState<"terminal" | "runs">("terminal");

  function moveTabFocus(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    const tabs = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('[role="tab"]'));
    if (!tabs.length) return;
    event.preventDefault();
    const index = tabs.indexOf(document.activeElement as HTMLElement);
    let next = 0;
    if (event.key === "End") next = tabs.length - 1;
    else if (event.key === "ArrowRight") next = index < 0 ? 0 : (index + 1) % tabs.length;
    else if (event.key === "ArrowLeft") next = index < 0 ? tabs.length - 1 : (index - 1 + tabs.length) % tabs.length;
    const target = tabs[next];
    target.focus();
    const id = target.dataset.termTab;
    if (id) props.onSelectTab(id);
  }

  const tabs = props.tabs.length ? (
    <div className="ws-term-tabs" role="tablist" aria-label="终端标签" onKeyDown={moveTabFocus}>
      {props.tabs.map((tab) => (
        <div
          key={tab.id}
          className={`ws-term-tab${tab.id === props.activeId ? " active" : ""}${tab.exited ? " exited" : ""}`}
          title={tab.title}
          role="tab"
          aria-selected={tab.id === props.activeId}
          tabIndex={tab.id === props.activeId ? 0 : -1}
          data-term-tab={tab.id}
          onClick={() => {
            setView("terminal");
            props.onSelectTab(tab.id);
          }}
          onKeyDown={(event) => {
            if (event.key !== "Enter" && event.key !== " ") return;
            event.preventDefault();
            setView("terminal");
            props.onSelectTab(tab.id);
          }}
        >
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
            <path d="m5 8 4 4-4 4M12 16h7" />
          </svg>
          <span className="ws-term-tab-label">{tab.title}</span>
          <button
            className="ws-term-tab-close"
            type="button"
            title="关闭此终端"
            aria-label={`关闭终端 ${tab.title}`}
            onClick={(event) => {
              event.stopPropagation();
              props.onCloseTab(tab.id);
            }}
          >
            ×
          </button>
        </div>
      ))}
      <button className="ws-term-new" type="button" title="新建终端" aria-label="新建终端" disabled={props.starting} onClick={props.onNew}>
        ＋
      </button>
    </div>
  ) : (
    <div className="ws-term-tabs" />
  );

  const runBody = (
    <div className="ws-agentlog" role="list">
      {props.runs.length === 0 ? (
        <EmptyState
          title="暂无 Agent 日志"
          description="从对话发起任务，或在终端标签关联 Agent Run 后，这里会显示真实执行记录。"
        />
      ) : (
        props.runs.map((run) => (
          <button
            key={run.id}
            className="ws-agentlog-row"
            type="button"
            role="listitem"
            title={`打开 Run ${run.id}`}
            onClick={() => props.onOpenRun(run.id)}
          >
            <span className="ws-agentlog-dot" aria-hidden="true" />
            <span className="ws-agentlog-question">{run.question || run.id}</span>
            <span className="ws-agentlog-status">{run.status}</span>
          </button>
        ))
      )}
    </div>
  );

  const body =
    view === "runs" ? (
      runBody
    ) : props.error && props.tabs.length === 0 ? (
      <div className="ws-terminal-state">
        <ErrorState title="终端启动失败" message={props.error} retry={props.onNew} retryLabel="重试" />
      </div>
    ) : props.tabs.length === 0 ? (
      props.starting ? (
        <div className="ws-terminal-state"><LoadingState label="正在启动终端" /></div>
      ) : (
        <div className="ws-terminal-state">
          <EmptyState
            title="没有打开的终端"
            description="新建终端后可以在这里运行本机命令；⌘K 清屏，⌘C 复制选中内容。"
            action={<Button size="sm" onClick={props.onNew}>新建终端</Button>}
          />
        </div>
      )
    ) : (
      <div className="ws-terminal-host" ref={props.hostRef} />
    );

  return (
    <section
      className={`panel ws-terminal${props.maximized ? " maximized" : ""}`}
      style={props.maximized ? undefined : { height: props.height }}
    >
      <div
        className="ws-term-resizer"
        title="拖动调整终端高度"
        role="separator"
        aria-orientation="horizontal"
        aria-label="调整终端高度"
        onPointerDown={props.onResizeStart}
      />
      <div className="ws-term-bar">
        <div className="ws-term-views" role="group" aria-label="底部面板视图">
          <button
            className={view === "terminal" ? "on" : ""}
            type="button"
            aria-pressed={view === "terminal"}
            onClick={() => setView("terminal")}
          >
            终端
          </button>
          <button
            className={view === "runs" ? "on" : ""}
            type="button"
            aria-pressed={view === "runs"}
            onClick={() => setView("runs")}
          >
            Agent 日志
          </button>
        </div>
        {tabs}
        <div className="ws-term-actions">
          {activeTab ? (
            <label className="ws-term-run-link" title="将当前终端关联到 Agent Run">
              <span>Run</span>
              <select
                aria-label="关联 Agent Run"
                value={activeTab.agentRunId ?? ""}
                onChange={(event) => props.onBindRun(event.target.value || null)}
              >
                <option value="">未关联</option>
                {props.runs.map((run) => (
                  <option key={run.id} value={run.id}>
                    {`${run.question.slice(0, 36) || run.id.slice(0, 8)} · ${run.status}`}
                  </option>
                ))}
              </select>
              {activeTab.agentRunId ? (
                <button
                  className="ws-term-run-open"
                  type="button"
                  onClick={() => {
                    const runId = activeTab.agentRunId;
                    if (runId) props.onOpenRun(runId);
                  }}
                >
                  详情
                </button>
              ) : null}
            </label>
          ) : null}
          <button
            className="ws-term-action"
            type="button"
            title="复制选中内容"
            aria-label="复制终端选中内容"
            disabled={props.tabs.length === 0}
            onClick={props.onCopy}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
              <rect x="9" y="9" width="10" height="11" rx="2" />
              <path d="M15 9V6.5A1.5 1.5 0 0 0 13.5 5H5.5A1.5 1.5 0 0 0 4 6.5v8A1.5 1.5 0 0 0 5.5 16H9" />
            </svg>
          </button>
          <button
            className="ws-term-action"
            type="button"
            title="粘贴到终端"
            aria-label="粘贴到终端"
            disabled={props.tabs.length === 0}
            onClick={props.onPaste}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
              <path d="M9 4h6v3H9z" />
              <path d="M9 5.5H6.5A1.5 1.5 0 0 0 5 7v12a1.5 1.5 0 0 0 1.5 1.5h11A1.5 1.5 0 0 0 19 19V7a1.5 1.5 0 0 0-1.5-1.5H15" />
              <path d="M12 11v5m0 0 2-2m-2 2-2-2" />
            </svg>
          </button>
          <button
            className="ws-term-action"
            type="button"
            title="清屏（⌘K）"
            aria-label="清空终端"
            disabled={props.tabs.length === 0}
            onClick={props.onClear}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
              <path d="M4 5h16v11H4z" />
              <path d="m4 16 16-11" />
            </svg>
          </button>
          <button
            className="ws-term-action"
            type="button"
            title={props.maximized ? "还原终端高度" : "最大化终端"}
            aria-label={props.maximized ? "还原终端高度" : "最大化终端"}
            aria-pressed={props.maximized}
            disabled={props.tabs.length === 0}
            onClick={props.onToggleMax}
          >
            {props.maximized ? (
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
                <path d="M9 4v5H4M15 20v-5h5M20 9h-5V4M4 15h5v5" />
              </svg>
            ) : (
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
                <path d="M4 9V4h5M20 15v5h-5M15 4h5v5M9 20H4v-5" />
              </svg>
            )}
          </button>
          <button
            className="ws-term-action"
            type="button"
            title="终止所有终端"
            aria-label="终止所有终端"
            disabled={props.tabs.length === 0}
            onClick={props.onCloseAll}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
              <path d="M4 7h16M9 7V5h6v2M7 7l1 13h8l1-13" />
            </svg>
          </button>
          <button className="ws-term-action" type="button" title="隐藏终端" aria-label="隐藏终端" onClick={props.onToggleOpen}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
              <path d="m6 9 6 6 6-6" />
            </svg>
          </button>
        </div>
      </div>
      <div className="ws-terminal-body">{body}</div>
    </section>
  );
}
