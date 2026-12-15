import { describe, expect, it } from "vitest";

import type { TeamBoard, TeamRunSummary } from "../../types";
import { syncRunSummaryFromBoard } from "./TeamsPage";

function summary(overrides: Partial<TeamRunSummary> = {}): TeamRunSummary {
  return {
    id: "run-running",
    team_id: "team-1",
    team_name: "Browser QA Fix Loop",
    objective: "后台运行 R03",
    status: "RUNNING",
    created_at: "2026-12-15T04:36:00Z",
    completed_at: null,
    task_count: 1,
    ...overrides,
  };
}

function board(status: string, completedAt: string | null): TeamBoard {
  return {
    run: {
      id: "run-running",
      team_id: "team-1",
      team_name: "Browser QA Fix Loop",
      objective: "后台运行 R03",
      status,
      completed_at: completedAt,
      created_at: "2026-12-15T04:36:00Z",
    },
    stats: { total: 1, pending: 0, running: 0, succeeded: 1, failed: 0 },
    columns: { pending: [], running: [], succeeded: ["r03"], failed: [] },
    tasks: [],
  } as unknown as TeamBoard;
}

describe("syncRunSummaryFromBoard", () => {
  it("updates the selected run picker after a board poll sees completion", () => {
    const first = summary();
    const other = summary({ id: "run-other", status: "completed" });
    const before = [first, other];
    const next = syncRunSummaryFromBoard(before, board("completed", "2026-12-15T04:38:12Z"));

    expect(next[0].status).toBe("completed");
    expect(next[0].completed_at).toBe("2026-12-15T04:38:12Z");
    expect(next[0].task_count).toBe(1);
    expect(next[1]).toBe(other);
    expect(first.status).toBe("RUNNING");
  });

  it("returns the same list when the summary already matches", () => {
    const before = [summary({ status: "completed", completed_at: "2026-12-15T04:38:12Z" })];
    expect(syncRunSummaryFromBoard(before, board("completed", "2026-12-15T04:38:12Z"))).toBe(before);
  });

  it("does not add a run that is not in the current list", () => {
    const before = [summary({ id: "another-run" })];
    expect(syncRunSummaryFromBoard(before, board("completed", "2026-12-15T04:38:12Z"))).toBe(before);
  });
});
