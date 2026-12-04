import type { ReactNode } from "react";

import { Button } from "./Button";
import { cn } from "./primitives";

export interface EmptyStateProps {
  title: string;
  description?: string;
  action?: { label: string; onClick: () => void };
  icon?: ReactNode;
}

/** 空状态：复用既有 .empty 结构，替换各页面重复的 EmptyState 实现。 */
export function EmptyState({ title, description, action, icon }: EmptyStateProps) {
  return (
    <div className="empty">
      <div className="empty-mark">
        {icon ?? (
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
            <path d="M4 6h16M4 12h16M4 18h10" />
          </svg>
        )}
      </div>
      <strong>{title}</strong>
      {description ? <p>{description}</p> : null}
      {action ? (
        <div className="empty-actions">
          <Button size="sm" onClick={action.onClick}>
            {action.label}
          </Button>
        </div>
      ) : null}
    </div>
  );
}

export interface LoadingStateProps {
  label?: string;
  /** 骨架行数；0 时只显示文案。 */
  rows?: number;
}

/** 加载态：带骨架行，避免各页面自造 spinner。 */
export function LoadingState({ label = "加载中", rows = 0 }: LoadingStateProps) {
  if (rows <= 0) {
    return (
      <div className="ui-loading" role="status" aria-live="polite">
        <span className="ui-hint">{label}</span>
      </div>
    );
  }
  return (
    <div className="ui-loading" role="status" aria-live="polite" aria-label={label}>
      {Array.from({ length: rows }, (_, index) => (
        <span key={index} className={cn("ui-loading-row", index % 3 === 2 ? "short" : null)} />
      ))}
    </div>
  );
}

export interface ErrorStateProps {
  title?: string;
  message: string;
  retry?: () => void;
  retryLabel?: string;
}

/** 错误态：统一文案结构，可选重试动作。 */
export function ErrorState({ title = "出错了", message, retry, retryLabel = "重试" }: ErrorStateProps) {
  return (
    <div className="empty" role="alert">
      <div className="empty-mark">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
          <path d="M12 8v5M12 17h.01" />
          <path d="M10.3 4.3 2.6 18a2 2 0 0 0 1.7 3h15.4a2 2 0 0 0 1.7-3L13.7 4.3a2 2 0 0 0-3.4 0Z" />
        </svg>
      </div>
      <strong>{title}</strong>
      <p>{message}</p>
      {retry ? (
        <div className="empty-actions">
          <Button size="sm" onClick={retry}>
            {retryLabel}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
