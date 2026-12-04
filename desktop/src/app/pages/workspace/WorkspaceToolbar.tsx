import type { Dispatch, SetStateAction } from "react";

import type { ChromePosition } from "../../../chrome";
import type { WorkspaceInfo } from "../../../workspace";
import type { BrowserState, TerminalState } from "./pane-state";

/** 工作区顶部工具栏：portal 到应用壳的标题栏，只负责展示与转发点击。 */
export interface WorkspaceToolbarProps {
  info: WorkspaceInfo;
  browser: BrowserState;
  term: TerminalState;
  toolbarPosition: ChromePosition;
  chatOpen: boolean;
  filePanelOpen: boolean;
  searchOpen: boolean;
  switchMenuOpen: boolean;
  dockMenuOpen: boolean;
  recentRoots: string[];
  setChatOpen: Dispatch<SetStateAction<boolean>>;
  setDockMenuOpen: Dispatch<SetStateAction<boolean>>;
  setSwitchMenuOpen: Dispatch<SetStateAction<boolean>>;
  setRecentRoots: Dispatch<SetStateAction<string[]>>;
  openDirectory: () => void;
  openSearch: () => void;
  switchWorkspace: (root: string) => void;
  toggleBrowser: () => void;
  toggleFilePanel: () => void;
  toggleTerminal: () => void;
  changeToolbarPosition: (next: ChromePosition) => void;
  readRecentRoots: () => string[];
  forgetRecentRoot: (root: string) => string[];
}

export function WorkspaceToolbar(props: WorkspaceToolbarProps) {
  const { info, browser, term, toolbarPosition, chatOpen, filePanelOpen, searchOpen, switchMenuOpen, dockMenuOpen, recentRoots, setChatOpen, setDockMenuOpen, setSwitchMenuOpen, setRecentRoots, openDirectory, openSearch, switchWorkspace, toggleBrowser, toggleFilePanel, toggleTerminal, changeToolbarPosition, readRecentRoots, forgetRecentRoot } = props;
  return (
    <div className={`ws-main-tabs pos-${toolbarPosition}`}>
      <span className="ws-main-tabs-spacer" />
      <button className="ws-main-icon" type="button" title="打开文件夹" onClick={openDirectory}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h3.7l1.8 2h7A1.5 1.5 0 0 1 18.5 9.5v.5" />
          <path d="M3 9.5h16.2l-1.7 7.6a1.5 1.5 0 0 1-1.5 1.4H4.5A1.5 1.5 0 0 1 3 17V9.5Z" />
        </svg>
      </button>
      <button
        className={`ws-main-icon${switchMenuOpen ? " on" : ""}`}
        type="button"
        title="切换文件夹"
        data-ws-switch
        onClick={() => {
          setSwitchMenuOpen((open) => !open);
          setDockMenuOpen(false);
          setRecentRoots(readRecentRoots());
        }}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <path d="M7 6.5A1.5 1.5 0 0 1 8.5 5h3l1.6 1.8h3.4A1.5 1.5 0 0 1 18 8.3v5.2" />
          <path d="M3 9.5A1.5 1.5 0 0 1 4.5 8h3.2l1.6 1.8h5.2A1.5 1.5 0 0 1 16 11.3v5.2a1.5 1.5 0 0 1-1.5 1.5h-10A1.5 1.5 0 0 1 3 16.5v-7Z" />
        </svg>
      </button>
      <button
        className={`ws-main-icon${filePanelOpen ? " on" : ""}`}
        type="button"
        title="文件目录"
        onClick={toggleFilePanel}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <path d="M6 3h8l4 4v14H6z" />
          <path d="M14 3v4h4" />
          <path d="M9 13h6M9 17h4" />
        </svg>
      </button>
      <button
        className={`ws-main-icon${searchOpen ? " on" : ""}`}
        type="button"
        title="搜索文件、页面或命令"
        onClick={openSearch}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <circle cx="11" cy="11" r="6" />
          <path d="m16 16 4 4" />
        </svg>
      </button>
      <button
        className={`ws-main-icon${term.open ? " on" : ""}`}
        type="button"
        title="终端"
        onClick={toggleTerminal}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <rect x="3" y="4" width="18" height="16" rx="2" />
          <path d="m7 9 3 3-3 3M13 15h4" />
        </svg>
      </button>
      <button
        className={`ws-main-icon${browser.open ? " on" : ""}`}
        type="button"
        title="浏览器预览"
        onClick={toggleBrowser}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <circle cx="12" cy="12" r="9" />
          <path d="M3 12h18M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18" />
        </svg>
      </button>
      <button
        className={`ws-main-icon${chatOpen ? " on" : ""}`}
        type="button"
        title="AI 对话"
        onClick={() => setChatOpen((current) => !current)}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <path d="M4 5h16v11H9l-5 4z" />
        </svg>
      </button>
      <span className="ws-main-tabs-sep" />
      <div className="ws-dock-anchor">
        <button
          className={`ws-main-icon${dockMenuOpen ? " on" : ""}`}
          type="button"
          title="图标栏位置"
          data-ws-dock
          aria-haspopup="menu"
          aria-expanded={dockMenuOpen}
          onClick={() => {
            setDockMenuOpen((open) => !open);
            setSwitchMenuOpen(false);
          }}
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
            <rect x="3" y="4" width="18" height="16" rx="2" />
            <path d="M9 4v16" />
          </svg>
        </button>
        {dockMenuOpen ? (
          <div className="ws-dock-menu" role="menu">
            <div className="ws-switch-menu-title">图标栏位置</div>
            {(
              [
                ["top", "顶部"],
                ["bottom", "底部"],
                ["left", "左侧"],
                ["right", "右侧"],
              ] as const
            ).map(([id, label]) => (
              <button
                className={`ws-dock-item${toolbarPosition === id ? " active" : ""}`}
                type="button"
                role="menuitemradio"
                aria-checked={toolbarPosition === id}
                key={id}
                onClick={() => changeToolbarPosition(id)}
              >
                <span>{label}</span>
                {toolbarPosition === id ? <span className="ws-dock-check">✓</span> : null}
              </button>
            ))}
          </div>
        ) : null}
      </div>
      {switchMenuOpen ? (
        <div className="ws-switch-menu" role="menu">
          <div className="ws-switch-menu-title">最近打开</div>
          {recentRoots.length === 0 ? (
            <div className="ws-switch-empty">暂无最近打开的文件夹</div>
          ) : (
            recentRoots.map((root) => {
              const name = root.split("/").filter(Boolean).pop() ?? root;
              return (
                <div className={`ws-switch-item${root === info.root ? " active" : ""}`} key={root}>
                  <button
                    className="ws-switch-item-main"
                    type="button"
                    title={root}
                    onClick={() => switchWorkspace(root)}
                  >
                    <span className="ws-switch-item-name">{name}</span>
                  </button>
                  <button
                    className="ws-switch-item-remove"
                    type="button"
                    title="从最近打开中移除"
                    onClick={() => setRecentRoots(forgetRecentRoot(root))}
                  >
                    ×
                  </button>
                </div>
              );
            })
          )}
          <div className="ws-switch-sep" />
          <button
            className="ws-switch-item pick"
            type="button"
            onClick={() => {
              setSwitchMenuOpen(false);
              openDirectory();
            }}
          >
            <span className="ws-switch-item-name">选择其他文件夹…</span>
          </button>
        </div>
      ) : null}
    </div>
  );
}
