import { beforeEach, describe, expect, it, vi } from "vitest";

const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("../../api", () => ({ client: { request } }));

import {
  fetchActiveRootRuns,
  fetchRunChildren,
  fetchRunEvents,
  fetchRunTree,
} from "./api";

describe("agent-command-center api", () => {
  beforeEach(() => {
    request.mockReset();
  });

  it("run tree / children 走共享 client 并编码 id", async () => {
    request.mockResolvedValue({});
    await fetchRunTree("run/1");
    await fetchRunChildren("run/1");
    expect(request.mock.calls[0][0]).toBe("/runs/run%2F1/tree");
    expect(request.mock.calls[1][0]).toBe("/runs/run%2F1/children");
  });

  it("根运行列表先取最大窗口，子运行不会挤掉根", async () => {
    request.mockResolvedValue([
      { id: "child-1", status: "running", parent_run_id: "root" },
      { id: "child-2", status: "running", parent_run_id: "root" },
      { id: "root", status: "running", updated_at: "2026-12-05T10:00:00Z" },
    ]);
    const runs = await fetchActiveRootRuns(5);
    expect(request).toHaveBeenCalledWith("/agent/runs?limit=100");
    expect(runs.map((run) => run.run_id)).toEqual(["root"]);
  });

  it("事件分页保留 after / limit 与 next_after", async () => {
    request.mockResolvedValue({
      events: [
        {
          aggregate_version: 12,
          event_type: "step_finished",
          aggregate_id: "run-1",
          occurred_at: "2026-12-05T00:00:00Z",
          payload: { run_id: "run-1", tool: "grep" },
        },
      ],
      next_after: 12,
    });

    const result = await fetchRunEvents("run-1", 11, 50);
    expect(request).toHaveBeenCalledWith(
      "/runs/run-1/events?format=json&after=11&limit=50",
      { signal: undefined },
    );
    expect(result.nextAfter).toBe(12);
    expect(result.terminal).toBe(false);
    expect(result.entries[0]).toMatchObject({ sequence: 12, type: "step_finished", tool: "grep" });
  });
});
