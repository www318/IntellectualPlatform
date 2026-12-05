import { describe, expect, it } from "vitest";

import { layoutDependencyGraph, type DependencyNodeInput } from "./collaboration-graph";

function task(id: string, dependsOn: string[] = [], status = "PENDING"): DependencyNodeInput {
  return { id, title: id, status, dependsOn };
}

function levelOf(layout: ReturnType<typeof layoutDependencyGraph>, id: string) {
  return layout.nodes.find((node) => node.id === id)?.level;
}

describe("layoutDependencyGraph", () => {
  it("按依赖深度分层，并生成方向正确的边", () => {
    const layout = layoutDependencyGraph([
      task("a"),
      task("b", ["a"]),
      task("c", ["b"]),
    ]);
    expect(levelOf(layout, "a")).toBe(0);
    expect(levelOf(layout, "b")).toBe(1);
    expect(levelOf(layout, "c")).toBe(2);
    expect(layout.edges).toEqual([
      { from: "a", to: "b" },
      { from: "b", to: "c" },
    ]);
    expect(layout.width).toBeGreaterThan(0);
    expect(layout.height).toBeGreaterThan(0);
    const a = layout.nodes.find((node) => node.id === "a")!;
    const c = layout.nodes.find((node) => node.id === "c")!;
    expect(c.x).toBeGreaterThan(a.x);
    expect(c.y).toBe(a.y);
  });

  it("没有依赖的任务放在同一层", () => {
    const layout = layoutDependencyGraph([task("a"), task("b"), task("c")]);
    expect(layout.nodes.every((node) => node.level === 0)).toBe(true);
    expect(layout.edges).toEqual([]);
  });

  it("忽略不存在的依赖", () => {
    const layout = layoutDependencyGraph([task("a", ["missing"])]);
    expect(layout.edges).toEqual([]);
    expect(levelOf(layout, "a")).toBe(0);
  });

  it("成环时仍返回有限层级与全部节点", () => {
    const layout = layoutDependencyGraph([task("a", ["b"]), task("b", ["a"])]);
    expect(layout.nodes).toHaveLength(2);
    expect(layout.edges).toHaveLength(2);
    expect(layout.nodes.every((node) => node.level < 2)).toBe(true);
  });
});
