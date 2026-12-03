// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { afterEach, describe, expect, it } from "vitest";

import { ConfirmProvider, useConfirm, type Confirm, type ConfirmOptions } from "./confirm";

afterEach(cleanup);

let confirmFn: Confirm | null = null;

function Capture() {
  const confirm = useConfirm();
  useEffect(() => {
    confirmFn = confirm;
  }, [confirm]);
  return (
    <button type="button" name="trigger">
      触发
    </button>
  );
}

function setup() {
  const view = render(
    <ConfirmProvider>
      <Capture />
    </ConfirmProvider>,
  );
  const trigger = screen.getByRole("button", { name: "触发" });
  trigger.focus();
  return { ...view, trigger };
}

function ask(overrides: Partial<ConfirmOptions> = {}): Promise<boolean> {
  let promise!: Promise<boolean>;
  act(() => {
    promise = confirmFn!({
      title: "删除？",
      body: "内容",
      confirmLabel: "删除",
      cancelLabel: "取消",
      ...overrides,
    });
  });
  return promise;
}

describe("ConfirmProvider", () => {
  it("确认返回 true，取消返回 false", async () => {
    const { unmount } = setup();
    const accepted = ask();
    fireEvent.click(screen.getByRole("button", { name: "删除" }));
    await expect(accepted).resolves.toBe(true);

    const cancelled = ask();
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    await expect(cancelled).resolves.toBe(false);
    unmount();
  });

  it("Escape 与点击遮罩都等价于取消", async () => {
    const { unmount } = setup();
    const escaped = ask();
    fireEvent.keyDown(document, { key: "Escape" });
    await expect(escaped).resolves.toBe(false);

    const masked = ask();
    const mask = document.querySelector(".confirm-mask");
    expect(mask).toBeTruthy();
    fireEvent.pointerDown(mask!);
    await expect(masked).resolves.toBe(false);
    unmount();
  });

  it("cancelLabel 为 null 时只提供确认按钮", async () => {
    const { unmount } = setup();
    const promise = ask({ cancelLabel: null, confirmLabel: "知道了" });
    expect(screen.queryByRole("button", { name: "取消" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "知道了" }));
    await expect(promise).resolves.toBe(true);
    unmount();
  });

  it("连续请求按顺序显示，两个 Promise 都有结果", async () => {
    const { unmount } = setup();
    const first = ask({ title: "第一项" });
    const second = ask({ title: "第二项" });
    expect(screen.queryByText("第二项")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "删除" }));
    await expect(first).resolves.toBe(true);
    expect(screen.getByText("第二项")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    await expect(second).resolves.toBe(false);
    unmount();
  });

  it("Provider 卸载时把未完成的请求 resolve 为 false", async () => {
    const { unmount } = setup();
    const pending = ask();
    unmount();
    await expect(pending).resolves.toBe(false);
  });

  it("调用方页面卸载时撤销自己的请求，弹层随之关闭", async () => {
    let callerConfirm: Confirm | null = null;
    function Caller() {
      callerConfirm = useConfirm();
      return <span>调用方</span>;
    }
    const view = render(
      <ConfirmProvider>
        <Caller />
      </ConfirmProvider>,
    );

    let pending!: Promise<boolean>;
    act(() => {
      pending = callerConfirm!({
        title: "删除？",
        body: "内容",
        confirmLabel: "删除",
        cancelLabel: "取消",
      });
    });
    expect(screen.getByText("删除？")).toBeTruthy();

    act(() => {
      view.rerender(
        <ConfirmProvider>
          <span>已离开</span>
        </ConfirmProvider>,
      );
    });
    await expect(pending).resolves.toBe(false);
    expect(screen.queryByText("删除？")).toBeNull();
    view.unmount();
  });

  it("焦点进入弹层，关闭后回到触发控件", async () => {
    const { unmount, trigger } = setup();
    const promise = ask();
    const cancel = screen.getByRole("button", { name: "取消" });
    await waitFor(() => expect(document.activeElement).toBe(cancel));

    fireEvent.click(cancel);
    await expect(promise).resolves.toBe(false);
    await waitFor(() => expect(document.activeElement).toBe(trigger));
    unmount();
  });
});
