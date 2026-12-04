import { useId, type SelectHTMLAttributes } from "react";

import { cn } from "./primitives";

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface SelectProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, "children"> {
  label?: string;
  hint?: string;
  error?: string;
  fieldId?: string;
  options: SelectOption[];
  placeholder?: string;
}

/** 统一下拉框：选项由调用方提供，错误与提示语义与 Input 一致。 */
export function Select({
  label,
  hint,
  error,
  fieldId,
  id,
  options,
  placeholder,
  className,
  ...rest
}: SelectProps) {
  const autoId = useId();
  const selectId = id ?? fieldId ?? autoId;
  const describedBy =
    [hint ? `${selectId}-hint` : null, error ? `${selectId}-error` : null].filter(Boolean).join(" ") ||
    undefined;

  return (
    <div className={cn("ui-field", error ? "has-error" : null)}>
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
