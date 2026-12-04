import { useEffect, useMemo, useRef, useState } from "react";

import { WORKSPACES, navItems } from "../../modes";
import type { ViewName } from "../../router";
import { LAYOUT_PRESETS } from "../../workspace/layout/presets";
import type { PresetId } from "../../workspace/layout/schema";

interface PaletteCommand {
  id: string;
  label: string;
  description?: string;
  group: string;
  icon: string;
  keywords: string;
  run(): void;
}

const ICONS = {
  search: `<circle cx="11" cy="11" r="7"/><path d="m16.5 16.5 4 4"/>`,
  layout: `<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M9 9v11"/>`,
  panel: `<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/>`,
  reset: `<path d="M4 4v6h6"/><path d="M4.5 13a8 8 0 1 0 2-8.5L4 10"/>`,
} as const;

function score(command: PaletteCommand, query: string): number {
  if (!query) return 0;
  const label = command.label.toLowerCase();
  if (label.startsWith(query)) return 0;
  if (label.includes(query)) return 1;
  if (command.keywords.includes(query)) return 2;
  return -1;
}

export interface CommandPaletteProps {
  open: boolean;
  onClose(): void;
  onOpenView(view: ViewName): void;
  onApplyPreset(id: PresetId): void;
  onToggleInspector(): void;
  onResetLayout(): void;
}

/** ⌘K 命令面板：本地索引 56 个视图与已有布局动作，不请求后端。 */
export function CommandPalette({
  open,
  onClose,
  onOpenView,
  onApplyPreset,
  onToggleInspector,
  onResetLayout,
}: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  const commands = useMemo<PaletteCommand[]>(() => {
    const views = navItems().map((item) => {
      const workspace = WORKSPACES.find((entry) =>
        entry.sections.some((section) => section.items.some((entryItem) => entryItem.view === item.view)),
      );
      return {
        id: `view:${item.view}`,
        label: item.label,
        description: item.desc,
        group: workspace?.label ?? "视图",
        icon: item.icon,
        keywords: [
          item.view,
          workspace?.id ?? "",
          workspace?.label ?? "",
          workspace?.short ?? "",
          workspace?.summary ?? "",
          item.desc ?? "",
        ].join(" ").toLowerCase(),
        run: () => onOpenView(item.view),
      };
    });

    const presets = LAYOUT_PRESETS.map((preset) => ({
      id: `preset:${preset.id}`,
      label: `布局：${preset.label}`,
      description: preset.summary,
      group: "布局",
      icon: ICONS.layout,
      keywords: `layout preset ${preset.id} ${preset.label}`.toLowerCase(),
      run: () => onApplyPreset(preset.id),
    }));

    return [
      ...views,
      ...presets,
      {
        id: "layout:toggle-inspector",
        label: "切换上下文面板",
        description: "显示或隐藏右侧 Inspector",
        group: "布局",
        icon: ICONS.panel,
        keywords: "inspector 面板 上下文 toggle",
        run: onToggleInspector,
      },
      {
        id: "layout:reset",
        label: "重置工作空间布局",
        description: "恢复为只包含当前页面的默认布局",
        group: "布局",
        icon: ICONS.reset,
        keywords: "reset layout 重置 布局",
        run: onResetLayout,
      },
    ];
  }, [onOpenView, onApplyPreset, onToggleInspector, onResetLayout]);

  const results = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    const matched = commands
      .map((command, order) => ({ command, order, score: score(command, normalized) }))
      .filter((entry) => entry.score >= 0)
      .sort((left, right) => left.score - right.score || left.order - right.order)
      .map((entry) => entry.command);
    return matched.slice(0, 60);
  }, [commands, query]);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setActiveIndex(0);
    const frame = requestAnimationFrame(() => inputRef.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, [open]);

  useEffect(() => {
    setActiveIndex((current) => Math.min(current, Math.max(results.length - 1, 0)));
  }, [results.length]);

  if (!open) return null;

  const runAt = (index: number) => {
    const command = results[index];
    if (!command) return;
    onClose();
    command.run();
  };

  return (
    <div
      className="palette-mask open"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="palette" role="dialog" aria-modal="true" aria-label="命令面板">
        <input
          ref={inputRef}
          value={query}
          placeholder="搜索页面、工作区或布局命令…"
          aria-label="搜索页面、工作区或布局命令"
          aria-controls="ipx-command-results"
          aria-activedescendant={results.length ? `ipx-command-${activeIndex}` : undefined}
          onChange={(event) => {
            setQuery(event.target.value);
            setActiveIndex(0);
          }}
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              onClose();
            } else if (event.key === "ArrowDown") {
              event.preventDefault();
              setActiveIndex((current) => (results.length ? (current + 1) % results.length : 0));
            } else if (event.key === "ArrowUp") {
              event.preventDefault();
              setActiveIndex((current) =>
                results.length ? (current - 1 + results.length) % results.length : 0,
              );
            } else if (event.key === "Enter") {
              event.preventDefault();
              runAt(activeIndex);
            }
          }}
        />

        <div className="palette-list" id="ipx-command-results" role="listbox" aria-label="命令结果">
          {results.map((command, index) => (
            <button
              key={command.id}
              id={`ipx-command-${index}`}
              className={`palette-item${index === activeIndex ? " hover" : ""}`}
              type="button"
              role="option"
              aria-selected={index === activeIndex}
              title={command.description}
              onMouseEnter={() => setActiveIndex(index)}
              onClick={() => runAt(index)}
            >
              <span className="palette-ico" aria-hidden="true">
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.7"
                  strokeLinejoin="round"
                  dangerouslySetInnerHTML={{ __html: command.icon }}
                />
              </span>
              <span className="palette-label">{command.label}</span>
              <span className="tag">{command.group}</span>
            </button>
          ))}
          {results.length === 0 ? <p className="palette-empty">没有匹配的页面或命令</p> : null}
        </div>

        <div className="palette-foot">
          <span><kbd>↑</kbd><kbd>↓</kbd> 选择</span>
          <span><kbd>↵</kbd> 打开</span>
          <span><kbd>esc</kbd> 关闭</span>
        </div>
      </div>
    </div>
  );
}
