import { useId, type ReactNode, type SelectHTMLAttributes } from "react";

import { cn } from "./primitives";

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  label?: string;
  hint?: string;
  error?: string;
  fieldId?: string;
  /** 包裹层的类名，用于页面级布局（例如栅格跨列）。 */
  fieldClassName?: string;
  /** 表格单元格等紧凑场景：不生成 .ui-field / label 包裹，只渲染下拉框本身。 */
  inline?: boolean;
  options?: SelectOption[];
  placeholder?: string;
  children?: ReactNode;
}

/** 统一下拉框：选项由调用方提供，错误与提示语义与 Input 一致。 */
export function Select({
  label,
  hint,
  error,
  fieldId,
  fieldClassName,
  inline = false,
  id,
  options = [],
  placeholder,
  children,
  className,
  ...rest
}: SelectProps) {
  const autoId = useId();
  const selectId = id ?? fieldId ?? autoId;
  const describedBy =
    [hint ? `${selectId}-hint` : null, error ? `${selectId}-error` : null].filter(Boolean).join(" ") ||
    undefined;

  if (inline) {
    return (
      <select
        {...rest}
        id={selectId}
        className={cn("ui-select ui-select-inline", className)}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
      >
        {placeholder ? <option value="">{placeholder}</option> : null}
        {options.map((option) => (
          <option key={option.value} value={option.value} disabled={option.disabled}>
            {option.label}
          </option>
        ))}
        {children}
      </select>
    );
  }

  return (
    <div className={cn("ui-field", fieldClassName, error ? "has-error" : null)}>
      {label ? (
        <label className="ui-label" htmlFor={selectId}>
          {label}
        </label>
      ) : null}
      <select
        {...rest}
        id={selectId}
        className={cn("ui-select", className)}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
      >
        {placeholder ? <option value="">{placeholder}</option> : null}
        {options.map((option) => (
          <option key={option.value} value={option.value} disabled={option.disabled}>
            {option.label}
          </option>
        ))}
        {children}
      </select>
      {hint ? (
        <p className="ui-hint" id={`${selectId}-hint`}>
          {hint}
        </p>
      ) : null}
      {error ? (
        <p className="ui-error" id={`${selectId}-error`}>
          {error}
        </p>
      ) : null}
    </div>
  );
}
