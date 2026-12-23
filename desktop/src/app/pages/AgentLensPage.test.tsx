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

const SNAPSHOT = {
  snapshot_id: "8fff6b28-39d3-46fb-b683-0d4b07566102",
  phase: "answer_after_tools",
  attempt: 1,
  invocation_id: "",
  model: "deepseek-flash",
  status: "dispatched",
  coverage: "model_request",
  estimate_method: "chars_per_model",
  estimated_input_tokens: 1014,
  budget_tokens: 13312,
  context_window: 16384,
  max_output_tokens: 2048,
  truncated: false,
  included_count: 6,
  omitted_count: 0,
  provider_usage: { prompt_tokens: 929, completion_tokens: 598 },
  created_at: "2026-12-15T14:59:26.818348+00:00",
};

const SNAPSHOT_DETAIL = {
  ...SNAPSHOT,
  content_retained: false,
  items: [
    {
      item_id: "999933ea-fc01-40c4-8c92-f86723a6d4a6",
      item_ref: "",
      kind: "convention",
      label: "conventions",
      status: "included",
      reason_code: "",
      source_version: "",
      estimated_tokens: 0,
      chars: 0,
      line_range: null,
      content: null,
    },
  ],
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
    request.mockResolvedValueOnce({ run_id: "run-1", snapshots: [], count: 0 });
    render(<AgentLensPage />);

    await waitFor(() => expect(screen.getByText("没有注入项")).toBeTruthy());
    fireEvent.change(screen.getByLabelText("Run ID"), { target: { value: "run-1" } });
    fireEvent.click(screen.getByRole("button", { name: "加载快照" }));

    await waitFor(() => expect(screen.getByText("这个 Run 没有上下文快照")).toBeTruthy());
  });

  it("按后端包装读取 Run 上下文快照，并加载条目的真实元数据", async () => {
    request.mockResolvedValueOnce(BUNDLE);
    request.mockResolvedValueOnce({ run_id: "run-1", snapshots: [SNAPSHOT], count: 1 });
    request.mockResolvedValueOnce(SNAPSHOT_DETAIL);
    render(<AgentLensPage />);

    await waitFor(() => expect(screen.getByText("分区账单")).toBeTruthy());
    fireEvent.change(screen.getByLabelText("Run ID"), { target: { value: "run-1" } });
    fireEvent.click(screen.getByRole("button", { name: "加载快照" }));

    await waitFor(() => expect(screen.getByText("answer_after_tools · #1")).toBeTruthy());
    expect(screen.getByText("1014/13312")).toBeTruthy();
    expect(screen.getByText("6 included · 0 omitted")).toBeTruthy();
    expect(request.mock.calls[1][0]).toBe("/agent/runs/run-1/context-snapshots");

    fireEvent.click(screen.getByRole("button", { name: "8fff6b28-3" }));
    await waitFor(() =>
      expect(screen.getByText("正文未保留或已过保留期，仅保留元信息。")).toBeTruthy(),
    );
    expect(screen.getByText("conventions")).toBeTruthy();
    expect(screen.getByText("included")).toBeTruthy();
    expect(screen.getByText(/context 16384 · output 2048/)).toBeTruthy();
    expect(request.mock.calls[2][0]).toBe(
      "/agent/runs/run-1/context-snapshots/8fff6b28-39d3-46fb-b683-0d4b07566102",
    );
  });
});
