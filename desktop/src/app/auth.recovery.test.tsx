// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError } from "@ipx/ui-contract";
const { request, clear } = vi.hoisted(() => ({ request: vi.fn(), clear: vi.fn() }));
vi.mock("./api", () => ({
  client: { request, setUnauthorizedHandler: vi.fn() },
  session: { hydrate: vi.fn(), token: () => "mock", clear },
}));
import { AuthProvider, useAuth } from "./auth";

function Probe() {
  const auth = useAuth();
  return <button onClick={() => void auth.reconnect()}>
    {auth.user?.id ?? (auth.offlineSession ? "offline" : auth.ready ? "login" : "checking")}
  </button>;
}

afterEach(() => { cleanup(); vi.resetAllMocks(); });

it("离线冷启动保留会话，联网后重新读取身份且不重复发送", async () => {
  request.mockRejectedValueOnce(new TypeError("offline")).mockResolvedValueOnce({ id: "verified" });
  render(<AuthProvider><Probe /></AuthProvider>);
  await screen.findByText("offline");
  expect(clear).not.toHaveBeenCalled();
  fireEvent(window, new Event("online"));
  fireEvent(window, new Event("online"));
  await screen.findByText("verified");
  expect(request.mock.calls).toEqual([["/auth/me"], ["/auth/me"]]);
});

it("重新验证返回 401 时清理失效会话", async () => {
  request.mockRejectedValueOnce(new TypeError("offline")).mockRejectedValueOnce(new ApiError("expired", 401));
  render(<AuthProvider><Probe /></AuthProvider>);
  fireEvent.click(await screen.findByText("offline"));
  await screen.findByText("login");
  expect(clear).toHaveBeenCalledOnce();
});
