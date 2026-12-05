import { describe, expect, it } from "vitest";

import type { AgentNode } from "./types";
import { flattenTree } from "./RunTree";

function node(
  id: string,
  parent: string | null,
  sequence = 0,
  createdAt = "2026-12-05T10:00:00Z",
): AgentNode {
  return {
    run_id: id,
    parent_run_id: parent,
    root_run_id: "root",
    delegation_step_id: null,
    child_sequence: sequence,
    delegation_depth: parent ? 1 : 0,
    agent_id: `agent-${id}`,
    agent_name: id,
    status: "running",
    sandbox_profile: null,
    question: id,
    answer: null,
    error: null,
    created_at: createdAt,
    updated_at: createdAt,
  };
}

describe("flattenTree", () => {
  it("按父子关系与 child_sequence 展开，并保留深度", () => {
    const rows = flattenTree([
      node("root", null),
      node("child-2", "root", 1),
      node("child-1", "root", 0),
    ]);
    expect(rows.map((row) => row.node.run_id)).toEqual(["root", "child-1", "child-2"]);
    expect(rows.map((row) => row.depth)).toEqual([0, 1, 1]);
  });

  it("找不到父的孤立节点也会展示", () => {
    const rows = flattenTree([node("root", null), node("orphan", "missing")]);
    expect(rows.map((row) => row.node.run_id)).toEqual(["root", "orphan"]);
    expect(rows[1].depth).toBe(0);
  });

  it("成环时不会丢节点", () => {
    const rows = flattenTree([node("a", "b"), node("b", "a")]);
    expect(rows.map((row) => row.node.run_id).sort()).toEqual(["a", "b"]);
  });
});
