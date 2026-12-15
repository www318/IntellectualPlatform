// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { RunStatusChip } from "./RunDetailPage";

afterEach(cleanup);

describe("RunDetail run status", () => {
  it("uses the run outcome label for a partial supervisor instead of the ledger gap label", () => {
    render(<RunStatusChip status="partial" />);

    expect(screen.getByText("部分完成").className).toContain("warn");
    expect(screen.queryByText("存在缺口")).toBeNull();
  });

  it("keeps the shared labels for ordinary run states", () => {
    render(<RunStatusChip status="succeeded" />);

    expect(screen.getByText("已成功")).toBeTruthy();
  });
});
