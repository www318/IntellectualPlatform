// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  RunDeliveries,
  RunDeliveryAttemptsList,
  deliveryBuildText,
  deliveryCheckLabel,
  deliveryParentText,
  deliveryStatusLabel,
  type RunDeliveryAttempt,
} from "./RunDeliveries";

const request = vi.fn();
vi.mock("../api", () => ({ client: { request: (...args: unknown[]) => request(...args) } }));

afterEach(cleanup);

function attempt(no: number, overrides: Partial<RunDeliveryAttempt> = {}): RunDeliveryAttempt {
  return {
    id: `attempt-${no}`,
    run_id: "run-1",
    attempt_no: no,
    status: "passed",
    goal: "让减号把计数减一",
    summary: `尝试 ${no} 的摘要`,
    build: { version: "0.1.0+counter.1", sha256: "a".repeat(64) },
    changes: [],
    checks: [],
    unresolved: [],
    evidence: [],
    digest: "b".repeat(64),
    ...overrides,
  };
}

describe("delivery presentation helpers", () => {
  it("labels pass/fail and missing status without pretending to pass", () => {
    expect(deliveryStatusLabel("passed")).toBe("通过");
    expect(deliveryStatusLabel("failed")).toBe("未通过");
    expect(deliveryStatusLabel(undefined)).toBe("未记录");
    expect(deliveryCheckLabel("failed")).toBe("未通过");
  });

  it("shows a short build digest and says when it is missing", () => {
    expect(deliveryBuildText({ version: "0.1.0+counter.1", sha256: "1234567890abcdef" })).toBe(
      "0.1.0+counter.1 · sha256 1234567890abcdef…",
    );
    expect(deliveryBuildText({ version: "demo", algorithm: "sha256-stable-json(manifest)", sha256: "a".repeat(64) }))
      .toBe("demo · 源码清单 sha256 aaaaaaaaaaaaaaaa…");
    expect(deliveryBuildText(undefined)).toBe("未记录构建摘要");
    expect(deliveryBuildText({})).toBe("版本未记录 · 摘要未记录");
  });

  it("links a repair attempt to its failed parent", () => {
    const first = attempt(1, { status: "failed" });
    const second = attempt(2, { parent_attempt_id: first.id });
    expect(deliveryParentText(second, [first, second])).toBe("修复自尝试 1（未通过）");
    expect(deliveryParentText(second, [second])).toBe("修复自更早的尝试");
    expect(deliveryParentText(first, [first, second])).toBeNull();
  });
});

describe("RunDeliveryAttemptsList", () => {
  it("keeps the failed attempt and its unresolved item visible next to the repair", () => {
    const first = attempt(1, {
      status: "failed",
      summary: "减号验证失败",
      checks: [
        { id: "plus-two", status: "passed", expected: "计数：2", actual: "计数：2" },
        { id: "minus-one", status: "failed", expected: "计数：1", actual: "计数：2" },
      ],
      unresolved: ["减号按钮无效"],
      evidence: ["counter-report.json#step-11"],
    });
    const second = attempt(2, {
      parent_attempt_id: first.id,
      summary: "修复后全量重跑通过",
    });
    render(<RunDeliveryAttemptsList attempts={[first, second]} />);
    expect(screen.getByText("编程交付记录")).toBeTruthy();
    expect(screen.getByText("2 次尝试")).toBeTruthy();
    expect(document.body.textContent).toContain("尝试 1");
    expect(document.body.textContent).toContain("未通过");
    expect(document.body.textContent).toContain("减号验证失败");
    expect(document.body.textContent).toContain("未通过项（1）");
    expect(document.body.textContent).toContain("减号按钮无效");
    expect(document.body.textContent).toContain("期望 计数：1 · 实际 计数：2");
    expect(document.body.textContent).toContain("修复自尝试 1（未通过）");
    expect(document.body.textContent).toContain("修复后全量重跑通过");
    expect(document.body.textContent).toContain("counter-report.json#step-11");
  });

  it("shows a build summary and check pass state instead of only a status badge", () => {
    render(
      <RunDeliveryAttemptsList
        attempts={[
          attempt(1, {
            checks: [{ id: "reset-zero", status: "passed", expected: "计数：0", actual: "计数：0" }],
          }),
        ]}
      />,
    );
    expect(document.body.textContent).toContain("0.1.0+counter.1 · sha256 aaaaaaaaaaaaaaaa…");
    expect(document.body.textContent).toContain("检查（1）");
    expect(document.body.textContent).toContain("reset-zero");
    expect(document.body.textContent).toContain("期望 计数：0 · 实际 计数：0");
  });
});

describe("RunDeliveries", () => {
  it("loads the attempts for a Team Run again when it reaches completion", async () => {
    request.mockResolvedValueOnce([]);
    const view = render(<RunDeliveries runId="team-run-1" revision="running:" />);
    await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
    expect(request).toHaveBeenLastCalledWith("/runs/team-run-1/deliveries");
    expect(screen.queryByText("编程交付记录")).toBeNull();

    request.mockResolvedValueOnce([
      attempt(1, {
        summary: "修复后全量回归通过",
        checks: [{ id: "c1", status: "passed", expected: "减一后显示 1", actual: "PASS" }],
      }),
    ]);
    view.rerender(<RunDeliveries runId="team-run-1" revision="completed:2026-12-15T09:00:00Z" />);
    await waitFor(() => expect(screen.getByText("编程交付记录")).toBeTruthy());
    expect(request).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).toContain("修复后全量回归通过");
    expect(document.body.textContent).toContain("减一后显示 1");
  });
});
