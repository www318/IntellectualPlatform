import type { ReactNode } from "react";

export type InsightTone = "info" | "warn" | "ok";

export interface InsightProps {
  text: string;
  tone?: InsightTone;
  /** 可选的提示图标内容；样式由 .admin-insight-glyph 控制。 */
  icon?: ReactNode;
}

const TONE_LABEL: Record<InsightTone, string> = {
  info: "智能提示",
  warn: "需要关注",
  ok: "运行良好",
};

/** 管理页智能提示：统一标签文案与容器结构，避免各页面复制一份。 */
export function Insight({ text, tone = "info", icon }: InsightProps) {
  return (
    <div className={`admin-insight${tone === "info" ? "" : ` is-${tone}`}`}>
      {icon ? <span className="admin-insight-glyph">{icon}</span> : null}
      <div className="admin-insight-copy">
        <strong>{TONE_LABEL[tone]}</strong>
        <span>{text}</span>
      </div>
    </div>
  );
}
