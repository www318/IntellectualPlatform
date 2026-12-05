// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AuditLog } from "../../types";

vi.mock("../auth", () => ({
  useAuth: () => ({ user: { roles: ["admin"] } }),
}));

const request = vi.fn();
vi.mock("../api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
}));

const { AuditPage } = await import("./AuditPage");

function log(index: number): AuditLog {
  return {
    id: `log-${index}`,
    action: `auth.login.${index}`,
    resource_type: "user",
    resource_id: `user-${index}`,
    created_at: "2026-12-05T00:00:00Z",
    user_id: null,
  };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("AuditPage 分页", () => {
  it("审计记录分页展示，翻页后切换到第二页", async () => {
    request.mockImplementation((path: string) =>
      Promise.resolve(path.startsWith("/audit-logs") ? Array.from({ length: 25 }, (_, index) => log(index + 1)) : []),
    );

    render(<AuditPage />);

    expect(await screen.findByText("auth.login.1")).toBeTruthy();
    expect(screen.getByText(/共 25 条 · 第 1\/2 页/)).toBeTruthy();
    expect(screen.queryByText("auth.login.21")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "下一页" }));

    expect(screen.getByText("auth.login.21")).toBeTruthy();
    expect(screen.queryByText("auth.login.1")).toBeNull();
    expect(screen.getByText(/共 25 条 · 第 2\/2 页/)).toBeTruthy();
  });
});
