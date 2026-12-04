import { useEffect, useRef, useState, type ReactNode } from "react";

export function ComposerSelect({
  icon,
  label,
  title,
  value,
  options,
  onChange,
  className,
}: {
  icon: ReactNode;
  label: string;
  title: string;
  value: string;
  options: { value: string; label: string; title?: string }[];
  onChange: (value: string) => void;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement | null>(null);
  const current = options.find((option) => option.value === value) ?? options[0];

  useEffect(() => {
    if (!open) return;
    const close = (event: globalThis.PointerEvent) => {
      if (!boxRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("pointerdown", close);
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("pointerdown", close);
      window.removeEventListener("keydown", escape);
    };
  }, [open]);

  return (
    <div
      className={`ws-agent-select${className ? ` ${className}` : ""}${open ? " is-open" : ""}`}
      ref={boxRef}
    >
      <button
        className="ws-agent-select-trigger"
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={label}
        title={current?.title ?? title}
        onClick={() => setOpen((current) => !current)}
      >
        {icon}
        <span className="ws-agent-select-label">{current?.label ?? label}</span>
        <svg className="ws-agent-select-chev" width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>
      <div className="ws-agent-select-menu" role="listbox" aria-label={title}>
        {options.map((option) => (
          <button
            key={option.value || "auto"}
            className={option.value === value ? "is-active" : ""}
            type="button"
            role="option"
            aria-selected={option.value === value}
            title={option.title}
            onClick={() => {
              onChange(option.value);
              setOpen(false);
            }}
          >
            <span>{option.label}</span>
            {option.value === value ? (
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="m5 12 4.5 4.5L19 7" />
              </svg>
            ) : null}
          </button>
        ))}
      </div>
    </div>
  );
}
