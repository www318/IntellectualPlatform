import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { cn } from "./primitives";
import { focusableWithin, isTopEscapeLayer, popEscapeLayer, pushEscapeLayer } from "./modal";

export type PopoverPlacement = "top" | "bottom" | "left" | "right";

export interface PopoverProps {
  open: boolean;
  onClose: () => void;
  /** 锚点元素；为空时不渲染。 */
  anchor: HTMLElement | null;
  placement?: PopoverPlacement;
  children?: ReactNode;
  className?: string;
}

interface Position {
  left: number;
  top: number;
}

/**
 * 浮层：贴着锚点定位，点击外部或 Esc 关闭。
 *
 * 不做模态（不阻断背景），但键盘可达：打开后焦点进入浮层，
 * 关闭后焦点回到锚点。
 */
export function Popover({ open, onClose, anchor, placement = "bottom", children, className }: PopoverProps) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const [position, setPosition] = useState<Position | null>(null);

  useLayoutEffect(() => {
    if (!open || !anchor) {
      setPosition(null);
      return;
    }
    const compute = () => {
      const rect = anchor.getBoundingClientRect();
      const panel = panelRef.current;
      const width = panel?.offsetWidth ?? 0;
      const height = panel?.offsetHeight ?? 0;
      const gap = 8;
      let left = rect.left;
      let top = rect.bottom + gap;
      if (placement === "top") top = rect.top - height - gap;
      if (placement === "left") {
        left = rect.left - width - gap;
        top = rect.top;
      }
      if (placement === "right") {
        left = rect.right + gap;
        top = rect.top;
      }
      // 贴边时收敛到视口内，避免浮层被窗口裁掉。
      const maxLeft = Math.max(gap, window.innerWidth - width - gap);
      const maxTop = Math.max(gap, window.innerHeight - height - gap);
      setPosition({
        left: Math.min(Math.max(gap, left), maxLeft),
        top: Math.min(Math.max(gap, top), maxTop),
      });
    };
    compute();
    window.addEventListener("scroll", compute, true);
    window.addEventListener("resize", compute);
    return () => {
      window.removeEventListener("scroll", compute, true);
      window.removeEventListener("resize", compute);
    };
  }, [open, anchor, placement]);

  useEffect(() => {
    if (!open) return;
    const layer = Symbol("popover-layer");
    pushEscapeLayer(layer);
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const frame = requestAnimationFrame(() => {
      const items = focusableWithin(panelRef.current);
      (items[0] ?? panelRef.current)?.focus();
    });
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Node)) return;
      if (panelRef.current?.contains(target)) return;
      if (anchor?.contains(target)) return;
      onClose();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (!isTopEscapeLayer(layer)) return;
      event.preventDefault();
      onClose();
    };
    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      cancelAnimationFrame(frame);
      document.removeEventListener("pointerdown", onPointerDown, true);
      document.removeEventListener("keydown", onKeyDown);
      popEscapeLayer(layer);
      previous?.focus?.();
    };
  }, [open, anchor, onClose]);

  if (!open || !anchor) return null;

  return createPortal(
    <div
      ref={panelRef}
      className={cn("ui-popover", className)}
      style={position ? { left: position.left, top: position.top } : { visibility: "hidden" }}
      role="dialog"
      tabIndex={-1}
    >
      {children}
    </div>,
    document.body,
  );
}
