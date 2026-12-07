// @vitest-environment jsdom
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../workspace", () => ({
  workspaceApi: {
    open: vi.fn(),
    close: vi.fn(),
    list: vi.fn(),
    read: vi.fn(),
    write: vi.fn(),
  },
}));

import { workspaceApi } from "../../workspace";
import { useWorkspaceFiles } from "./useWorkspaceFiles";

const api = vi.mocked(workspaceApi);

const storage = new Map<string, string>();
vi.stubGlobal("localStorage", {
  getItem: (key: string) => storage.get(key) ?? null,
  setItem: (key: string, value: string) => void storage.set(key, value),
  removeItem: (key: string) => void storage.delete(key),
  clear: () => storage.clear(),
});

const ROOT = "/Users/me/project";

beforeEach(() => {
  vi.clearAllMocks();
  storage.clear();
  api.open.mockResolvedValue({
    root: ROOT,
    name: "project",
    git: { branch: "main", repo_root: ROOT },
  });
  api.list.mockResolvedValue([
    { name: "src", path: `${ROOT}/src`, kind: "dir", size: null },
    { name: "README.md", path: `${ROOT}/README.md`, kind: "file", size: 12 },
  ]);
  api.read.mockResolvedValue({
    path: `${ROOT}/README.md`,
    bytes: 12,
    content: "# hi\n",
    binary: false,
    preview: null,
  });
  api.write.mockResolvedValue(undefined);
  api.close.mockResolvedValue(undefined);
});

describe("useWorkspaceFiles", () => {
  it("打开目录后自动加载根目录并展开", async () => {
    const { result } = renderHook(() => useWorkspaceFiles());

    await act(async () => {
      await result.current.open(ROOT);
    });

    expect(api.open).toHaveBeenCalledWith(ROOT);
    expect(api.list).toHaveBeenCalledWith(ROOT);
    expect(result.current.info?.name).toBe("project");
    expect(result.current.tree[ROOT]).toHaveLength(2);
    expect(result.current.expanded.has(ROOT)).toBe(true);
  });

  it("目录只请求一次，折叠再展开走缓存", async () => {
    const { result } = renderHook(() => useWorkspaceFiles());
    await act(async () => {
      await result.current.open(ROOT);
    });
    await act(async () => {
      await result.current.toggle(`${ROOT}/src`);
    });
    expect(api.list).toHaveBeenCalledTimes(2);

    await act(async () => {
      await result.current.toggle(`${ROOT}/src`);
    });
    await act(async () => {
      await result.current.toggle(`${ROOT}/src`);
    });
    // 折叠再展开不会重新请求
    expect(api.list).toHaveBeenCalledTimes(2);
  });

  it("读文件后 dirty=false，编辑置 dirty，保存后回到干净态", async () => {
    const { result } = renderHook(() => useWorkspaceFiles());
    await act(async () => {
      await result.current.open(ROOT);
    });
    await act(async () => {
      await result.current.openFile(`${ROOT}/README.md`);
    });
    expect(result.current.file?.content).toBe("# hi\n");
    expect(result.current.file?.dirty).toBe(false);

    act(() => result.current.updateDraft("# changed\n"));
    await waitFor(() => expect(result.current.file?.dirty).toBe(true));

    await act(async () => {
      await result.current.save();
    });
    expect(api.write).toHaveBeenCalledWith(`${ROOT}/README.md`, "# changed\n");
    expect(result.current.file?.dirty).toBe(false);
  });

  it("refreshLoaded 重读所有已加载目录", async () => {
    const { result } = renderHook(() => useWorkspaceFiles());
    await act(async () => {
      await result.current.open(ROOT);
    });
    await act(async () => {
      await result.current.toggle(`${ROOT}/src`);
    });
    expect(api.list).toHaveBeenCalledTimes(2);

    await act(async () => {
      await result.current.refreshLoaded();
    });
    expect(api.list).toHaveBeenCalledTimes(4);
    expect(api.list).toHaveBeenCalledWith(ROOT);
    expect(api.list).toHaveBeenCalledWith(`${ROOT}/src`);
  });

  it("同步 Change Review 使用的工作区根路径，关闭时清除", async () => {
    const { result } = renderHook(() => useWorkspaceFiles());

    await act(async () => {
      await result.current.open(ROOT);
    });
    expect(storage.get("ipx.workspace.root")).toBe(ROOT);
    expect(storage.get("ipx.desktop.workspace.root")).toBe(ROOT);

    await act(async () => {
      await result.current.close();
    });
    expect(storage.get("ipx.workspace.root")).toBeUndefined();
    expect(storage.get("ipx.desktop.workspace.root")).toBeUndefined();
  });

  it("打开目录失败时记录错误且不写入 info", async () => {
    api.open.mockRejectedValueOnce(new Error("路径不可访问"));
    const { result } = renderHook(() => useWorkspaceFiles());

    await act(async () => {
      await result.current.open("/nope");
    });

    expect(result.current.info).toBeNull();
    expect(result.current.error).toBe("路径不可访问");
    expect(result.current.opening).toBe(false);
  });
});
