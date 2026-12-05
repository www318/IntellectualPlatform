/**
 * content-v4 内容区原语。
 *
 * 设计稿在 `docs/ui/content-v4/`：18 张 SVG 描述了「保留现有侧边栏、只重排
 * 右侧内容区」之后的页面结构。这里把稿子里反复出现的零件抽成组件，
 * 页面只负责组织信息，不再各写一套样式。
 *
 * 规则（来自设计稿 generate.py）：
 *   - 蓝色提示条 InsightBanner：先给结论和入口，再给细节。
 *   - ContentPanel：白色卡片，标题 + 一行副标题 + 分隔线。
 *   - DataRow：一条记录 = 名称 + 说明 + 状态徽标 + 一个动作链接。
 *   - 状态色：绿=完成/可用，橙=进行中/待处理，红=异常。
 */
import type { ReactNode } from "react";

import { Icon } from "./Icon";
import { Button } from "./ui";

/** 状态色：ok 完成/可用，warn 进行中/待处理，bad 异常/拒绝，info 进行中提示。 */
export type Tone = "ok" | "warn" | "bad" | "info" | "neutral";

/** 状态徽标。 */
export function StatePill({ label, tone = "neutral" }: { label: string; tone?: Tone }) {
  return <span className={`cx-pill cx-pill-${tone}`}>{label}</span>;
}

/** 蓝色提示条：给一句结论 + 一个入口。 */
export function InsightBanner({
  heading,
  body,
  action,
  onAction,
}: {
  heading: string;
  body: ReactNode;
  action?: string;
  onAction?: () => void;
}) {
  return (
    <div className="cx-insight">
      <span className="cx-insight-mark" aria-hidden="true">
        <Icon name="spark" size={15} />
      </span>
      <div className="cx-insight-text">
        <strong>{heading}</strong>
        <p>{body}</p>
      </div>
      {action ? (
        <button type="button" className="cx-link" onClick={onAction}>
          {action} →
        </button>
      ) : null}
    </div>
  );
}

/**
 * 页面标题区：标题 + 副标题 + 右侧主动作。
 *
 * 与 `ui.tsx` 的 PageHeader 是同一个实现，避免两套页头各写一遍；
 * 这里只保留导出位置，方便旧页面按原路径引入。
 */
export { PageHeader } from "./ui";

/** 内容卡片：标题 + 副标题 + 分隔线 + 内容区。 */
export function ContentPanel({
  title,
  detail,
  actions,
  children,
  className = "",
  bodyClassName = "",
}: {
  title: ReactNode;
  detail?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
}) {
  return (
    <section className={`cx-panel ${className}`.trim()}>
      <div className="cx-panel-head">
        <div className="cx-panel-title">
          <h3>{title}</h3>
          {detail ? <p>{detail}</p> : null}
        </div>
        {actions ? <div className="cx-panel-actions">{actions}</div> : null}
      </div>
      <div className={`cx-panel-body ${bodyClassName}`.trim()}>{children}</div>
    </section>
  );
}

/** 一条记录行：名称 + 说明 +（可选）状态徽标 +（可选）动作链接。 */
export function DataRow({
  name,
  detail,
  state,
  tone,
  action,
  onAction,
  leading,
  children,
  onClick,
}: {
  name: ReactNode;
  detail?: ReactNode;
  state?: string;
  tone?: Tone;
  action?: string;
  onAction?: () => void;
  leading?: ReactNode;
  children?: ReactNode;
  onClick?: () => void;
}) {
  const Tag = onClick ? "button" : "div";
  return (
    <Tag
      className={`cx-row${onClick ? " cx-row-clickable" : ""}`}
      {...(onClick ? { type: "button" as const, onClick } : {})}
    >
      {leading ? <span className="cx-row-leading">{leading}</span> : null}
      <span className="cx-row-text">
        <strong>{name}</strong>
        {detail ? <small>{detail}</small> : null}
      </span>
      {children ? <span className="cx-row-extra">{children}</span> : null}
      {state ? <StatePill label={state} tone={tone} /> : null}
      {action ? (
        <button type="button" className="cx-link" onClick={onAction}>
          {action} →
        </button>
      ) : null}
    </Tag>
  );
}

/** 搜索框。 */
export function SearchField({
  value,
  onChange,
  placeholder,
  onSubmit,
  className = "",
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  onSubmit?: () => void;
  className?: string;
}) {
  return (
    <div className={`cx-search ${className}`.trim()}>
      <Icon name="search" size={15} />
      <input
        value={value}
        placeholder={placeholder}
        aria-label={placeholder}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && onSubmit) onSubmit();
        }}
      />
    </div>
  );
}

/** 轻量筛选标签组（设计稿里是纯文字标签，不是药丸）。 */
export function FilterTabs<T extends string>({
  tabs,
  active,
  onChange,
}: {
  tabs: { id: T; label: string }[];
  active: T;
  onChange: (id: T) => void;
}) {
  return (
    <div className="cx-tabs" role="tablist">
      {tabs.map((tab) => (
        <button
          key={tab.id}
          type="button"
          role="tab"
          aria-selected={active === tab.id}
          className={active === tab.id ? "active" : ""}
          onClick={() => onChange(tab.id)}
        >
          {tab.label}
        </button>
      ))}
    </div>
  );
}

/** 右侧事实清单：键值成对，行间有分隔线。 */
export function FactList({
  facts,
  className = "",
}: {
  facts: { label: string; value?: ReactNode }[];
  className?: string;
}) {
  return (
    <dl className={`cx-facts ${className}`.trim()}>
      {facts.map((fact) => (
        <div className="cx-fact" key={fact.label}>
          <dt>{fact.label}</dt>
          <dd>{fact.value ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

/** 流程步骤卡：左侧色条表示进度。 */
export function StepCard({
  index,
  title,
  detail,
  state,
  tone = "warn",
  onClick,
  selected,
}: {
  index?: string | number;
  title: ReactNode;
  detail?: ReactNode;
  state?: string;
  tone?: Tone;
  onClick?: () => void;
  selected?: boolean;
}) {
  const Tag = onClick ? "button" : "div";
  return (
    <Tag
      className={`cx-step cx-step-${tone}${onClick ? " cx-step-interactive" : ""}${selected ? " is-selected" : ""}`}
      {...(onClick ? { type: "button" as const, onClick } : {})}
    >
      <div className="cx-step-title">
        {index !== undefined ? <span className="cx-step-index">{index}</span> : null}
        <strong>{title}</strong>
      </div>
      {detail ? <p>{detail}</p> : null}
      {state ? <StatePill label={state} tone={tone} /> : null}
    </Tag>
  );
}

/** 右侧说明卡：几个要点 + 一个动作。 */
export function AsideCard({
  title,
  detail,
  facts,
  action,
  onAction,
  actionLabel,
  children,
}: {
  title: string;
  detail?: string;
  facts?: string[];
  action?: ReactNode;
  onAction?: () => void;
  actionLabel?: string;
  children?: ReactNode;
}) {
  return (
    <ContentPanel title={title} detail={detail}>
      {facts?.length ? (
        <ul className="cx-aside-facts">
          {facts.map((fact) => (
            <li key={fact}>{fact}</li>
          ))}
        </ul>
      ) : null}
      {children}
      {actionLabel ? (
        <Button variant="primary" type="button" onClick={onAction}>
          {actionLabel}
        </Button>
      ) : null}
      {action}
    </ContentPanel>
  );
}

/** 主按钮。 */
export function PrimaryButton({
  children,
  onClick,
  type = "button",
  disabled,
  className = "",
}: {
  children: ReactNode;
  onClick?: () => void;
  type?: "button" | "submit";
  disabled?: boolean;
  className?: string;
}) {
  return (
    <Button
      type={type}
      variant="primary"
      className={className}
      onClick={onClick}
      disabled={disabled}
    >
      {children}
    </Button>
  );
}

/** 空状态提示。 */
export function EmptyHint({ children }: { children: ReactNode }) {
  return <p className="cx-empty">{children}</p>;
}
