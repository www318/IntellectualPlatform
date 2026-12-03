// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";

async function loadRouter(initialHash: string) {
  vi.resetModules();
  window.history.replaceState(null, "", `/${initialHash}`);
  return import("./router");
}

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
