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
}

export interface GitStatus {
  branch: string;
  files: GitFile[];
  clean: boolean;
}

export interface GitDiff {
  path: string;
  status: string;
  original: string;
  modified: string;
  binary: boolean;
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
  gitDiff(path: string) {
    return invoke<GitDiff>("workspace_git_diff", { path });
  },
  gitCommit(message: string) {
    return invoke<GitStatus>("workspace_git_commit", { message });
  },
  gitStage(path: string) {
    return invoke<GitStatus>("workspace_git_stage", { path });
  },
  gitDiscard(path: string) {
    return invoke<GitStatus>("workspace_git_discard", { path });
  },
  gitBranches() {
    return invoke<string[]>("workspace_git_branches");
  },
  gitCheckout(branch: string) {
    return invoke<GitStatus>("workspace_git_checkout", { branch });
  },
  gitCheckoutPreview(branch: string) {
    return invoke<CheckoutPreview>("workspace_git_checkout_preview", { branch });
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
  start(id: string, cwd: string, rows: number, cols: number) {
    return invoke<TerminalInfo>("terminal_start", { id, cwd, rows, cols });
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
