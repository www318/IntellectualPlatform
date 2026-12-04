import { describe, expect, it } from "vitest";

import type { ViewName } from "../../router";
import {
  MAX_LAYOUT_TABS,
  createDefaultLayout,
  type LayoutDocument,
} from "../../workspace/layout/schema";
import { LAYOUT_PRESETS, layoutPresetById } from "../../workspace/layout/presets";
import {
  applyPresetLayout,
  ensureTab,
  layoutStorageKey,
  loadLayout,
  removeTab,
  resetLayout,
  saveLayout,
  setInspectorVisible,
} from "./layout-store";

const NOW = new Date("2026-12-05T00:00:00.000Z");

function storage(initial: Record<string, string> = {}) {
  const map = new Map(Object.entries(initial));
  return {
    getItem(key: string) {
      return map.get(key) ?? null;
    },
    setItem(key: string, value: string) {
      map.set(key, value);
    },
  };
}

function docWith(tabs: ViewName[], active: ViewName): LayoutDocument {
  const base = createDefaultLayout(tabs[0] ?? "workspace", NOW);
  return {
    ...base,
    center: {
      tabs: tabs.map((view) => ({ id: view, panel: view })),
      activeTabId: active,
    },
  };
}

describe("layout store", () => {
  it("存储键按租户与用户隔离", () => {
    expect(layoutStorageKey("tenant-1", "user-1")).toBe(
      "ipx.desktop.workspaceLayout.v1:tenant-1:user-1",
    );
  });

  it("ensureTab 新增并激活，不重复创建", () => {
    const first = ensureTab(createDefaultLayout("workspace", NOW), "tasks", NOW);
    expect(first.center.tabs.map((tab) => tab.panel)).toEqual(["workspace", "tasks"]);
    expect(first.center.activeTabId).toBe("tasks");

    const second = ensureTab(first, "workspace", NOW);
    expect(second.center.tabs.map((tab) => tab.panel)).toEqual(["workspace", "tasks"]);
    expect(second.center.activeTabId).toBe("workspace");
  });

  it("超过上限时淘汰非当前的最左标签", () => {
    const many = docWith(
      ["workspace", "tasks", "knowledge", "graph", "memory", "projects", "artifacts", "settings"],
      "settings",
    );
    const next = ensureTab(many, "costs", NOW);
    expect(next.center.tabs).toHaveLength(MAX_LAYOUT_TABS);
    expect(next.center.tabs.some((tab) => tab.panel === "costs")).toBe(true);
    expect(next.center.tabs.some((tab) => tab.panel === "workspace")).toBe(false);
  });

  it("关闭当前标签优先激活右邻，其次左邻", () => {
    const doc = docWith(["workspace", "tasks", "knowledge"], "tasks");
    const result = removeTab(doc, "tasks", NOW);
    expect(result.doc.center.tabs.map((tab) => tab.panel)).toEqual(["workspace", "knowledge"]);
    expect(result.doc.center.activeTabId).toBe("knowledge");
    expect(result.next).toBe("knowledge");

    const left = removeTab(docWith(["workspace", "tasks"], "tasks"), "tasks", NOW);
    expect(left.next).toBe("workspace");
  });

  it("关闭非当前标签不改变焦点", () => {
    const doc = docWith(["workspace", "tasks", "knowledge"], "tasks");
    const result = removeTab(doc, "knowledge", NOW);
    expect(result.doc.center.activeTabId).toBe("tasks");
    expect(result.next).toBeNull();
  });

  it("关闭最后一个标签返回 null", () => {
    const result = removeTab(docWith(["workspace"], "workspace"), "workspace", NOW);
    expect(result.doc.center.tabs).toEqual([]);
    expect(result.next).toBeNull();
  });

  it("预设会补齐当前视图并应用 Inspector / 终端偏好", () => {
    const preset = layoutPresetById("developer");
    expect(preset).not.toBeNull();
    const doc = applyPresetLayout(createDefaultLayout("settings", NOW), preset!, "settings", NOW);
    expect(doc.presetId).toBe("developer");
    expect(doc.center.tabs.map((tab) => tab.panel)).toEqual([
      "workspace",
      "tasks",
      "task-detail",
      "settings",
    ]);
    expect(doc.center.activeTabId).toBe("workspace");
    expect(doc.right.inspectorVisible).toBe(true);
    expect(doc.bottom.terminalOpen).toBe(true);
  });

  it("Inspector 显隐可写回三态", () => {
    const doc = createDefaultLayout("workspace", NOW);
    expect(setInspectorVisible(doc, false, NOW).right.inspectorVisible).toBe(false);
    expect(setInspectorVisible(doc, true, NOW).right.inspectorVisible).toBe(true);
    expect(setInspectorVisible(doc, null, NOW).right.inspectorVisible).toBeNull();
  });

  it("保存后可读回；损坏数据回退默认布局", () => {
    const key = layoutStorageKey("tenant", "user");
    const store = storage();
    const doc = ensureTab(createDefaultLayout("workspace", NOW), "costs", NOW);
    saveLayout(key, doc, store);
    expect(loadLayout(key, "workspace", store, NOW).center.tabs.map((tab) => tab.panel)).toEqual([
      "workspace",
      "costs",
    ]);

    store.setItem(key, "{not-json");
    expect(loadLayout(key, "tasks", store, NOW).center.tabs.map((tab) => tab.panel)).toEqual(["tasks"]);

    store.setItem(key, JSON.stringify({ schemaVersion: 99 }));
    expect(loadLayout(key, "tasks", store, NOW).center.activeTabId).toBe("tasks");
  });

  it("重置只保留当前视图", () => {
    const doc = ensureTab(ensureTab(createDefaultLayout("workspace", NOW), "tasks", NOW), "costs", NOW);
    const reset = resetLayout("knowledge", NOW);
    expect(doc.center.tabs).toHaveLength(3);
    expect(reset.center.tabs.map((tab) => tab.panel)).toEqual(["knowledge"]);
    expect(reset.presetId).toBe("custom");
  });

  it("所有预设都在 Schema 白名单内且至少一个标签", () => {
    for (const preset of LAYOUT_PRESETS) {
      expect(preset.tabs.length).toBeGreaterThan(0);
      expect(layoutPresetById(preset.id)).not.toBeNull();
    }
  });
});
