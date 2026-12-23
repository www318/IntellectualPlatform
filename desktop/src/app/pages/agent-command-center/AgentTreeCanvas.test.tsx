// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AgentTreeCanvas } from "./AgentTreeCanvas";
import type { AgentNode } from "./types";

class FakeResizeObserver {
  static active = new Set<FakeResizeObserver>();
  readonly callback: ResizeObserverCallback;

  constructor(callback: ResizeObserverCallback) {
    this.callback = callback;
  }

  observe() {
    FakeResizeObserver.active.add(this);
  }

  unobserve() {}

  disconnect() {
    FakeResizeObserver.active.delete(this);
  }

  fire() {
    this.callback([], this as unknown as ResizeObserver);
  }
}

const viewport = { width: 600, height: 360 };
const ownClientWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "clientWidth");
const ownClientHeight = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "clientHeight");

function restoreProperty(name: "clientWidth" | "clientHeight", descriptor?: PropertyDescriptor) {
  if (descriptor) Object.defineProperty(HTMLElement.prototype, name, descriptor);
  else delete (HTMLElement.prototype as unknown as Record<string, unknown>)[name];
}

function fireResize() {
  act(() => {
    for (const observer of [...FakeResizeObserver.active]) observer.fire();
  });
}

function node(id: string, overrides: Partial<AgentNode> = {}): AgentNode {
  return {
    run_id: id,
    parent_run_id: null,
    root_run_id: id,
    delegation_step_id: null,
    child_sequence: 0,
    delegation_depth: 0,
    agent_id: "agent-1",
    agent_name: "Agent",
    status: "completed",
    sandbox_profile: "standard",
    question: "任务",
    answer: null,
    error: null,
    created_at: "2026-12-04T10:00:00Z",
    updated_at: "2026-12-04T10:01:00Z",
    ...overrides,
  };
}

const twoNodes = [
  node("root"),
  node("child", { parent_run_id: "root", root_run_id: "root", delegation_depth: 1 }),
];

function renderCanvas(runs = twoNodes) {
  const result = render(
    <AgentTreeCanvas runs={runs} selectedRunId={runs[0].run_id} onSelect={vi.fn()} onOpen={vi.fn()} />,
  );
  const zoom = () => result.container.querySelector(".acc-canvas-zoom-value")?.textContent;
  return { ...result, zoom };
}

beforeEach(() => {
  viewport.width = 600;
  viewport.height = 360;
  FakeResizeObserver.active.clear();
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  Object.defineProperty(HTMLElement.prototype, "clientWidth", {
    configurable: true,
    get(this: HTMLElement) {
      return this.classList.contains("acc-canvas-scroll") ? viewport.width : 0;
    },
  });
  Object.defineProperty(HTMLElement.prototype, "clientHeight", {
    configurable: true,
    get(this: HTMLElement) {
      return this.classList.contains("acc-canvas-scroll") ? viewport.height : 0;
    },
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  restoreProperty("clientWidth", ownClientWidth);
  restoreProperty("clientHeight", ownClientHeight);
});

describe("AgentTreeCanvas 自动适配", () => {
  it("容器变窄后重新把拓扑放进视口", () => {
    const { zoom } = renderCanvas();
    expect(zoom()).toBe("100%");

    viewport.width = 432;
    fireResize();
    expect(zoom()).toBe("80%");
  });

  it("手动缩放后不被容器尺寸抢走比例，重新适配后恢复跟随", () => {
    const { zoom } = renderCanvas();
    viewport.width = 432;
    fireResize();
    expect(zoom()).toBe("80%");

    fireEvent.click(screen.getByRole("button", { name: "放大画布" }));
    expect(zoom()).toBe("90%");
    viewport.width = 552;
    fireResize();
    expect(zoom()).toBe("90%");

    fireEvent.click(screen.getByRole("button", { name: "适配" }));
    expect(zoom()).toBe("100%");
    viewport.width = 432;
    fireResize();
    expect(zoom()).toBe("80%");
  });

  it("切换任务树会恢复自动适配", () => {
    const { rerender, zoom } = renderCanvas();
    viewport.width = 432;
    fireResize();
    fireEvent.click(screen.getByRole("button", { name: "放大画布" }));
    expect(zoom()).toBe("90%");

    const next = [
      node("root-2"),
      node("child-2", { parent_run_id: "root-2", root_run_id: "root-2", delegation_depth: 1 }),
    ];
    rerender(
      <AgentTreeCanvas runs={next} selectedRunId="root-2" onSelect={vi.fn()} onOpen={vi.fn()} />,
    );
    expect(zoom()).toBe("80%");
  });
});
