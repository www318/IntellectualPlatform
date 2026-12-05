import { beforeEach, describe, expect, it } from "vitest";

import {
  CHAT_WIDTH_KEY,
  DEFAULT_SHELL_INSPECTOR_WIDTH,
  DEFAULT_WORKSPACE_LAYOUT,
  MAX_SHELL_INSPECTOR_WIDTH,
  MIN_SHELL_INSPECTOR_WIDTH,
  SHELL_INSPECTOR_WIDTH_KEY,
  WORKSPACE_LAYOUT_KEY,
  clampShellInspectorWidth,
  normalizeWorkspaceLayout,
  readShellInspectorWidth,
  readWorkspaceLayout,
  writeWorkspaceLayout,
} from "./workspace-prefs";

// 本文件在 node 环境下跑：workspace-prefs 只用到 getItem / setItem，
// 用一个最小内存实现顶替 localStorage，避免依赖具体 DOM 环境。
const store = new Map<string, string>();
Object.defineProperty(globalThis, "localStorage", {
  configurable: true,
  value: {
    getItem: (key: string) => (store.has(key) ? (store.get(key) as string) : null),
    setItem: (key: string, value: string) => void store.set(key, String(value)),
    removeItem: (key: string) => void store.delete(key),
    clear: () => store.clear(),
  },
});

describe("shell inspector width", () => {
  beforeEach(() => {
    store.clear();
  });

  it("使用独立存储键，不与对话面板宽度共用", () => {
    expect(SHELL_INSPECTOR_WIDTH_KEY).not.toBe(CHAT_WIDTH_KEY);
  });

  it("默认 320px，并把取值夹在 300–340 之间", () => {
    expect(DEFAULT_SHELL_INSPECTOR_WIDTH).toBe(320);
    expect(readShellInspectorWidth()).toBe(320);
    expect(clampShellInspectorWidth(100)).toBe(MIN_SHELL_INSPECTOR_WIDTH);
    expect(clampShellInspectorWidth(9999)).toBe(MAX_SHELL_INSPECTOR_WIDTH);
    expect(clampShellInspectorWidth(333.4)).toBe(333);
  });

  it("读取已保存的宽度，越界时夹到范围内", () => {
    localStorage.setItem(SHELL_INSPECTOR_WIDTH_KEY, "336");
    expect(readShellInspectorWidth()).toBe(336);

    localStorage.setItem(SHELL_INSPECTOR_WIDTH_KEY, "9000");
    expect(readShellInspectorWidth()).toBe(MAX_SHELL_INSPECTOR_WIDTH);
  });
});

describe("workspace layout prefs", () => {
  beforeEach(() => {
    store.clear();
  });

  it("没有记录时使用默认布局", () => {
    expect(readWorkspaceLayout()).toEqual(DEFAULT_WORKSPACE_LAYOUT);
    expect(DEFAULT_WORKSPACE_LAYOUT).toEqual({
      filePanelOpen: true,
      chatOpen: true,
      sidebarTab: "files",
    });
  });

  it("写入后可以恢复显隐与页签", () => {
    writeWorkspaceLayout({ filePanelOpen: false, chatOpen: false, sidebarTab: "git" });
    expect(readWorkspaceLayout()).toEqual({
      filePanelOpen: false,
      chatOpen: false,
      sidebarTab: "git",
    });
  });

  it("损坏或字段缺失时逐项回退，不让坏数据破坏页面", () => {
    localStorage.setItem(WORKSPACE_LAYOUT_KEY, "{not json");
    expect(readWorkspaceLayout()).toEqual(DEFAULT_WORKSPACE_LAYOUT);

    localStorage.setItem(
      WORKSPACE_LAYOUT_KEY,
      JSON.stringify({ filePanelOpen: "no", chatOpen: false, sidebarTab: "unknown" }),
    );
    expect(readWorkspaceLayout()).toEqual({
      filePanelOpen: true,
      chatOpen: false,
      sidebarTab: "files",
    });
  });

  it("归一化只接受布尔值与已知页签", () => {
    expect(normalizeWorkspaceLayout(null)).toEqual(DEFAULT_WORKSPACE_LAYOUT);
    expect(normalizeWorkspaceLayout({ filePanelOpen: false, chatOpen: true, sidebarTab: "git" })).toEqual({
      filePanelOpen: false,
      chatOpen: true,
      sidebarTab: "git",
    });
  });
});
