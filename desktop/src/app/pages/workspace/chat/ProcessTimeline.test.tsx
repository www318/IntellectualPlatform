// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { applyEvent, type ChatTurn } from "../chat-stream";
import { ProcessTimeline } from "./ProcessTimeline";

afterEach(cleanup);

const planStep = {
  id: "planner",
  tool: "",
  label: "规则回退",
  kind: "plan" as const,
  status: "completed" as const,
  detail: "寒暄无需调用工具，直接回答。",
};

function finishedTurn(): ChatTurn {
  return {
    id: "t1",
    role: "assistant",
    text: "你好",
    streaming: false,
    process: [planStep],
  };
}

describe("ProcessTimeline terminal state", () => {
  it("does not say it is still planning after a finished direct answer", () => {
    render(<ProcessTimeline steps={[planStep]} streaming={false} />);
    expect(screen.getByText("已完成")).toBeTruthy();
    expect(document.body.textContent).not.toContain("正在规划");
    expect(document.body.textContent).not.toContain("正在理解问题");
  });

  it("still shows a live planning hint while the stream is open", () => {
    render(<ProcessTimeline steps={[]} streaming />);
    expect(document.body.textContent).toContain("正在规划步骤");
    expect(document.body.textContent).toContain("正在理解问题并规划步骤");
  });

  it("ignores a late planner event after the turn reached a terminal state", () => {
    const done = applyEvent(
      { id: "t1", role: "assistant", text: "", streaming: true },
      { type: "done", status: "completed" },
    );
    const before = { ...done, process: [planStep] };
    const late = applyEvent(before, {
      type: "planner",
      mode: "rules",
      reason: "late duplicate",
      candidates: ["workspace_write"],
    });
    expect(late).toBe(before);
    expect(late.process).toEqual([planStep]);
  });

  it("keeps accepting planner events for a waiting-approval turn", () => {
    const waiting: ChatTurn = {
      id: "t1",
      role: "assistant",
      text: "",
      streaming: false,
      waitingApproval: true,
    };
    const updated = applyEvent(waiting, { type: "planner", mode: "rules", reason: "late" });
    expect(updated.process?.map((step) => step.id)).toEqual(["planner"]);
  });
});
