import type { ReactNode } from "react";

import { statusMeta } from "../ui";

export interface ContextStat {
  label: string;
  value: ReactNode;
  hint?: string;
  tone?: "ok" | "warn" | "bad" | "info";
}

export interface ChangeReviewContextBarProps {
  title: string;
  /** 对象 ID / Digest 等可追溯信息，用等宽字体展示。 */
  reference?: string;
  subtitle?: ReactNode;
  status?: string;
  stats?: ContextStat[];
  actions?: ReactNode;
  /** 面板收放等页面级控件。 */
  controls?: ReactNode;
}

/**
 * 变更审查上下文条（UX-27）。
 *
 * 取代原先的 PageHead + KPI 卡片堆叠：标题、真实 ID、状态、关键计数与
 * 页面动作在同一行，正文空间留给 Diff / 阶段内容。所有计数都来自服务端
 * 记录，没有数据时由调用方传 `—`，这里不生成默认值。
 */
export function ChangeReviewContextBar({
  title,
  reference,
  subtitle,
  status,
  stats = [],
  actions,
  controls,
}: ChangeReviewContextBarProps) {
  const meta = status ? statusMeta(status) : null;

  return (
    <header className="cr-ctx">
      <div className="cr-ctx-main">
        <div className="cr-ctx-title">
          <strong>{title}</strong>
          {meta ? (
            <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>
          ) : null}
          {reference ? (
            <code className="cr-ctx-ref" title={reference}>
              {reference}
            </code>
          ) : null}
        </div>
        {subtitle ? <div className="cr-ctx-sub">{subtitle}</div> : null}
      </div>
      {stats.length > 0 ? (
        <div className="cr-ctx-stats">
          {stats.map((stat) => (
            <div key={stat.label} className="cr-ctx-stat">
              <em>{stat.label}</em>
              <b className={stat.tone ? `is-${stat.tone}` : undefined}>{stat.value}</b>
              {stat.hint ? <small>{stat.hint}</small> : null}
            </div>
          ))}
        </div>
      ) : null}
      <div className="cr-ctx-right">
        {controls}
        {actions}
      </div>
    </header>
  );
}
