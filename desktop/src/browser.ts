/**
 * 工作区内嵌浏览器：Tauri 原生子 WebView。
 *
 * iframe 会受 X-Frame-Options、CSP frame-ancestors 与第三方 Cookie/存储限制，
 * 大量站点无法预览；这里改用窗口内的原生子 WebView。前端只负责把宿主元素
 * 的位置和尺寸同步给它，导航、刷新、显隐都由 Rust 命令完成。
 */

import { invoke } from "@tauri-apps/api/core";

interface BrowserBounds {
  x: number;
  y: number;
  width: number;
  height: number;
}

let host: HTMLElement | null = null;
let observer: ResizeObserver | null = null;
let listening = false;
let visible = false;
let lastUrl = "";
let frameRequest = 0;

function currentBounds(): BrowserBounds | null {
  if (!host || !host.isConnected) return null;
  const rect = host.getBoundingClientRect();
  if (rect.width < 2 || rect.height < 2) return null;
  return { x: rect.left, y: rect.top, width: rect.width, height: rect.height };
}

function syncBounds(): void {
  if (!visible) return;
  const bounds = currentBounds();
  if (!bounds) return;
  void invoke("browser_bounds", { ...bounds }).catch(() => {});
}

function scheduleBounds(): void {
  if (frameRequest) return;
  frameRequest = window.requestAnimationFrame(() => {
    frameRequest = 0;
    syncBounds();
  });
}

function listenLayout(): void {
  if (listening) return;
  listening = true;
  window.addEventListener("resize", scheduleBounds);
  document.addEventListener("scroll", scheduleBounds, { capture: true, passive: true });
}

/** 把子 WebView 对齐到工作区里的浏览器宿主。 */
export function mountBrowser(hostElement: HTMLElement): void {
  host = hostElement;
  observer?.disconnect();
  observer ??= new ResizeObserver(scheduleBounds);
  observer.observe(hostElement);
  listenLayout();
  visible = true;
  scheduleBounds();
}

/** 导航前探测地址是否可达；失败时返回用户可读的错误。 */
export async function checkBrowserUrl(url: string): Promise<{ ok: true } | { ok: false; error: string }> {
  try {
    await invoke("browser_check", { url });
    return { ok: true };
  } catch (error) {
    return { ok: false, error: typeof error === "string" ? error : "无法访问该地址" };
  }
}

/** 导航；地址未变化时只重新显示并同步位置。 */
export function navigateBrowser(url: string): void {
  const bounds = currentBounds();
  if (!bounds) return;
  visible = true;
  if (lastUrl === url) {
    void invoke("browser_show")
      .then(() => syncBounds())
      .catch(() => {});
    return;
  }
  lastUrl = url;
  void invoke("browser_open", { url, ...bounds }).catch(() => {});
}

export function hideBrowser(): void {
  visible = false;
  void invoke("browser_hide").catch(() => {});
}

export function reloadBrowser(): void {
  void invoke("browser_reload").catch(() => {});
}

export function disposeBrowser(): void {
  observer?.disconnect();
  observer = null;
  host = null;
  visible = false;
  lastUrl = "";
  void invoke("browser_close").catch(() => {});
}
