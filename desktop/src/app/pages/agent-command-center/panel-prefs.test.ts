import { describe, expect, it } from "vitest";

import {
  ACC_LAYOUT_KEY,
  DEFAULT_CENTER_LAYOUT,
  clampInspectorWidth,
  clampNavWidth,
  clampTimelineHeight,
  normalizeCenterLayout,
  readCenterLayout,
  writeCenterLayout,
} from "./panel-prefs";

function memoryStorage(seed?: string) {
  const values = new Map<string, string>();
  if (seed !== undefined) values.set(ACC_LAYOUT_KEY, seed);
  return {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => {
      values.set(key, value);
    },
    value: () => values.get(ACC_LAYOUT_KEY),
  };
}

describe("指挥中心布局偏好", () => {
  it("宽度越界时夹到可用范围", () => {
    expect(clampNavWidth(20)).toBe(200);
    expect(clampNavWidth(999)).toBe(360);
    expect(clampInspectorWidth(100)).toBe(280);
    expect(clampInspectorWidth(999)).toBe(480);
    expect(clampTimelineHeight(100)).toBe(170);
    expect(clampTimelineHeight(999)).toBe(360);
  });

  it("损坏或缺失的存储回退默认布局", () => {
    expect(readCenterLayout(memoryStorage())).toEqual(DEFAULT_CENTER_LAYOUT);
    expect(readCenterLayout(memoryStorage("not-json"))).toEqual(DEFAULT_CENTER_LAYOUT);
    expect(normalizeCenterLayout({ navWidth: "x", inspectorCollapsed: "yes" })).toEqual(
      DEFAULT_CENTER_LAYOUT,
    );
  });

  it("写入后可恢复宽度与收起状态", () => {
    const storage = memoryStorage();
    writeCenterLayout(
      { navWidth: 260, inspectorWidth: 390, timelineHeight: 240, navCollapsed: true, inspectorCollapsed: false },
      storage,
    );
    expect(readCenterLayout(storage)).toEqual({
      navWidth: 260,
      inspectorWidth: 390,
      timelineHeight: 240,
      navCollapsed: true,
      inspectorCollapsed: false,
    });
  });
});
