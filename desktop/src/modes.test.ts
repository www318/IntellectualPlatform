import { describe, expect, it } from "vitest";

import { APP_VIEWS } from "./router";
import {
  WORKSPACES,
  navItemFor,
  navItems,
  workspaceForView,
  workspaceMenuItems,
} from "./modes";

describe("五大工作区导航", () => {
  it("恰好五个工作区", () => {
    expect(WORKSPACES.map((workspace) => workspace.id)).toEqual([
      "agent",
      "knowledge",
      "development",
      "integrations",
      "admin",
    ]);
  });

  it("覆盖全部路由视图，且每个视图只出现一次", () => {
    const views = navItems().map((item) => item.view);
    expect(new Set(views).size).toBe(views.length);
    expect(new Set(views)).toEqual(new Set(APP_VIEWS));
  });

  it("每个视图都能反查到所属工作区", () => {
    for (const view of APP_VIEWS) {
      expect(workspaceForView(view), view).not.toBeNull();
    }
  });

  it("工作区首页属于自己，且不是详情页", () => {
    for (const workspace of WORKSPACES) {
      expect(workspaceForView(workspace.home)?.id).toBe(workspace.id);
      const home = navItemFor(workspace.home);
      expect(home, workspace.home).not.toBeNull();
      expect(home?.detail).not.toBe(true);
      expect(workspaceMenuItems(workspace).some((item) => item.view === workspace.home)).toBe(true);
    }
  });

  it("所有条目都有标签与图标", () => {
    for (const item of navItems()) {
      expect(item.label.trim(), item.view).not.toBe("");
      expect(item.icon, item.view).toContain("<");
    }
  });
});
