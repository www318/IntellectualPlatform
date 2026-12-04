import { useId, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { cn } from "./primitives";
import { useModalBehavior } from "./modal";

export interface DrawerProps {
  open: boolean;
  onClose: () => void;
  title: string;
  children?: ReactNode;
  footer?: ReactNode;
  side?: "left" | "right";
  /** 面板宽度（px），响应式下会被视口宽度约束。 */
  width?: number;
  dismissible?: boolean;
  showClose?: boolean;
}

/**
 * 侧滑抽屉：用于 Agent Inspector、Decision Detail、Knowledge Entity Detail 等
 * 需要承载复杂业务内容的场景。内容区独立滚动，行为语义与 Dialog 一致。
 */
export function Drawer({
  open,
  onClose,
  title,
  children,
  footer,
  side = "right",
  width = 420,
  dismissible = true,
  showClose = true,
}: DrawerProps) {
  const cardRef = useRef<HTMLDivElement | null>(null);
  const titleId = useId();
  useModalBehavior(open, cardRef, onClose, { dismissible });

  if (!open) return null;

  return createPortal(
    <div
      className="ui-drawer-mask"
      onPointerDown={(event) => {
        if (!dismissible) return;
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={cardRef}
        className={cn("ui-drawer", side === "left" ? "ui-drawer-left" : "ui-drawer-right")}
        style={{ width }}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
      >
        <div className="ui-dialog-head">
          <div className="ui-dialog-title" id={titleId}>
            {title}
          </div>
          {showClose ? (
            <button type="button" className="ui-dialog-close" aria-label="关闭" onClick={onClose}>
              ×
            </button>
          ) : null}
        </div>
        <div className="ui-drawer-body">{children}</div>
        {footer ? <div className="ui-dialog-footer">{footer}</div> : null}
      </div>
    </div>,
    document.body,
  );
}
