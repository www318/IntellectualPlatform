// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const navigate = vi.fn();
vi.mock("../router", () => ({
  useNavigate: () => navigate,
}));

const { NotFoundPage } = await import("./NotFoundPage");

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("NotFoundPage", () => {
  it("显示无法解析的地址并提供明确出口", () => {
    render(<NotFoundPage path="app/more" />);

    expect(screen.getByText("页面不存在")).toBeTruthy();
    expect(screen.getByText(/app\/more/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "打开代码工作台" }));
    expect(navigate).toHaveBeenCalledWith("workspace");

    fireEvent.click(screen.getByRole("button", { name: "打开 Agent 看板" }));
    expect(navigate).toHaveBeenCalledWith("agent-board");
  });
});
