// @vitest-environment jsdom
/**
 * Dialog 测试：模态语义、焦点进入与恢复、Esc、遮罩点击、背景 inert。
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Dialog } from "./Dialog";

afterEach(() => {
  cleanup();
  document.body.classList.remove("ui-modal-open");
  document.getElementById("root")?.remove();
});

describe("Dialog", () => {
  it("渲染 role=dialog、aria-modal 与标题", () => {
    render(
      <Dialog open onClose={() => {}} title="删除？">
        内容
      </Dialog>,
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(screen.getByText("删除？")).toBeTruthy();
    expect(screen.getByText("内容")).toBeTruthy();
  });

  it("打开时焦点进入面板，关闭后回到触发控件", async () => {
    function Harness() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            打开
          </button>
          <Dialog
            open={open}
            onClose={() => setOpen(false)}
            title="标题"
            showClose={false}
            footer={
              <button type="button" onClick={() => setOpen(false)}>
                确定
              </button>
            }
          >
            内容
          </Dialog>
        </>
      );
    }
    render(<Harness />);
    const trigger = screen.getByRole("button", { name: "打开" });
    trigger.focus();
    fireEvent.click(trigger);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "确定" })));
    fireEvent.click(screen.getByRole("button", { name: "确定" }));
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });

  it("Esc 触发 onClose", () => {
    const onClose = vi.fn();
    render(
      <Dialog open onClose={onClose} title="标题">
        内容
      </Dialog>,
    );
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("dismissible=false 时 Esc 不触发 onClose", () => {
    const onClose = vi.fn();
    render(
      <Dialog open onClose={onClose} title="标题" dismissible={false}>
        内容
      </Dialog>,
    );
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
  });

  it("点击遮罩触发 onClose，点击面板不触发", () => {
    const onClose = vi.fn();
    render(
      <Dialog open onClose={onClose} title="标题">
        内容
      </Dialog>,
    );
    const mask = document.querySelector(".ui-dialog-mask");
    expect(mask).toBeTruthy();
    fireEvent.pointerDown(screen.getByText("内容"));
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.pointerDown(mask!);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("打开期间背景被 inert，关闭后恢复", async () => {
    const root = document.createElement("div");
    root.id = "root";
    document.body.appendChild(root);
    const { rerender } = render(
      <Dialog open onClose={() => {}} title="标题">
        内容
      </Dialog>,
    );
    await waitFor(() => expect(root.hasAttribute("inert")).toBe(true));
    expect(root.getAttribute("aria-hidden")).toBe("true");
    rerender(
      <Dialog open={false} onClose={() => {}} title="标题">
        内容
      </Dialog>,
    );
    await waitFor(() => expect(root.hasAttribute("inert")).toBe(false));
    expect(root.hasAttribute("aria-hidden")).toBe(false);
  });

  it("嵌套弹层只有最上层响应 Esc", () => {
    const outerClose = vi.fn();
    const innerClose = vi.fn();
    render(
      <>
        <Dialog open onClose={outerClose} title="外层">
          外层内容
        </Dialog>
        <Dialog open onClose={innerClose} title="内层">
          内层内容
        </Dialog>
      </>,
    );
    fireEvent.keyDown(document, { key: "Escape" });
    expect(innerClose).toHaveBeenCalledTimes(1);
    expect(outerClose).not.toHaveBeenCalled();
  });

  it("Tab 焦点在面板内循环", async () => {
    render(
      <Dialog open onClose={() => {}} title="标题" showClose={false}>
        <button type="button">第一</button>
        <button type="button">第二</button>
      </Dialog>,
    );
    const first = screen.getByRole("button", { name: "第一" });
    const second = screen.getByRole("button", { name: "第二" });
    await waitFor(() => expect(document.activeElement).toBe(first));
    second.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(first);
  });
});
