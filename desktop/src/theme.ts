/** 外观主题：跟随系统 / 浅色 / 深色。
 *
 *  颜色本身来自 tokens.css 的 `:root[data-theme="dark"]` 覆盖块，这里只负责三件事：
 *  解析当前选择、持久化用户覆写、把结果同步到 `<html data-theme>` 与
 *  `<meta name="color-scheme">`。首屏防闪白由 index.html 的内联脚本完成，
 *  本模块只在 JS 加载后接管。
 */
export type ThemeChoice = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";

const STORAGE_KEY = "ipx-theme";

/** 桌面端默认深色；未写入过偏好时使用它，而不是跟随系统。 */
export const DEFAULT_THEME_CHOICE: ThemeChoice = "dark";

export function themeChoice(): ThemeChoice {
  try {
    const stored = localStorage.getItem(STORAGE_KEY);
    if (stored === "light" || stored === "dark" || stored === "system") return stored;
  } catch {
    // 存储不可用时退回默认值。
  }
  return DEFAULT_THEME_CHOICE;
}

export function systemTheme(): ResolvedTheme {
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function resolvedTheme(choice: ThemeChoice = themeChoice()): ResolvedTheme {
  return choice === "system" ? systemTheme() : choice;
}

export function applyTheme(choice: ThemeChoice = themeChoice()): void {
  const resolved = resolvedTheme(choice);
  document.documentElement.dataset.theme = resolved;
  document.querySelector('meta[name="color-scheme"]')?.setAttribute("content", resolved);
}

export function setThemeChoice(choice: ThemeChoice): void {
  try {
    // 三态都显式写入：只有存过 "system" 才跟随系统，未存过则是默认深色。
    localStorage.setItem(STORAGE_KEY, choice);
  } catch {
    // 存储被禁用时仍应用本次选择，只是无法跨重启保留。
  }
  applyTheme(choice);
}

export function watchSystemTheme(): void {
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    if (themeChoice() === "system") applyTheme("system");
  });
}
