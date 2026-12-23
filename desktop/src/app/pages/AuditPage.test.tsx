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

  it("按服务器 offset 加载更早的审计记录，并能过滤新增记录", async () => {
    const first = Array.from({ length: 200 }, (_, index) => log(index + 1));
    const older = Array.from({ length: 25 }, (_, index) => log(index + 201));
    request.mockImplementation((path: string) => {
      if (path === "/audit-logs?limit=200") return Promise.resolve(first);
      if (path === "/audit-logs?limit=200&offset=200") return Promise.resolve(older);
      return Promise.resolve([]);
    });

    render(<AuditPage />);

    expect(await screen.findByText("auth.login.1")).toBeTruthy();
    expect(screen.getByText(/共 200 条 · 第 1\/10 页/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "加载更多审计记录" }));

    expect(await screen.findByText(/共 225 条 · 第 1\/12 页/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "加载更多审计记录" })).toBeNull();
    expect(request.mock.calls.map(([path]) => path).filter((path) => String(path).startsWith("/audit-logs"))).toEqual([
      "/audit-logs?limit=200",
      "/audit-logs?limit=200&offset=200",
    ]);

    fireEvent.change(screen.getByLabelText("过滤审计记录"), { target: { value: "auth.login.225" } });
    fireEvent.click(screen.getByRole("button", { name: "过滤" }));

    expect(await screen.findByText("auth.login.225")).toBeTruthy();
    expect(screen.getByText("1 / 225 条")).toBeTruthy();
  });

  it("满页时继续加载，短页后停止请求并隐藏按钮", async () => {
    const first = Array.from({ length: 200 }, (_, index) => log(index + 1));
    const second = Array.from({ length: 200 }, (_, index) => log(index + 201));
    const third = Array.from({ length: 5 }, (_, index) => log(index + 401));
    request.mockImplementation((path: string) => {
      if (path === "/audit-logs?limit=200") return Promise.resolve(first);
      if (path === "/audit-logs?limit=200&offset=200") return Promise.resolve(second);
      if (path === "/audit-logs?limit=200&offset=400") return Promise.resolve(third);
      return Promise.resolve([]);
    });

    render(<AuditPage />);

    expect(await screen.findByText("auth.login.1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "加载更多审计记录" }));
    expect(await screen.findByText(/共 400 条 · 第 1\/20 页/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "加载更多审计记录" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "加载更多审计记录" }));

    expect(await screen.findByText(/共 405 条 · 第 1\/21 页/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "加载更多审计记录" })).toBeNull();
    expect(request.mock.calls.map(([path]) => path).filter((path) => String(path).startsWith("/audit-logs"))).toEqual([
      "/audit-logs?limit=200",
      "/audit-logs?limit=200&offset=200",
      "/audit-logs?limit=200&offset=400",
    ]);
  });

  it("加载更多失败时保留现有记录，并可重试成功", async () => {
    const first = Array.from({ length: 200 }, (_, index) => log(index + 1));
    const older = Array.from({ length: 5 }, (_, index) => log(index + 201));
    let attempts = 0;
    request.mockImplementation((path: string) => {
      if (path === "/audit-logs?limit=200") return Promise.resolve(first);
      if (path === "/audit-logs?limit=200&offset=200") {
        attempts += 1;
        return attempts === 1 ? Promise.reject(new Error("第二页读取失败")) : Promise.resolve(older);
      }
      return Promise.resolve([]);
    });

    render(<AuditPage />);

    expect(await screen.findByText("auth.login.1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "加载更多审计记录" }));
    expect((await screen.findByRole("alert")).textContent).toContain("加载更多审计记录失败：第二页读取失败");
    expect(screen.getByText(/共 200 条 · 第 1\/10 页/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "加载更多审计记录" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "加载更多审计记录" }));
    expect(await screen.findByText(/共 205 条 · 第 1\/11 页/)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: "加载更多审计记录" })).toBeNull();
    expect(attempts).toBe(2);
  });
});
