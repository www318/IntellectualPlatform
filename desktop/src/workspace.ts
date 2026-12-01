import { invoke, isTauri } from "@tauri-apps/api/core";

/** 只有 Tauri 窗口里才有本机工作空间命令；纯浏览器 dev 用这个标记走降级页。 */
export const nativeWorkspace = isTauri();

export interface WorkspaceInfo {
  root: string;
  name: string;
  git: { branch: string; repo_root: string } | null;
}

export interface FsEntry {
  name: string;
  path: string;
  kind: "file" | "dir" | "symlink" | "other";
  size: number | null;
}

export interface FileContent {
  path: string;
  bytes: number;
  content: string | null;
  binary: boolean;
  /** 图片类二进制的 data URL，其它情况为 null。 */
  preview?: string | null;
}

export interface SearchHit {
  path: string;
  name: string;
  kind: "file" | "dir" | "symlink" | "other";
}

export interface GitFile {
  path: string;
  status: string;
  staged: boolean;
  from: string | null;
  index: string;
  worktree: string;
  unstaged: boolean;
  untracked: boolean;
  conflicted: boolean;
}

export interface GitStatus {
  branch: string;
  upstream: string | null;
  ahead: number;
  behind: number;
  files: GitFile[];
  conflicts: string[];
  merging: boolean;
  rebasing: boolean;
  clean: boolean;
}

export interface GitBranch {
  name: string;
  current: boolean;
  upstream: string | null;
}

export interface GitRemote {
  name: string;
  url: string;
}

export interface GitCommit {
  hash: string;
  short: string;
  author: string;
  email: string;
  date: string;
  subject: string;
  refs: string[];
  parents: string[];
}

export interface GitTag {
  name: string;
  target: string;
  subject: string;
}

export interface GitCommitSuggestion {
  message: string;
  staged: number;
}

export interface GitPullRequest {
  provider: string;
  remote: string;
  url: string | null;
  base: string;
  head: string;
  ahead: GitCommit[];
  behind: number;
  pushed: boolean;
}

export interface GitBlameLine {
  line: number;
  hash: string;
  short: string;
  author: string;
  /** 作者时间（Unix 秒）。 */
  time: number;
  content: string;
}

export interface GitBlame {
  path: string;
  lines: GitBlameLine[];
  truncated: boolean;
}

export interface GitCommitFile {
  path: string;
  status: string;
  from: string | null;
  added: number;
  removed: number;
  binary: boolean;
}

export interface GitCommitDetail {
  commit: GitCommit;
  files: GitCommitFile[];
}

export interface GitDiff {
  path: string;
  status: string;
  original: string;
  modified: string;
  binary: boolean;
  original_size: number | null;
  modified_size: number | null;
  original_preview: string | null;
  modified_preview: string | null;
}

export interface GitStash {
  index: number;
  reference: string;
  message: string;
}

export interface CheckoutPreview {
  branch: string;
  conflicts: string[];
  untracked: string[];
}

export interface GitWorktree {
  path: string;
  branch: string;
  head: string;
  locked: boolean;
}

export interface GitCheckpoint {
  id: string;
  commit: string;
  message: string;
  created_at: string;
}

export interface TerminalInfo {
  shell: string;
  cwd: string;
}

export interface TerminalSessionInfo {
  id: string;
  shell: string;
  cwd: string;
  alive: boolean;
  sequence: number;
  output: string[];
  agent_run_id: string | null;
}

export const workspaceApi = {
  open(path: string) {
    return invoke<WorkspaceInfo>("workspace_open", { path });
  },
  close() {
    return invoke<void>("workspace_close");
  },
  list(path: string) {
    return invoke<FsEntry[]>("workspace_list", { path });
  },
  read(path: string) {
    return invoke<FileContent>("workspace_read", { path });
  },
  write(path: string, content: string) {
    return invoke<void>("workspace_write", { path, content });
  },
  create(path: string, kind: "file" | "dir") {
    return invoke<void>("workspace_create", { path, kind });
  },
  rename(from: string, to: string) {
    return invoke<void>("workspace_rename", { from, to });
  },
  remove(path: string) {
    return invoke<void>("workspace_delete", { path });
  },
  search(query: string) {
    return invoke<SearchHit[]>("workspace_search", { query });
  },
  gitStatus() {
    return invoke<GitStatus | null>("workspace_git_status");
  },
  gitDiff(path: string, mode: "head" | "worktree" | "staged" | "commit" = "head", commit: string | null = null) {
    return invoke<GitDiff>("workspace_git_diff", { path, mode, commit });
  },
  gitCommit(message: string) {
    return invoke<GitStatus>("workspace_git_commit", { message });
  },
  gitStage(path: string) {
    return invoke<GitStatus>("workspace_git_stage", { path });
  },
  gitUnstage(path: string) {
    return invoke<GitStatus>("workspace_git_unstage", { path });
  },
  gitStageAll() {
    return invoke<GitStatus>("workspace_git_stage_all");
  },
  gitUnstageAll() {
    return invoke<GitStatus>("workspace_git_unstage_all");
  },
  gitDiscard(path: string) {
    return invoke<GitStatus>("workspace_git_discard", { path });
  },
  gitBranches() {
    return invoke<GitBranch[]>("workspace_git_branches");
  },
  gitBranchCreate(branch: string, checkout = true) {
    return invoke<GitBranch[]>("workspace_git_branch_create", { branch, checkout });
  },
  gitBranchDelete(branch: string, force = false) {
    return invoke<GitBranch[]>("workspace_git_branch_delete", { branch, force });
  },
  gitTags() {
    return invoke<GitTag[]>("workspace_git_tags");
  },
  gitTagCreate(name: string, message = "", hash: string | null = null) {
    return invoke<GitTag[]>("workspace_git_tag_create", { name, message, hash });
  },
  gitTagDelete(name: string) {
    return invoke<GitTag[]>("workspace_git_tag_delete", { name });
  },
  gitFileHistory(path: string, limit = 30) {
    return invoke<GitCommit[]>("workspace_git_file_history", { path, limit });
  },
  gitBlame(path: string) {
    return invoke<GitBlame>("workspace_git_blame", { path });
  },
  gitRebase(onto: string) {
    return invoke<GitStatus>("workspace_git_rebase", { onto });
  },
  gitRebaseContinue() {
    return invoke<GitStatus>("workspace_git_rebase_continue");
  },
  gitRebaseAbort() {
    return invoke<GitStatus>("workspace_git_rebase_abort");
  },
  gitSuggestCommit() {
    return invoke<GitCommitSuggestion>("workspace_git_suggest_commit");
  },
  gitRemoteAdd(name: string, url: string) {
    return invoke<GitRemote[]>("workspace_git_remote_add", { name, url });
  },
  gitRemoteRemove(name: string) {
    return invoke<GitRemote[]>("workspace_git_remote_remove", { name });
  },
  gitPrPreview(base: string | null = null) {
    return invoke<GitPullRequest>("workspace_git_pr_preview", { base });
  },
  openExternal(url: string) {
    return invoke<void>("workspace_open_external", { url });
  },
  gitCheckout(branch: string) {
    return invoke<GitStatus>("workspace_git_checkout", { branch });
  },
  gitCheckoutPreview(branch: string) {
    return invoke<CheckoutPreview>("workspace_git_checkout_preview", { branch });
  },
  gitLog(limit = 30) {
    return invoke<GitCommit[]>("workspace_git_log", { limit });
  },
  gitCommitDetail(hash: string) {
    return invoke<GitCommitDetail>("workspace_git_commit_detail", { hash });
  },
  gitCommitDiff(hash: string, path: string) {
    return invoke<GitDiff>("workspace_git_commit_diff", { hash, path });
  },
  gitReset(hash: string) {
    return invoke<GitStatus>("workspace_git_reset", { hash });
  },
  gitRemotes() {
    return invoke<GitRemote[]>("workspace_git_remotes");
  },
  gitFetch() {
    return invoke<GitStatus>("workspace_git_fetch");
  },
  gitPull() {
    return invoke<GitStatus>("workspace_git_pull");
  },
  gitPush() {
    return invoke<GitStatus>("workspace_git_push");
  },
  gitMerge(branch: string) {
    return invoke<GitStatus>("workspace_git_merge", { branch });
  },
  gitMergeAbort() {
    return invoke<GitStatus>("workspace_git_merge_abort");
  },
  gitResolveConflict(path: string, side: "ours" | "theirs" | "mark") {
    return invoke<GitStatus>("workspace_git_resolve_conflict", { path, side });
  },
  gitStashList() {
    return invoke<GitStash[]>("workspace_git_stash_list");
  },
  gitStashPush(message: string) {
    return invoke<GitStatus>("workspace_git_stash_push", { message });
  },
  gitStashPop(index: number) {
    return invoke<GitStatus>("workspace_git_stash_pop", { index });
  },
  gitStashDrop(index: number) {
    return invoke<GitStash[]>("workspace_git_stash_drop", { index });
  },
  gitStashShow(index: number) {
    return invoke<string>("workspace_git_stash_show", { index });
  },
  gitWorktrees() {
    return invoke<GitWorktree[]>("workspace_git_worktree_list");
  },
  gitWorktreeCreate(path: string, branch: string) {
    return invoke<GitWorktree[]>("workspace_git_worktree_create", { path, branch });
  },
  gitWorktreeRemove(path: string, force: boolean) {
    return invoke<GitWorktree[]>("workspace_git_worktree_remove", { path, force });
  },
  gitCheckpoints() {
    return invoke<GitCheckpoint[]>("workspace_git_checkpoint_list");
  },
  gitCheckpointCreate(message: string) {
    return invoke<GitCheckpoint>("workspace_git_checkpoint_create", { message });
  },
  gitCheckpointRestore(id: string) {
    return invoke<GitStatus>("workspace_git_checkpoint_restore", { id });
  },
};

/** 本机 PTY 终端；输出的 base64 分片通过 terminal-output 事件到达。 */
export const terminalApi = {
  list() {
    return invoke<TerminalSessionInfo[]>("terminal_list");
  },
  start(id: string, cwd: string, rows: number, cols: number) {
    return invoke<TerminalInfo>("terminal_start", { id, cwd, rows, cols });
  },
  bindRun(id: string, agentRunId: string | null) {
    return invoke<void>("terminal_bind_run", { id, agentRunId });
  },
  write(id: string, data: string) {
    return invoke<void>("terminal_write", { id, data });
  },
  resize(id: string, rows: number, cols: number) {
    return invoke<void>("terminal_resize", { id, rows, cols });
  },
  stop(id: string) {
    return invoke<void>("terminal_stop", { id });
  },
  stopAll() {
    return invoke<void>("terminal_stop_all");
  },
  /** 系统剪贴板文本；WebView 的 clipboard API 在应用内可能被拒。 */
  readClipboard() {
    return invoke<string>("terminal_clipboard_read");
  },
};

/** 原生目录选择器；用户取消时返回 null。 */
export async function chooseWorkspaceDirectory(): Promise<string | null> {
  const { open } = await import("@tauri-apps/plugin-dialog");
  const selected = await open({
    directory: true,
    multiple: false,
    title: "选择工作区目录",
  });
  return typeof selected === "string" ? selected : null;
}
