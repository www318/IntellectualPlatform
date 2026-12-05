import { useEffect, useRef, type Dispatch, type KeyboardEvent as ReactKeyboardEvent, type RefObject, type SetStateAction } from "react";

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
  onResetLayout: () => void;
  readRecentRoots: () => string[];
  forgetRecentRoot: (root: string) => string[];
}

/** 菜单打开后把焦点交给第一项；关闭时仅当焦点仍在菜单内才还给触发器。 */
function useMenuFocus(open: boolean, menuRef: RefObject<HTMLDivElement | null>, triggerRef: RefObject<HTMLButtonElement | null>) {
  const entered = useRef(false);
  useEffect(() => {
    if (!open) return;
    const menu = menuRef.current;
    const first = menu?.querySelector<HTMLElement>("[role='menuitem'], [role='menuitemradio']");
    first?.focus();
    entered.current = Boolean(first);
    return () => {
      const active = document.activeElement;
      // 菜单卸载后焦点可能落回 body；此时（或焦点仍在菜单内）把焦点还给触发器。
      const lost = !active || active === document.body;
      if (entered.current && (lost || menu?.contains(active))) triggerRef.current?.focus();
      entered.current = false;
    };
  }, [open, menuRef, triggerRef]);
}

function moveMenuFocus(event: ReactKeyboardEvent<HTMLElement>) {
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
  const items = Array.from(
    event.currentTarget.querySelectorAll<HTMLElement>("[role='menuitem'], [role='menuitemradio']"),
  );
  if (!items.length) return;
  event.preventDefault();
  const index = items.indexOf(document.activeElement as HTMLElement);
  let next = 0;
  if (event.key === "End") next = items.length - 1;
  else if (event.key === "ArrowDown") next = index < 0 ? 0 : (index + 1) % items.length;
  else if (event.key === "ArrowUp") next = index < 0 ? items.length - 1 : (index - 1 + items.length) % items.length;
  items[next]?.focus();
}

export function WorkspaceToolbar(props: WorkspaceToolbarProps) {
  const { info, browser, term, toolbarPosition, chatOpen, filePanelOpen, searchOpen, switchMenuOpen, dockMenuOpen, recentRoots, setChatOpen, setDockMenuOpen, setSwitchMenuOpen, setRecentRoots, openDirectory, openSearch, switchWorkspace, toggleBrowser, toggleFilePanel, toggleTerminal, changeToolbarPosition, onResetLayout, readRecentRoots, forgetRecentRoot } = props;
  const switchTriggerRef = useRef<HTMLButtonElement | null>(null);
  const switchMenuRef = useRef<HTMLDivElement | null>(null);
  const dockTriggerRef = useRef<HTMLButtonElement | null>(null);
  const dockMenuRef = useRef<HTMLDivElement | null>(null);
  useMenuFocus(switchMenuOpen, switchMenuRef, switchTriggerRef);
  useMenuFocus(dockMenuOpen, dockMenuRef, dockTriggerRef);
  return (
    <div className={`ws-main-tabs pos-${toolbarPosition}`}>
      <span className="ws-main-tabs-spacer" />
      <button className="ws-main-icon" type="button" title="打开文件夹" aria-label="打开文件夹" onClick={openDirectory}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h3.7l1.8 2h7A1.5 1.5 0 0 1 18.5 9.5v.5" />
          <path d="M3 9.5h16.2l-1.7 7.6a1.5 1.5 0 0 1-1.5 1.4H4.5A1.5 1.5 0 0 1 3 17V9.5Z" />
        </svg>
      </button>
      <button
        ref={switchTriggerRef}
        className={`ws-main-icon${switchMenuOpen ? " on" : ""}`}
        type="button"
        title="切换文件夹"
        aria-label="切换文件夹"
        aria-haspopup="menu"
        aria-expanded={switchMenuOpen}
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
        title="文件目录（⌘B）"
        aria-label="显示或隐藏文件目录"
        aria-pressed={filePanelOpen}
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
        title="快速打开文件（⌘P）"
        aria-label="搜索文件、页面或命令"
        aria-pressed={searchOpen}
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
        title="终端（⌘J）"
        aria-label="显示或隐藏终端"
        aria-pressed={term.open}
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
        aria-label="打开或关闭浏览器预览"
        aria-pressed={browser.open}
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
        aria-label="显示或隐藏 AI 对话"
        aria-pressed={chatOpen}
        onClick={() => setChatOpen((current) => !current)}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <path d="M4 5h16v11H9l-5 4z" />
        </svg>
      </button>
      <span className="ws-main-tabs-sep" />
      <div className="ws-dock-anchor">
        <button
          ref={dockTriggerRef}
          className={`ws-main-icon${dockMenuOpen ? " on" : ""}`}
          type="button"
          title="图标栏位置"
          aria-label="图标栏位置"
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
          <div className="ws-dock-menu" role="menu" aria-label="图标栏位置" ref={dockMenuRef} onKeyDown={moveMenuFocus}>
            <div className="ws-switch-menu-title" aria-hidden="true">图标栏位置</div>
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
            <div className="ws-switch-sep" role="separator" />
            <button
              className="ws-dock-item"
              type="button"
              role="menuitem"
              onClick={() => {
                onResetLayout();
                setDockMenuOpen(false);
              }}
            >
              <span>重置面板布局</span>
            </button>
          </div>
        ) : null}
      </div>
      {switchMenuOpen ? (
        <div className="ws-switch-menu" role="menu" aria-label="切换文件夹" ref={switchMenuRef} onKeyDown={moveMenuFocus}>
          <div className="ws-switch-menu-title" aria-hidden="true">最近打开</div>
          {recentRoots.length === 0 ? (
            <div className="ws-switch-empty" role="presentation">暂无最近打开的文件夹</div>
          ) : (
            recentRoots.map((root) => {
              const name = root.split("/").filter(Boolean).pop() ?? root;
              return (
                <div className={`ws-switch-item${root === info.root ? " active" : ""}`} key={root} role="none">
                  <button
                    className="ws-switch-item-main"
                    type="button"
                    role="menuitem"
                    title={root}
                    aria-label={`打开 ${name}`}
                    onClick={() => switchWorkspace(root)}
                  >
                    <span className="ws-switch-item-name">{name}</span>
                  </button>
                  <button
                    className="ws-switch-item-remove"
                    type="button"
                    role="menuitem"
                    title="从最近打开中移除"
                    aria-label={`从最近打开中移除 ${name}`}
                    onClick={() => setRecentRoots(forgetRecentRoot(root))}
                  >
                    ×
                  </button>
                </div>
              );
            })
          )}
          <div className="ws-switch-sep" role="separator" />
          <button
            className="ws-switch-item pick"
            type="button"
            role="menuitem"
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
