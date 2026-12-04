import { describe, expect, it } from "vitest";

import { isDone, isFailed, isRunning, layoutTree } from "./layout";
import type { AgentNode } from "./types";

function run(overrides: Partial<AgentNode> & { run_id: string }): AgentNode {
  return {
    parent_run_id: null,
    root_run_id: null,
    delegation_step_id: null,
    child_sequence: 0,
    delegation_depth: 0,
    agent_id: "agent-1",
    agent_name: "Agent",
    status: "completed",
    sandbox_profile: "standard",
    question: "任务",
    answer: null,
    error: null,
    created_at: "2026-12-04T10:00:00Z",
    updated_at: "2026-12-04T10:01:00Z",
    ...overrides,
  };
}

describe("layoutTree", () => {
  it("把父子关系排成从左到右的拓扑层", () => {
    const layout = layoutTree([
      run({ run_id: "root", parent_run_id: null, delegation_depth: 0 }),
      run({ run_id: "a", parent_run_id: "root", child_sequence: 0, delegation_depth: 1 }),
      run({ run_id: "b", parent_run_id: "root", child_sequence: 1, delegation_depth: 1 }),
    ]);
    const byId = new Map(layout.nodes.map((item) => [item.node.run_id, item]));
    expect(byId.get("root")!.x).toBeLessThan(byId.get("a")!.x);
    expect(byId.get("a")!.x).toBe(byId.get("b")!.x);
    // 同层按 child_sequence 纵向排开
    expect(byId.get("a")!.y).toBeLessThan(byId.get("b")!.y);
  });

  it("为每条父子边产出一条连线", () => {
    const layout = layoutTree([
      run({ run_id: "root", parent_run_id: null }),
      run({ run_id: "a", parent_run_id: "root", child_sequence: 0 }),
    ]);
    expect(layout.edges).toHaveLength(1);
    expect(layout.edges[0]).toMatchObject({ from: "root", to: "a", failed: false });
  });

  it("把失败的子运行标记成失败连线", () => {
    const layout = layoutTree([
      run({ run_id: "root", parent_run_id: null }),
      run({ run_id: "bad", parent_run_id: "root", status: "failed" }),
    ]);
    expect(layout.edges[0].failed).toBe(true);
  });

  it("三级委派也能排布，且孙节点在最右列", () => {
    const layout = layoutTree([
      run({ run_id: "root", parent_run_id: null, delegation_depth: 0 }),
      run({ run_id: "mid", parent_run_id: "root", delegation_depth: 1 }),
      run({ run_id: "leaf", parent_run_id: "mid", delegation_depth: 2 }),
    ]);
    const byId = new Map(layout.nodes.map((item) => [item.node.run_id, item]));
    expect(byId.get("root")!.x).toBeLessThan(byId.get("mid")!.x);
    expect(byId.get("mid")!.x).toBeLessThan(byId.get("leaf")!.x);
  });

  it("孤立节点（找不到父）当作根处理，不会丢节点", () => {
    const layout = layoutTree([
      run({ run_id: "orphan", parent_run_id: "missing-parent" }),
      run({ run_id: "other", parent_run_id: "missing-parent" }),
    ]);
    expect(layout.nodes).toHaveLength(2);
  });

  it("成环输入不会死循环，也不会丢节点", () => {
    // 后端保证 DAG，但前端不能信任任何输入：环必须安全降级，不能挂死画布。
    const layout = layoutTree([
      run({ run_id: "x", parent_run_id: "y" }),
      run({ run_id: "y", parent_run_id: "x" }),
    ]);
    expect(layout.nodes).toHaveLength(2);
  });

  it("空输入返回空画布尺寸而不是抛错", () => {
    const layout = layoutTree([]);
    expect(layout.nodes).toEqual([]);
    expect(layout.edges).toEqual([]);
    expect(layout.width).toBeGreaterThan(0);
    expect(layout.height).toBeGreaterThan(0);
  });

  it("节点数量与输入一致，不重复也不遗漏", () => {
    const runs = [
      run({ run_id: "root", parent_run_id: null }),
      run({ run_id: "a", parent_run_id: "root", child_sequence: 0 }),
      run({ run_id: "b", parent_run_id: "root", child_sequence: 1 }),
      run({ run_id: "c", parent_run_id: "a", child_sequence: 0 }),
    ];
    expect(layoutTree(runs).nodes).toHaveLength(runs.length);
  });
});

describe("状态分类", () => {
  it("区分失败、执行中与完成", () => {
    expect(isFailed("failed")).toBe(true);
    expect(isFailed("blocked")).toBe(true);
    expect(isFailed("completed")).toBe(false);

    expect(isRunning("running")).toBe(true);
    expect(isRunning("queued")).toBe(true);
    expect(isRunning("completed")).toBe(false);

    expect(isDone("completed")).toBe(true);
    expect(isDone("succeeded")).toBe(true);
    expect(isDone("failed")).toBe(false);
  });
});
