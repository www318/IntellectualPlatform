// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it } from "vitest";

import { Tabs } from "./Tabs";

afterEach(cleanup);

const ITEMS = [
  { id: "all", label: "全部" },
  { id: "running", label: "运行中" },
  { id: "failed", label: "失败" },
];

function Harness() {
  const [active, setActive] = useState("all");
  return <Tabs items={ITEMS} active={active} onSelect={setActive} ariaLabel="任务筛选" />;
}

describe("Tabs", () => {
  it("渲染 tablist 与 tab 语义", () => {
    render(<Harness />);
    expect(screen.getByRole("tablist", { name: "任务筛选" }).getAttribute("aria-orientation")).toBe(
      "horizontal",
    );
    const tabs = screen.getAllByRole("tab");
    expect(tabs).toHaveLength(3);
    expect(tabs[0].getAttribute("aria-selected")).toBe("true");
    expect(tabs[1].getAttribute("aria-selected")).toBe("false");
    expect(tabs[1].getAttribute("tabindex")).toBe("-1");
  });

  it("方向键切换选中项并移动焦点", () => {
    render(<Harness />);
    const tabs = screen.getAllByRole("tab");
    tabs[0].focus();
    fireEvent.keyDown(tabs[0], { key: "ArrowRight" });
    expect(screen.getAllByRole("tab")[1].getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(screen.getAllByRole("tab")[1]);

    fireEvent.keyDown(screen.getAllByRole("tab")[1], { key: "End" });
    expect(screen.getAllByRole("tab")[2].getAttribute("aria-selected")).toBe("true");

    fireEvent.keyDown(screen.getAllByRole("tab")[2], { key: "Home" });
    expect(screen.getAllByRole("tab")[0].getAttribute("aria-selected")).toBe("true");
  });

  it("点击切换选中项", () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole("tab", { name: "失败" }));
    expect(screen.getByRole("tab", { name: "失败" }).getAttribute("aria-selected")).toBe("true");
  });
});
