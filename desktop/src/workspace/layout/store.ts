import type { ViewName } from "../../router";
import {
  MAX_LAYOUT_TABS,
  createDefaultLayout,
  layoutToExport,
  normalizeLayout,
  parseLayoutExport,
  type LayoutDocument,
  type LayoutPreset,
  type LayoutTab,
} from "./schema";

/**
 * Layout Store：只管理布局这一层 UI 数据。
 *
 * 不导入 main.ts，也不触发业务请求；导航、paint、Inspector、终端
 * 这些副作用由调用方通过返回值 / onChange 自行处理。
 */

export interface LayoutStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export interface LayoutStoreOptions {
  storageKey: string;
  /** 默认使用 localStorage；传 null 可关闭持久化（测试 / 隐私模式） */
  storage?: LayoutStorage | null;
  onChange?: (layout: LayoutDocument) => void;
  onError?: (message: string, error?: unknown) => void;
  now?: () => Date;
  saveDelayMs?: number;
}

export interface LayoutImportResult {
  ok: boolean;
  warnings: string[];
  error?: string;
}

export interface ApplyPresetOptions {
  /** 当前视图不在预设中时，是否保留它（默认 true） */
  keepCurrent?: boolean;
}

function resolveStorage(): LayoutStorage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
}

export function layoutStorageKey(tenantSlug: string, userId: string): string {
  return `ipx.desktop.workspaceLayout.v1:${tenantSlug || "unknown"}:${userId || "anonymous"}`;
}

export class LayoutStore {
  private doc: LayoutDocument;
  private warnings: string[] = [];
  private saveTimer: ReturnType<typeof setTimeout> | null = null;
  private readonly scrollTops = new Map<ViewName, number>();
  private readonly loadedAt = new Map<ViewName, number>();

  private readonly storageKey: string;
  private readonly storage: LayoutStorage | null;
  private readonly onChange?: (layout: LayoutDocument) => void;
  private readonly onError?: (message: string, error?: unknown) => void;
  private readonly now: () => Date;
  private readonly saveDelayMs: number;

  constructor(options: LayoutStoreOptions) {
    this.storageKey = options.storageKey;
    this.storage = options.storage === undefined ? resolveStorage() : options.storage;
    this.onChange = options.onChange;
    this.onError = options.onError;
    this.now = options.now ?? (() => new Date());
    this.saveDelayMs = options.saveDelayMs ?? 300;
    this.doc = this.readStoredLayout();
  }

  get layout(): LayoutDocument {
    return this.doc;
  }

  get tabs(): readonly LayoutTab[] {
    return this.doc.center.tabs;
  }

  get activeTab(): LayoutTab {
    const active = this.doc.center.tabs.find((tab) => tab.id === this.doc.center.activeTabId);
    return active ?? this.doc.center.tabs[0];
  }

  get activeView(): ViewName {
    return this.activeTab.panel;
  }

  /** 最近一次读取 / 归一化产生的提示，供界面 toast 使用 */
  get loadWarnings(): string[] {
    return [...this.warnings];
  }

  hasTab(view: ViewName): boolean {
    return this.doc.center.tabs.some((tab) => tab.panel === view);
  }

  /** 打开或激活一个视图，返回最终应该导航到的视图。 */
  ensureTab(view: ViewName, activate = true): ViewName {
    const tabs = this.doc.center.tabs;
    let tab = tabs.find((item) => item.panel === view);
    let changed = false;

    if (!tab) {
      if (tabs.length >= MAX_LAYOUT_TABS) {
        const active = this.activeView;
        const removable = tabs.findIndex((item) => item.panel !== active && item.panel !== view);
        if (removable < 0) return active;
        tabs.splice(removable, 1);
      }
      tab = { id: view, panel: view };
      tabs.push(tab);
      this.doc.presetId = "custom";
      changed = true;
    }

    if (activate && this.doc.center.activeTabId !== tab.id) {
      this.doc.center.activeTabId = tab.id;
      changed = true;
    }
    if (changed) this.commit();
    return tab.panel;
  }

  /** 仅切换激活 Tab；视图不存在时返回 null。 */
  activateTab(view: ViewName): ViewName | null {
    const tab = this.doc.center.tabs.find((item) => item.panel === view);
    if (!tab) return null;
    if (this.doc.center.activeTabId !== tab.id) {
      this.doc.center.activeTabId = tab.id;
      this.commit();
    }
    return tab.panel;
  }

  /**
   * 关闭 Tab 并返回下一个应激活的视图。
   * 关闭最后一个 Tab 时自动补回 workspace，避免出现无视图状态。
   */
  closeTab(view: ViewName): ViewName {
    const tabs = this.doc.center.tabs;
    const index = tabs.findIndex((item) => item.panel === view);
    if (index < 0) return this.activeView;

    const closingActive = tabs[index].id === this.doc.center.activeTabId;
    tabs.splice(index, 1);
    if (tabs.length === 0) tabs.push({ id: "workspace", panel: "workspace" });

    const activeStillExists = tabs.some((tab) => tab.id === this.doc.center.activeTabId);
    if (closingActive || !activeStillExists) {
      const next = tabs[Math.min(index, tabs.length - 1)];
      this.doc.center.activeTabId = next.id;
    }
    this.doc.presetId = "custom";
    this.scrollTops.delete(view);
    this.loadedAt.delete(view);
    this.commit();
    return this.activeView;
  }

  /** 将 Tab 移动到目标下标（M1.1 拖拽排序复用）。 */
  reorderTab(view: ViewName, toIndex: number): boolean {
    const tabs = this.doc.center.tabs;
    const from = tabs.findIndex((item) => item.panel === view);
    if (from < 0) return false;
    const target = Math.max(0, Math.min(tabs.length - 1, toIndex));
    if (from === target) return false;
    const [tab] = tabs.splice(from, 1);
    tabs.splice(target, 0, tab);
    this.doc.presetId = "custom";
    this.commit();
    return true;
  }

  setInspectorVisible(visible: boolean | null): void {
    if (this.doc.right.inspectorVisible === visible) return;
    this.doc.right.inspectorVisible = visible;
    this.commit();
  }

  setTerminalOpen(open: boolean): void {
    if (this.doc.bottom.terminalOpen === open) return;
    this.doc.bottom.terminalOpen = open;
    this.commit();
  }

  /**
   * 应用预设，返回应激活的视图。
   * 默认保留当前视图：若它不在预设中，则作为额外 Tab 追加。
   */
  applyPreset(preset: LayoutPreset, options: ApplyPresetOptions = {}): ViewName {
    const keepCurrent = options.keepCurrent !== false;
    const current = this.activeView;
    const tabs: LayoutTab[] = [];
    const seen = new Set<ViewName>();

    for (const view of preset.tabs) {
      if (seen.has(view)) continue;
      seen.add(view);
      tabs.push({ id: view, panel: view });
      if (tabs.length >= MAX_LAYOUT_TABS) break;
    }
    if (tabs.length === 0) tabs.push({ id: "workspace", panel: "workspace" });

    let active: ViewName = tabs[0].panel;
    if (preset.focus && seen.has(preset.focus)) {
      // 预设指定了落点：应用后直接进入主视图，而不是停在原视图。
      active = preset.focus;
    } else if (keepCurrent && seen.has(current)) {
      active = current;
    }
    if (keepCurrent && !seen.has(current) && tabs.length < MAX_LAYOUT_TABS) {
      // 当前视图不在预设中：保留为额外 Tab，但焦点仍切到预设的主视图。
      tabs.push({ id: current, panel: current });
    }

    this.doc.center.tabs = tabs;
    this.doc.center.activeTabId = active;
    this.doc.presetId = preset.id;
    this.doc.right.inspectorVisible = preset.inspectorVisible;
    this.doc.bottom.terminalOpen = preset.terminalOpen;
    this.commit();
    return this.activeView;
  }

  /** 恢复默认布局（保留指定视图）。 */
  reset(view: ViewName = "workspace"): ViewName {
    this.doc = createDefaultLayout(view, this.now());
    this.warnings = [];
    this.scrollTops.clear();
    this.loadedAt.clear();
    this.commit();
    return view;
  }

  importJson(text: string): LayoutImportResult {
    try {
      const { layout, warnings } = parseLayoutExport(text, { now: this.now() });
      this.doc = layout;
      this.warnings = warnings;
      this.scrollTops.clear();
      this.loadedAt.clear();
      this.commit();
      return { ok: true, warnings };
    } catch (error) {
      const message = error instanceof Error ? error.message : "无法解析布局文件";
      this.onError?.("导入布局失败", error);
      return { ok: false, warnings: [], error: message };
    }
  }

  exportJson(pretty = true): string {
    return JSON.stringify(layoutToExport(this.doc, this.now()), null, pretty ? 2 : 0);
  }

  /** 应用一份已经通过 schema 校验的布局文档（例如画廊里的远端布局）。 */
  applyDocument(layout: LayoutDocument): void {
    this.doc = layout;
    this.warnings = [];
    this.scrollTops.clear();
    this.loadedAt.clear();
    this.commit();
  }

  /** Tab 滚动位置：只保存在内存，重启后回到顶部。 */
  rememberScroll(view: ViewName, scrollTop: number): void {
    this.scrollTops.set(view, Math.max(0, scrollTop));
  }

  takeScroll(view: ViewName, fallback = 0): number {
    return this.scrollTops.get(view) ?? fallback;
  }

  /** 记录视图最近一次数据加载时间，用于 30 秒内的软切换。 */
  markLoaded(view: ViewName, at: number = Date.now()): void {
    this.loadedAt.set(view, at);
  }

  isFresh(view: ViewName, ttlMs = 30_000, at: number = Date.now()): boolean {
    const loaded = this.loadedAt.get(view);
    return loaded !== undefined && at - loaded <= ttlMs;
  }

  /** 立即写入持久化，退出或切换账号前调用。 */
  flush(): void {
    if (this.saveTimer !== null) {
      clearTimeout(this.saveTimer);
      this.saveTimer = null;
    }
    this.write();
  }

  clearStorage(): void {
    if (!this.storage) return;
    try {
      this.storage.removeItem(this.storageKey);
    } catch (error) {
      this.onError?.("清除布局失败", error);
    }
  }

  dispose(): void {
    this.flush();
  }

  private readStoredLayout(): LayoutDocument {
    const fallback = createDefaultLayout("workspace", this.now());
    if (!this.storage) return fallback;

    let raw: string | null = null;
    try {
      raw = this.storage.getItem(this.storageKey);
    } catch (error) {
      this.onError?.("读取布局失败", error);
      return fallback;
    }
    if (!raw) return fallback;

    try {
      const { layout, warnings } = normalizeLayout(JSON.parse(raw), { now: this.now() });
      this.warnings = warnings;
      return layout;
    } catch (error) {
      this.warnings = ["已忽略损坏的布局数据，使用默认布局"];
      this.onError?.("读取布局失败，已使用默认布局", error);
      return fallback;
    }
  }

  private commit(): void {
    this.doc.updatedAt = this.now().toISOString();
    this.pruneRuntime();
    this.onChange?.(this.doc);
    this.scheduleSave();
  }

  private pruneRuntime(): void {
    const views = new Set(this.doc.center.tabs.map((tab) => tab.panel));
    for (const view of this.scrollTops.keys()) {
      if (!views.has(view)) this.scrollTops.delete(view);
    }
    for (const view of this.loadedAt.keys()) {
      if (!views.has(view)) this.loadedAt.delete(view);
    }
  }

  private scheduleSave(): void {
    if (!this.storage) return;
    if (this.saveTimer !== null) clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(() => {
      this.saveTimer = null;
      this.write();
    }, this.saveDelayMs);
  }

  private write(): void {
    if (!this.storage) return;
    try {
      this.storage.setItem(this.storageKey, JSON.stringify(this.doc));
    } catch (error) {
      this.onError?.("保存布局失败", error);
    }
  }
}
