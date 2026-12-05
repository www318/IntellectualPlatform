import { useId, type TextareaHTMLAttributes } from "react";

import { cn } from "./primitives";

export interface TextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  label?: string;
  hint?: string;
  error?: string;
  fieldId?: string;
  /** 包裹层的类名，用于页面级布局（例如栅格跨列）。 */
  fieldClassName?: string;
}

/** 统一多行输入：字段语义与 Input 一致，错误用 aria-invalid + aria-describedby 暴露。 */
export function Textarea({ label, hint, error, fieldId, fieldClassName, id, className, ...rest }: TextareaProps) {
  const autoId = useId();
  const fieldIdValue = id ?? fieldId ?? autoId;
  const describedBy =
    [
      hint ? `${fieldIdValue}-hint` : null,
      error ? `${fieldIdValue}-error` : null,
    ]
      .filter(Boolean)
      .join(" ") || undefined;

  return (
    <div className={cn("ui-field", fieldClassName, error ? "has-error" : null)}>
      {label ? (
        <label className="ui-label" htmlFor={fieldIdValue}>
          {label}
        </label>
      ) : null}
      <textarea
        {...rest}
        id={fieldIdValue}
        className={cn("ui-textarea", className)}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
      />
      {hint ? (
        <p className="ui-hint" id={`${fieldIdValue}-hint`}>
          {hint}
        </p>
      ) : null}
      {error ? (
        <p className="ui-error" id={`${fieldIdValue}-error`}>
          {error}
        </p>
      ) : null}
    </div>
  );
}
