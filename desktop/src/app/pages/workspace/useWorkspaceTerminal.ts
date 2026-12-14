import { useCallback, useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";

import { client } from "../../api";
import { toast } from "../../../ui";
import { terminalApi } from "../../../workspace";
import { messageOf } from "./errors";
import { MAX_TERMINAL_TABS, TERMINAL_HEIGHT_KEY, TERMINAL_MIN_HEIGHT, readTerminalHeight } from "../workspace-prefs";
import { shellName } from "./workspace-utils";
import { TERMINAL_IDLE, type TerminalState } from "./pane-state";
import type { TerminalTabState } from "./panels";
import type { useWorkspaceFiles } from "../../hooks/useWorkspaceFiles";

/**
 * 终端面板：标签、PTY 会话与面板高度拖拽。
 *
 * xterm 实例由 `terminal.ts` 管理，这里只保存 React 侧状态与宿主节点；切换
 * 标签或关闭标签时通过动态导入调用原生模块，避免把 xterm 打进首屏。
 */
export function useWorkspaceTerminal(files: ReturnType<typeof useWorkspaceFiles>) {
  function relativeToRoot(path: string): string {
    const root = files.info?.root ?? "";
    return root && path.startsWith(`${root}/`) ? path.slice(root.length + 1) : path;
  }

  const [term, setTerm] = useState<TerminalState>(TERMINAL_IDLE);

  const [terminalHeight, setTerminalHeight] = useState(readTerminalHeight);
  const [terminalMaximized, setTerminalMaximized] = useState(false);
  const [terminalRuns, setTerminalRuns] = useState<
    { id: string; question: string; status: string }[]
  >([]);

  const terminalHostRef = useRef<HTMLDivElement | null>(null);
  const creatingTerminalRef = useRef(false);
  const terminalSeqRef = useRef(0);
  const terminalDragCleanupRef = useRef<(() => void) | null>(null);

  const terminalApiRef = useRef<typeof import("../../../terminal") | null>(null);

  const startTerminal = useCallback(async () => {
    if (creatingTerminalRef.current) return;
    if (term.tabs.length >= MAX_TERMINAL_TABS) {
      toast(`最多同时打开 ${MAX_TERMINAL_TABS} 个终端`, "warn");
      return;
    }
    creatingTerminalRef.current = true;
    setTerm((current) => ({ ...current, open: true, starting: true, error: null }));
    try {
      const terminal = await import("../../../terminal");
      terminalApiRef.current = terminal;
      await terminal.prepareTerminalEvents();

      // 首次打开先接管仍在运行的 PTY，避免 WebView 重载后丢掉已有会话。
      if (term.tabs.length === 0) {
        const existing = await terminalApi.list();
        const restored: TerminalTabState[] = [];
        for (const saved of existing.slice(0, MAX_TERMINAL_TABS)) {
          await terminal.restoreTerminal(null, saved, {
            onExit: () =>
              setTerm((current) => ({
                ...current,
                tabs: current.tabs.map((tab) =>
                  tab.id === saved.id ? { ...tab, exited: true } : tab,
                ),
              })),
          });
          terminalSeqRef.current += 1;
          restored.push({
            id: saved.id,
            title: `${shellName(saved.shell)} ${terminalSeqRef.current}`,
            shell: saved.shell,
            cwd: saved.cwd,
            agentRunId: saved.agent_run_id,
            exited: !saved.alive,
          });
        }
        if (restored.length > 0) {
          setTerm((current) => ({
            ...current,
            open: true,
            starting: false,
            error: null,
            activeId: restored[0].id,
            tabs: restored,
          }));
          terminal.requestTerminalFocus(restored[0].id);
          if (existing.length > MAX_TERMINAL_TABS) {
            toast(`已恢复 ${MAX_TERMINAL_TABS} 个终端，其余会话仍在后台运行`, "warn");
          }
          return;
        }
      }

      const id = crypto.randomUUID();
      const path = files.activePath;
      const slash = path ? path.lastIndexOf("/") : -1;
      // 后端只接受工作区内的相对目录；根目录用空字符串表示。
      const directory = slash > 0 ? path!.slice(0, slash) : "";
      const cwd = directory ? relativeToRoot(directory) : "";
      const info = await terminal.createTerminal(terminalHostRef.current, id, cwd, {
        onExit: () =>
          setTerm((current) => ({
            ...current,
            tabs: current.tabs.map((tab) => (tab.id === id ? { ...tab, exited: true } : tab)),
          })),
      });
      terminalSeqRef.current += 1;
      setTerm((current) => ({
        ...current,
        open: true,
        starting: false,
        error: null,
        activeId: id,
        tabs: [
          ...current.tabs,
          {
            id,
            title: `${shellName(info.shell)} ${terminalSeqRef.current}`,
            shell: info.shell,
            cwd: info.cwd,
            agentRunId: null,
            exited: false,
          },
        ],
      }));
      terminal.requestTerminalFocus(id);
    } catch (cause) {
      setTerm((current) => ({
        ...current,
        starting: false,
        error: messageOf(cause),
      }));
    } finally {
      creatingTerminalRef.current = false;
    }
  }, [files.activePath, files.info?.root, term.tabs.length]);

  // 卸载时移除尚未结束的拖拽监听。
  useEffect(
    () => () => {
      terminalDragCleanupRef.current?.();
    },
    [],
  );

  useEffect(() => {
    if (!term.open || term.tabs.length > 0) return;
    void startTerminal();
  }, [term.open, term.tabs.length, startTerminal]);

  useEffect(() => {
    if (!term.open || term.tabs.length === 0) return;
    const host = terminalHostRef.current;
    if (!host) return;
    let live = true;
    void import("../../../terminal")
      .then((terminal) => {
        if (live) terminal.attachTerminal(host, term.activeId);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [term.open, term.tabs.length, term.activeId]);

  // 终端打开时刷新最近 Agent Run，供标签关联使用；失败不影响终端本身。
  useEffect(() => {
    if (!term.open) return;
    let live = true;
    void client
      .request<{ id: string; question: string; status: string }[]>("/agent/runs?limit=20")
      .then((runs) => {
        if (!live) return;
        setTerminalRuns(
          runs.map((run) => ({ id: run.id, question: run.question, status: run.status })),
        );
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [term.open]);

  function toggleTerminal() {
    if (term.open) {
      setTerminalMaximized(false);
      setTerm((current) => ({ ...current, open: false }));
      return;
    }
    setTerm((current) => ({ ...current, open: true, error: null }));
    if (term.tabs.length > 0 && term.activeId) {
      const id = term.activeId;
      void import("../../../terminal")
        .then((mod) => mod.requestTerminalFocus(id))
        .catch(() => undefined);
    }
  }

  /** 结束全部 PTY 并复位终端面板，供终止按钮与切换工作区复用。 */
  function stopTerminals() {
    void import("../../../terminal")
      .then((mod) => mod.stopAll())
      .catch(() => undefined);
    terminalSeqRef.current = 0;
    setTerm(TERMINAL_IDLE);
    setTerminalMaximized(false);
  }

  function closeAllTerminals() {
    stopTerminals();
  }

  function newTerminal() {
    void startTerminal();
  }

  function selectTerminalTab(id: string) {
    setTerm((current) => ({ ...current, activeId: id }));
    void import("../../../terminal")
      .then((mod) => mod.requestTerminalFocus(id))
      .catch(() => undefined);
  }

  function closeTerminalTab(id: string) {
    const index = term.tabs.findIndex((item) => item.id === id);
    if (index < 0) return;
    const next = term.tabs[index + 1] ?? term.tabs[index - 1] ?? null;
    void import("../../../terminal")
      .then((mod) => mod.stopTerminal(id))
      .catch(() => undefined);
    setTerm((current) => {
      const tabs = current.tabs.filter((item) => item.id !== id);
      if (tabs.length === 0) {
        return {
          ...current,
          tabs,
          activeId: null,
          open: false,
          starting: false,
          error: null,
        };
      }
      return {
        ...current,
        tabs,
        activeId: current.activeId === id ? next?.id ?? null : current.activeId,
      };
    });
    if (term.tabs.length <= 1) setTerminalMaximized(false);
    if (term.activeId === id && next) {
      const nextId = next.id;
      void import("../../../terminal")
        .then((mod) => mod.requestTerminalFocus(nextId))
        .catch(() => undefined);
    }
  }

  function bindTerminalRun(runId: string | null) {
    const id = term.activeId;
    if (!id) return;
    void terminalApi
      .bindRun(id, runId)
      .then(() => {
        setTerm((current) => ({
          ...current,
          tabs: current.tabs.map((tab) => (tab.id === id ? { ...tab, agentRunId: runId } : tab)),
        }));
        toast(runId ? "终端已关联到 Agent Run" : "已解除 Run 关联", "ok");
      })
      .catch((cause) => toast(messageOf(cause), "error"));
  }

  function clearTerminal() {
    void import("../../../terminal")
      .then((mod) => mod.clearTerminal(term.activeId))
      .catch(() => undefined);
  }

  function copyTerminal() {
    void import("../../../terminal")
      .then((mod) => {
        terminalApiRef.current = mod;
        return mod.copyTerminalSelection(term.activeId);
      })
      .catch(() => undefined);
  }

  function currentTerminalSelection(): string {
    try {
      return terminalApiRef.current?.readTerminalSelection(term.activeId ?? null) ?? "";
    } catch {
      return "";
    }
  }

  function pasteTerminal() {
    void import("../../../terminal")
      .then((mod) => mod.pasteIntoTerminal(term.activeId))
      .catch(() => undefined);
  }

  function handleTerminalResizeStart(event: ReactPointerEvent<HTMLDivElement>) {
    event.preventDefault();
    const startY = event.clientY;
    const startHeight = terminalHeight;
    // 上限取终端所在主区的真实高度，保证可以一直拖到主区顶部。
    const parent = event.currentTarget.parentElement?.parentElement;
    const available = parent?.getBoundingClientRect().height;
    const maxHeight = Math.max(
      TERMINAL_MIN_HEIGHT,
      Math.round(available && available > 0 ? available : window.innerHeight - 96),
    );
    let latest = startHeight;
    function onMove(moveEvent: PointerEvent) {
      const next = Math.min(
        Math.max(TERMINAL_MIN_HEIGHT, startHeight + startY - moveEvent.clientY),
        maxHeight,
      );
      latest = next;
      setTerminalHeight(next);
    }
    function onUp() {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
      document.body.classList.remove("resizing-terminal");
      terminalDragCleanupRef.current = null;
      try {
        localStorage.setItem(TERMINAL_HEIGHT_KEY, String(latest));
      } catch {
        // 记忆失败只影响下次启动的默认高度。
      }
    }
    document.body.classList.add("resizing-terminal");
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
    terminalDragCleanupRef.current = onUp;
  }

  return {
    term, setTerm, terminalHeight, setTerminalHeight, terminalMaximized, setTerminalMaximized,
    terminalRuns, setTerminalRuns, terminalHostRef, terminalApiRef, terminalSeqRef,
    startTerminal, toggleTerminal, stopTerminals, closeAllTerminals, newTerminal,
    selectTerminalTab, closeTerminalTab, bindTerminalRun, clearTerminal, copyTerminal,
    currentTerminalSelection, pasteTerminal, handleTerminalResizeStart,
  };
}
