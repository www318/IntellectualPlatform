import { describe, expect, it } from "vitest";

import { tabScrollDelta } from "./tab-scroll";

describe("tabScrollDelta", () => {
  const track = { left: 100, right: 400 };

  it("活动标签完全可见时不滚动", () => {
    expect(tabScrollDelta(track, { left: 150, right: 250 })).toBe(0);
  });

  it("活动标签在右侧被裁切时向右滚动到留出边距", () => {
    expect(tabScrollDelta(track, { left: 350, right: 450 })).toBe(54);
  });

  it("活动标签在左侧被裁切时向左滚动到留出边距", () => {
    expect(tabScrollDelta(track, { left: 80, right: 200 })).toBe(-24);
  });
});
