import type { ReactNode } from "react";

import { Button } from "./Button";
import { cn } from "./primitives";

export interface EmptyStateProps {
  title: string;
  description?: string;
  /** 任意动作节点（按钮组等），沿用各页面既有写法。 */
  action?: ReactNode;
}

/** 空状态：COMPONENT_RULES 规定不使用大图标，只保留标题、说明与下一步动作。 */
export function EmptyState({ title, description, action }: EmptyStateProps) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {description ? <p>{description}</p> : null}
      {action ? <div className="empty-actions">{action}</div> : null}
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
