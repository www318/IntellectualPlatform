import { describe, expect, it } from "vitest";

import { parseRoute, routeHash } from "./router";

/**
 * 路由只支持 `view + 单 id`。E2E 曾暴露一个真实缺陷：除 tasks 外所有视图的
 * id 都被丢弃，导致 Change Review 各页面始终显示「缺少 Session ID」。
 */
describe("hash 路由的 id 传递", () => {
  it("Change Review 视图保留 id", () => {
    expect(parseRoute("#/app/change-review-session/sid-1")).toEqual({
      view: "change-review-session",
      id: "sid-1",
    });
    expect(parseRoute("#/app/change-review-decision/sid-1:did-1")).toEqual({
      view: "change-review-decision",
      id: "sid-1:did-1",
    });
    expect(parseRoute("#/app/change-review-trace/sid-1")).toEqual({
      view: "change-review-trace",
      id: "sid-1",
    });
  });

  it("复合键经 encodeURIComponent 后能原样还原", () => {
    const hash = routeHash("change-review-decisions", "sid-1:rid-1");
    expect(hash).toBe("#/app/change-review-decisions/sid-1%3Arid-1");
    expect(parseRoute(hash)).toEqual({
      view: "change-review-decisions",
      id: "sid-1:rid-1",
    });
  });

  it("tasks 详情仍然可用", () => {
    expect(parseRoute("#/app/tasks/run-1")).toEqual({ view: "task-detail", id: "run-1" });
    expect(routeHash("task-detail", "run-1")).toBe("#/app/tasks/run-1");
  });

  it("Agent Timeline 的运行 id 同样保留", () => {
    expect(parseRoute("#/app/agent-timeline/run-1")).toEqual({
      view: "agent-timeline",
      id: "run-1",
    });
    expect(routeHash("agent-timeline", "run-1")).toBe("#/app/agent-timeline/run-1");
  });

  it("不需要 id 的视图忽略多余段，未知视图返回 null", () => {
    expect(parseRoute("#/app/settings/ignored")).toEqual({ view: "settings", id: null });
    expect(parseRoute("#/app/not-a-view")).toBeNull();
  });

  it("非法百分号编码不抛异常", () => {
    expect(parseRoute("#/app/change-review-session/%E0%A4%A")).toEqual({
      view: "change-review-session",
      id: "%E0%A4%A",
    });
  });
});
