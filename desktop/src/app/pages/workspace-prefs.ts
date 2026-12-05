
export type ChatSide = "left" | "center" | "right";

export const CHAT_SIDE_KEY = "ipx.desktop.inspector.side";
export const CHAT_WIDTH_KEY = "ipx.desktop.inspector.width";
export const DEFAULT_CHAT_WIDTH = 380;
export const MIN_CHAT_WIDTH = 280;
export const MAX_CHAT_WIDTH = 900;
export const FILES_WIDTH_KEY = "ipx.desktop.workspace.filesWidth";
export const DEFAULT_FILES_WIDTH = 260;
export const MIN_FILES_WIDTH = 180;
export const MAX_FILES_WIDTH = 560;

export function clampFilesWidth(value: number): number {
  return Math.max(MIN_FILES_WIDTH, Math.min(MAX_FILES_WIDTH, Math.round(value)));
}

export function readFilesWidth(): number {
  try {
    const raw = Number(localStorage.getItem(FILES_WIDTH_KEY));
    if (Number.isFinite(raw) && raw > 0) return clampFilesWidth(raw);
  } catch {
    // localStorage 不可用时用默认宽度。
  }
  return DEFAULT_FILES_WIDTH;
}

export function clampChatWidth(value: number): number {
  return Math.max(MIN_CHAT_WIDTH, Math.min(MAX_CHAT_WIDTH, Math.round(value)));
}

export function readChatSide(): ChatSide {
  try {
    const raw = localStorage.getItem(CHAT_SIDE_KEY);
    if (raw === "left" || raw === "center" || raw === "right") return raw;
  } catch {
    // localStorage 不可用时用默认值，不影响对话。
  }
  return "right";
}

export function readChatWidth(): number {
  try {
    const raw = Number(localStorage.getItem(CHAT_WIDTH_KEY));
    if (Number.isFinite(raw) && raw > 0) return clampChatWidth(raw);
  } catch {
    // 同上。
  }
  return DEFAULT_CHAT_WIDTH;
}

export const SHELL_INSPECTOR_WIDTH_KEY = "ipx.desktop.shell.inspectorWidth";
export const DEFAULT_SHELL_INSPECTOR_WIDTH = 320;
export const MIN_SHELL_INSPECTOR_WIDTH = 300;
export const MAX_SHELL_INSPECTOR_WIDTH = 340;

/**
 * Shell 右侧 Inspector 的宽度记忆。
 *
 * 与 `CHAT_WIDTH_KEY` 分开：对话面板有更宽的取值范围（280–900），
 * 共用一个键会让两个面板互相覆盖宽度。
 */
export function clampShellInspectorWidth(value: number): number {
  return Math.max(
    MIN_SHELL_INSPECTOR_WIDTH,
    Math.min(MAX_SHELL_INSPECTOR_WIDTH, Math.round(value)),
  );
}

export function readShellInspectorWidth(): number {
  try {
    const raw = Number(localStorage.getItem(SHELL_INSPECTOR_WIDTH_KEY));
    if (Number.isFinite(raw) && raw > 0) return clampShellInspectorWidth(raw);
  } catch {
    // localStorage 不可用时用默认宽度。
  }
  return DEFAULT_SHELL_INSPECTOR_WIDTH;
}

/** 工作台面板的显隐与左侧页签；宽度仍由上面的独立键记忆。 */
export type WorkspaceSidebarTab = "files" | "git";

export const WORKSPACE_LAYOUT_KEY = "ipx.desktop.workspace.layout.v1";

export interface WorkspaceLayoutPrefs {
  filePanelOpen: boolean;
  chatOpen: boolean;
  sidebarTab: WorkspaceSidebarTab;
}

export const DEFAULT_WORKSPACE_LAYOUT: WorkspaceLayoutPrefs = {
  filePanelOpen: true,
  chatOpen: true,
  sidebarTab: "files",
};

/** 容错归一化：字段缺失或类型不对时回退默认值。 */
export function normalizeWorkspaceLayout(raw: unknown): WorkspaceLayoutPrefs {
  const source = (raw ?? {}) as Partial<Record<keyof WorkspaceLayoutPrefs, unknown>>;
  return {
    filePanelOpen:
      typeof source.filePanelOpen === "boolean"
        ? source.filePanelOpen
        : DEFAULT_WORKSPACE_LAYOUT.filePanelOpen,
    chatOpen:
      typeof source.chatOpen === "boolean"
        ? source.chatOpen
        : DEFAULT_WORKSPACE_LAYOUT.chatOpen,
    sidebarTab: source.sidebarTab === "git" ? "git" : "files",
  };
}

export function readWorkspaceLayout(): WorkspaceLayoutPrefs {
  try {
    const raw = localStorage.getItem(WORKSPACE_LAYOUT_KEY);
    if (!raw) return DEFAULT_WORKSPACE_LAYOUT;
    return normalizeWorkspaceLayout(JSON.parse(raw));
  } catch {
    // 存储被禁用或内容损坏时回到默认布局。
    return DEFAULT_WORKSPACE_LAYOUT;
  }
}

export function writeWorkspaceLayout(prefs: WorkspaceLayoutPrefs): void {
  try {
    localStorage.setItem(WORKSPACE_LAYOUT_KEY, JSON.stringify(prefs));
  } catch {
    // 持久化失败只影响下次启动的默认布局。
  }
}

export function clearWorkspaceLayout(): void {
  try {
    localStorage.removeItem(WORKSPACE_LAYOUT_KEY);
  } catch {
    // 同上。
  }
}

export const RECENT_ROOTS_KEY = "ipx.desktop.workspace.recentRoots";
export const MAX_RECENT_ROOTS = 8;

export function readRecentRoots(): string[] {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(RECENT_ROOTS_KEY) ?? "[]");
    if (Array.isArray(raw)) return raw.filter((item): item is string => typeof item === "string");
  } catch {
    // 同上。
  }
  return [];
}

export function rememberRecentRoot(root: string): string[] {
  const next = [root, ...readRecentRoots().filter((item) => item !== root)].slice(0, MAX_RECENT_ROOTS);
  try {
    localStorage.setItem(RECENT_ROOTS_KEY, JSON.stringify(next));
  } catch {
    // 同上。
  }
  return next;
}

export function forgetRecentRoot(root: string): string[] {
  const next = readRecentRoots().filter((item) => item !== root);
  try {
    localStorage.setItem(RECENT_ROOTS_KEY, JSON.stringify(next));
  } catch {
    // 同上。
  }
  return next;
}

export const MAX_TERMINAL_TABS = 5;
export const TERMINAL_HEIGHT_KEY = "ipx.desktop.workspace.terminalHeight";
export const TERMINAL_MIN_HEIGHT = 120;
export const TERMINAL_DEFAULT_HEIGHT = 240;

/** 终端高度记忆：窗口变矮时夹到可用范围内，避免面板盖住整个工作区。 */
export function readTerminalHeight(): number {
  const max = Math.max(160, window.innerHeight - 96);
  try {
    const raw = Number(localStorage.getItem(TERMINAL_HEIGHT_KEY));
    if (Number.isFinite(raw) && raw > 0) {
      return Math.max(TERMINAL_MIN_HEIGHT, Math.min(max, Math.round(raw)));
    }
  } catch {
    // localStorage 不可用时用默认高度，不影响终端使用。
  }
  return Math.min(TERMINAL_DEFAULT_HEIGHT, max);
}
