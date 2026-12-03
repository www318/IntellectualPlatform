import { useEffect, useRef, type RefObject } from "react";

/**
 * 原生子 WebView 的 React 适配。
 *
 * 预览用的是 Tauri 子 WebView（不是 iframe），它按宿主元素的屏幕矩形定位。
 * 位置/尺寸同步已在 `browser.ts` 内用 ResizeObserver 处理；React 只负责挂载、
 * 导航与隐藏。卸载时必须 hide，否则 WebView 会浮在下一个页面上。
 *
 * 首次导航放在挂载回调里，而不是另一个 effect：两者都走动态 import，
 * 分开会让"挂载完成"与"开始导航"产生竞争，出现挂载后空白的效果。
 */
export function useWebviewPane(
  hostRef: RefObject<HTMLElement | null>,
  url: string | null,
): void {
  const urlRef = useRef(url);
  urlRef.current = url;

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    let live = true;

    void import("../../browser").then((browser) => {
      if (!live) return;
      browser.mountBrowser(host);
      if (urlRef.current) browser.navigateBrowser(urlRef.current);
    });

    return () => {
      live = false;
      void import("../../browser")
        .then((browser) => browser.hideBrowser())
        .catch(() => undefined);
    };
  }, [hostRef]);

  useEffect(() => {
    if (!url) return;
    void import("../../browser")
      .then((browser) => browser.navigateBrowser(url))
      .catch(() => undefined);
  }, [url]);
}
