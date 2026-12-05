// @vitest-environment jsdom
/**
 * Popover 测试：贴锚点渲染、外部点击关闭、Esc 关闭、焦点进入。
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useRef, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Popover } from "./Popover";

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
});
