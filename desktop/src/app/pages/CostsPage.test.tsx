// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { CostEntry, CostIntegrity } from "../../types";

vi.mock("../auth", () => ({
  useAuth: () => ({ user: { roles: ["admin"] } }),
}));

const request = vi.fn();
vi.mock("../api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
}));

const { CostsPage } = await import("./CostsPage");

const integrity: CostIntegrity = {
  days: 7,
  usage_calls: 0,
  usage_priced: 0,
  usage_unpriced: 0,
  pricing_errors: 0,
  usage_unmetered: 0,
  amount_total: 0,
  amount_estimated: 0,
  amount_actual: 0,
  state: "empty",
  missing_prices: [],
};

function entry(overrides: Record<string, unknown> = {}): CostEntry {
  return {
    id: "cost-1",
    execution_id: "12345678-1234-4abc-9def-1234567890ab",
    agent_run_id: null,
    usage_record_id: null,
    price_id: null,
    cost_type: "input_tokens",
    quantity: 1000,
    unit_price: 0.00002,
    amount: 0.02,
    currency: "USD",
    calculation_status: "estimated",
    created_at: "2026-12-15T00:00:00Z",
    ...overrides,
  } as unknown as CostEntry;
}

function mockCosts(entries: CostEntry[]) {
  request.mockImplementation((path: string) => {
    if (path === "/costs?limit=200") return Promise.resolve(entries);
    if (path.startsWith("/costs/summary")) return Promise.resolve([]);
    if (path === "/costs/integrity?days=7") return Promise.resolve(integrity);
    if (path === "/budgets" || path === "/model-prices" || path.startsWith("/projects")) {
      return Promise.resolve([]);
    }
    return Promise.reject(new Error(`未预期的请求 ${path}`));
  });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("CostsPage 运行归属", () => {
  it("execution_id 为空的有效账本条目显示未归属运行，不导致界面崩溃", async () => {
    mockCosts([
      entry({ id: "cost-without-execution", execution_id: null, amount: 0.03 }),
      entry({ id: "cost-with-execution", amount: 0.02 }),
    ]);

    render(<CostsPage />);

    expect(await screen.findByText("未归属运行")).toBeTruthy();
    expect(screen.getByText("12345678-123", { exact: true })).toBeTruthy();
    expect(screen.queryByText("界面启动失败")).toBeNull();
  });

  it("有真实 execution_id 的账本条目仍显示其运行短 ID", async () => {
    mockCosts([entry({ id: "cost-with-execution" })]);

    render(<CostsPage />);

    expect(await screen.findByText("12345678-123", { exact: true })).toBeTruthy();
    expect(screen.queryByText("未归属运行")).toBeNull();
  });
});
