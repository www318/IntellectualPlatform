// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const request = vi.fn();
vi.mock("../api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
}));

const { KnowledgePage } = await import("./KnowledgePage");
const { IntelligencePage } = await import("./IntelligencePage");

const KB = {
  id: "kb-1",
  name: "产品手册",
  description: "产品与交付文档",
  document_count: 1,
  created_at: "2026-12-01T00:00:00Z",
};

const DOC = {
  id: "doc-1",
  filename: "manual.pdf",
  media_type: "application/pdf",
  byte_size: 2048,
  version: 1,
  status: "INDEXED",
  checksum: "abc",
  chunk_count: 12,
  index_error: null,
  created_at: "2026-12-01T00:00:00Z",
};

function mockKnowledgeErrorOnce() {
  let documentCalls = 0;
  request.mockImplementation((path: string) => {
    if (path === "/knowledge-bases") return Promise.resolve([KB]);
    if (path.includes("/documents")) {
      documentCalls += 1;
      return documentCalls === 1
        ? Promise.reject(new Error("索引服务不可用"))
        : Promise.resolve([DOC]);
    }
    return Promise.resolve(null);
  });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("KnowledgePage", () => {
  it("文档文件名是可聚焦按钮，点击后暴露选中态", async () => {
    request.mockImplementation((path: string) => {
      if (path === "/knowledge-bases") return Promise.resolve([KB]);
      if (path.includes("/documents")) return Promise.resolve([DOC]);
      return Promise.resolve(null);
    });

    render(<KnowledgePage />);

    const name = await screen.findByRole("button", { name: "manual.pdf" });
    expect(name.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(name);
    expect(name.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: /产品手册/ }).getAttribute("aria-current")).toBe("true");
  });

  it("文档加载失败时展示错误态，重试后恢复列表", async () => {
    mockKnowledgeErrorOnce();

    render(<KnowledgePage />);

    expect(await screen.findByText("索引服务不可用")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    expect(await screen.findByRole("button", { name: "manual.pdf" })).toBeTruthy();
  });
});

describe("IntelligencePage", () => {
  it("日报不可用时展示空态与错误重试", async () => {
    request.mockRejectedValue(new Error("日报服务不可用"));

    render(<IntelligencePage />);

    expect(await screen.findByText("日报服务不可用")).toBeTruthy();
    expect(screen.getByText("这一天还没有日报")).toBeTruthy();
    const calls = request.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    expect(request.mock.calls.length).toBeGreaterThan(calls);
  });
});
