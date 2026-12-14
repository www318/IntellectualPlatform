import { useCallback, useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";

import { toast } from "../../../ui";
import {
  readChromePosition,
  subscribeChromePosition,
  writeChromePosition,
  type ChromePosition,
} from "../../../chrome";
import { chooseWorkspaceDirectory, workspaceApi, type SearchHit } from "../../../workspace";
import { useConfirm } from "../../confirm";
import type { useWorkspaceFiles } from "../../hooks/useWorkspaceFiles";
import {
  type ChatSide,
  type WorkspaceSidebarTab,
  clearWorkspaceLayout,
  clampChatWidth,
  clampFilesWidth,
  readChatSide,
  readChatWidth,
  readFilesWidth,
  readRecentRoots,
  readWorkspaceLayout,
  rememberRecentRoot,
  writeWorkspaceLayout,
  CHAT_SIDE_KEY,
  CHAT_WIDTH_KEY,
  DEFAULT_CHAT_WIDTH,
  DEFAULT_FILES_WIDTH,
  FILES_WIDTH_KEY,
  TERMINAL_DEFAULT_HEIGHT,
  TERMINAL_HEIGHT_KEY,
} from "../workspace-prefs";
import { BROWSER_IDLE, type BrowserState } from "./pane-state";
import { messageOf } from "./errors";
import { useDockHost } from "../workspace-page-shared";
import type { useWorkspaceOverlays } from "./useWorkspaceOverlays";
import type { useWorkspaceTerminal } from "./useWorkspaceTerminal";

/**
 * 工作区的布局偏好、目录切换、工具栏菜单与搜索面板。
 *
 * 宽度/显隐持久化在 localStorage；拖拽期间临时挂全局 pointer 监听并在卸载时
 * 清理。打开目录/切换工作区会先停掉终端并清空临时视图，避免旧会话串台。
 */
export function useWorkspaceLayout(
  files: ReturnType<typeof useWorkspaceFiles>,
  terminal: ReturnType<typeof useWorkspaceTerminal>,
  overlays: ReturnType<typeof useWorkspaceOverlays>,
) {
  const confirm = useConfirm();
  const { stopTerminals, setTerminalHeight, setTerminalMaximized } = terminal;
  const { clearTransientViews, handleOpenFile } = overlays;

  const [browser, setBrowser] = useState<BrowserState>(BROWSER_IDLE);

  const [initialLayout] = useState(readWorkspaceLayout);
  const [chatOpen, setChatOpen] = useState(initialLayout.chatOpen);
  const [chatSide, setChatSide] = useState<ChatSide>(readChatSide);
  const [chatWidth, setChatWidth] = useState<number>(readChatWidth);
  const [filesWidth, setFilesWidth] = useState<number>(readFilesWidth);

  const [toolbarPosition, setToolbarPosition] = useState<ChromePosition>(readChromePosition);
  const [switchMenuOpen, setSwitchMenuOpen] = useState(false);
  const [dockMenuOpen, setDockMenuOpen] = useState(false);
  const [recentRoots, setRecentRoots] = useState<string[]>(readRecentRoots);
  const [filePanelOpen, setFilePanelOpen] = useState(initialLayout.filePanelOpen);
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<SearchHit[] | null>(null);
  const [searching, setSearching] = useState(false);
  const chromeHost = useDockHost("chrome-dock");

  const [pathDraft, setPathDraft] = useState("");
  const [sidebarTab, setSidebarTab] = useState<WorkspaceSidebarTab>(initialLayout.sidebarTab);

  const filesDragCleanupRef = useRef<(() => void) | null>(null);
  const chatDragCleanupRef = useRef<(() => void) | null>(null);

  const changeChatSide = useCallback((next: ChatSide) => {
    setChatSide(next);
    try {
      localStorage.setItem(CHAT_SIDE_KEY, next);
    } catch {
      // 持久化失败只影响下次启动的默认位置。
    }
  }, []);

  // 面板显隐与左侧页签属于布局偏好：刷新或重开窗口后保持上一次的选择。
  useEffect(() => {
    writeWorkspaceLayout({ filePanelOpen, chatOpen, sidebarTab });
  }, [filePanelOpen, chatOpen, sidebarTab]);

  const startChatResize = useCallback(
    (edge: "left" | "right", startX: number) => {
      chatDragCleanupRef.current?.();
      const startWidth = chatWidth;
      document.body.classList.add("layout-resizing");
      const cleanup = () => {
        document.body.classList.remove("layout-resizing");
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        chatDragCleanupRef.current = null;
      };
      const move = (event: PointerEvent) => {
        const dx = event.clientX - startX;
        setChatWidth(clampChatWidth(edge === "left" ? startWidth - dx : startWidth + dx));
      };
      const up = () => {
        cleanup();
        setChatWidth((value) => {
          try {
            localStorage.setItem(CHAT_WIDTH_KEY, String(value));
          } catch {
            // 同上。
          }
          return value;
        });
      };
      chatDragCleanupRef.current = cleanup;
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
    },
    [chatWidth],
  );

  useEffect(
    () => () => {
      chatDragCleanupRef.current?.();
      filesDragCleanupRef.current?.();
    },
    [],
  );

  const startFilesResize = useCallback(
    (event: ReactMouseEvent<HTMLButtonElement>) => {
      if (event.button !== 0) return;
      event.preventDefault();
      const panel = event.currentTarget.parentElement;
      const rect = panel?.getBoundingClientRect();
      const onLeftEdge = rect ? event.clientX < rect.left + rect.width / 2 : false;
      const startX = event.clientX;
      const startWidth = filesWidth;
      filesDragCleanupRef.current?.();
      document.body.classList.add("layout-resizing");
      const cleanup = () => {
        document.body.classList.remove("layout-resizing");
        window.removeEventListener("mousemove", move);
        window.removeEventListener("mouseup", up);
        filesDragCleanupRef.current = null;
      };
      const move = (moveEvent: MouseEvent) => {
        const dx = moveEvent.clientX - startX;
        setFilesWidth(clampFilesWidth(onLeftEdge ? startWidth - dx : startWidth + dx));
      };
      const up = () => {
        cleanup();
        setFilesWidth((value) => {
          try {
            localStorage.setItem(FILES_WIDTH_KEY, String(value));
          } catch {
            // 持久化失败只影响下次启动的默认宽度。
          }
          return value;
        });
      };
      filesDragCleanupRef.current = cleanup;
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", up);
    },
    [filesWidth],
  );

  useEffect(() => {
    const root = files.info?.root;
    if (root) setRecentRoots(rememberRecentRoot(root));
  }, [files.info?.root]);

  useEffect(() => subscribeChromePosition(setToolbarPosition), []);

  // 点击工具栏菜单之外时收起。
  useEffect(() => {
    if (!switchMenuOpen && !dockMenuOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Element | null;
      if (target?.closest(".ws-switch-menu, [data-ws-switch]")) return;
      if (target?.closest(".ws-dock-menu, [data-ws-dock]")) return;
      setSwitchMenuOpen(false);
      setDockMenuOpen(false);
    };
    window.addEventListener("pointerdown", onPointerDown);
    return () => window.removeEventListener("pointerdown", onPointerDown);
  }, [switchMenuOpen, dockMenuOpen]);

  // 搜索面板：停顿后再查本机工作区，避免逐字打满命令队列。
  useEffect(() => {
    if (!searchOpen) return;
    const query = searchQuery.trim();
    if (!query) {
      setSearchResults(null);
      setSearching(false);
      return;
    }
    setSearching(true);
    let alive = true;
    const timer = window.setTimeout(() => {
      workspaceApi
        .search(query)
        .then((hits) => {
          if (!alive) return;
          setSearchResults(hits);
          setSearching(false);
        })
        .catch(() => {
          if (!alive) return;
          setSearchResults([]);
          setSearching(false);
        });
    }, 180);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [searchOpen, searchQuery]);

  function openDirectory() {
    void (async () => {
      try {
        const directory = await chooseWorkspaceDirectory();
        if (directory) {
          const opened = await files.open(directory);
          if (opened) stopTerminals();
          clearTransientViews();
          setPathDraft("");
        }
      } catch (cause) {
        toast(messageOf(cause), "error");
      }
    })();
  }

  function openTypedPath() {
    const value = pathDraft.trim();
    if (!value) return;
    clearTransientViews();
    void files.open(value).then((opened) => {
      if (opened) stopTerminals();
    });
  }

  function changeToolbarPosition(next: ChromePosition) {
    writeChromePosition(next);
    setDockMenuOpen(false);
  }

  function switchWorkspace(root: string) {
    setSwitchMenuOpen(false);
    if (!root || root === files.info?.root) return;
    clearTransientViews();
    setPathDraft("");
    void files.open(root).then((opened) => {
      if (opened) stopTerminals();
    });
  }

  function toggleFilePanel() {
    setFilePanelOpen((open) => !open);
  }

  /** 从 Explorer 切换 Worktree；有未保存修改时先确认，避免静默丢失编辑内容。 */
  async function switchToWorktree(path: string) {
    if (!path || path === files.info?.root) return;
    if (files.file?.dirty) {
      const label = files.activePath ? relativeToRoot(files.activePath) : "当前文件";
      const ok = await confirm({
        title: "切换 Worktree？",
        body: `${label} 有未保存的修改。切换后编辑器会重新加载，未保存内容将丢失。`,
        confirmLabel: "仍然切换",
        tone: "danger",
      });
      if (!ok) return;
    }
    switchWorkspace(path);
  }

  /** 恢复到默认布局：宽度、面板显隐、左侧页签与终端高度一起复位。 */
  function resetLayout() {
    setFilesWidth(DEFAULT_FILES_WIDTH);
    setChatWidth(DEFAULT_CHAT_WIDTH);
    setChatSide("right");
    setTerminalHeight(
      Math.min(TERMINAL_DEFAULT_HEIGHT, Math.max(160, window.innerHeight - 96)),
    );
    setFilePanelOpen(true);
    setChatOpen(true);
    setSidebarTab("files");
    setTerminalMaximized(false);
    try {
      localStorage.removeItem(FILES_WIDTH_KEY);
      localStorage.removeItem(CHAT_WIDTH_KEY);
      localStorage.removeItem(CHAT_SIDE_KEY);
      localStorage.removeItem(TERMINAL_HEIGHT_KEY);
      clearWorkspaceLayout();
    } catch {
      // 存储不可用时仍然复位当前会话的布局。
    }
    toast("已恢复默认布局", "ok");
  }

  function openSearch() {
    setSwitchMenuOpen(false);
    setDockMenuOpen(false);
    setSearchQuery("");
    setSearchResults(null);
    setSearchOpen(true);
  }

  function openSearchResult(hit: SearchHit) {
    setSearchOpen(false);
    if (hit.kind === "dir") void files.toggle(hit.path);
    else handleOpenFile(hit.path);
  }

  function relativeToRoot(path: string): string {
    const root = files.info?.root ?? "";
    return root && path.startsWith(`${root}/`) ? path.slice(root.length + 1) : path;
  }

  function toggleBrowser() {
    setBrowser((current) => ({ ...current, open: !current.open }));
  }

  function copyText(text: string) {
    void navigator.clipboard?.writeText(text).catch(() => undefined);
  }

  return {
    browser, setBrowser, chatOpen, setChatOpen, chatSide, setChatSide, chatWidth, setChatWidth,
    filesWidth, setFilesWidth, toolbarPosition, switchMenuOpen, setSwitchMenuOpen, dockMenuOpen,
    setDockMenuOpen, recentRoots, setRecentRoots, filePanelOpen, setFilePanelOpen, searchOpen, setSearchOpen,
    searchQuery, setSearchQuery, searchResults, setSearchResults, searching, chromeHost, pathDraft,
    setPathDraft, sidebarTab, setSidebarTab, changeChatSide, changeToolbarPosition, switchWorkspace,
    toggleFilePanel, resetLayout, openSearch, openSearchResult, relativeToRoot, toggleBrowser,
    copyText, openDirectory, openTypedPath, switchToWorktree, startChatResize, startFilesResize,
  };
}
