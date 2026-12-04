// @vitest-environment jsdom
/**
 * Drawer 测试：侧滑语义、关闭方式、内容滚动容器。
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Drawer } from "./Drawer";

afterEach(() => {
  cleanup();
  document.body.classList.remove("ui-modal-open");
});

describe("Drawer", () => {
  it("渲染模态语义与左右侧样式", () => {
    const { rerender } = render(
      <Drawer open onClose={() => {}} title="Agent 详情" side="left">
        详情内容
      </Drawer>,
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.className).toContain("ui-drawer-left");
    expect(screen.getByText("详情内容")).toBeTruthy();

    rerender(
      <Drawer open onClose={() => {}} title="Agent 详情" side="right">
        详情内容
      </Drawer>,
    );
    expect(screen.getByRole("dialog").className).toContain("ui-drawer-right");
  });

  it("Esc 关闭，遮罩点击关闭", () => {
    const onClose = vi.fn();
    render(
      <Drawer open onClose={onClose} title="详情">
        内容
      </Drawer>,
    );
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    const mask = document.querySelector(".ui-drawer-mask");
    expect(mask).toBeTruthy();
    fireEvent.pointerDown(mask!);
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("内容区独立滚动", () => {
    const { container } = render(
      <Drawer open onClose={() => {}} title="详情">
        内容
      </Drawer>,
    );
    expect(container.ownerDocument.querySelector(".ui-drawer-body")).toBeTruthy();
  });

  it("打开时焦点进入面板（首个可聚焦元素）", async () => {
    render(
      <Drawer open onClose={() => {}} title="详情">
        <button type="button">操作</button>
      </Drawer>,
    );
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "关闭" })));
  });
});
