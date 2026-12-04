import { useId, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { cn } from "./primitives";
import { useModalBehavior } from "./modal";

export interface DialogProps {
  open: boolean;
  onClose: () => void;
  title: string;
  children?: ReactNode;
  footer?: ReactNode;
  size?: "sm" | "md" | "lg";
  /** Esc 是否关闭，默认 true。 */
  dismissible?: boolean;
  /** 点击遮罩是否关闭，默认同 dismissible。 */
  closeOnMask?: boolean;
  /** 是否显示右上角关闭按钮，默认 true。 */
  showClose?: boolean;
  /** 覆盖遮罩类名（确认弹层复用经典样式）。 */
  maskClassName?: string;
  /** 覆盖面板类名。 */
  cardClassName?: string;
}

/**
 * 统一模态框。
 *
 * 不是「一个覆盖层」：包含 role=dialog、aria-modal、焦点进入与恢复、
 * Esc 关闭、Tab 焦点约束，以及打开期间对背景内容的 inert 处理。
 */
export function Dialog({
  open,
  onClose,
  title,
  children,
  footer,
  size = "md",
  dismissible = true,
  closeOnMask,
  showClose = true,
  maskClassName,
  cardClassName,
}: DialogProps) {
  const cardRef = useRef<HTMLDivElement | null>(null);
  const titleId = useId();
  useModalBehavior(open, cardRef, onClose, { dismissible });

  if (!open) return null;

  const maskDismissible = closeOnMask ?? dismissible;

  return createPortal(
    <div
      className={cn("ui-dialog-mask", maskClassName)}
      onPointerDown={(event) => {
        if (!maskDismissible) return;
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={cardRef}
        className={cn("ui-dialog", `ui-dialog-${size}`, cardClassName)}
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
        <div className="ui-dialog-body">{children}</div>
        {footer ? <div className="ui-dialog-footer">{footer}</div> : null}
      </div>
    </div>,
    document.body,
  );
}
