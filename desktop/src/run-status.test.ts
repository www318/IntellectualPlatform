import { describe, expect, it } from "vitest";

import { runStatusMeta, statusMeta } from "./ui";

describe("runStatusMeta", () => {
  it("运行 partial 表示部分完成，不沿用账本的「存在缺口」", () => {
    expect(runStatusMeta("partial")).toEqual({ label: "部分完成", tone: "warn" });
    expect(statusMeta("partial")).toEqual({ label: "存在缺口", tone: "warn" });
  });

  it("补齐会被运行界面直接显示出来的英文状态", () => {
    expect(runStatusMeta("partially_succeeded").label).toBe("部分成功");
    expect(runStatusMeta("blocked").label).toBe("已阻塞");
    expect(runStatusMeta("replayed").label).toBe("已复用");
  });

  it("保留普通运行状态与现有文案", () => {
    expect(runStatusMeta("running").label).toBe("运行中");
    expect(runStatusMeta("completed").label).toBe("已完成");
    expect(runStatusMeta("unknown-state").label).toBe("unknown-state");
  });
});
