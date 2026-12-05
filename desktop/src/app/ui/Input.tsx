import { useId, type InputHTMLAttributes } from "react";

import { cn } from "./primitives";

export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  hint?: string;
  error?: string;
  fieldId?: string;
  /** 包裹层的类名，用于页面级布局（例如栅格跨列）。 */
  fieldClassName?: string;
}

/** 统一输入框：label 与控件通过 for/id 关联，错误用 aria-invalid + aria-describedby 暴露。 */
export function Input({ label, hint, error, fieldId, fieldClassName, id, className, ...rest }: InputProps) {
  const autoId = useId();
  const inputId = id ?? fieldId ?? autoId;
  const describedBy =
    [hint ? `${inputId}-hint` : null, error ? `${inputId}-error` : null].filter(Boolean).join(" ") ||
    undefined;

  return (
    <div className={cn("ui-field", fieldClassName, error ? "has-error" : null)}>
      {label ? (
        <label className="ui-label" htmlFor={inputId}>
          {label}
        </label>
      ) : null}
      <input
        {...rest}
        id={inputId}
        className={cn("ui-input", className)}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
      />
      {hint ? (
        <p className="ui-hint" id={`${inputId}-hint`}>
          {hint}
        </p>
      ) : null}
      {error ? (
        <p className="ui-error" id={`${inputId}-error`}>
          {error}
        </p>
      ) : null}
    </div>
  );
}
