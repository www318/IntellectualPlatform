import type { ReactNode } from "react";

import { cn } from "./primitives";

export interface PageHeadProps {
  title: string;
  description?: string;
  actions?: ReactNode;
  /** 标题下方的状态胶囊、计数等附加信息。 */
  meta?: ReactNode;
}

/** 页面标题区：复用既有 .page-head 结构，替换各页面手写的 58 处标题块。 */
export function PageHead({ title, description, actions, meta }: PageHeadProps) {
  return (
    <div className={cn("page-head")}>
      <div className="ui-page-title">
        <h1>{title}</h1>
        {description ? <p>{description}</p> : null}
        {meta ? <div className="ui-page-meta">{meta}</div> : null}
      </div>
      {actions ? <div className="actions">{actions}</div> : null}
    </div>
  );
}

export interface ToolbarProps {
  left?: ReactNode;
  right?: ReactNode;
  children?: ReactNode;
}

/** 工具条：页面级筛选与批量操作容器。 */
export function Toolbar({ left, right, children }: ToolbarProps) {
  return (
    <div className="ui-toolbar">
      {left ? <div className="ui-toolbar-left">{left}</div> : null}
      {children}
      {right ? <div className="ui-toolbar-right">{right}</div> : null}
    </div>
  );
}
