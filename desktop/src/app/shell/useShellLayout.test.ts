import { describe, expect, it } from "vitest";

import { INSPECTOR_AUTO_HIDE_WIDTH, resolveInspectorVisible } from "./useShellLayout";

describe("Inspector 显隐", () => {
  it("没有显式偏好时默认收起", () => {
    expect(resolveInspectorVisible(undefined, false)).toBe(false);
    expect(resolveInspectorVisible(null, false)).toBe(false);
  });

  it("显式偏好可以展开", () => {
    expect(resolveInspectorVisible(true, false)).toBe(true);
    expect(resolveInspectorVisible(false, false)).toBe(false);
  });

  it("窄窗口始终隐藏，即使偏好为展开", () => {
    expect(resolveInspectorVisible(true, true)).toBe(false);
    expect(INSPECTOR_AUTO_HIDE_WIDTH).toBe(1280);
  });
});
