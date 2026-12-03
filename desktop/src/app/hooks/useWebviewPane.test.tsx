// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { useRef } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../browser", () => ({
  mountBrowser: vi.fn(),
  hideBrowser: vi.fn(),
  navigateBrowser: vi.fn(),
}));

import * as browser from "../../browser";
import { useWebviewPane } from "./useWebviewPane";

function Pane({ url }: { url: string | null }) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  useWebviewPane(hostRef, url);
  return <div ref={hostRef} />;
}

describe("useWebviewPane", () => {
  // 每个用例独立计数：WebView 的挂载/导航是全局单例，跨用例累积会让断言失去意义。
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("挂载一次、URL 变化时导航、卸载时隐藏", async () => {
    const view = render(<Pane url="https://example.com/a" />);

    await vi.waitFor(() => expect(browser.mountBrowser).toHaveBeenCalledTimes(1));
    await vi.waitFor(() =>
      expect(browser.navigateBrowser).toHaveBeenCalledWith("https://example.com/a"),
    );

    view.rerender(<Pane url="https://example.com/b" />);
    await vi.waitFor(() =>
      expect(browser.navigateBrowser).toHaveBeenLastCalledWith("https://example.com/b"),
    );
    // 换 URL 不应重建 WebView
    expect(browser.mountBrowser).toHaveBeenCalledTimes(1);

    view.unmount();
    await vi.waitFor(() => expect(browser.hideBrowser).toHaveBeenCalledTimes(1));
  });

  it("没有 URL 时不触发导航", async () => {
    render(<Pane url={null} />);
    await vi.waitFor(() => expect(browser.mountBrowser).toHaveBeenCalled());
    expect(browser.navigateBrowser).not.toHaveBeenCalled();
  });
});
