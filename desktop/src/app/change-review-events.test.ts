import { describe, expect, it } from "vitest";

import {
  connectionLabel,
  eventLabel,
  summarizeEvents,
} from "./change-review-events";
import { isTerminalEvent, type SessionEventFrame } from "./change-reviews-api";

function frame(
  sequence: number,
  type: string,
  payload: Record<string, unknown> = {},
): SessionEventFrame {
  return { sequence, type, payload, createdAt: "2026-12-04T00:00:00Z" };
}

describe("事件语义折叠", () => {
  it("从服务端事件推导任务状态，不引入服务端没有的事件", () => {
    const summary = summarizeEvents([
      frame(1, "execution.run.started"),
      frame(2, "execution.team.task.started", { task_key: "code" }),
      frame(3, "execution.team.task.succeeded", { task_key: "code" }),
      frame(4, "execution.team.task.started", { task_key: "security" }),
      frame(5, "execution.team.task.failed", { task_key: "security", error: "timeout" }),
      frame(6, "execution.usage.reported", { prompt_tokens: 120, completion_tokens: 40 }),
      frame(7, "execution.run.succeeded"),
    ]);

    expect(summary.started).toBe(true);
    expect(summary.finished).toBe(true);
    expect(summary.failed).toBe(false);
    expect(summary.runningTasks).toEqual([]);
    expect(summary.finishedTasks.map((item) => item.key)).toEqual(["code", "security"]);
    expect(summary.failedTasks).toEqual([{ key: "security", error: "timeout" }]);
    expect(summary.promptTokens).toBe(120);
    expect(summary.completionTokens).toBe(40);
  });

  it("运行失败时标记 failed，并保留进行中的任务", () => {
    const summary = summarizeEvents([
      frame(1, "execution.run.started"),
      frame(2, "execution.team.task.started", { task_key: "code" }),
      frame(3, "execution.run.failed"),
    ]);

    expect(summary.failed).toBe(true);
    expect(summary.runningTasks).toEqual(["code"]);
  });

  it("未知事件类型不参与统计", () => {
    const summary = summarizeEvents([frame(1, "execution.something.new")]);
    expect(summary.started).toBe(false);
    expect(summary.finishedTasks).toEqual([]);
  });
});

describe("终态与文案", () => {
  it("只有服务端终态事件会停止重连", () => {
    expect(isTerminalEvent("execution.run.succeeded")).toBe(true);
    expect(isTerminalEvent("execution.run.failed")).toBe(true);
    expect(isTerminalEvent("execution.run.cancelled")).toBe(true);
    expect(isTerminalEvent("execution.team.task.succeeded")).toBe(false);
  });

  it("事件与连接状态都有中文标签，未知值原样展示", () => {
    expect(eventLabel("execution.run.started")).toBe("审查启动");
    expect(eventLabel("execution.unknown")).toBe("execution.unknown");
    expect(connectionLabel("live")).toBe("实时");
    expect(connectionLabel("reconnecting")).toBe("重连中");
    // 循环把确定性失败的 "failed" 映射成 "error"，文案统一为「连接失败」。
    expect(connectionLabel("error")).toBe("连接失败");
  });
});
