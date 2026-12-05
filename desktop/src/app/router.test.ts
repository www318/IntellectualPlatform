// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";

import { resolveRoute } from "./router";

async function loadRouter(initialHash: string) {
  vi.resetModules();
  window.history.replaceState(null, "", `/${initialHash}`);
  return import("./router");
}

describe("resolveRoute", () => {
  it("空地址落到工作空间，不算未知路由", () => {
    expect(resolveRoute("")).toEqual({ view: "workspace", id: null, unknownPath: null });
    expect(resolveRoute("#")).toEqual({ view: "workspace", id: null, unknownPath: null });
  });

  it("已知视图正常解析", () => {
    expect(resolveRoute("#/app/agent-board")).toEqual({
      view: "agent-board",
      id: null,
      unknownPath: null,
    });
    // `tasks` 是 taskSlug：解析成 task-detail，无 id 时由 dispatch 渲染任务列表。
    expect(resolveRoute("#/app/tasks")).toEqual({
      view: "task-detail",
      id: null,
      unknownPath: null,
    });
    expect(resolveRoute("#/app/change-review-session/abc")).toEqual({
      view: "change-review-session",
      id: "abc",
      unknownPath: null,
    });
  });

  it("未知视图返回 unknownPath，不再静默回落到工作空间", () => {
    expect(resolveRoute("#/app/more")).toEqual({
      view: "workspace",
      id: null,
      unknownPath: "app/more",
    });
    expect(resolveRoute("#/app/first-session")).toEqual({
      view: "workspace",
      id: null,
      unknownPath: "app/first-session",
    });
    expect(resolveRoute("#/nope/x")).toEqual({
      view: "workspace",
      id: null,
      unknownPath: "nope/x",
    });
  });

  it("旧地址仍可解析", () => {
    expect(resolveRoute("#/workspace/knowledge")).toEqual({
      view: "knowledge",
      id: null,
      unknownPath: null,
    });
  });
});

describe("goBack", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.history.replaceState(null, "", "/");
  });

  it("没有应用内历史时回到兜底视图", async () => {
    const router = await loadRouter("#/app/harnesses");
    router.goBack("more");
    expect(window.location.hash).toBe("#/app/extensions");
  });

  it("有应用内历史时使用浏览器后退而不是固定目的地", async () => {
    const router = await loadRouter("#/app/tasks");
    window.history.replaceState(null, "", "/#/app/workspace");
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    const back = vi.spyOn(window.history, "back").mockImplementation(() => {});

    router.goBack("tasks");

    expect(back).toHaveBeenCalledTimes(1);
    expect(window.location.hash).toBe("#/app/workspace");
  });
});
