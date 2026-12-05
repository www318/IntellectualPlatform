import { useRef, type KeyboardEvent, type ReactNode } from "react";

import { cn } from "./primitives";

export interface TabItem {
  id: string;
  label: ReactNode;
}

export interface TabsProps {
  items: readonly TabItem[];
  active: string;
  onSelect(id: string): void;
  ariaLabel?: string;
  className?: string;
}

/**
 * 统一标签栏。
 *
 * 语义与键盘行为固定在这里：role=tablist/tab、aria-selected、roving tabIndex，
 * 左右方向键循环切换，Home/End 跳到首尾。视觉沿用 `.tabs / .tab` 经典类名。
 */
export function Tabs({ items, active, onSelect, ariaLabel, className }: TabsProps) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    if (items.length === 0) return;
    event.preventDefault();
    const index = Math.max(
      0,
      items.findIndex((item) => item.id === active),
    );
    let next = index;
    if (event.key === "ArrowLeft") next = (index - 1 + items.length) % items.length;
    if (event.key === "ArrowRight") next = (index + 1) % items.length;
    if (event.key === "Home") next = 0;
    if (event.key === "End") next = items.length - 1;
    const target = items[next];
    onSelect(target.id);
    refs.current[target.id]?.focus();
  }

  return (
    <div
      className={cn("tabs", className)}
      role="tablist"
      aria-label={ariaLabel}
      aria-orientation="horizontal"
      onKeyDown={onKeyDown}
    >
      {items.map((item) => {
        const selected = item.id === active;
        return (
          <button
            key={item.id}
            ref={(node) => {
              refs.current[item.id] = node;
            }}
            className={cn("tab", selected && "active")}
            type="button"
            role="tab"
            aria-selected={selected}
            tabIndex={selected ? 0 : -1}
            data-tab-id={item.id}
            onClick={() => onSelect(item.id)}
          >
            {item.label}
          </button>
        );
      })}
    </div>
  );
}
