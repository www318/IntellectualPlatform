import type { ViewName } from "../router";
import { statusMeta } from "../ui";
import { useNavigate } from "./router";

/** 会话级工作台视图：所有页面共享同一套入口与当前会话上下文。 */
export type ChangeReviewSessionTab =
  | "session"
  | "decisions"
  | "conflicts"
  | "human-review"
  | "trace"
  | "report";

const SESSION_TABS: ReadonlyArray<{
  key: ChangeReviewSessionTab;
  label: string;
  view: ViewName;
}> = [
  { key: "session", label: "会话", view: "change-review-session" },
  { key: "decisions", label: "决策", view: "change-review-decisions" },
  { key: "conflicts", label: "冲突", view: "change-review-conflicts" },
  { key: "human-review", label: "人工审核", view: "change-review-human-review" },
  { key: "trace", label: "执行轨迹", view: "change-review-trace" },
  { key: "report", label: "审查报告", view: "change-review-report" },
];

const INDEX_TABS: ReadonlyArray<{
  key: "list" | "new" | "dashboard";
  label: string;
  view: ViewName;
}> = [
  { key: "list", label: "全部会话", view: "change-reviews" },
  { key: "dashboard", label: "概览", view: "change-review-dashboard" },
  { key: "new", label: "新建审查", view: "change-review-new" },
];

export interface ChangeReviewWorkbenchNavProps {
  sessionId: string | null;
  active: ChangeReviewSessionTab;
  /** 已知时展示会话状态；未知则不展示，避免伪造。 */
  status?: string;
}

/**
 * 变更审查工作台导航。
 *
 * 所有会话级页面都从这里进入彼此，保留既有深链（页面参数语义不变），
 * 只把散落在各页 PageHead 里的临时按钮收敛为一处。当前页标记为
 * active，点击当前页不产生导航，避免无意义的 hash 变化。
 */
export function ChangeReviewWorkbenchNav({
  sessionId,
  active,
  status,
}: ChangeReviewWorkbenchNavProps) {
  const navigate = useNavigate();
  if (!sessionId) return null;
  const meta = status ? statusMeta(status) : null;

  return (
    <nav className="cr-workbench-nav" aria-label="变更审查工作台">
      <div className="cr-workbench-context">
        <span className="cr-workbench-kicker">变更审查工作台</span>
        <code title={sessionId}>{sessionId}</code>
        {meta ? (
          <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>
        ) : null}
      </div>
      <div className="cr-workbench-tabs" role="tablist" aria-label="工作台视图">
        {SESSION_TABS.map((tab) => {
          const current = tab.key === active;
          return (
            <button
              key={tab.key}
              className={`cr-workbench-tab${current ? " active" : ""}`}
              type="button"
              role="tab"
              aria-selected={current}
              onClick={() => {
                if (!current) navigate(tab.view, sessionId);
              }}
            >
              {tab.label}
            </button>
          );
        })}
      </div>
    </nav>
  );
}

export interface ChangeReviewIndexNavProps {
  active: "list" | "new" | "dashboard";
}

/** 工作台入口层导航：会话列表 / 概览 / 新建审查。 */
export function ChangeReviewIndexNav({ active }: ChangeReviewIndexNavProps) {
  const navigate = useNavigate();

  return (
    <nav className="cr-workbench-nav" aria-label="变更审查入口">
      <div className="cr-workbench-context">
        <span className="cr-workbench-kicker">变更审查</span>
      </div>
      <div className="cr-workbench-tabs" role="tablist" aria-label="变更审查入口">
        {INDEX_TABS.map((tab) => {
          const current = tab.key === active;
          return (
            <button
              key={tab.key}
              className={`cr-workbench-tab${current ? " active" : ""}`}
              type="button"
              role="tab"
              aria-selected={current}
              onClick={() => {
                if (!current) navigate(tab.view);
              }}
            >
              {tab.label}
            </button>
          );
        })}
      </div>
    </nav>
  );
}
