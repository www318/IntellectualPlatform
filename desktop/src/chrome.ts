/**
 * 图标栏停靠位置。
 *
 * 导航图标由 Shell 渲染、工作区工具栏由 WorkspacePage 渲染，但两者要作为
 * 一体停靠到窗口四边，因此位置偏好放在这里共享：菜单在 WorkspacePage 里，
 * 布局由 Shell 消费，通过自定义事件保持两端同步。
 */

export type ChromePosition = "top" | "bottom" | "left" | "right";

export const CHROME_POSITION_KEY = "ipx.desktop.workspace.toolbarPosition";
export const CHROME_POSITION_EVENT = "ipx:chrome-position";

export function readChromePosition(): ChromePosition {
  try {
    const saved = localStorage.getItem(CHROME_POSITION_KEY);
    if (saved === "bottom" || saved === "left" || saved === "right") return saved;
  } catch {
    // 存储不可用时回落到顶部，不影响图标栏使用。
  }
  return "top";
}

export function writeChromePosition(position: ChromePosition): void {
  try {
    localStorage.setItem(CHROME_POSITION_KEY, position);
  } catch {
    // 记忆失败只影响下次启动的默认位置。
  }
  window.dispatchEvent(
    new CustomEvent<ChromePosition>(CHROME_POSITION_EVENT, { detail: position }),
  );
}

export function subscribeChromePosition(
  listener: (position: ChromePosition) => void,
): () => void {
  const onLocal = (event: Event) => {
    listener((event as CustomEvent<ChromePosition>).detail);
  };
  // 多窗口场景下 localStorage 变化同样同步停靠位置。
  const onStorage = (event: StorageEvent) => {
    if (event.key === CHROME_POSITION_KEY) listener(readChromePosition());
  };
  window.addEventListener(CHROME_POSITION_EVENT, onLocal);
  window.addEventListener("storage", onStorage);
  return () => {
    window.removeEventListener(CHROME_POSITION_EVENT, onLocal);
    window.removeEventListener("storage", onStorage);
  };
}
