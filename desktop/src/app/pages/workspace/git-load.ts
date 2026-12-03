import type {
  GitBranch,
  GitCheckpoint,
  GitCommit,
  GitRemote,
  GitStash,
  GitStatus,
  GitTag,
  GitWorktree,
} from "../../../workspace";

export interface GitLoaders {
  status(): Promise<GitStatus>;
  branches(): Promise<GitBranch[]>;
  log(): Promise<GitCommit[]>;
  tags(): Promise<GitTag[]>;
  stash(): Promise<GitStash[]>;
  worktrees(): Promise<GitWorktree[]>;
  checkpoints(): Promise<GitCheckpoint[]>;
  remotes(): Promise<GitRemote[]>;
}

export interface GitSnapshot {
  status: GitStatus;
  branches: GitBranch[];
  branchError: string | null;
  history: GitCommit[];
  tags: GitTag[];
  stashes: GitStash[];
  worktrees: GitWorktree[];
  checkpoints: GitCheckpoint[];
  toolError: string | null;
  remotes: GitRemote[];
  remoteError: string | null;
}

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

/**
 * 读取 Git 面板数据。
 *
 * 分支列表、工作树、检查点和远端都是可选数据：它们失败时保留主状态（变更、历史、
 * 标签、Stash）并单独返回错误，避免一个接口故障把整个面板变成错误页。
 */
export async function loadGitSnapshot(loaders: GitLoaders): Promise<GitSnapshot> {
  const [status, history, tags, stashes, branches, worktrees, checkpoints, remotes] =
    await Promise.all([
      loaders.status(),
      loaders.log(),
      loaders.tags(),
      loaders.stash(),
      loaders
        .branches()
        .then((list) => ({ list, error: null as string | null }))
        .catch((cause: unknown) => ({ list: [] as GitBranch[], error: messageOf(cause) })),
      loaders
        .worktrees()
        .then((list) => ({ list, error: null as string | null }))
        .catch((cause: unknown) => ({ list: [] as GitWorktree[], error: messageOf(cause) })),
      loaders
        .checkpoints()
        .then((list) => ({ list, error: null as string | null }))
        .catch((cause: unknown) => ({ list: [] as GitCheckpoint[], error: messageOf(cause) })),
      loaders
        .remotes()
        .then((list) => ({ list, error: null as string | null }))
        .catch((cause: unknown) => ({ list: [] as GitRemote[], error: messageOf(cause) })),
    ]);

  return {
    status,
    branches: branches.list,
    branchError: branches.error,
    history,
    tags,
    stashes,
    worktrees: worktrees.list,
    checkpoints: checkpoints.list,
    toolError: worktrees.error ?? checkpoints.error,
    remotes: remotes.list,
    remoteError: remotes.error,
  };
}
