import type { ViewName } from "../../router";
import {
  createDefaultLayout,
  MAX_LAYOUT_TABS,
  normalizeLayout,
  type LayoutDocument,
  type LayoutPreset,
  type LayoutTab,
} from "../../workspace/layout/schema";

type StorageLike = Pick<Storage, "getItem" | "setItem">;

export const LAYOUT_STORAGE_PREFIX = "ipx.desktop.workspaceLayout.v1";

export function layoutStorageKey(tenantId: string, userId: string): string {
  return `${LAYOUT_STORAGE_PREFIX}:${tenantId}:${userId}`;
}

function storageOrDefault(storage?: StorageLike): StorageLike | null {
  if (storage) return storage;
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function stamp(doc: LayoutDocument, now: Date): LayoutDocument {
  return { ...doc, updatedAt: now.toISOString() };
}

function tabFor(view: ViewName): LayoutTab {
  return { id: view, panel: view };
}

/** 读取布局；损坏或缺失时回退默认布局，不阻塞启动。 */
export function loadLayout(
  key: string | null,
  fallbackView: ViewName,
  storage?: StorageLike,
  now: Date = new Date(),
): LayoutDocument {
  if (!key) return createDefaultLayout(fallbackView, now);
  try {
    const raw = storageOrDefault(storage)?.getItem(key);
    if (!raw) return createDefaultLayout(fallbackView, now);
    return normalizeLayout(JSON.parse(raw) as unknown, { fallbackView, now }).layout;
  } catch {
    return createDefaultLayout(fallbackView, now);
  }
}

/** 写入布局；localStorage 不可用时只影响下次启动的恢复。 */
export function saveLayout(
  key: string,
  doc: LayoutDocument,
  storage?: StorageLike,
): void {
  try {
    storageOrDefault(storage)?.setItem(key, JSON.stringify(doc));
  } catch {
    // 忽略配额/隐私模式错误。
  }
}

export function hasTab(doc: LayoutDocument, view: ViewName): boolean {
  return doc.center.tabs.some((tab) => tab.panel === view);
}

/**
 * 确保视图存在于标签栏并激活。
 * 超过上限时淘汰最左侧的非当前标签（视图单例，不创建重复标签）。
 */
export function ensureTab(
  doc: LayoutDocument,
  view: ViewName,
  now: Date = new Date(),
): LayoutDocument {
  const existing = doc.center.tabs.find((tab) => tab.panel === view);
  if (existing) {
    if (doc.center.activeTabId === view) return doc;
    return stamp(
      { ...doc, center: { ...doc.center, activeTabId: view } },
      now,
    );
  }

  const tabs = [...doc.center.tabs];
  if (tabs.length >= MAX_LAYOUT_TABS) {
    const evictAt = tabs.findIndex(
      (tab) => tab.panel !== doc.center.activeTabId && tab.panel !== view,
    );
    if (evictAt >= 0) tabs.splice(evictAt, 1);
  }
  tabs.push(tabFor(view));

  return stamp(
    {
      ...doc,
      presetId: "custom",
      center: { tabs, activeTabId: view },
    },
    now,
  );
}

/** 关闭标签；返回文档与关闭当前标签后应激活的邻居（最后一个则为 null）。 */
export function removeTab(
  doc: LayoutDocument,
  view: ViewName,
  now: Date = new Date(),
): { doc: LayoutDocument; next: ViewName | null; removed: boolean } {
  const index = doc.center.tabs.findIndex((tab) => tab.panel === view);
  if (index < 0) return { doc, next: null, removed: false };

  const tabs = doc.center.tabs.filter((tab) => tab.panel !== view);
  const active = doc.center.activeTabId === view;
  const neighbor = tabs[index] ?? tabs[index - 1] ?? null;
  const next = active ? neighbor?.panel ?? null : null;

  return {
    doc: stamp(
      {
        ...doc,
        presetId: "custom",
        center: { tabs, activeTabId: active ? neighbor?.panel ?? null : doc.center.activeTabId },
      },
      now,
    ),
    next,
    removed: true,
  };
}

export function setInspectorVisible(
  doc: LayoutDocument,
  visible: boolean | null,
  now: Date = new Date(),
): LayoutDocument {
  return stamp({ ...doc, right: { inspectorVisible: visible } }, now);
}

/** 应用预设；默认保留当前视图，避免用户丢失上下文。 */
export function applyPresetLayout(
  doc: LayoutDocument,
  preset: LayoutPreset,
  current: ViewName,
  now: Date = new Date(),
): LayoutDocument {
  const tabs: LayoutTab[] = preset.tabs.slice(0, MAX_LAYOUT_TABS).map(tabFor);
  if (current && !tabs.some((tab) => tab.panel === current) && tabs.length < MAX_LAYOUT_TABS) {
    tabs.push(tabFor(current));
  }
  if (tabs.length === 0) tabs.push(tabFor(current || "workspace"));

  const focus = preset.focus && tabs.some((tab) => tab.panel === preset.focus)
    ? preset.focus
    : tabs[0].panel;

  return stamp(
    {
      ...doc,
      presetId: preset.id,
      center: { tabs, activeTabId: focus },
      right: { inspectorVisible: preset.inspectorVisible },
      bottom: { terminalOpen: preset.terminalOpen },
    },
    now,
  );
}

/** 重置为只包含当前视图的默认布局。 */
export function resetLayout(view: ViewName, now: Date = new Date()): LayoutDocument {
  return createDefaultLayout(view, now);
}
