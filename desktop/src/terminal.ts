import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import "@xterm/xterm/css/xterm.css";
import { terminalApi, type TerminalInfo } from "./workspace";

/** 终端输出事件：后端把 PTY 字节块 base64 后发过来。 */
type OutputPayload = { id: string; data: string };
type ExitPayload = { id: string; code: number | null };

export interface TerminalHandlers {
  onExit: (code: number | null) => void;
}

interface Session {
  id: string;
  term: Terminal;
  fit: FitAddon;
  handlers: TerminalHandlers;
  exited: boolean;
  observer: ResizeObserver | null;
  resizeTimer: number | undefined;
}

const sessions = new Map<string, Session>();
let unlisteners: UnlistenFn[] = [];
let listenersReady = false;
let focusOnAttach: string | null = null;

function bytesFromBase64(data: string): Uint8Array {
  const binary = atob(data);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return bytes;
}

/** 全局只订阅一次事件，再按会话 ID 分发，避免每个标签各挂一份监听。 */
async function ensureListeners(): Promise<void> {
  if (listenersReady) return;
  listenersReady = true;
  try {
    unlisteners.push(
      await listen<OutputPayload>("terminal-output", (event) => {
        sessions.get(event.payload.id)?.term.write(bytesFromBase64(event.payload.data));
      }),
    );
    unlisteners.push(
      await listen<ExitPayload>("terminal-exit", (event) => {
        const session = sessions.get(event.payload.id);
        if (!session) return;
        session.exited = true;
        session.term.write("\r\n\x1b[90m[进程已退出，点击「＋」新开终端]\x1b[0m\r\n");
        session.handlers.onExit(event.payload.code);
      }),
    );
  } catch (error) {
    listenersReady = false;
    for (const unlisten of unlisteners) unlisten();
    unlisteners = [];
    throw error;
  }
}

function syncSize(session: Session): void {
  if (!session.term.element) return;
  const rect = session.term.element.getBoundingClientRect();
  if (rect.width < 20 || rect.height < 20) return;
  try {
    session.fit.fit();
  } catch {
    return;
  }
  void terminalApi.resize(session.id, session.term.rows, session.term.cols).catch(() => {});
}

function bindResize(session: Session): void {
  if (!session.term.element) return;
  session.observer?.disconnect();
  session.observer = new ResizeObserver(() => {
    if (session.resizeTimer) window.clearTimeout(session.resizeTimer);
    session.resizeTimer = window.setTimeout(() => syncSize(session), 60);
  });
  session.observer.observe(session.term.element);
}

function disposeSession(session: Session): void {
  session.observer?.disconnect();
  if (session.resizeTimer) window.clearTimeout(session.resizeTimer);
  session.term.dispose();
}

/** 在指定工作目录里创建一个独立终端会话；各会话的缓冲区互不影响。 */
export async function createTerminal(
  host: HTMLElement | null,
  id: string,
  cwd: string,
  handlers: TerminalHandlers,
): Promise<TerminalInfo> {
  const term = new Terminal({
    fontFamily: '"SFMono-Regular", ui-monospace, Menlo, Consolas, monospace',
    fontSize: 12,
    lineHeight: 1.42,
    cursorBlink: true,
    cursorStyle: "block",
    scrollback: 10000,
    rightClickSelectsWord: true,
    theme: {
      background: "#ffffff",
      foreground: "#1f2937",
      cursor: "#2563eb",
      cursorAccent: "#ffffff",
      selectionBackground: "rgba(37, 99, 235, 0.18)",
      black: "#1f2937",
      red: "#dc2626",
      green: "#15803d",
      yellow: "#b45309",
      blue: "#2563eb",
      magenta: "#7c3aed",
      cyan: "#0e7490",
      white: "#e5e7eb",
      brightBlack: "#6b7280",
      brightRed: "#ef4444",
      brightGreen: "#16a34a",
      brightYellow: "#d97706",
      brightBlue: "#3b82f6",
      brightMagenta: "#8b5cf6",
      brightCyan: "#0891b2",
      brightWhite: "#111827",
    },
  });
  const fit = new FitAddon();
  term.loadAddon(fit);

  // 用离屏容器兜底：宿主为 null 时仍能创建终端，等面板重新挂载后再接回去。
  const offscreen = host?.isConnected ? null : document.createElement("div");
  if (offscreen) document.body.appendChild(offscreen);
  term.open(host?.isConnected ? host : offscreen!);
  offscreen?.remove();

  const session: Session = { id, term, fit, handlers, exited: false, observer: null, resizeTimer: undefined };
  sessions.set(id, session);

  term.attachCustomKeyEventHandler((event) => {
    // 有选区时 ⌘C 复制，而不是把 Ctrl+C 发给 shell。
    if (event.type === "keydown" && event.metaKey && event.key.toLowerCase() === "c" && term.hasSelection()) {
      const selection = term.getSelection();
      if (selection) void navigator.clipboard?.writeText(selection).catch(() => {});
      return false;
    }
    // ⌘K 清屏，与 VS Code 一致。
    if (event.type === "keydown" && event.metaKey && event.key.toLowerCase() === "k") {
      term.clear();
      return false;
    }
    return true;
  });

  term.onData((data) => {
    void terminalApi.write(id, data).catch(() => {});
  });

  bindResize(session);
  syncSize(session);

  try {
    // 监听器必须先于 start 建立，避免丢掉 shell 的首屏输出。
    await ensureListeners();
    const info = await terminalApi.start(id, cwd, term.rows, term.cols);
    if (host?.isConnected) term.focus();
    return info;
  } catch (error) {
    await stopTerminal(id);
    throw error;
  }
}

/** 每次整页重绘后，把当前活动会话的 xterm DOM 挂回新的容器。 */
export function attachTerminal(host: HTMLElement, id: string | null): boolean {
  const session = id ? sessions.get(id) : null;
  if (!session?.term.element) return false;
  if (session.term.element.parentElement !== host) host.appendChild(session.term.element);
  requestAnimationFrame(() => syncSize(session));
  if (focusOnAttach === id) {
    focusOnAttach = null;
    session.term.focus();
  }
  return true;
}

/** 下一次挂载后把焦点交给指定会话。 */
export function requestTerminalFocus(id: string): void {
  focusOnAttach = id;
}

export function focusTerminal(id: string): void {
  sessions.get(id)?.term.focus();
}

/** 清空可视区与回滚缓冲，不影响正在运行的进程。 */
export function clearTerminal(id: string | null): void {
  if (!id) return;
  sessions.get(id)?.term.clear();
}

/** 复制终端选区；没有选区时不做任何事。 */
export async function copyTerminalSelection(id: string | null): Promise<void> {
  if (!id) return;
  const session = sessions.get(id);
  const selection = session?.term.getSelection() ?? "";
  if (!selection) return;
  try {
    await navigator.clipboard.writeText(selection);
  } catch {
    /* 剪贴板不可用时保持静默 */
  }
}

/** 把剪贴板内容粘贴进终端，走 xterm 的 paste 以兼容括号粘贴模式。 */
export async function pasteIntoTerminal(id: string | null): Promise<void> {
  if (!id) return;
  const session = sessions.get(id);
  if (!session) return;
  let text = "";
  try {
    text = await terminalApi.readClipboard();
  } catch {
    try {
      text = await navigator.clipboard.readText();
    } catch {
      return;
    }
  }
  if (text) {
    session.term.paste(text);
    session.term.focus();
  }
}

export function hasTerminal(id: string): boolean {
  return sessions.has(id);
}

/** 关闭单个终端：先释放 xterm，再让后端杀掉子进程。 */
export async function stopTerminal(id: string | null): Promise<void> {
  if (!id) return;
  const session = sessions.get(id);
  if (session) {
    disposeSession(session);
    sessions.delete(id);
  }
  try {
    await terminalApi.stop(id);
  } catch {
    /* 会话可能已经因为 shell 退出而不存在 */
  }
}

/** 停止并释放全部终端，供切换工作区、退出登录和关闭面板时复用。 */
export async function stopAll(): Promise<void> {
  for (const session of sessions.values()) disposeSession(session);
  sessions.clear();
  focusOnAttach = null;
  for (const unlisten of unlisteners) unlisten();
  unlisteners = [];
  listenersReady = false;
  try {
    await terminalApi.stopAll();
  } catch {
    /* 应用退出时后端可能已经不可用 */
  }
}
