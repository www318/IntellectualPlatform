/**
 * 右侧 Agent 详情面板。
 *
 * 画布只回答「谁在做什么」，这里回答「为什么、用了什么、结果是什么」。
 * 五个页签分责明确：Overview 看身份与血缘，Events 看过程，Tools 看权限，
 * Context 看输入，Metrics 看开销。不要把所有细节都塞进画布节点。
 */

import { useState } from "react";

import { fmtTime, statusMeta } from "../../../ui";
import type { AgentNode, TimelineEntry } from "./types";
import { isFailed } from "./layout";

const TABS = ["概览", "事件", "沙箱", "结果"] as const;
type Tab = (typeof TABS)[number];

interface Props {
  node: AgentNode | null;
  entries: TimelineEntry[];
  onOpenRun: (runId: string) => void;
}

export function AgentInspector({ node, entries, onOpenRun }: Props) {
  const [tab, setTab] = useState<Tab>("概览");

  if (!node) {
    return (
      <aside className="acc-inspector">
        <div className="ws-placeholder">
          <strong>未选中 Agent</strong>
          <p>在画布上点击一个节点，这里会显示它的任务、状态与执行记录。</p>
        </div>
      </aside>
    );
  }

  const meta = statusMeta(node.status);
  const nodeEntries = entries.filter(
    (entry) => entry.run_id === node.run_id || entry.child_run_id === node.run_id,
  );

  return (
    <aside className="acc-inspector">
      <header className="acc-inspector-head">
        <div>
          <h2>{node.agent_name || "未命名 Agent"}</h2>
          <p className="acc-inspector-sub">
            运行 {node.run_id.slice(0, 8)} · 层级 {node.delegation_depth}
          </p>
        </div>
        <span className={`chip ${meta.tone}`}>{meta.label}</span>
      </header>

      <nav className="acc-tabs" role="tablist">
        {TABS.map((item) => (
          <button
            key={item}
            type="button"
            role="tab"
            aria-selected={tab === item}
            className={tab === item ? "acc-tab active" : "acc-tab"}
            onClick={() => setTab(item)}
          >
            {item}
          </button>
        ))}
      </nav>

      <div className="acc-inspector-body">
        {tab === "概览" ? (
          <dl className="acc-kv">
            <dt>任务</dt>
            <dd>{node.question || "—"}</dd>
            <dt>Agent ID</dt>
            <dd><code>{node.agent_id ?? "—"}</code></dd>
            <dt>父运行</dt>
            <dd>
              {node.parent_run_id ? (
                <button type="button" className="linklike" onClick={() => onOpenRun(node.parent_run_id!)}>
                  {node.parent_run_id.slice(0, 8)}
                </button>
              ) : (
                "根运行"
              )}
            </dd>
            <dt>委派步骤</dt>
            <dd>{node.delegation_step_id ?? "—"}</dd>
            <dt>子序列</dt>
            <dd>{node.child_sequence}</dd>
            <dt>开始</dt>
            <dd>{fmtTime(node.created_at)}</dd>
            <dt>更新</dt>
            <dd>{fmtTime(node.updated_at)}</dd>
            {node.error ? (
              <>
                <dt>错误</dt>
                <dd className="danger">{node.error}</dd>
              </>
            ) : null}
          </dl>
        ) : null}

        {tab === "事件" ? (
          nodeEntries.length ? (
            <ol className="acc-event-list">
              {nodeEntries.map((entry) => (
                <li key={`${entry.run_id}-${entry.sequence}`}>
                  <span className="acc-event-type">{entry.type}</span>
                  <span className="acc-event-detail">{entry.detail || entry.tool || ""}</span>
                  {entry.duration_ms ? <span className="acc-event-ms">{entry.duration_ms}ms</span> : null}
                </li>
              ))}
            </ol>
          ) : (
            <p className="acc-empty">这个 Agent 还没有事件。</p>
          )
        ) : null}

        {tab === "沙箱" ? (
          <dl className="acc-kv">
            <dt>沙箱档位</dt>
            <dd>{node.sandbox_profile || "—"}</dd>
            <dt>风险天花板</dt>
            <dd>{node.sandbox_profile === "restricted" ? "MEDIUM" : "CRITICAL"}</dd>
            <dt>需审批工具</dt>
            <dd>{node.sandbox_profile === "restricted" ? "不可见" : "按策略"}</dd>
            <dt>可再委派</dt>
            <dd>{node.sandbox_profile === "restricted" ? "否（工具不可见）" : "是"}</dd>
            <dt>说明</dt>
            <dd>
              子运行的权限是父权限、Agent 自身授权与本次任务授权的交集，
              不会因为被委派就继承父 Agent 的高风险工具。
            </dd>
          </dl>
        ) : null}

        {tab === "结果" ? (
          node.answer ? (
            <pre className="acc-answer">{node.answer}</pre>
          ) : (
            <p className="acc-empty">{isFailed(node.status) ? "该 Agent 未产出结果。" : "尚未产出结果。"}</p>
          )
        ) : null}
      </div>

      <footer className="acc-inspector-foot">
        <button type="button" className="btn sm" onClick={() => onOpenRun(node.run_id)}>
          打开完整运行
        </button>
      </footer>
    </aside>
  );
}
