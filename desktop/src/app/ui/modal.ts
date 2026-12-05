import { useEffect, useRef, type RefObject } from "react";

/**
 * 模态层共享行为（内部实现，不对外导出）。
 *
 * Dialog 与 Drawer 共用同一套可访问性约定：
 *   - 打开时把焦点移入面板（第一个可聚焦元素，没有则聚焦面板本身）；
 *   - Tab 在面板内循环，Shift+Tab 反向循环；
 *   - Esc 关闭（dismissible=false 时忽略）；
 *   - 关闭后把焦点还给打开它的控件；
 *   - 打开期间给 #root 加 inert + aria-hidden，背景内容不可被操作或读屏命中；
 *   - 打开期间锁定 body 滚动。
 */

const FOCUSABLE_SELECTOR = [
  "button:not([disabled])",
  "[href]",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(",");

/**
 * 弹层栈：Dialog / Drawer / Popover 打开时登记，关闭时出栈。
 * Esc 与 Tab 只由最上层处理，避免嵌套弹层同时关闭或抢焦点。
 */
const escapeLayers: symbol[] = [];

export function pushEscapeLayer(token: symbol): void {
  escapeLayers.push(token);
}

export function popEscapeLayer(token: symbol): void {
  const index = escapeLayers.lastIndexOf(token);
  if (index >= 0) escapeLayers.splice(index, 1);
}

export function isTopEscapeLayer(token: symbol): boolean {
  return escapeLayers[escapeLayers.length - 1] === token;
}

/** 面板内可聚焦元素，按文档顺序。 */
export function focusableWithin(root: HTMLElement | null): HTMLElement[] {
  if (!root) return [];
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR));
}

export interface ModalBehaviorOptions {
  /** Esc 是否关闭，默认 true。 */
  dismissible?: boolean;
  /** 是否锁定 body 滚动，默认 true。 */
  lockScroll?: boolean;
}

export function useModalBehavior(
  open: boolean,
  cardRef: RefObject<HTMLElement | null>,
  onClose: () => void,
  options: ModalBehaviorOptions = {},
): void {
  const dismissible = options.dismissible ?? true;
  const lockScroll = options.lockScroll ?? true;
  // onClose 常常是内联函数，放进 ref 避免每次渲染重跑副作用导致焦点被反复抢走。
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    if (!open) return;

    const layer = Symbol("modal-layer");
    pushEscapeLayer(layer);
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const root = document.getElementById("root");
    if (root) {
      root.setAttribute("inert", "");
      root.setAttribute("aria-hidden", "true");
    }
    if (lockScroll) document.body.classList.add("ui-modal-open");

    const frame = requestAnimationFrame(() => {
      const card = cardRef.current;
      const items = focusableWithin(card);
      (items[0] ?? card)?.focus();
    });

    const onKeyDown = (event: KeyboardEvent) => {
      if (!isTopEscapeLayer(layer)) return;
      if (event.key === "Escape") {
        if (!dismissible) return;
        event.preventDefault();
        closeRef.current();
        return;
      }
      if (event.key !== "Tab") return;
      const card = cardRef.current;
      if (!card) return;
      const items = focusableWithin(card);
      if (items.length === 0) {
        event.preventDefault();
        card.focus();
        return;
      }
      const first = items[0];
      const last = items[items.length - 1];
      if (!card.contains(document.activeElement)) {
        event.preventDefault();
        first.focus();
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", onKeyDown);
    return () => {
      cancelAnimationFrame(frame);
      document.removeEventListener("keydown", onKeyDown);
      popEscapeLayer(layer);
      if (lockScroll) document.body.classList.remove("ui-modal-open");
      if (root) {
        root.removeAttribute("inert");
        root.removeAttribute("aria-hidden");
      }
      previous?.focus?.();
    };
  }, [open, dismissible, lockScroll, cardRef]);
}
