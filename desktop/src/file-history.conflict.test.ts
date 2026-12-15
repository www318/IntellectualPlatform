// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";

import { showRevertConflict } from "./file-history";

afterEach(() => {
  document.body.innerHTML = "";
});

describe("R06 revert conflict view", () => {
  it("shows before, agent and current content in three distinct states and never offers an overwrite", () => {
    const before = "count = count;\nfooter\n";
    const agent = "count = count - 1;\nfooter\n";
    const current = "count = count - 1;\n// 手工保留\nfooter\n";
    showRevertConflict({
      status: "conflict",
      conflict: true,
      path: "public/index.html",
      message: "文件在 Agent 写入后被手工修改，本次没有覆盖。",
      before,
      agent,
      current,
    }, "fallback.html");

    const dialog = document.querySelector<HTMLElement>("#agent-diff-overlay .agent-conflict");
    expect(dialog).not.toBeNull();
    expect(dialog?.getAttribute("role")).toBe("dialog");
    const text = dialog?.textContent ?? "";
    expect(text).toContain("回滚已暂停 · public/index.html");
    expect(text).toContain("未覆盖当前文件");
    expect(text).toContain("当前文件没有被覆盖。请先比较下面三个版本，手动合并或另存后再决定是否重试回滚。");
    expect(text).toContain("① 原始版本 → ② Agent 写入后");
    expect(text).toContain("② Agent 写入后 → ③ 当前版本（已被手工修改）");
    expect(text).toContain("文件在 Agent 写入后被手工修改，本次没有覆盖。");
    expect(text).toContain("回滚没有修改磁盘");

    const heading = dialog?.querySelector(".agent-conflict-heading");
    expect(heading?.nextElementSibling?.textContent).toContain("count = count;");
    expect(dialog?.textContent).toContain("count = count - 1;");
    expect(dialog?.textContent).toContain("// 手工保留");

    const buttons = Array.from(dialog?.querySelectorAll("button") ?? []);
    expect(buttons.map((button) => button.textContent?.trim() ?? "")).toEqual(["✕", "关闭"]);
    dialog?.querySelector<HTMLElement>("[data-diff-close]")?.click();
    expect(document.getElementById("agent-diff-overlay")).toBeNull();
  });

  it("labels a deleted current file instead of inventing its content", () => {
    showRevertConflict({
      status: "conflict",
      conflict: true,
      path: "public/index.html",
      before: "before",
      agent: "agent",
      current: null,
    }, "fallback.html");
    expect(document.body.textContent).toContain("（当前文件已不存在）");
  });
});
