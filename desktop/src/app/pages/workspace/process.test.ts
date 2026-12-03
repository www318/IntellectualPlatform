import { describe, expect, it } from "vitest";

import type { RunEventItem } from "../../../types";
import { processFromRunEvents, reduceAgentEvent } from "./process";

function runEvent(
  event_type: string,
  payload: Record<string, unknown>,
  aggregate_version: number,
): RunEventItem {
  return {
    event_id: `e${aggregate_version}`,
    event_type,
    tenant_id: "t",
    source: "agent",
    aggregate_id: "run-1",
    aggregate_version,
    occurred_at: "2026-01-01T00:00:00Z",
    payload,
  };
}

describe("replan decisions", () => {
  it("appends the next round without dropping finished steps", () => {
    let steps = reduceAgentEvent(undefined, {
      type: "plan",
      steps: [
        { step_id: "s1", tool: "workspace_read" },
        { step_id: "s2", tool: "workspace_list" },
      ],
    });
    steps = reduceAgentEvent(steps, { type: "step_finished", step_id: "s1", status: "completed" });
    steps = reduceAgentEvent(steps, {
      type: "replan",
      iteration: 2,
      decision: "检查了 2 个步骤的结果，判断还需要继续处理。",
      steps: [{ step_id: "s3", tool: "workspace_write" }],
    });

    expect(steps?.map((step) => step.id)).toEqual(["s1", "s2", "decision-2", "s3"]);
    expect(steps?.find((step) => step.id === "s1")?.status).toBe("completed");
    const decision = steps?.find((step) => step.kind === "plan");
    expect(decision?.label).toBe("继续规划");
    expect(decision?.detail).toContain("还需要继续处理");
  });

  it("keeps earlier steps and records why automatic execution stopped", () => {
    let steps = reduceAgentEvent(undefined, {
      type: "plan",
      steps: [{ step_id: "s1", tool: "workspace_read" }],
    });
    steps = reduceAgentEvent(steps, {
      type: "replan",
      iteration: 3,
      decision: "已达到自动执行上限（3 轮 / 12 步），本轮结果已保留。",
      steps: [],
    });

    expect(steps?.map((step) => step.id)).toEqual(["s1", "decision-3"]);
    expect(steps?.[1].label).toBe("停止自动执行");
    expect(steps?.[1].detail).toContain("已达到自动执行上限");
  });

  it("keeps the planner source row when the plan arrives", () => {
    let steps = reduceAgentEvent(undefined, {
      type: "planner",
      mode: "model",
      reason: "planned",
      model: "qwen-max",
      candidates: ["web_search", "workspace_read"],
    });
    steps = reduceAgentEvent(steps, {
      type: "plan",
      steps: [{ step_id: "s1", tool: "web_search" }],
    });

    expect(steps?.map((step) => step.id)).toEqual(["planner", "s1"]);
    expect(steps?.[0].label).toBe("模型规划");
    expect(steps?.[0].detail).toContain("候选工具 2 个");
  });

  it("explains a rules fallback and its error", () => {
    const steps = reduceAgentEvent(undefined, {
      type: "planner",
      mode: "rules",
      reason: "model_error",
      error: "TimeoutError",
      candidates: ["web_search"],
    });
    expect(steps?.[0].label).toBe("规则回退");
    expect(steps?.[0].detail).toContain("TimeoutError");
  });

  it("rebuilds planner diagnostics from persisted run events", () => {
    const steps = processFromRunEvents([
      runEvent("execution.planner.selected", { mode: "rules", reason: "empty_plan" }, 1),
      runEvent("execution.plan.created", { steps: [{ step_id: "s1", tool: "workspace_read" }] }, 2),
    ]);
    expect(steps.map((step) => step.id)).toEqual(["planner", "s1"]);
    expect(steps[0].detail).toContain("没有给出可用步骤");
  });

  it("rebuilds replan rounds from persisted run events", () => {
    const steps = processFromRunEvents([
      runEvent("execution.plan.created", { steps: [{ step_id: "s1", tool: "workspace_read" }] }, 1),
      runEvent("execution.step.succeeded", { step_id: "s1", tool: "workspace_read" }, 2),
      runEvent(
        "execution.plan.created",
        {
          steps: [{ step_id: "s2", tool: "workspace_write" }],
          attributes: { replan: true, iteration: 2, decision: "还需要写入文件。" },
        },
        3,
      ),
      runEvent(
        "execution.plan.created",
        { steps: [], attributes: { replan: true, iteration: 3, decision: "验证连续失败 2 次，已停止自动修复；结果保留在执行记录中。" } },
        4,
      ),
    ]);

    expect(steps.map((step) => step.id)).toEqual(["s1", "decision-2", "s2", "decision-3"]);
    expect(steps.find((step) => step.id === "s1")?.status).toBe("completed");
    expect(steps.find((step) => step.id === "decision-3")?.label).toBe("停止自动执行");
  });
});
