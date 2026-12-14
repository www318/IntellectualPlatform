import { useEffect } from "react";

import { useNavigate } from "../router";
import { useWorkspaceFiles } from "../hooks/useWorkspaceFiles";
import type { WorkspacePageModel } from "./workspace-page-model";
import { useServiceHealth } from "./workspace/useServiceHealth";
import { useWorkspaceEditor } from "./workspace/useWorkspaceEditor";
import { useWorkspaceGit } from "./workspace/useWorkspaceGit";
import { useWorkspaceLayout } from "./workspace/useWorkspaceLayout";
import { useWorkspaceOverlays } from "./workspace/useWorkspaceOverlays";
import { useWorkspaceTerminal } from "./workspace/useWorkspaceTerminal";
import { WorkspacePageView } from "./workspace/WorkspacePageView";

let restoredRoot = false;

/**
 * 工作空间。
 *
 * 全部面板以原生 JSX 渲染；Monaco、xterm 与原生子 WebView 只通过 ref 指向
 * 各自的宿主节点，由 `editor.ts` / `terminal.ts` / `browser.ts` 管理实例
 * 生命周期。文件、Git、终端、浏览器仍然只经 `workspaceApi` / Tauri 命令访问。
 *
 * 本文件只负责组合各领域 hook（布局、Git、终端、编辑器、临时视图）并注册
 * 全局快捷键与恢复逻辑；入口视图与主界面分别在 WorkspacePageView /
 * WorkspaceMainView。
 */
export function WorkspacePage({ hidden = false }: { hidden?: boolean }) {
  const files = useWorkspaceFiles();
  const navigate = useNavigate();
  const service = useServiceHealth();
  const overlays = useWorkspaceOverlays(files);
  const terminal = useWorkspaceTerminal(files);
  const layout = useWorkspaceLayout(files, terminal, overlays);
  const git = useWorkspaceGit(files, overlays);
  const editor = useWorkspaceEditor(files, overlays, terminal, layout, git);

  const {
    setFilePanelOpen, setSwitchMenuOpen, setDockMenuOpen, setSearchQuery,
    setSearchResults, setSearchOpen, searchOpen, switchMenuOpen, dockMenuOpen,
  } = layout;
  const { term, toggleTerminal } = terminal;
  const { review } = git;
  const { ctxMenu, setCtxMenu } = editor;
  const {
    hasStash, hasDiff, closeStash, closeDiff, commitDetailHash, closeCommitDetail,
    hasFileHistory, closeFileHistory, hasBlame, closeBlame,
  } = overlays;

  // ⌘S / Ctrl+S 保存；Esc 退出 Diff / Stash / 提交详情与右键菜单。
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      // 工作区常驻后台时不能让它的快捷键抢走其他页面的输入。
      if (hidden) return;
      const target = event.target as Element | null;
      // Monaco 的输入宿主也是 textarea；编辑器聚焦时仍应保留面板快捷键。
      const inMonaco = Boolean(target?.closest(".monaco-editor"));
      const typing =
        !inMonaco &&
        target instanceof Element &&
        Boolean(target.closest("input, textarea, select, [contenteditable='true'], .xterm"));
      // ⌘B 文件目录、⌘J 终端、⌘P 快速打开；输入框与终端内保持原有语义。
      if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && !typing) {
        const key = event.key.toLowerCase();
        if (key === "b") {
          event.preventDefault();
          setFilePanelOpen((open) => !open);
          return;
        }
        if (key === "j") {
          event.preventDefault();
          toggleTerminal();
          return;
        }
        if (key === "p") {
          event.preventDefault();
          setSwitchMenuOpen(false);
          setDockMenuOpen(false);
          setSearchQuery("");
          setSearchResults(null);
          setSearchOpen(true);
          return;
        }
      }
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        const wasDirty = Boolean(files.file?.dirty && !files.file.binary);
        void files.save().then(() => {
          // 保存后工作区 Diff 已变化：正在展示的审阅结果不能再当作现状。
          if (wasDirty && review.open) review.markStale();
        });
        return;
      }
      if (event.key !== "Escape") return;
      if (searchOpen) {
        setSearchOpen(false);
        return;
      }
      if (switchMenuOpen || dockMenuOpen) {
        setSwitchMenuOpen(false);
        setDockMenuOpen(false);
        return;
      }
      if (ctxMenu) {
        setCtxMenu(null);
        return;
      }
      if (hasStash) {
        closeStash();
        return;
      }
      if (hasDiff) {
        closeDiff();
        return;
      }
      if (commitDetailHash !== null) closeCommitDetail();
      else if (hasFileHistory) closeFileHistory();
      else if (hasBlame) closeBlame();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [hidden, files, review.open, ctxMenu, hasStash, hasDiff, commitDetailHash, hasFileHistory, hasBlame, searchOpen, switchMenuOpen, dockMenuOpen, term]);

  // 重开窗口时恢复上次打开的目录：目录树不该每次启动都是空的。
  // StrictMode 在开发模式下会把挂载副作用跑两遍，恢复到第二次就是重复的
  // workspace_open 调用（审计里会多一条），所以只允许恢复一次。
  useEffect(() => {
    if (restoredRoot) return;
    restoredRoot = true;
    void files.restore();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const model: WorkspacePageModel = {
    hidden,
    files,
    navigate,
    service,
    ...overlays,
    ...terminal,
    ...layout,
    ...git,
    ...editor,
  };
  return <WorkspacePageView model={model} />;
}
