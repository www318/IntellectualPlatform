// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const request = vi.fn();
vi.mock("../api", () => ({ client: { request: (...args: unknown[]) => request(...args) } }));
vi.mock("../router", () => ({ useNavigate: () => vi.fn() }));

const { AgentLensPage } = await import("./AgentLensPage");

const BUNDLE = {
  generated_at: "2026-12-06T10:00:00Z",
  empty: false,
  model: "gpt-5.1",
  items: [
    {
      section: "preferences",
      source: "记忆 · mem-1",
      label: "中文偏好",
      text: "周报默认使用中文，先给结论。",
      why: "用户偏好命中",
      ref: "mem-1",
    },
  ],
  bill: {
    model: "gpt-5.1",
    tokens: 640,
    budget_tokens: 1500,
    truncated: true,
    sections: [
      {
        section: "preferences",
        items: 6,
        chars: 1280,
        tokens: 640,
        budget_chars: 3000,
        budget_tokens: 1500,
        dropped: 2,
        truncated: true,
        reasons: ["预算裁剪 2 条"],
      },
    ],
    coverage: "bundle_only",
    estimate_method: "chars_per_model",
  },
  errors: {},
  trace: {},
  prompt: "PROMPT",
};

afterEach(() => {
  cleanup();
  request.mockReset();
});

describe("AgentLensPage", () => {
  it("展示真实分区账单、注入项与 why", async () => {
    request.mockResolvedValueOnce(BUNDLE);
    render(<AgentLensPage />);

    await waitFor(() => expect(screen.getByText("分区账单")).toBeTruthy());
    expect(screen.getByText("640")).toBeTruthy();
    expect(screen.getByText(/省略 2/)).toBeTruthy();
    expect(screen.getAllByText("用户偏好与记忆").length).toBeGreaterThan(0);
    expect(screen.getByText("记忆 · mem-1")).toBeTruthy();
    expect(screen.getByText(/why：用户偏好命中/)).toBeTruthy();
    expect(request.mock.calls[0][0]).toContain("/context/bundle?");
  });

  it("没有快照时显示明确缺失态，不生成推算值", async () => {
    request.mockResolvedValueOnce({ ...BUNDLE, items: [], empty: true, bill: { ...BUNDLE.bill, sections: [], tokens: 0 } });
    request.mockResolvedValueOnce([]);
    render(<AgentLensPage />);

    await waitFor(() => expect(screen.getByText("没有注入项")).toBeTruthy());
    fireEvent.change(screen.getByLabelText("Run ID"), { target: { value: "run-1" } });
    fireEvent.click(screen.getByRole("button", { name: "加载快照" }));

    await waitFor(() => expect(screen.getByText("这个 Run 没有上下文快照")).toBeTruthy());
  });
});
