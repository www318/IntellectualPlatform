import type { ReactNode } from "react";

import { cn } from "./primitives";

export interface PanelProps {
  title: ReactNode;
  /** 标题右侧的计数、状态或说明，沿用 .panel-head .more 位置。 */
  actions?: ReactNode;
  /** 附加类名，用于页面级布局。 */
  className?: string;
  id?: string;
  children: ReactNode;
}

/**
 * 统一面板：标题、右侧附加信息与内容。
 *
 * 只复用既有 .panel / .panel-head 结构，不新增视觉语言；各页面不再重复定义。
 */
export function Panel({ title, actions, className, id, children }: PanelProps) {
  return (
    <section className={cn("panel", className)} id={id}>
      <div className="panel-head">
        <h2>{title}</h2>
        {actions ? <span className="more">{actions}</span> : null}
      </div>
      {children}
    </section>
  );
}
