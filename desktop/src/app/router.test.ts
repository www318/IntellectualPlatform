// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";

import { routeHash, type ViewName } from "../router";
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
    for (const path of ["#/app/tasks", "#/workspace/tasks/", "#/professional/runs"]) {
      expect(resolveRoute(path)).toEqual({ view: "tasks", id: null, unknownPath: null });
      expect(resolveRoute(path.replace(/\/$/, "") + "/run-1")).toEqual({
        view: "task-detail", id: "run-1", unknownPath: null,
      });
    }
    expect(resolveRoute("#/app/change-review-session/abc")).toEqual({
      view: "change-review-session",
      id: "abc",
      unknownPath: null,
    });
  });

  it("带运行 id 的 Agent Timeline 深链不再丢失 id", () => {
    expect(resolveRoute("#/app/agent-timeline/run-1")).toEqual({
      view: "agent-timeline",
      id: "run-1",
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

describe("带 id 的视图", () => {
  // 每个从页面传 id 的视图都必须能写进地址再解析回来；漏登记 ID_VIEWS 时
  // 路由会静默丢掉 id，页面看起来「点了没反应」。
  const ID_CASES: ReadonlyArray<[ViewName, string]> = [
    ["task-detail", "run-1"],
    ["agent-timeline", "run-1"],
    ["agent-command-center", "run-1"],
    ["teams", "team-run-1"],
    ["plugin-detail", "plugin-1"],
    ["change-review-session", "session-1"],
    ["change-review-decisions", "session-1:run-1"],
    ["change-review-decision", "session-1:decision-1"],
    ["change-review-conflicts", "session-1:conflict-1"],
    ["change-review-human-review", "session-1"],
    ["change-review-trace", "session-1"],
    ["change-review-report", "session-1"],
  ];

  it("序列化后再解析，id 原样保留", () => {
    for (const [view, id] of ID_CASES) {
      const hash = routeHash(view, id);
      expect(resolveRoute(hash), `${view} -> ${hash}`).toEqual({
        view,
        id,
        unknownPath: null,
      });
    }
  });

  it("navigate 会把 Agent Timeline 的运行 id 写进地址", async () => {
    const router = await loadRouter("#/app/agent-timeline");
    router.navigate("agent-timeline", "run-1");
    expect(window.location.hash).toBe("#/app/agent-timeline/run-1");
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
