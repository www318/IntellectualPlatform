import { useRef, useState } from "react";

import { workspaceApi, type GitBlame, type GitCommit, type GitDiff } from "../../../workspace";
import { toast } from "../../../ui";
import type { useWorkspaceFiles } from "../../hooks/useWorkspaceFiles";
import { messageOf } from "./errors";
import type { DiffStats } from "./panels";

/**
 * 编辑器区域的临时视图：Git Diff、Stash、提交详情、文件历史、Blame。
 *
 * 这些视图共用同一块编辑器面板，打开任意一个都要让其它视图让位；因此把
 * 状态、请求序号（防止过期响应覆盖新视图）和开关动作集中在这里。实际渲染
 * 仍由 WorkspacePage 的 EditorPanel 负责。
 */
export function useWorkspaceOverlays(files: ReturnType<typeof useWorkspaceFiles>) {
  const [diff, setDiff] = useState<GitDiff | null>(null);
  const [diffPath, setDiffPath] = useState<string | null>(null);
  const [diffMode, setDiffMode] = useState<"head" | "worktree" | "staged" | "commit">("worktree");
  const [diffCommit, setDiffCommit] = useState<string | null>(null);
  const [diffOrigin, setDiffOrigin] = useState<"detail" | "fileHistory">("detail");
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffError, setDiffError] = useState<string | null>(null);
  const [diffStats, setDiffStats] = useState<DiffStats | null>(null);

  const [stashView, setStashView] = useState<{ index: number; text: string } | null>(null);
  const [commitDetail, setCommitDetail] = useState<
    Awaited<ReturnType<typeof workspaceApi.gitCommitDetail>> | null
  >(null);
  const [commitDetailHash, setCommitDetailHash] = useState<string | null>(null);
  const [commitDetailLoading, setCommitDetailLoading] = useState(false);
  const [commitDetailError, setCommitDetailError] = useState<string | null>(null);
  const [fileHistory, setFileHistory] = useState<GitCommit[] | null>(null);
  const [fileHistoryPath, setFileHistoryPath] = useState<string | null>(null);
  const [fileHistoryLoading, setFileHistoryLoading] = useState(false);
  const [fileHistoryError, setFileHistoryError] = useState<string | null>(null);
  const [blame, setBlame] = useState<GitBlame | null>(null);
  const [blamePath, setBlamePath] = useState<string | null>(null);
  const [blameLoading, setBlameLoading] = useState(false);
  const [blameError, setBlameError] = useState<string | null>(null);
  const [stashViewLoading, setStashViewLoading] = useState(false);
  const [stashViewError, setStashViewError] = useState<string | null>(null);

  const diffRequestRef = useRef(0);
  const stashRequestRef = useRef(0);
  const commitDetailRequestRef = useRef(0);
  const fileHistoryRequestRef = useRef(0);
  const blameRequestRef = useRef(0);

  const hasStash = stashView !== null || stashViewLoading || stashViewError !== null;
  const hasDiff = diffPath !== null;
  const hasFileHistory = fileHistoryPath !== null;
  const hasBlame = blamePath !== null;
  const overlayVisible = !hasDiff && !hasStash && (commitDetailHash !== null || hasFileHistory || hasBlame);
  const hasEditorContent =
    files.activePath !== null ||
    hasDiff ||
    hasStash ||
    commitDetailHash !== null ||
    hasFileHistory ||
    hasBlame;

  function clearTransientViews() {
    diffRequestRef.current += 1;
    stashRequestRef.current += 1;
    commitDetailRequestRef.current += 1;
    fileHistoryRequestRef.current += 1;
    blameRequestRef.current += 1;
    setDiffPath(null);
    setDiffCommit(null);
    setDiff(null);
    setDiffLoading(false);
    setDiffError(null);
    setDiffStats(null);
    setStashView(null);
    setStashViewLoading(false);
    setStashViewError(null);
    setCommitDetailHash(null);
    setCommitDetail(null);
    setCommitDetailLoading(false);
    setCommitDetailError(null);
    setFileHistory(null);
    setFileHistoryPath(null);
    setFileHistoryLoading(false);
    setFileHistoryError(null);
    setBlame(null);
    setBlamePath(null);
    setBlameLoading(false);
    setBlameError(null);
    setDiffOrigin("detail");
  }

  function handleOpenFile(path: string) {
    clearTransientViews();
    void files.openFile(path);
  }

  function openGitDiff(path: string, mode: "head" | "worktree" | "staged") {
    const token = ++diffRequestRef.current;
    stashRequestRef.current += 1;
    commitDetailRequestRef.current += 1;
    fileHistoryRequestRef.current += 1;
    blameRequestRef.current += 1;
    setDiffPath(path);
    setDiffMode(mode);
    setDiffCommit(null);
    setDiff(null);
    setDiffStats(null);
    setDiffError(null);
    setDiffLoading(true);
    setStashView(null);
    setStashViewError(null);
    setCommitDetailHash(null);
    setCommitDetail(null);
    setCommitDetailError(null);
    setFileHistory(null); setFileHistoryPath(null); setFileHistoryLoading(false); setFileHistoryError(null);
    setBlame(null); setBlamePath(null); setBlameLoading(false); setBlameError(null);
    setDiffOrigin("detail");
    void workspaceApi
      .gitDiff(path, mode)
      .then((payload) => {
        if (token === diffRequestRef.current) setDiff(payload);
      })
      .catch((cause: unknown) => {
        if (token !== diffRequestRef.current) return;
        const message = messageOf(cause);
        setDiffError(message);
        toast(message, "error");
      })
      .finally(() => {
        if (token === diffRequestRef.current) setDiffLoading(false);
      });
  }

  function closeDiff() {
    diffRequestRef.current += 1;
    setDiffPath(null);
    setDiffCommit(null);
    setDiff(null);
    setDiffLoading(false);
    setDiffError(null);
    setDiffStats(null);
  }

  function closeStash() {
    stashRequestRef.current += 1;
    setStashView(null);
    setStashViewLoading(false);
    setStashViewError(null);
  }

  function closeCommitDetail() {
    commitDetailRequestRef.current += 1;
    setCommitDetailHash(null);
    setCommitDetail(null);
    setCommitDetailLoading(false);
    setCommitDetailError(null);
  }

  function openFileHistory(path: string) {
    const token = ++fileHistoryRequestRef.current;
    diffRequestRef.current += 1; stashRequestRef.current += 1; commitDetailRequestRef.current += 1; blameRequestRef.current += 1;
    setDiffPath(null); setDiffCommit(null); setDiff(null); setDiffLoading(false); setDiffError(null); setDiffStats(null);
    setStashView(null); setStashViewLoading(false); setStashViewError(null);
    setCommitDetailHash(null); setCommitDetail(null); setCommitDetailLoading(false); setCommitDetailError(null);
    setBlamePath(null); setBlame(null); setBlameLoading(false); setBlameError(null);
    setFileHistoryPath(path); setFileHistory(null); setFileHistoryLoading(true); setFileHistoryError(null);
    void workspaceApi.gitFileHistory(path).then((commits) => { if (token === fileHistoryRequestRef.current) setFileHistory(commits); }).catch((cause: unknown) => { if (token === fileHistoryRequestRef.current) setFileHistoryError(messageOf(cause)); }).finally(() => { if (token === fileHistoryRequestRef.current) setFileHistoryLoading(false); });
  }

  function retryFileHistory() { if (fileHistoryPath) openFileHistory(fileHistoryPath); }

  function closeFileHistory() {
    fileHistoryRequestRef.current += 1; setFileHistoryPath(null); setFileHistory(null); setFileHistoryLoading(false); setFileHistoryError(null);
  }

  function openBlame(path: string) {
    const token = ++blameRequestRef.current;
    diffRequestRef.current += 1; stashRequestRef.current += 1; commitDetailRequestRef.current += 1; fileHistoryRequestRef.current += 1;
    setDiffPath(null); setDiffCommit(null); setDiff(null); setDiffLoading(false); setDiffError(null); setDiffStats(null);
    setStashView(null); setStashViewLoading(false); setStashViewError(null);
    setCommitDetailHash(null); setCommitDetail(null); setCommitDetailLoading(false); setCommitDetailError(null);
    setFileHistoryPath(null); setFileHistory(null); setFileHistoryLoading(false); setFileHistoryError(null);
    setBlamePath(path); setBlame(null); setBlameLoading(true); setBlameError(null);
    void workspaceApi.gitBlame(path).then((result) => { if (token === blameRequestRef.current) setBlame(result); }).catch((cause: unknown) => { if (token === blameRequestRef.current) setBlameError(messageOf(cause)); }).finally(() => { if (token === blameRequestRef.current) setBlameLoading(false); });
  }

  function retryBlame() { if (blamePath) openBlame(blamePath); }

  function closeBlame() {
    blameRequestRef.current += 1; setBlamePath(null); setBlame(null); setBlameLoading(false); setBlameError(null);
  }

  function closeEditorTab() {
    if (hasStash) closeStash();
    else if (hasDiff) closeDiff();
    else if (commitDetailHash !== null) closeCommitDetail();
    else if (hasFileHistory) closeFileHistory();
    else if (hasBlame) closeBlame();
    else files.closeFile();
  }

  function openCommit(hash: string) {
    const token = ++commitDetailRequestRef.current;
    diffRequestRef.current += 1;
    stashRequestRef.current += 1;
    fileHistoryRequestRef.current += 1;
    blameRequestRef.current += 1;
    setDiffPath(null);
    setDiffCommit(null);
    setDiff(null);
    setDiffStats(null);
    setDiffLoading(false);
    setDiffError(null);
    setStashView(null);
    setStashViewError(null);
    setFileHistory(null); setFileHistoryPath(null); setFileHistoryLoading(false); setFileHistoryError(null);
    setBlame(null); setBlamePath(null); setBlameLoading(false); setBlameError(null);
    setCommitDetailHash(hash);
    setCommitDetail(null);
    setCommitDetailError(null);
    setCommitDetailLoading(true);
    void workspaceApi
      .gitCommitDetail(hash)
      .then((detail) => {
        if (token === commitDetailRequestRef.current) setCommitDetail(detail);
      })
      .catch((cause: unknown) => {
        if (token === commitDetailRequestRef.current) {
          const message = messageOf(cause);
          setCommitDetailError(message);
          toast(message, "error");
        }
      })
      .finally(() => {
        if (token === commitDetailRequestRef.current) setCommitDetailLoading(false);
      });
  }

  function retryCommitDetail() { if (commitDetailHash) openCommit(commitDetailHash); }

  function loadCommitDiff(path: string, hash: string, origin: "detail" | "fileHistory") {
    const token = ++diffRequestRef.current;
    stashRequestRef.current += 1;
    setStashView(null); setStashViewLoading(false); setStashViewError(null);
    setDiffPath(path); setDiffMode("commit"); setDiffOrigin(origin); setDiffCommit(hash);
    setDiff(null); setDiffStats(null); setDiffError(null); setDiffLoading(true);
    if (origin === "detail") {
      fileHistoryRequestRef.current += 1; blameRequestRef.current += 1;
      setFileHistory(null); setFileHistoryPath(null); setFileHistoryLoading(false); setFileHistoryError(null);
      setBlame(null); setBlamePath(null); setBlameLoading(false); setBlameError(null);
    }
    void workspaceApi.gitCommitDiff(hash, path).then((payload) => { if (token === diffRequestRef.current) setDiff(payload); }).catch((cause: unknown) => { if (token === diffRequestRef.current) { const message = messageOf(cause); setDiffError(message); toast(message, "error"); } }).finally(() => { if (token === diffRequestRef.current) setDiffLoading(false); });
  }

  function openCommitFile(path: string) {
    const hash = commitDetailHash;
    if (!hash) return;
    loadCommitDiff(path, hash, "detail");
  }

  function openFileHistoryCommit(hash: string) {
    if (fileHistoryPath) loadCommitDiff(fileHistoryPath, hash, "fileHistory");
  }

  function retryDiff() {
    if (!diffPath) return;
    if (diffMode === "commit" && diffCommit) loadCommitDiff(diffPath, diffCommit, diffOrigin);
    else if (diffMode !== "commit") openGitDiff(diffPath, diffMode);
  }

  function viewStash(index: number) {
    const token = ++stashRequestRef.current;
    diffRequestRef.current += 1;
    commitDetailRequestRef.current += 1;
    setDiffPath(null);
    setDiffCommit(null);
    setDiff(null);
    setDiffStats(null);
    setDiffLoading(false);
    setDiffError(null);
    setCommitDetailHash(null);
    setCommitDetail(null);
    setStashView(null);
    setStashViewError(null);
    setStashViewLoading(true);
    void workspaceApi
      .gitStashShow(index)
      .then((text) => {
        if (token === stashRequestRef.current) setStashView({ index, text });
      })
      .catch((cause: unknown) => {
        if (token !== stashRequestRef.current) return;
        const message = messageOf(cause);
        setStashViewError(message);
        toast(message, "error");
      })
      .finally(() => {
        if (token === stashRequestRef.current) setStashViewLoading(false);
      });
  }

  return {
    diff, setDiff, diffPath, setDiffPath, diffMode, setDiffMode, diffCommit, setDiffCommit,
    diffOrigin, setDiffOrigin, diffLoading, setDiffLoading, diffError, setDiffError, diffStats, setDiffStats,
    stashView, setStashView, stashViewLoading, stashViewError, setStashViewLoading, setStashViewError,
    commitDetail, setCommitDetail, commitDetailHash, setCommitDetailHash, commitDetailLoading, setCommitDetailError,
    commitDetailError, setCommitDetailLoading,
    fileHistory, setFileHistory, fileHistoryPath, setFileHistoryPath, fileHistoryLoading, setFileHistoryError,
    fileHistoryError, setFileHistoryLoading,
    blame, setBlame, blamePath, setBlamePath, blameLoading, setBlameError, blameError, setBlameLoading,
    diffRequestRef, stashRequestRef, commitDetailRequestRef, fileHistoryRequestRef, blameRequestRef,
    hasStash, hasDiff, hasFileHistory, hasBlame, overlayVisible, hasEditorContent,
    clearTransientViews, handleOpenFile, openGitDiff, closeDiff, closeStash, closeCommitDetail,
    openFileHistory, retryFileHistory, closeFileHistory, openBlame, retryBlame, closeBlame, closeEditorTab,
    openCommit, retryCommitDetail, loadCommitDiff, openCommitFile, openFileHistoryCommit, retryDiff, viewStash,
  };
}
