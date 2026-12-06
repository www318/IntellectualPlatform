import { describe, expect, it } from "vitest";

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
import { loadGitSnapshot, type GitLoaders } from "./git-load";

const STATUS: GitStatus = {
  branch: "main",
  upstream: "origin/main",
  ahead: 1,
  behind: 1,
  files: [],
  conflicts: [],
  merging: false,
  rebasing: false,
  clean: false,
};

const BRANCHES: GitBranch[] = [
  { name: "main", current: true, upstream: "origin/main" },
  { name: "feature", current: false, upstream: null },
];

const COMMITS: GitCommit[] = [
  {
    hash: "abcdef123456",
    short: "abcdef1",
    author: "IPX Test",
    email: "ipx-test@example.invalid",
    date: "2026-12-03T10:00:00Z",
    subject: "initial",
    refs: [],
    parents: [],
  },
];

const TAGS: GitTag[] = [{ name: "v1", target: "abcdef1", subject: "release" }];
const STASHES: GitStash[] = [{ index: 0, reference: "stash@{0}", message: "wip" }];
const WORKTREES: GitWorktree[] = [
  {
    path: "/tmp/repo",
    branch: "main",
    head: "abcdef1",
    locked: false,
    is_main: true,
    is_current: true,
    detached: false,
    managed: false,
  },
];
const CHECKPOINTS: GitCheckpoint[] = [
  { id: "cp-1", commit: "abcdef1", message: "before", created_at: "2026-12-03T10:00:00Z" },
];
const REMOTES: GitRemote[] = [
  { name: "origin", url: "https://example.invalid/ipx/repo.git" },
];

function makeLoaders(overrides: Partial<GitLoaders> = {}): GitLoaders {
  return {
    status: async () => STATUS,
    branches: async () => BRANCHES,
    log: async () => COMMITS,
    tags: async () => TAGS,
    stash: async () => STASHES,
    worktrees: async () => WORKTREES,
    checkpoints: async () => CHECKPOINTS,
    remotes: async () => REMOTES,
    ...overrides,
  };
}

describe("loadGitSnapshot", () => {
  it("分支列表失败时仍保存变更、历史、标签、Stash 和工具数据", async () => {
    const snapshot = await loadGitSnapshot(
      makeLoaders({
        branches: async () => {
          throw new Error("branch backend down");
        },
      }),
    );

    expect(snapshot.status).toBe(STATUS);
    expect(snapshot.history).toEqual(COMMITS);
    expect(snapshot.tags).toEqual(TAGS);
    expect(snapshot.stashes).toEqual(STASHES);
    expect(snapshot.worktrees).toEqual(WORKTREES);
    expect(snapshot.checkpoints).toEqual(CHECKPOINTS);
    expect(snapshot.branches).toEqual([]);
    expect(snapshot.branchError).toBe("branch backend down");
    expect(snapshot.toolError).toBeNull();
  });

  it("分支接口恢复后重新加载会清除分支错误", async () => {
    let failing = true;
    const loaders = makeLoaders({
      branches: async () => {
        if (failing) throw new Error("branch backend down");
        return BRANCHES;
      },
    });

    const first = await loadGitSnapshot(loaders);
    expect(first.branchError).toBe("branch backend down");
    expect(first.branches).toEqual([]);

    failing = false;
    const second = await loadGitSnapshot(loaders);
    expect(second.branchError).toBeNull();
    expect(second.branches).toEqual(BRANCHES);
    expect(second.status).toBe(STATUS);
  });

  it("工作树或检查点失败只记录工具错误，不影响主数据", async () => {
    const snapshot = await loadGitSnapshot(
      makeLoaders({
        worktrees: async () => {
          throw new Error("worktree list failed");
        },
        checkpoints: async () => {
          throw new Error("checkpoint list failed");
        },
      }),
    );

    expect(snapshot.status).toBe(STATUS);
    expect(snapshot.branches).toEqual(BRANCHES);
    expect(snapshot.branchError).toBeNull();
    expect(snapshot.worktrees).toEqual([]);
    expect(snapshot.checkpoints).toEqual([]);
    expect(snapshot.toolError).toBe("worktree list failed");
  });

  it("远端列表失败时仍保存其它数据并单独返回远端错误", async () => {
    const snapshot = await loadGitSnapshot(
      makeLoaders({
        remotes: async () => {
          throw new Error("remote list failed");
        },
      }),
    );

    expect(snapshot.status).toBe(STATUS);
    expect(snapshot.branches).toEqual(BRANCHES);
    expect(snapshot.history).toEqual(COMMITS);
    expect(snapshot.worktrees).toEqual(WORKTREES);
    expect(snapshot.checkpoints).toEqual(CHECKPOINTS);
    expect(snapshot.remotes).toEqual([]);
    expect(snapshot.remoteError).toBe("remote list failed");
    expect(snapshot.toolError).toBeNull();
  });

  it("远端接口恢复后重新加载会清除远端错误", async () => {
    let failing = true;
    const loaders = makeLoaders({
      remotes: async () => {
        if (failing) throw new Error("remote list failed");
        return REMOTES;
      },
    });

    const first = await loadGitSnapshot(loaders);
    expect(first.remoteError).toBe("remote list failed");
    expect(first.remotes).toEqual([]);

    failing = false;
    const second = await loadGitSnapshot(loaders);
    expect(second.remoteError).toBeNull();
    expect(second.remotes).toEqual(REMOTES);
  });
});
