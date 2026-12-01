import {
  useEffect,
  useRef,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";

type Tone = "ok" | "warn" | "bad" | "info" | "neutral";

export function PageHeader({
  title,
  subtitle,
  actions,
  badge,
}: {
  title: string;
  subtitle?: ReactNode;
  actions?: ReactNode;
  badge?: ReactNode;
}) {
  return (
    <header className="ipx-page-head">
      <div className="ipx-page-head-text">
        <div className="ipx-page-title-row">
          <h1>{title}</h1>
          {badge}
        </div>
        {subtitle ? <p>{subtitle}</p> : null}
      </div>
      {actions ? <div className="ipx-page-actions">{actions}</div> : null}
    </header>
  );
}

export type CapabilityState = "implemented" | "partial" | "planned";

const CAPABILITY_LABEL: Record<CapabilityState, string> = {
  implemented: "已实现",
  partial: "部分可用",
  planned: "规划中",
};

export function CapabilityBadge({ state, detail }: { state: CapabilityState; detail?: string }) {
  return (
    <span className={`ipx-capability is-${state}`} title={detail}>
      {CAPABILITY_LABEL[state]}
    </span>
  );
}

export function BoundaryNote({
  title = "可用边界",
  children,
}: {
  title?: string;
  children: ReactNode;
}) {
  return (
    <div className="ipx-boundary" role="note">
      <strong>{title}</strong>
      <div>{children}</div>
    </div>
  );
}

export function Tabs({
  items,
  active,
  onChange,
  label,
}: {
  items: { id: string; label: string }[];
  active: string;
  onChange: (id: string) => void;
  label: string;
}) {
  return (
    <div className="ipx-tabs" role="tablist" aria-label={label}>
      {items.map((item) => (
        <button
          key={item.id}
          type="button"
          role="tab"
          aria-selected={active === item.id}
          className={active === item.id ? "is-active" : ""}
          onClick={() => onChange(item.id)}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}

export function JsonBlock({
  value,
  summary = "查看 JSON",
  open = false,
}: {
  value: unknown;
  summary?: string;
  open?: boolean;
}) {
  return (
    <details className="ipx-json" open={open}>
      <summary>{summary}</summary>
      <pre>{JSON.stringify(value, null, 2)}</pre>
    </details>
  );
}

export function Section({
  title,
  detail,
  actions,
  children,
  className = "",
  flush = false,
}: {
  title?: string;
  detail?: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  flush?: boolean;
}) {
  return (
    <section className={`ipx-section ${className}`.trim()}>
      {title || actions ? (
        <header className="ipx-section-head">
          <div className="ipx-section-title">
            {title ? <h2>{title}</h2> : null}
            {detail ? <p>{detail}</p> : null}
          </div>
          {actions ? <div className="ipx-section-actions">{actions}</div> : null}
        </header>
      ) : null}
      <div className={flush ? "ipx-section-body is-flush" : "ipx-section-body"}>{children}</div>
    </section>
  );
}

export function Toolbar({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`ipx-toolbar ${className}`.trim()}>{children}</div>;
}

export interface StatItem {
  label: string;
  value: ReactNode;
  hint?: string;
  tone?: "default" | "ok" | "warn" | "bad";
  onSelect?: () => void;
}

export function StatStrip({ items }: { items: StatItem[] }) {
  if (items.length === 0) return null;
  return (
    <dl className="ipx-statstrip">
      {items.slice(0, 4).map((item) => (
        <div className={`ipx-stat${item.tone && item.tone !== "default" ? ` tone-${item.tone}` : ""}`} key={item.label}>
          <dt>{item.label}</dt>
          <dd>
            {item.onSelect ? (
              <button type="button" className="ipx-stat-link" onClick={item.onSelect} title={`查看${item.label}`}>
                {item.value}
              </button>
            ) : item.value}
          </dd>
          {item.hint ? <small>{item.hint}</small> : null}
        </div>
      ))}
    </dl>
  );
}

export function StatusChip({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span className={`ipx-chip tone-${tone}`}>
      <span className="ipx-chip-dot" aria-hidden="true" />
      {children}
    </span>
  );
}

export function EmptyState({
  title,
  description,
  action,
  align = "start",
}: {
  title: string;
  description?: string;
  action?: ReactNode;
  align?: "start" | "center";
}) {
  return (
    <div className={`ipx-empty align-${align}`}>
      <strong>{title}</strong>
      {description ? <p>{description}</p> : null}
      {action ? <div className="ipx-empty-action">{action}</div> : null}
    </div>
  );
}

export function ErrorLine({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="ipx-alert" role="alert">
      <span>{message}</span>
      {onRetry ? (
        <button className="ipx-button is-small" type="button" onClick={onRetry} style={{ marginLeft: "var(--ipx-space-2)" }}>
          重试
        </button>
      ) : null}
    </div>
  );
}

export function Skeleton({ lines = 3 }: { lines?: number }) {
  return (
    <div className="ipx-skeleton" aria-hidden="true">
      {Array.from({ length: lines }).map((_, index) => (
        <span key={index} style={{ width: `${100 - index * 12}%` }} />
      ))}
    </div>
  );
}

export function Field({
  label,
  hint,
  error,
  children,
}: {
  label: string;
  hint?: string;
  error?: string;
  children: ReactNode;
}) {
  return (
    <label className={`ipx-field${error ? " has-error" : ""}`}>
      <span className="ipx-field-label">{label}</span>
      {children}
      {error ? <small className="ipx-field-error">{error}</small> : hint ? <small className="ipx-field-hint">{hint}</small> : null}
    </label>
  );
}

export function Dialog({
  open,
  title,
  description,
  onClose,
  children,
  footer,
}: {
  open: boolean;
  title: string;
  description?: string;
  onClose: () => void;
  children?: ReactNode;
  footer?: ReactNode;
}) {
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== "Tab" || !panelRef.current) return;
      const focusables = panelRef.current.querySelectorAll<HTMLElement>(
        'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
      );
      if (focusables.length === 0) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    panelRef.current?.querySelector<HTMLElement>("button, input, select, textarea")?.focus();
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;
  return createPortal(
    <div className="ipx-dialog-backdrop" role="presentation" onMouseDown={(event) => {
      if (event.target === event.currentTarget) onClose();
    }}>
      <div className="ipx-dialog" role="dialog" aria-modal="true" aria-label={title} ref={panelRef}>
        <header className="ipx-dialog-head">
          <div>
            <h2>{title}</h2>
            {description ? <p>{description}</p> : null}
          </div>
          <button type="button" className="ipx-icon-button" aria-label="关闭" onClick={onClose}>×</button>
        </header>
        {children ? <div className="ipx-dialog-body">{children}</div> : null}
        {footer ? <footer className="ipx-dialog-foot">{footer}</footer> : null}
      </div>
    </div>,
    document.body,
  );
}

export function Menu({
  open,
  items,
  onClose,
}: {
  open: boolean;
  items: { label: string; onSelect: () => void; danger?: boolean; disabled?: boolean }[];
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDocClick = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) onClose();
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="ipx-menu" role="menu" ref={ref}>
      {items.map((item) => (
        <button
          key={item.label}
          type="button"
          role="menuitem"
          className={item.danger ? "is-danger" : ""}
          disabled={item.disabled}
          onClick={() => {
            onClose();
            item.onSelect();
          }}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}
