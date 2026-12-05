import { describe, expect, it } from "vitest";

import type { RunEventItem } from "../../../types";
import {
  artifactFromStep,
  contextBillFromRunEvents,
  contextSnapshotsFromRunEvents,
  processFromRunEvents,
  reduceAgentEvent,
} from "./process";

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

describe("step receipts", () => {
  it("keeps the live tool result summary and attempts", () => {
    let steps = reduceAgentEvent(undefined, {
      type: "plan",
      steps: [{ step_id: "s1", tool: "workspace_read" }],
    });
    steps = reduceAgentEvent(steps, {
      type: "step_finished",
      step_id: "s1",
      status: "completed",
      duration_ms: 42,
      attempts: 2,
      result_summary: '{"path":"README.md"}',
    });

    expect(steps?.[0].summary).toBe('{"path":"README.md"}');
    expect(steps?.[0].attempts).toBe(2);
    expect(steps?.[0].detail).toBeUndefined();
  });

  it("rebuilds the receipt from persisted step events", () => {
    const steps = processFromRunEvents([
      runEvent("execution.plan.created", { steps: [{ step_id: "s1", tool: "workspace_list" }] }, 1),
      runEvent(
        "execution.step.succeeded",
        {
          step_id: "s1",
          tool: "workspace_list",
          latency_ms: 18,
          attempts: 3,
          attributes: { iteration: 1, result_summary: "共 12 个文件" },
        },
        2,
      ),
    ]);

    expect(steps[0].summary).toBe("共 12 个文件");
    expect(steps[0].attempts).toBe(3);
    expect(steps[0].durationMs).toBe(18);
  });

  it("does not invent a receipt when the event has none", () => {
    const steps = processFromRunEvents([
      runEvent("execution.step.succeeded", { step_id: "s1", tool: "web_search" }, 1),
    ]);
    expect(steps[0].summary).toBeUndefined();
    expect(steps[0].attempts).toBeUndefined();
  });
});

describe("artifact receipts", () => {
  const artifactStep = {
    id: "s1",
    tool: "publish_artifact",
    label: "发布交付物",
    kind: "workspace" as const,
    status: "completed" as const,
    summary: JSON.stringify({
      id: "art-1",
      name: "周报",
      filename: "weekly.md",
      version: 2,
      size_bytes: 2048,
      media_type: "text/markdown",
    }),
  };

  it("reads a real publish_artifact receipt", () => {
    const artifact = artifactFromStep(artifactStep);
    expect(artifact).toMatchObject({
      id: "art-1",
      name: "周报",
      filename: "weekly.md",
      version: 2,
      sizeBytes: 2048,
    });
  });

  it("falls back when the summary is truncated or unrelated", () => {
    expect(artifactFromStep({ ...artifactStep, summary: '{"id":"art-1","name":"周' })).toBeNull();
    expect(artifactFromStep({ ...artifactStep, tool: "workspace_write" })).toBeNull();
    expect(artifactFromStep({ ...artifactStep, status: "running" })).toBeNull();
    expect(artifactFromStep({ ...artifactStep, summary: "已发布" })).toBeNull();
  });
});

describe("context bill replay", () => {
  it("rebuilds the persisted bill including attachment receipts", () => {
    const bill = contextBillFromRunEvents([
      runEvent(
        "execution.context.bill",
        {
          tokens: 900,
          budget_tokens: 4000,
          truncated: true,
          coverage: "bundle_only",
          estimate_method: "chars_per_model",
          model: "doubao-pro",
          sections: [
            {
              section: "conventions",
              items: 1,
              tokens: 120,
              budget_tokens: 750,
              dropped: 1,
              truncated: true,
              reasons: ["命中规范"],
            },
          ],
          attachments: [
            {
              id: "att-1",
              kind: "file",
              label: "需求说明.md",
              status: "included",
              estimated_tokens: 200,
            },
          ],
        },
        1,
      ),
    ]);

    expect(bill?.coverage).toBe("bundle_only");
    expect(bill?.estimateMethod).toBe("chars_per_model");
    expect(bill?.sections[0].dropped).toBe(1);
    expect(bill?.attachments?.[0].label).toBe("需求说明.md");
  });

  it("returns null for runs recorded before the bill existed", () => {
    expect(contextBillFromRunEvents([runEvent("execution.step.started", {}, 1)])).toBeNull();
  });
});
describe("context snapshot replay", () => {
  it("rebuilds persisted snapshots keyed by snapshot id", () => {
    const snapshots = contextSnapshotsFromRunEvents([
      runEvent(
        "execution.context.snapshot",
        {
          snapshot_id: "snap-1",
          phase: "answer",
          attempt: 2,
          coverage: "model_request",
          estimated_input_tokens: 9_000,
          budget_tokens: 23_000,
          included_count: 5,
          omitted_count: 1,
          truncated: true,
        },
        1,
      ),
      runEvent("execution.context.snapshot", { snapshot_id: "snap-1", phase: "answer" }, 2),
    ]);
    expect(snapshots).toHaveLength(1);
    // 第二段只补了 phase：缺字段不能把已有的 attempt/计数重置成 0。
    expect(snapshots[0].attempt).toBe(2);
    expect(snapshots[0].omittedCount).toBe(1);
    expect(snapshots[0].includedCount).toBe(5);
  });

  it("returns an empty list when the run recorded no snapshot", () => {
    expect(contextSnapshotsFromRunEvents([runEvent("execution.step.started", {}, 1)])).toEqual([]);
  });
});
