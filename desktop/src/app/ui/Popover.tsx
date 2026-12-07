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

interface Rect {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

interface Size {
  width: number;
  height: number;
}

export interface PopoverPosition {
  left: number;
  top: number;
  /** 垂直方向的空间被压缩时用于滚动，避免菜单溢出视口。 */
  maxHeight?: number;
  placement: PopoverPlacement;
}

/** 浮层与窗口边缘、锚点之间保留的间距。 */
const VIEWPORT_MARGIN = 8;
const ANCHOR_GAP = 8;

const OPPOSITE: Record<PopoverPlacement, PopoverPlacement> = {
  top: "bottom",
  bottom: "top",
  left: "right",
  right: "left",
};

function availableSpace(anchor: Rect, viewport: Size, placement: PopoverPlacement): number {
  switch (placement) {
    case "top":
      return anchor.top - ANCHOR_GAP - VIEWPORT_MARGIN;
    case "bottom":
      return viewport.height - anchor.bottom - ANCHOR_GAP - VIEWPORT_MARGIN;
    case "left":
      return anchor.left - ANCHOR_GAP - VIEWPORT_MARGIN;
    case "right":
      return viewport.width - anchor.right - ANCHOR_GAP - VIEWPORT_MARGIN;
  }
}

function requiredSpace(panel: Size, placement: PopoverPlacement): number {
  return placement === "top" || placement === "bottom" ? panel.height : panel.width;
}

/**
 * 计算浮层位置：优先使用期望方向，空间不足时翻转到相反方向，
 * 再按视口收敛；垂直方向空间不足时返回最大高度供内容滚动。
 *
 * 单独导出便于在没有真实排版的 jsdom 里覆盖各种窗口尺寸。
 */
export function computePopoverPosition(
  anchor: Rect,
  panel: Size,
  viewport: Size,
  preferred: PopoverPlacement = "bottom",
): PopoverPosition {
  let placement = preferred;
  if (availableSpace(anchor, viewport, preferred) < requiredSpace(panel, preferred)) {
    const opposite = OPPOSITE[preferred];
    if (
      availableSpace(anchor, viewport, opposite) >= requiredSpace(panel, opposite) ||
      availableSpace(anchor, viewport, opposite) > availableSpace(anchor, viewport, preferred)
    ) {
      placement = opposite;
    }
  }

  const space = Math.max(0, availableSpace(anchor, viewport, placement));
  let left: number;
  let top: number;
  let maxHeight: number | undefined;

  if (placement === "top" || placement === "bottom") {
    left = anchor.left;
    top =
      placement === "bottom"
        ? anchor.bottom + ANCHOR_GAP
        : anchor.top - Math.min(panel.height, space) - ANCHOR_GAP;
    maxHeight = space;
  } else {
    top = anchor.top;
    left =
      placement === "right"
        ? anchor.right + ANCHOR_GAP
        : anchor.left - Math.min(panel.width, space) - ANCHOR_GAP;
  }

  const maxLeft = Math.max(VIEWPORT_MARGIN, viewport.width - panel.width - VIEWPORT_MARGIN);
  // 收敛时必须使用面板的实际可见高度，而不是“可用空间”。
  // 否则短菜单（实际高度小于可用空间）会被 maxTop 推到视口顶部，远离锚点。
  const effectiveHeight = Math.min(panel.height, maxHeight ?? panel.height);
  const visibleHeight = Math.min(effectiveHeight, viewport.height - VIEWPORT_MARGIN * 2);
  const maxTop = Math.max(VIEWPORT_MARGIN, viewport.height - visibleHeight - VIEWPORT_MARGIN);

  return {
    left: Math.min(Math.max(VIEWPORT_MARGIN, left), maxLeft),
    top: Math.min(Math.max(VIEWPORT_MARGIN, top), maxTop),
    maxHeight,
    placement,
  };
}

function samePosition(left: PopoverPosition | null, right: PopoverPosition): boolean {
  return (
    left !== null &&
    left.left === right.left &&
    left.top === right.top &&
    left.maxHeight === right.maxHeight &&
    left.placement === right.placement
  );
}

function sameRect(left: Rect, right: Rect): boolean {
  return (
    left.left === right.left &&
    left.top === right.top &&
    left.right === right.right &&
    left.bottom === right.bottom
  );
}

/**
 * 浮层：贴着锚点定位，空间不足时自动翻转，点击外部或 Esc 关闭。
 *
 * 不做模态（不阻断背景），但键盘可达：打开后焦点进入浮层，
 * 关闭后焦点回到锚点。窗口 resize、滚动与内容尺寸变化都会重新定位。
 */
export function Popover({ open, onClose, anchor, placement = "bottom", children, className }: PopoverProps) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const [position, setPosition] = useState<PopoverPosition | null>(null);

  useLayoutEffect(() => {
    if (!open || !anchor) {
      setPosition(null);
      return;
    }
    const compute = () => {
      const panel = panelRef.current;
      if (!panel) return;
      const next = computePopoverPosition(
        anchor.getBoundingClientRect(),
        { width: panel.offsetWidth, height: panel.offsetHeight },
        { width: window.innerWidth, height: window.innerHeight },
        placement,
      );
      setPosition((current) => (samePosition(current, next) ? current : next));
    };
    compute();
    // 内容切换（例如账号菜单进入编辑态）会改变高度，需要重新决定方向。
    const observer =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(compute);
    if (panelRef.current) observer?.observe(panelRef.current);
    window.addEventListener("scroll", compute, true);
    window.addEventListener("resize", compute);
    // 锚点可能被布局变化（侧栏展开、工具栏移动等）带动而不触发刷新事件，
    // 因此逐帧比较矩形；只有位置真正变化时才重算，避免多余渲染。
    let frame = 0;
    let lastRect = anchor.getBoundingClientRect();
    const watchAnchor = () => {
      const rect = anchor.getBoundingClientRect();
      if (!sameRect(lastRect, rect)) {
        lastRect = rect;
        compute();
      }
      frame = requestAnimationFrame(watchAnchor);
    };
    frame = requestAnimationFrame(watchAnchor);
    return () => {
      cancelAnimationFrame(frame);
      observer?.disconnect();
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
      style={
        position
          ? {
              left: position.left,
              top: position.top,
              maxHeight: position.maxHeight,
              overflowY: "auto",
            }
          : { visibility: "hidden" }
      }
      role="dialog"
      tabIndex={-1}
    >
      {children}
    </div>,
    document.body,
  );
}
