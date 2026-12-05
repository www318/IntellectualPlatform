import { useEffect, useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";

import { LAYOUT_PRESETS } from "../../workspace/layout/presets";
import { navItemFor, workspaceForView, workspaceMenuItems } from "../../modes";
import type { ViewName } from "../../router";
import { DEFAULT_SHELL_INSPECTOR_WIDTH } from "../pages/workspace-prefs";
import { Popover } from "../ui";
import { CommandPalette } from "./CommandPalette";
import { InspectorPanel } from "./InspectorPanel";
import { Sidebar } from "./Sidebar";
import { ServiceStatus } from "./ServiceStatus";
import { tabScrollDelta } from "./tab-scroll";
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
/**
 * 页面自带右侧详情面板的视图。
 *
 * 这些页面再把全局「布局面板」展开，会与页面 Inspector 同时挤压中央画布；
 * 因此全局面板在这里只保留用户的偏好，不实际占用栅格。
 */
const PAGE_OWNED_INSPECTOR = new Set<ViewName>(["agent-command-center"]);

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
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [menuAnchor, setMenuAnchor] = useState<HTMLButtonElement | null>(null);
  const [pageAnchor, setPageAnchor] = useState<HTMLButtonElement | null>(null);
  const tabsTrackRef = useRef<HTMLDivElement | null>(null);
  const layout = useShellLayout(view, id, onNavigate);
  const workspace = workspaceForView(view);
  const pageOwnsInspector = PAGE_OWNED_INSPECTOR.has(view);
  const shellInspectorVisible = layout.inspectorVisible && !pageOwnsInspector;

  useEffect(() => {
    const open = () => setPaletteOpen(true);
    window.addEventListener("ipx:open-command-palette", open);
    return () => window.removeEventListener("ipx:open-command-palette", open);
  }, []);

  // 标签超出可用宽度时，把当前活动标签滚入可视区（窄窗口下不再被右端按钮裁切）。
  useEffect(() => {
    const track = tabsTrackRef.current;
    const active = track?.querySelector<HTMLElement>(".main-tab.active");
    if (!track || !active) return;
    const delta = tabScrollDelta(track.getBoundingClientRect(), active.getBoundingClientRect());
    if (delta) track.scrollLeft += delta;
  }, [view, layout.doc.center.tabs]);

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
    <div className="window" id="window">
      <header className="titlebar" data-tauri-drag-region="deep">
        <div className="titlebar-title">
          <span className="titlebar-brand" aria-hidden="true">
            <img className="titlebar-brand-logo" src="/horse-logo.png" alt="" />
          </span>
          <strong>Pegasus</strong>
        </div>

        <div className="titlebar-right">
          <div className="window-actions">
            <button
              className="win-btn"
              type="button"
              title={
                pageOwnsInspector
                  ? "本页使用自带的 Agent 详情面板"
                  : layout.inspectorVisible
                    ? "隐藏布局面板"
                    : "显示布局面板"
              }
              aria-label={pageOwnsInspector ? "本页使用自带的 Agent 详情面板" : "切换布局面板"}
              aria-pressed={shellInspectorVisible}
              data-toggle-inspector
              disabled={pageOwnsInspector}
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

      <div
        className={`app-body${shellInspectorVisible ? "" : " no-inspector"}`}
        id="app-body"
        style={appBodyStyle}
      >
        {bar}
        <main className="main" id="main">
          <div className="main-tabs" id="main-tabs" role="tablist" aria-label="工作区标签">
            <div className="main-tabs-track" ref={tabsTrackRef}>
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

        {shellInspectorVisible ? (
          <InspectorPanel
            onClose={() => layout.setInspectorVisible(false)}
            onReset={layout.reset}
            onResetWidth={() => layout.setInspectorWidth(DEFAULT_SHELL_INSPECTOR_WIDTH)}
          />
        ) : (
          <aside className="inspector" id="inspector" aria-hidden="true" />
        )}
      </div>

      <footer className="statusbar">
        <ServiceStatus />
        <span className="sep" />
        <span className="seg" title="当前工作区">
          {workspace?.label ?? "未归属工作区"}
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
          disabled={pageOwnsInspector}
          onClick={() => {
            layout.toggleInspector();
            setMenuAnchor(null);
          }}
        >
          <span>{shellInspectorVisible ? "隐藏布局面板" : "显示布局面板"}</span>
          <small>{pageOwnsInspector ? "本页使用自带详情面板" : "布局与快捷键"}</small>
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
