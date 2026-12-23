import { useEffect, useRef, useState, type ReactNode } from "react";

import { navItemFor, workspaceForView } from "../../modes";
import type { ViewName } from "../../router";
import { resolvedTheme, setThemeChoice, type ResolvedTheme } from "../../theme";
import { LAYOUT_PRESETS } from "../../workspace/layout/presets";
import { Popover } from "../ui";
import { CommandPalette } from "./CommandPalette";
import { Sidebar } from "./Sidebar";
import { ServiceStatus } from "./ServiceStatus";
import { WorkspaceRail } from "./WorkspaceRail";
import { tabScrollDelta } from "./tab-scroll";
import { useShellLayout } from "./useShellLayout";

/**
 * 外壳（UX-23）。
 *
 * 结构从「侧栏 + 主区 + 常驻 Inspector」收敛成：
 *   1. 60px 工作区 Rail：只切换五个一级工作区；
 *   2. 252px Sidebar：当前工作区的完整二级页面分组；
 *   3. 主区：标签栏 + 页面内容；
 *   4. 顶部命令入口（⌘K）与主题切换。
 *
 * 全局布局 Inspector 已移除：它原本只承载布局恢复、宽度与快捷键，这些操作
 * 现在留在标签栏的「布局」菜单里，把右侧空间还给页面自己的详情面板。
 */
export function Shell({
  view,
  id,
  children,
  onNavigate,
  recoveryCount = 0,
  onOpenRecovery,
}: {
  view: ViewName;
  id: string | null;
  children: ReactNode;
  onNavigate(view: ViewName, id?: string | null): void;
  recoveryCount?: number;
  onOpenRecovery?: () => void;
}) {
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [menuAnchor, setMenuAnchor] = useState<HTMLButtonElement | null>(null);
  const [theme, setTheme] = useState<ResolvedTheme>(() => resolvedTheme());
  const tabsTrackRef = useRef<HTMLDivElement | null>(null);
  const layout = useShellLayout(view, id, onNavigate);
  const workspace = workspaceForView(view);

  useEffect(() => {
    const open = () => setPaletteOpen(true);
    window.addEventListener("ipx:open-command-palette", open);
    return () => window.removeEventListener("ipx:open-command-palette", open);
  }, []);

  // 主题可能在账号菜单里被切换；跟随 data-theme 变化同步顶部按钮。
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(resolvedTheme()));
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"],
    });
    return () => observer.disconnect();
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

  function toggleTheme() {
    setThemeChoice(theme === "dark" ? "light" : "dark");
  }

  return (
    <div className="window" id="window">
      <header className="titlebar" data-tauri-drag-region="deep">
        <div className="titlebar-title">
          <span className="titlebar-brand" aria-hidden="true">
            <img className="titlebar-brand-logo" src="/horse-logo.png" alt="" />
          </span>
          <strong>IPX</strong>
          <small className="titlebar-product">Enterprise AI Workspace</small>
          <span className="brand-sep" aria-hidden="true">/</span>
          <button
            className="ws-chip"
            type="button"
            title={workspace?.summary ?? "IntellectualPlatform"}
            onClick={() => layout.openTab(workspace?.home ?? "agent-board")}
          >
            <span className="dot" aria-hidden="true" />
            <span>{workspace?.label ?? "IntellectualPlatform"}</span>
          </button>
        </div>

        <div className="titlebar-right">
          {onOpenRecovery && recoveryCount > 0 ? (
            <button
              className="recovery-trigger"
              type="button"
              aria-label={`恢复上次工作，${recoveryCount} 条记录`}
              onClick={onOpenRecovery}
            >
              恢复上次工作
              {recoveryCount > 1 ? <span className="recovery-trigger-count">{recoveryCount}</span> : null}
            </button>
          ) : null}
          <button
            className="search-trigger"
            type="button"
            aria-label="搜索页面与操作，Command K"
            onClick={() => setPaletteOpen(true)}
          >
            <svg
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.8"
            >
              <circle cx="11" cy="11" r="7" />
              <path d="m16.5 16.5 4 4" />
            </svg>
            <span className="label">搜索页面与操作</span>
            <kbd>⌘K</kbd>
          </button>
          <button
            className="icon-btn theme-toggle"
            type="button"
            title={theme === "dark" ? "切换到浅色主题" : "切换到深色主题"}
            aria-label={theme === "dark" ? "切换到浅色主题" : "切换到深色主题"}
            aria-pressed={theme === "dark"}
            onClick={toggleTheme}
          >
            {theme === "dark" ? (
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
                <circle cx="12" cy="12" r="4" />
                <path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4" />
              </svg>
            ) : (
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
                <path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5Z" />
              </svg>
            )}
          </button>
        </div>
      </header>

      <div className="app-body" id="app-body">
        <WorkspaceRail
          current={workspace?.id ?? null}
          onSelect={(next) => layout.openTab(next)}
        />
        <Sidebar current={view} onNavigate={(next) => layout.openTab(next)} />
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
              title="布局预设"
              aria-haspopup="dialog"
              aria-expanded={menuAnchor !== null}
              onClick={(event) => setMenuAnchor(event.currentTarget)}
            >
              布局<span className="main-tabs-caret" aria-hidden="true">▾</span>
            </button>
          </div>

          {children}
        </main>
      </div>

      <footer className="statusbar">
        <ServiceStatus />
        <span className="sep" />
        <span className="seg" title="当前工作区">
          {workspace?.label ?? "未归属工作区"}
        </span>
      </footer>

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
            layout.reset();
            setMenuAnchor(null);
          }}
        >
          <span>重置布局</span>
          <small>仅保留当前页</small>
        </button>
        <div className="layout-menu-sep" />
        <div className="layout-menu-head">快捷键</div>
        <div className="layout-menu-item" role="presentation">
          <span>打开命令面板</span>
          <small><kbd>⌘K</kbd></small>
        </div>
      </Popover>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onOpenView={layout.openTab}
        onApplyPreset={layout.applyPreset}
        onResetLayout={layout.reset}
      />
    </div>
  );
}
