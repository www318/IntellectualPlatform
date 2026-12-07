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

/** AI Change Digest：本地采集并脱敏后的单文件变更。 */
export interface ChangeFile {
  path: string;
  status: string;
  additions: number;
  deletions: number;
  diff: string;
}

export interface ChangeDigestStats {
  total: number;
  included: number;
  additions: number;
  deletions: number;
  diffChars: number;
  sensitive: number;
  binary: number;
  tooLarge: number;
  undecodable: number;
  unreadable: number;
  truncated: number;
  omittedByFileLimit: number;
  partial: number;
  withDiff: number;
  redacted: number;
  submodules: number;
}

export interface ChangeDigest {
  files: ChangeFile[];
  stats: ChangeDigestStats;
  signature: string;
  branch: string;
}

export interface ChangeDigestBatch {
  index: number;
  files: ChangeFile[];
  additions: number;
  deletions: number;
  diffChars: number;
  withDiff: number;
  pathOnly: number;
  partial: number;
}

export interface ChangeDigestOptions {
  maxFileDiffChars?: number;
  maxFileBytes?: number;
  maxFiles?: number;
}

export interface ChangeDigestChunkOptions {
  maxChars?: number;
  maxFiles?: number;
  minFileDiffChars?: number;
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
  worktree?: string | null;
}

export interface GitWorktree {
  path: string;
  branch: string;
  head: string;
  locked: boolean;
  /** Git 主工作树（`git worktree list` 第一项）。 */
  is_main: boolean;
  /** 当前打开的工作区根目录就是此工作树。 */
  is_current: boolean;
  /** detached HEAD。 */
  detached: boolean;
  /** 分支带 IPX 创建标记，可在安全检查后清理。 */
  managed: boolean;
}

export interface BranchCleanup {
  branch: string;
  removed: boolean;
  reason: string | null;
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

/** 当前工作区根目录；打开后由 `workspace_open` 返回值记录。 */
let workspaceRoot = "";

/**
 * Tauri 侧的文件与 Git 命令只接受相对工作区根的路径，
 * 前端状态统一用绝对路径；这里在边界上折算一次。
 */
function relativePath(path: string): string {
  if (!workspaceRoot) return path;
  if (path === workspaceRoot) return "";
  const prefix = `${workspaceRoot}/`;
  return path.startsWith(prefix) ? path.slice(prefix.length) : path;
}

export const workspaceApi = {
  async open(path: string) {
    const info = await invoke<WorkspaceInfo>("workspace_open", { path });
    workspaceRoot = info.root;
    return info;
  },
  async close() {
    await invoke<void>("workspace_close");
    workspaceRoot = "";
  },
  list(path: string) {
    return invoke<FsEntry[]>("workspace_list", { path: relativePath(path) });
  },
  read(path: string) {
    return invoke<FileContent>("workspace_read", { path: relativePath(path) });
  },
  write(path: string, content: string) {
    return invoke<void>("workspace_write", { path: relativePath(path), content });
  },
  create(path: string, kind: "file" | "dir") {
    return invoke<void>("workspace_create", { path: relativePath(path), kind });
  },
  rename(from: string, to: string) {
    return invoke<void>("workspace_rename", {
      from: relativePath(from),
      to: relativePath(to),
    });
  },
  remove(path: string) {
    return invoke<void>("workspace_delete", { path: relativePath(path) });
  },
  search(query: string) {
    return invoke<SearchHit[]>("workspace_search", { query });
  },
  gitStatus() {
    return invoke<GitStatus | null>("workspace_git_status");
  },
  gitDiff(path: string, mode: "head" | "worktree" | "staged" | "commit" = "head", commit: string | null = null) {
    return invoke<GitDiff>("workspace_git_diff", { path: relativePath(path), mode, commit });
  },
  changeDigest(options: ChangeDigestOptions = {}) {
    return invoke<ChangeDigest>("workspace_change_digest", { options });
  },
  changeDigestBatches(digest: ChangeDigest, options: ChangeDigestChunkOptions = {}) {
    return invoke<ChangeDigestBatch[]>("workspace_change_digest_batches", {
      request: { digest, options },
    });
  },
  gitCommit(message: string) {
    return invoke<GitStatus>("workspace_git_commit", { message });
  },
  gitStage(path: string) {
    return invoke<GitStatus>("workspace_git_stage", { path: relativePath(path) });
  },
  gitUnstage(path: string) {
    return invoke<GitStatus>("workspace_git_unstage", { path: relativePath(path) });
  },
  gitStageAll() {
    return invoke<GitStatus>("workspace_git_stage_all");
  },
  gitUnstageAll() {
    return invoke<GitStatus>("workspace_git_unstage_all");
  },
  gitDiscard(path: string) {
    return invoke<GitStatus>("workspace_git_discard", { path: relativePath(path) });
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
    return invoke<GitCommit[]>("workspace_git_file_history", { path: relativePath(path), limit });
  },
  gitBlame(path: string) {
    return invoke<GitBlame>("workspace_git_blame", { path: relativePath(path) });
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
  reveal(path: string) {
    return invoke<void>("workspace_reveal", { path: relativePath(path) });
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
  /** 仅删除带 IPX 创建标记的分支；未合并或被占用时保留并返回原因。 */
  gitBranchCleanup(branch: string) {
    return invoke<BranchCleanup>("workspace_git_branch_cleanup", { branch });
  },
  projectGitWorktrees(root: string) {
    return invoke<GitWorktree[]>("project_git_worktree_list", { root });
  },
  projectGitBranches(root: string) {
    return invoke<GitBranch[]>("project_git_branch_list", { root });
  },
  projectGitWorktreeCreate(root: string, path: string, branch: string, baseBranch: string) {
    return invoke<GitWorktree[]>("project_git_worktree_create", { root, path, branch, baseBranch });
  },
  projectGitWorktreeRemove(root: string, path: string) {
    return invoke<GitWorktree[]>("project_git_worktree_remove", { root, path });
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

/** 项目仓库检测结果；只包含元数据，不含文件内容。 */
export interface RepositoryInspection {
  local_path: string;
  git_root: string;
  repository_url: string | null;
  repository_identity: string;
  default_branch: string;
  current_branch: string;
  clean: boolean;
}

export async function chooseRepositoryDirectory(): Promise<string | null> {
  const { open } = await import("@tauri-apps/plugin-dialog");
  const selected = await open({
    directory: true,
    multiple: false,
    title: "选择代码仓库目录",
  });
  return typeof selected === "string" ? selected : null;
}

/** 由 Tauri 完成 canonicalize、Git 根目录与路径越界校验；浏览器环境直接拒绝。 */
export async function inspectRepository(path: string): Promise<RepositoryInspection> {
  if (!isTauri()) {
    throw new Error("绑定本地仓库需要在 Pegasus Desktop 中操作");
  }
  return invoke<RepositoryInspection>("project_repository_inspect", { path });
}

/** 聊天附件导入结果：文件已复制进工作区，文本或 OCR 内容已提取。 */
export interface ChatAttachmentImport {
  name: string;
  path: string;
  size: number;
  kind: "text" | "image";
  mediaType: string;
  text: string | null;
  truncated: boolean;
  preview: string | null;
  ocrError: string | null;
}

/** 打开原生文件选择器；支持任意本地文件，用户取消时返回空数组。 */
export async function chooseChatAttachmentPaths(): Promise<string[]> {
  const { open } = await import("@tauri-apps/plugin-dialog");
  const selected = await open({
    multiple: true,
    title: "选择要上传的文件或图片",
  });
  if (Array.isArray(selected)) {
    return selected.filter((item): item is string => typeof item === "string");
  }
  return typeof selected === "string" ? [selected] : [];
}

/** 把本地文件或剪贴板字节导入工作区附件目录。 */
export function importChatAttachment(input: {
  sourcePath?: string;
  fileName?: string;
  dataBase64?: string;
}): Promise<ChatAttachmentImport> {
  return invoke<ChatAttachmentImport>("workspace_import_attachment", input);
}
