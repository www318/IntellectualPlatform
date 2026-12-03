import { describe, expect, it } from "vitest";

import { APP_VIEWS, type ViewName } from "../router";
import { NATIVE_VIEWS, viewRoute } from "./dispatch";

/**
 * 迁移覆盖率护栏。
 *
 * 全部可路由视图都必须由原生 React 页面承接，且不重复、不遗漏。
 */
describe("view dispatch", () => {
  it("每个可路由视图都有且只有一个原生页面", () => {
    expect(new Set(NATIVE_VIEWS).size).toBe(NATIVE_VIEWS.length);
    expect(new Set(NATIVE_VIEWS)).toEqual(new Set(APP_VIEWS));
  });

  it("所有已注册视图都返回 native", () => {
    for (const view of NATIVE_VIEWS) expect(viewRoute(view)).toBe("native");
  });

  it("未知视图不会伪装成可路由页面", () => {
    expect(viewRoute("not-a-view" as ViewName)).toBe("unavailable");
  });
});
