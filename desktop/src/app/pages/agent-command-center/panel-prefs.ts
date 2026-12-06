/**
 * Agent 指挥中心的布局偏好。
 *
 * 四个区域的分工固定，但不同窗口宽度下用户需要的导航与详情宽度不同。
 * 只保存“宽度 + 是否收起”，不保存画布缩放：缩放属于一次观察状态，
 * 下次打开时按当前任务树重新适配更合理。
 */

export const ACC_LAYOUT_KEY = "ipx.desktop.agentCenter.layout.v1";

export const DEFAULT_NAV_WIDTH = 224;
export const MIN_NAV_WIDTH = 200;
export const MAX_NAV_WIDTH = 360;

export const DEFAULT_INSPECTOR_WIDTH = 320;
export const MIN_INSPECTOR_WIDTH = 280;
export const MAX_INSPECTOR_WIDTH = 480;

export const DEFAULT_TIMELINE_HEIGHT = 260;
export const MIN_TIMELINE_HEIGHT = 170;
export const MAX_TIMELINE_HEIGHT = 360;

export interface CenterLayoutPrefs {
  navWidth: number;
  inspectorWidth: number;
  timelineHeight: number;
  navCollapsed: boolean;
  inspectorCollapsed: boolean;
}

export const DEFAULT_CENTER_LAYOUT: CenterLayoutPrefs = {
  navWidth: DEFAULT_NAV_WIDTH,
  inspectorWidth: DEFAULT_INSPECTOR_WIDTH,
  timelineHeight: DEFAULT_TIMELINE_HEIGHT,
  navCollapsed: false,
  inspectorCollapsed: false,
};

type StorageLike = Pick<Storage, "getItem" | "setItem">;

export function clampNavWidth(value: number): number {
  return Math.max(MIN_NAV_WIDTH, Math.min(MAX_NAV_WIDTH, Math.round(value)));
}

export function clampInspectorWidth(value: number): number {
  return Math.max(MIN_INSPECTOR_WIDTH, Math.min(MAX_INSPECTOR_WIDTH, Math.round(value)));
}

export function clampTimelineHeight(value: number): number {
  return Math.max(MIN_TIMELINE_HEIGHT, Math.min(MAX_TIMELINE_HEIGHT, Math.round(value)));
}

/** 容错归一化：损坏字段回退默认值，不让坏 localStorage 破坏整个页面。 */
export function normalizeCenterLayout(raw: unknown): CenterLayoutPrefs {
  const source = (raw ?? {}) as Partial<Record<keyof CenterLayoutPrefs, unknown>>;
  const navWidth = Number(source.navWidth);
  const inspectorWidth = Number(source.inspectorWidth);
  const timelineHeight = Number(source.timelineHeight);
  return {
    navWidth: Number.isFinite(navWidth) && navWidth > 0
      ? clampNavWidth(navWidth)
      : DEFAULT_NAV_WIDTH,
    inspectorWidth: Number.isFinite(inspectorWidth) && inspectorWidth > 0
      ? clampInspectorWidth(inspectorWidth)
      : DEFAULT_INSPECTOR_WIDTH,
    timelineHeight: Number.isFinite(timelineHeight) && timelineHeight > 0
      ? clampTimelineHeight(timelineHeight)
      : DEFAULT_TIMELINE_HEIGHT,
    navCollapsed: source.navCollapsed === true,
    inspectorCollapsed: source.inspectorCollapsed === true,
  };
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

export function readCenterLayout(storage?: StorageLike): CenterLayoutPrefs {
  try {
    const raw = storageOrDefault(storage)?.getItem(ACC_LAYOUT_KEY);
    if (!raw) return { ...DEFAULT_CENTER_LAYOUT };
    return normalizeCenterLayout(JSON.parse(raw));
  } catch {
    return { ...DEFAULT_CENTER_LAYOUT };
  }
}

export function writeCenterLayout(prefs: CenterLayoutPrefs, storage?: StorageLike): void {
  try {
    storageOrDefault(storage)?.setItem(ACC_LAYOUT_KEY, JSON.stringify(prefs));
  } catch {
    // localStorage 不可用时只影响下次恢复，不影响当前布局。
  }
}
