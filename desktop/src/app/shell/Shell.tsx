import { useEffect, useState, type CSSProperties, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";

import { LAYOUT_PRESETS } from "../../workspace/layout/presets";
import { navItemFor, workspaceForView, workspaceMenuItems } from "../../modes";
import { readChromePosition, subscribeChromePosition, type ChromePosition } from "../../chrome";
import type { ViewName } from "../../router";
import { Popover } from "../ui";
import { CommandPalette } from "./CommandPalette";
import { InspectorPanel } from "./InspectorPanel";
import { Sidebar } from "./Sidebar";
import { ServiceStatus } from "./ServiceStatus";
import { useShellLayout } from "./useShellLayout";

/**
 * 外壳。
 *
 * DOM 结构与 `index.html` 的静态骨架逐节点对齐（.window / .titlebar /
 * .sidebar / .app-body / .main / .statusbar），因此 `style.css` 与 `herdr.css`
 * 里现成的栅格、颜色、间距、拖拽区全部原样生效。
 *
 * B3-07-03 起，外壳承担四件事：
 *   1. 五个工作区入口（Sidebar）；
 *   2. 标签栏与布局预设（main-tabs，受 Layout Schema 驱动）；
 *   3. 全局命令面板（⌘K / Ctrl+K）；
 *   4. 右侧上下文面板（显隐与宽度持久化）。
 */
export function Shell({
  view,
  id,
  children,
  onNavigate,
}: {
  view: ViewName;
  id: string | null;
  children: ReactNode;
  onNavigate(view: ViewName, id?: string | null): void;
}) {
  const [position, setPosition] = useState<ChromePosition>(readChromePosition);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [menuAnchor, setMenuAnchor] = useState<HTMLButtonElement | null>(null);
  const [pageAnchor, setPageAnchor] = useState<HTMLButtonElement | null>(null);
  const layout = useShellLayout(view, id, onNavigate);
  const workspace = workspaceForView(view);
  const currentItem = navItemFor(view);

  useEffect(() => subscribeChromePosition(setPosition), []);

  // ⌘K / Ctrl+K 打开命令面板；终端与输入控件里的 ⌘K 保持原有语义。
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "k") return;
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        target.closest("input, textarea, select, [contenteditable='true'], .xterm")
      ) {
        return;
      }
      event.preventDefault();
      setPaletteOpen((open) => !open);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  function beginInspectorResize(event: ReactPointerEvent<HTMLButtonElement>) {
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = layout.inspectorWidth;
    document.body.classList.add("layout-resizing");
    const onMove = (move: PointerEvent) => {
      layout.setInspectorWidth(startWidth + (startX - move.clientX));
    };
    const onUp = () => {
      document.body.classList.remove("layout-resizing");
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  }

  const bar = <Sidebar current={view} onNavigate={(next) => layout.openTab(next)} />;
  const appBodyStyle = { "--inspector-width": `${layout.inspectorWidth}px` } as CSSProperties;

  return (
    <div className="window" id="window" data-chrome-pos={position}>
      <header className="titlebar" data-tauri-drag-region="deep">
        <div className="titlebar-title">
          <span className="titlebar-brand" aria-hidden="true">
            <img className="titlebar-brand-logo" src="/horse-logo.png" alt="" />
          </span>
          <strong>Pegasus</strong>
        </div>

        {position === "top" ? bar : null}

        <button
          className="shell-search"
          type="button"
          title="全局搜索（⌘K）"
          aria-label="全局搜索"
          onClick={() => setPaletteOpen(true)}
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
            <circle cx="11" cy="11" r="7" />
            <path d="m16.5 16.5 4 4" />
          </svg>
          <span className="shell-search-label">搜索页面与操作</span>
          <kbd>⌘K</kbd>
        </button>

        <div className="titlebar-right">
          <div className="window-actions">
            <button
              className="win-btn"
              type="button"
              title={layout.inspectorVisible ? "隐藏上下文面板" : "显示上下文面板"}
              aria-label={layout.inspectorVisible ? "隐藏上下文面板" : "显示上下文面板"}
              aria-pressed={layout.inspectorVisible}
              data-toggle-inspector
              onClick={layout.toggleInspector}
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
                <rect x="3" y="4" width="18" height="16" rx="2" />
                <path d="M15 4v16" />
              </svg>
            </button>
          </div>
        </div>
      </header>

      {position === "left" ? <div className="chrome-rail chrome-rail-left">{bar}</div> : null}

      <div
        className={`app-body${layout.inspectorVisible ? "" : " no-inspector"}`}
        id="app-body"
        style={appBodyStyle}
      >
        <main className="main" id="main">
          <div className="main-tabs" id="main-tabs" role="tablist" aria-label="工作区标签">
            <div className="main-tabs-track">
              {layout.doc.center.tabs.map((tab) => {
                const item = navItemFor(tab.panel);
                const active = tab.panel === view;
                return (
                  <div key={tab.id} className={`main-tab${active ? " active" : ""}`}>
                    <button
                      className="main-tab-btn"
                      type="button"
                      role="tab"
                      aria-selected={active}
                      title={tab.title ?? item?.desc ?? tab.panel}
                      onClick={() => layout.openTab(tab.panel)}
                    >
                      <span className="main-tab-dot" aria-hidden="true" />
                      <span className="main-tab-title">{tab.title ?? item?.label ?? tab.panel}</span>
                    </button>
                    <button
                      className="main-tab-close"
                      type="button"
                      title="关闭标签"
                      aria-label={`关闭 ${tab.title ?? item?.label ?? tab.panel}`}
                      onClick={() => layout.closeTab(tab.panel)}
                    >
                      ×
                    </button>
                  </div>
                );
              })}
            </div>
            <button
              className="main-tabs-menu"
              type="button"
              title={`${workspace?.label ?? "工作区"}内的页面`}
              aria-haspopup="dialog"
              aria-expanded={pageAnchor !== null}
              onClick={(event) => setPageAnchor(event.currentTarget)}
            >
              {workspace?.short ?? "页面"}
              <span className="main-tabs-caret" aria-hidden="true">▾</span>
            </button>
            <button
              className="main-tabs-menu"
              type="button"
              title="布局预设与面板"
              aria-haspopup="dialog"
              aria-expanded={menuAnchor !== null}
              onClick={(event) => setMenuAnchor(event.currentTarget)}
            >
              布局<span className="main-tabs-caret" aria-hidden="true">▾</span>
            </button>
          </div>

          {children}
        </main>

        <button
          className="resize-handle"
          type="button"
          data-resize="inspector"
          role="separator"
          aria-orientation="vertical"
          aria-label="调整上下文面板宽度"
          aria-valuenow={layout.inspectorWidth}
          title="拖动调整上下文面板宽度"
          onPointerDown={beginInspectorResize}
          onKeyDown={(event) => {
            if (event.key === "ArrowLeft") layout.setInspectorWidth(layout.inspectorWidth + 16);
            if (event.key === "ArrowRight") layout.setInspectorWidth(layout.inspectorWidth - 16);
          }}
        />

        {layout.inspectorVisible ? (
          <InspectorPanel
            workspace={workspace}
            current={currentItem}
            tabs={layout.doc.center.tabs}
            activeTabId={layout.doc.center.activeTabId}
            onOpen={layout.openTab}
            onClose={() => layout.setInspectorVisible(false)}
            onReset={layout.reset}
          />
        ) : (
          <aside className="inspector" id="inspector" aria-hidden="true" />
        )}
      </div>

      {position === "right" ? (
        <div className="chrome-rail chrome-rail-right">{bar}</div>
      ) : null}

      {position === "bottom" ? <div className="chrome-bottom">{bar}</div> : null}

      <footer className="statusbar">
        <ServiceStatus />
        <span className="sep" />
        <span className="seg" title="当前工作区">
          {workspace?.label ?? "未归属工作区"}
        </span>
        <span className="sep" />
        <span className="seg" title="当前渲染管线">
          React 19 外壳
        </span>
      </footer>

      <Popover
        open={pageAnchor !== null}
        anchor={pageAnchor}
        onClose={() => setPageAnchor(null)}
        className="layout-menu"
        placement="bottom"
      >
        <div className="layout-menu-head">{workspace?.label ?? "工作区页面"}</div>
        {workspace
          ? workspaceMenuItems(workspace).map((item) => (
              <button
                key={item.view}
                className={`layout-menu-item${view === item.view ? " active" : ""}`}
                type="button"
                onClick={() => {
                  layout.openTab(item.view);
                  setPageAnchor(null);
                }}
              >
                <span>{item.label}</span>
                {item.availability === "planned" ? <small>规划中</small> : null}
              </button>
            ))
          : null}
      </Popover>

      <Popover
        open={menuAnchor !== null}
        anchor={menuAnchor}
        onClose={() => setMenuAnchor(null)}
        className="layout-menu"
        placement="bottom"
      >
        <div className="layout-menu-head">布局预设</div>
        {LAYOUT_PRESETS.map((preset) => (
          <button
            key={preset.id}
            className={`layout-menu-item${layout.doc.presetId === preset.id ? " active" : ""}`}
            type="button"
            onClick={() => {
              layout.applyPreset(preset.id);
              setMenuAnchor(null);
            }}
          >
            <span>{preset.label}</span>
            <small>{preset.tabs.length} 个标签</small>
          </button>
        ))}
        <div className="layout-menu-sep" />
        <button
          className="layout-menu-item"
          type="button"
          onClick={() => {
            layout.toggleInspector();
            setMenuAnchor(null);
          }}
        >
          <span>{layout.inspectorVisible ? "隐藏上下文面板" : "显示上下文面板"}</span>
          <small>Inspector</small>
        </button>
        <button
          className="layout-menu-item"
          type="button"
          onClick={() => {
            layout.reset();
            setMenuAnchor(null);
          }}
        >
          <span>重置布局</span>
          <small>仅保留当前页</small>
        </button>
      </Popover>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onOpenView={layout.openTab}
        onApplyPreset={layout.applyPreset}
        onToggleInspector={layout.toggleInspector}
        onResetLayout={layout.reset}
      />
    </div>
  );
}
