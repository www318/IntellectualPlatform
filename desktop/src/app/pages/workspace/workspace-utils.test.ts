import { describe, expect, it } from "vitest";

import { checkoutBlockMessage } from "./workspace-utils";

describe("checkoutBlockMessage", () => {
  it("returns null when the branch can be checked out", () => {
    expect(
      checkoutBlockMessage({
        branch: "feature",
        conflicts: [],
        untracked: [],
        worktree: null,
      }),
    ).toBeNull();
  });

  it("blocks a branch already checked out in another worktree", () => {
    const message = checkoutBlockMessage({
      branch: "feature",
      conflicts: [],
      untracked: [],
      worktree: "/tmp/repo-feature",
    });
    expect(message).toContain("feature 已在另一个 Worktree 中检出");
    expect(message).toContain("/tmp/repo-feature");
    expect(message).toContain("移除该 Worktree");
  });

  it("keeps conflict guidance when a worktree also blocks checkout", () => {
    const message = checkoutBlockMessage({
      branch: "feature",
      conflicts: ["readme.md"],
      untracked: [],
      worktree: "/tmp/repo-feature",
    });
    expect(message).toContain("readme.md");
    expect(message).toContain("移除该 Worktree");
    expect(message).toContain("提交、暂存或丢弃");
  });
});
