// @vitest-environment jsdom
/**
 * Popover 测试：贴锚点渲染、外部点击关闭、Esc 关闭、焦点进入。
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useRef, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { computePopoverPosition, Popover } from "./Popover";

afterEach(cleanup);

function Harness({ onClose }: { onClose: () => void }) {
  const anchorRef = useRef<HTMLButtonElement | null>(null);
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" ref={anchorRef} onClick={() => setOpen(true)}>
        触发
      </button>
      <Popover open={open} anchor={anchorRef.current} onClose={() => { onClose(); setOpen(false); }}>
        <button type="button">浮层操作</button>
      </Popover>
    </>
  );
}

describe("Popover", () => {
  it("锚点存在时渲染浮层内容", async () => {
    render(<Harness onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "触发" }));
    await waitFor(() => expect(screen.getByText("浮层操作")).toBeTruthy());
    // 非模态浮层不应声明 aria-modal。
    expect(screen.getByRole("dialog").getAttribute("aria-modal")).toBeNull();
  });

  it("点击外部关闭", async () => {
    const onClose = vi.fn();
    render(<Harness onClose={onClose} />);
    fireEvent.click(screen.getByRole("button", { name: "触发" }));
    await waitFor(() => expect(screen.getByText("浮层操作")).toBeTruthy());
    fireEvent.pointerDown(document.body);
    expect(onClose).toHaveBeenCalled();
  });

  it("Esc 关闭", async () => {
    const onClose = vi.fn();
    render(<Harness onClose={onClose} />);
    fireEvent.click(screen.getByRole("button", { name: "触发" }));
    await waitFor(() => expect(screen.getByText("浮层操作")).toBeTruthy());
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });

  it("打开时焦点进入浮层", async () => {
    render(<Harness onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "触发" }));
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole("button", { name: "浮层操作" })),
    );
  });

  it("锚点被布局移动后重新定位", async () => {
    const anchor = document.createElement("button");
    document.body.appendChild(anchor);
    const rect = (top: number) =>
      ({
        x: 100,
        y: top,
        left: 100,
        top,
        right: 180,
        bottom: top + 20,
        width: 80,
        height: 20,
        toJSON: () => ({}),
      }) as DOMRect;
    let current = rect(500);
    anchor.getBoundingClientRect = () => current;
    try {
      render(
        <Popover open anchor={anchor} onClose={() => {}}>
          <button type="button">浮层操作</button>
        </Popover>,
      );
      const dialog = await screen.findByRole("dialog");
      await waitFor(() => expect(dialog.style.top).toBe("528px"));

      // 锚点上移 400px：没有 resize/scroll 事件，浮层也必须跟随。
      current = rect(100);
      await waitFor(() => expect(dialog.style.top).toBe("128px"));
    } finally {
      anchor.remove();
    }
  });
});

describe("computePopoverPosition", () => {
  const panel = { width: 268, height: 450 };
  // 账号行位于窗口左下角：模拟 900×600 下侧栏锚点。
  const accountAnchor = { left: 56, top: 500, right: 268, bottom: 520 };

  it("900×600 下向空间不足时翻转到上方并完整留在视口内", () => {
    const position = computePopoverPosition(accountAnchor, panel, { width: 900, height: 600 }, "bottom");
    expect(position.placement).toBe("top");
    expect(position.left).toBeGreaterThanOrEqual(8);
    expect(position.left + panel.width).toBeLessThanOrEqual(900 - 8);
    expect(position.top).toBeGreaterThanOrEqual(8);
    expect(position.top + Math.min(panel.height, position.maxHeight ?? panel.height)).toBeLessThanOrEqual(600 - 8);
  });

  it("900×600 下短菜单仍紧贴锚点上方，而不是被顶到视口顶部", () => {
    const shortPanel = { width: 268, height: 135 };
    const position = computePopoverPosition(accountAnchor, shortPanel, { width: 900, height: 600 }, "top");
    expect(position.placement).toBe("top");
    expect(position.top).toBe(accountAnchor.top - shortPanel.height - 8);
    expect(position.top + shortPanel.height).toBeLessThanOrEqual(600 - 8);
  });

  it.each([
    [1024, 800],
    [1280, 800],
    [1440, 900],
  ])("%i×%i 下账号菜单完整落在视口内", (width, height) => {
    const anchor = { left: 56, top: height - 100, right: 268, bottom: height - 80 };
    const position = computePopoverPosition(anchor, panel, { width, height }, "top");
    expect(position.left).toBeGreaterThanOrEqual(8);
    expect(position.left + panel.width).toBeLessThanOrEqual(width - 8);
    expect(position.top).toBeGreaterThanOrEqual(8);
    const visible = Math.min(panel.height, position.maxHeight ?? panel.height);
    expect(position.top + visible).toBeLessThanOrEqual(height - 8);
  });

  it("垂直空间都放不下时压缩最大高度并保持贴边", () => {
    const position = computePopoverPosition(
      { left: 40, top: 140, right: 240, bottom: 160 },
      { width: 260, height: 600 },
      { width: 600, height: 300 },
      "bottom",
    );
    expect(position.maxHeight).toBeGreaterThan(0);
    expect(position.maxHeight!).toBeLessThan(600);
    expect(position.top).toBeGreaterThanOrEqual(8);
    expect(position.top + Math.min(600, position.maxHeight!)).toBeLessThanOrEqual(300 - 8);
  });

  it("水平方向同样支持翻转与收敛", () => {
    const position = computePopoverPosition(
      { left: 880, top: 100, right: 980, bottom: 120 },
      { width: 240, height: 160 },
      { width: 1000, height: 700 },
      "right",
    );
    expect(position.placement).toBe("left");
    expect(position.left).toBe(880 - 240 - 8);
    expect(position.top).toBeGreaterThanOrEqual(8);
  });
});
