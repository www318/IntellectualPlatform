// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Budget, CostIntegrity, Organization } from "../../types";

vi.mock("../auth", () => ({
  useAuth: () => ({ user: { roles: ["admin"] } }),
}));

const request = vi.fn();
vi.mock("../api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
}));

const { EnterpriseOverviewPage } = await import("./EnterpriseOverviewPage");

const organizations: Organization[] = [
  { id: "org-1", name: "总部", department_count: 2 },
];

const budgets: Budget[] = [
  {
    id: "bg-1",
    project_id: null,
    budget_type: "amount",
    limit_amount: 100,
    currency: "USD",
    period: "monthly",
    warning_threshold: 0.8,
    status: "active",
    policy: "warn",
    spent: 120,
    ratio: 1.2,
    state: "exceeded",
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
  },
];

const integrity: CostIntegrity = {
  days: 7,
  state: "partial",
  complete: false,
  usage_calls: 10,
  usage_priced: 8,
  usage_unpriced: 2,
  pricing_errors: 0,
  usage_unmetered: 1,
  cost_entries: 8,
  amount_total: 12.5,
  amount_estimated: 2,
  amount_actual: 10.5,
  missing_prices: [{ provider: "openai", model: "gpt-5.1", calls: 2 }],
};

function backendResponse(path: string) {
  if (path.startsWith("/organizations")) return Promise.resolve(organizations);
  if (path.startsWith("/departments")) return Promise.resolve([]);
  if (path.startsWith("/users")) return Promise.resolve([]);
  if (path.startsWith("/budgets")) return Promise.resolve(budgets);
  if (path.startsWith("/costs/summary")) return Promise.resolve([{ key: "gpt-5.1", amount: 12.5, entries: 8 }]);
  if (path.startsWith("/costs/integrity")) return Promise.resolve(integrity);
  if (path.startsWith("/audit-logs")) return Promise.resolve([]);
  return Promise.resolve([]);
}

function mockBackend() {
  request.mockImplementation(backendResponse);
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("EnterpriseOverviewPage", () => {
  it("聚合真实分区并显示超额预算与成本", async () => {
    mockBackend();
    render(<EnterpriseOverviewPage />);

    expect(await screen.findByText("1 个已超额")).toBeTruthy();
    expect(screen.getByText("$12.50")).toBeTruthy();
    expect(screen.getByText("10 次调用")).toBeTruthy();
    expect(screen.getByText("部分")).toBeTruthy();
  });

  it("单个分区失败只标记该分区，其余数据仍展示", async () => {
    request.mockImplementation((path: string) =>
      path.startsWith("/audit-logs")
        ? Promise.reject(new Error("上游不可用"))
        : backendResponse(path),
    );
    render(<EnterpriseOverviewPage />);

    expect(await screen.findByText("审计加载失败")).toBeTruthy();
    expect(screen.getByText(/部分数据不可用/)).toBeTruthy();
    expect(screen.getByText("$12.50")).toBeTruthy();
  });
});
