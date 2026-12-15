import { describe, expect, it, vi } from "vitest";
import { workspaceApi } from "../workspace";
import { compareOpenFiles } from "./RecoveryFiles";

const file = { path: "public/index.html", bytes: 3, sha256: "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad" };
const tree = { path: "/demo", branch: "fix", head: "v1", is_current: true, is_main: true,
  detached: false, managed: false, locked: false };
function fixture() {
  return {
    ...workspaceApi,
    gitWorktrees: vi.fn().mockResolvedValue([tree]),
    read: vi.fn().mockResolvedValue({ path: file.path, bytes: 3, content: "abc", binary: false }),
    open: vi.fn(), create: vi.fn(), write: vi.fn(),
  };
}

describe("恢复只读核对", () => {
  it("比对真实 SHA-256，等长人工修改也会发现", async () => {
    const api = fixture();
    expect(await compareOpenFiles("fix", [file], api)).toContain("摘要一致");
    api.read.mockResolvedValue({ path: file.path, bytes: 3, content: "abd", binary: false });
    expect(await compareOpenFiles("fix", [file], api)).toContain("不一致");
    expect(api.write).not.toHaveBeenCalled();
  });
  it("空目录、分支切换和不安全路径不触发读取或创建", async () => {
    const api = fixture();
    api.gitWorktrees.mockResolvedValueOnce([]);
    await compareOpenFiles("fix", [file], api);
    await compareOpenFiles("other", [file], api);
    for (const path of ["../file", "/tmp/other", ".git/config", "a\\b"]) {
      expect(await compareOpenFiles("fix", [{ ...file, path }], api)).toContain("清单");
    }
    expect(api.read).not.toHaveBeenCalled();
    expect(api.open).not.toHaveBeenCalled();
    expect(api.create).not.toHaveBeenCalled();
  });
  it("目录丢失和核对期间切换工作树不能标记一致", async () => {
    const api = fixture();
    api.read.mockRejectedValueOnce(new Error("missing"));
    expect(await compareOpenFiles("fix", [file], api)).toContain("不存在");
    api.gitWorktrees.mockResolvedValueOnce([tree]).mockResolvedValueOnce([{ ...tree, path: "/other" }]);
    expect(await compareOpenFiles("fix", [file], api)).toContain("已切换");
  });
});
