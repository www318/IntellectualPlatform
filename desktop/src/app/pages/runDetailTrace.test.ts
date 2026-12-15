import { describe, expect, it } from "vitest";

import type { RunEventItem } from "../../types";
import { runDetailTraceEntry } from "./runDetailTrace";

function event(overrides: Partial<RunEventItem> = {}): RunEventItem {
  return {
    event_id: "evt-1",
    event_type: "execution.step.started",
    tenant_id: "tenant-1",
    source: "ipx.execution",
    aggregate_id: "run-1",
    aggregate_version: 7,
    occurred_at: "2026-12-15T01:41:53Z",
    payload: {
      status: "running",
      tool: "search_docs",
      step_id: "step-1",
      latency_ms: 120,
    },
    ...overrides,
  };
}

describe("runDetailTraceEntry", () => {
  it("does not turn the historical payload.status into a current event-row status", () => {
    const entry = runDetailTraceEntry(event());

    expect(entry.status).toBeUndefined();
    expect(entry.type).toBe("execution.step.started");
    expect(entry.id).toBe("evt-1-7");
    expect(entry.sequence).toBe(7);
    expect(entry.timestamp).toBe("2026-12-15T01:41:53Z");
  });

  it("preserves tool, step and duration detail without forwarding snapshot status", () => {
    const entry = runDetailTraceEntry(
      event({
        payload: {
          status: "succeeded",
          tool: "search_docs",
          step_id: "step-1",
          error: "x".repeat(100),
          latency_ms: 0,
        },
      }),
    );

    expect(entry.detail).toBe(`search_docs · 步骤 step-1 · ${"x".repeat(80)}`);
    expect(entry.durationMs).toBe(0);
    expect(entry.status).toBeUndefined();
  });
});
