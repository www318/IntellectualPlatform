import type { ButtonHTMLAttributes, ReactNode } from "react";

import {
  BUTTON_SIZE_CLASS,
  BUTTON_VARIANT_CLASS,
  cn,
  type ButtonSize,
  type ButtonVariant,
} from "./primitives";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** 加载中：禁用点击、保持宽度、对外暴露 aria-busy。 */
  loading?: boolean;
  icon?: ReactNode;
  /** 只有图标：必须同时提供 aria-label。 */
  iconOnly?: boolean;
}

/** 统一按钮：复用既有 .btn 体系，禁用态用 disabled + aria-disabled。 */
export function Button({
  variant = "secondary",
  size = "md",
  loading = false,
  icon,
  iconOnly = false,
  className,
  children,
  disabled,
  type = "button",
  ...rest
}: ButtonProps) {
  const inert = Boolean(disabled) || loading;
  return (
    <button
      {...rest}
      type={type}
      className={cn(
        "btn",
        BUTTON_VARIANT_CLASS[variant] || null,
        BUTTON_SIZE_CLASS[size] || null,
        iconOnly ? "ui-btn-icon" : null,
        loading ? "ui-btn-loading" : null,
        className,
      )}
      disabled={inert}
      aria-busy={loading || undefined}
      aria-disabled={inert || undefined}
    >
      {loading ? <span className="ui-spinner" aria-hidden="true" /> : null}
      {!loading && icon ? <span className="ui-btn-icon-slot" aria-hidden="true">{icon}</span> : null}
      {iconOnly ? null : children}
    </button>
  );
}
