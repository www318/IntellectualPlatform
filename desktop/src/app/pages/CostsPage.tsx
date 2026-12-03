import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import type {
  Budget,
  CostEntry,
  CostIntegrity,
  CostSummary,
  ModelPrice,
  Project,
} from "../../types";
import { fmtTime, statusMeta, toast } from "../../ui";
import { client } from "../api";
import { useAuth } from "../auth";

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function StatusChip({ status }: { status: string }) {
  const { label, tone } = statusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
}

function Panel({ title, more, children }: { title: string; more?: ReactNode; children: ReactNode }) {
  return (
    <section className="panel ep-panel">
      <div className="panel-head">
        <h2>{title}</h2>
        {more ? <span className="more">{more}</span> : null}
      </div>
      {children}
    </section>
  );
}

const BUDGET_POLICY_LABEL: Record<string, string> = {
  warn: "仅告警",
  pause: "暂停调用",
  approval: "需审批",
};

const GROUPS: { id: "model" | "project" | "execution"; label: string }[] = [
  { id: "model", label: "按模型" },
  { id: "project", label: "按项目" },
  { id: "execution", label: "按运行" },
];

const UNDEFINED_PROJECT = "00000000-0000-0000-0000-000000000000";

export function CostsPage() {
  const { user } = useAuth();
  const canManage = (user?.roles ?? []).includes("admin");
  const [summary, setSummary] = useState<CostSummary[]>([]);
  const [entries, setEntries] = useState<CostEntry[]>([]);
  const [budgets, setBudgets] = useState<Budget[]>([]);
  const [prices, setPrices] = useState<ModelPrice[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [integrity, setIntegrity] = useState<CostIntegrity | null>(null);
  const [groupBy, setGroupBy] = useState<"model" | "project" | "execution">("model");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const loadRequestId = useRef(0);

  const load = useCallback(async () => {
    const request = ++loadRequestId.current;
    setLoading(true);
    setError(null);
    try {
      const [summaryList, entryList, budgetList, priceList, projectList, integrityReport] = await Promise.all([
        client.request<CostSummary[]>(`/costs/summary?group_by=${groupBy}`),
        client.request<CostEntry[]>("/costs?limit=200"),
        client.request<Budget[]>("/budgets"),
        client.request<ModelPrice[]>("/model-prices"),
        client.request<Project[]>("/projects?limit=50"),
        client.request<CostIntegrity>("/costs/integrity?days=7"),
      ]);
      if (request !== loadRequestId.current) return;
      setSummary(summaryList);
      setEntries(entryList);
      setBudgets(budgetList);
      setPrices(priceList);
      setProjects(projectList);
      setIntegrity(integrityReport);
    } catch (cause) {
      if (request === loadRequestId.current) setError(messageOf(cause));
    } finally {
      if (request === loadRequestId.current) setLoading(false);
    }
  }, [groupBy]);

  useEffect(() => {
    if (!canManage) return;
    void load();
    return () => {
      loadRequestId.current += 1;
    };
  }, [canManage, load]);

  async function updatePolicy(budgetId: string, policy: string) {
    if (busy) return;
    setBusy(budgetId);
    setError(null);
    try {
      await client.request<Budget>(`/budgets/${encodeURIComponent(budgetId)}`, {
        method: "PATCH",
        body: { policy },
      });
      await load();
    } catch (cause) {
      const text = messageOf(cause);
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  if (!canManage) {
    return (
      <section className="view active" data-panel="costs">
        <header className="page-head">
          <div>
            <h1>Token 与成本</h1>
            <p>按模型、项目与运行查看 Token 成本，维护预算与价格。</p>
          </div>
        </header>
        <section className="panel">
          <div className="panel-body">
            <strong>仅管理员可访问</strong>
            <p className="ep-muted">当前账户没有管理员角色。该页面包含租户级配置或全租户数据，请让管理员在 Web 或桌面端操作。</p>
          </div>
        </section>
      </section>
    );
  }

  const total = summary.reduce((sum, item) => sum + Number(item.amount || 0), 0);
  const projectNames = new Map(projects.map((project) => [project.id, project.name]));
  const summaryKey = (key: string): string => {
    if (groupBy !== "project") return key || "未归属";
    if (!key) return "未归属";
    if (key === UNDEFINED_PROJECT) return "未归属项目";
    return projectNames.get(key) ?? "未归属项目";
  };
  const exceeded = budgets.filter((budget) => budget.state === "exceeded").length;
  const integrityBody = integrity && integrity.usage_calls > 0
    ? (
      <div className="panel-body">
        <p className="ep-muted">{`近 ${integrity.days} 天调用 ${integrity.usage_calls.toLocaleString()} 次：已定价 ${integrity.usage_priced.toLocaleString()}，未定价 ${integrity.usage_unpriced.toLocaleString()}，计价失败 ${integrity.pricing_errors.toLocaleString()}，成功但未上报用量 ${integrity.usage_unmetered.toLocaleString()}。`}</p>
        <p className="ep-muted">{`金额合计 $${integrity.amount_total.toFixed(4)}，其中估算 $${integrity.amount_estimated.toFixed(4)}、实计 $${integrity.amount_actual.toFixed(4)}。成本预算只统计已定价条目：未定价期间预算会被低估。`}</p>
        {integrity.missing_prices.length > 0 && (
          <div className="ep-table-wrap">
            <table className="ep-table">
              <thead><tr><th>提供方</th><th>模型</th><th>未定价调用</th></tr></thead>
              <tbody>
                {integrity.missing_prices.map((row, index) => (
                  <tr key={`${row.provider}-${row.model}-${index}`}>
                    <td>{row.provider || "未标注"}</td>
                    <td>{row.model || "未标注"}</td>
                    <td>{row.calls}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    )
    : <p className="ep-muted">{`近 ${integrity?.days ?? 7} 天没有模型调用，暂无完整性数据。`}</p>;

  return (
    <section className="view active" data-panel="costs">
      <header className="page-head">
        <div>
          <h1>Token 与成本</h1>
          <p>按模型、项目与运行查看用量成本，核对预算与价格版本。</p>
        </div>
        <div className="actions">
          <button className="btn" type="button" onClick={() => void load()}>刷新</button>
        </div>
      </header>

      {error && <div className="ep-error" role="alert">{error}</div>}

      <div className="tabs ep-tabs">
        {GROUPS.map((group) => (
          <button
            key={group.id}
            className={`tab${group.id === groupBy ? " active" : ""}`}
            type="button"
            onClick={() => setGroupBy(group.id)}
          >
            {group.label}
          </button>
        ))}
      </div>

      {loading ? (
        <section className="panel"><div className="panel-body ep-loading">加载中…</div></section>
      ) : (
        <>
          <div className="ep-kpi-grid">
            <div className="ep-kpi">
              <span>当前分组总成本</span>
              <strong>${total.toFixed(4)}</strong>
              <small>{summary.length} 个分组</small>
            </div>
            <div className="ep-kpi">
              <span>成本条目</span>
              <strong>{entries.length}</strong>
              <small>最近 200 条</small>
            </div>
            <div className="ep-kpi">
              <span>预算</span>
              <strong>{budgets.length}</strong>
              <small>{exceeded > 0 ? `${exceeded} 个已超额` : "含租户与项目预算"}</small>
            </div>
            <div className="ep-kpi">
              <span>价格版本</span>
              <strong>{prices.length}</strong>
              <small>模型价格表</small>
            </div>
          </div>

          <Panel title="账本完整性" more={<StatusChip status={integrity?.state ?? "empty"} />}>
            {integrityBody}
          </Panel>

          <Panel title="成本汇总">
            {summary.length ? (
              <div className="ep-table-wrap">
                <table className="ep-table">
                  <thead><tr><th>分组</th><th>金额</th><th>条目</th></tr></thead>
                  <tbody>
                    {summary.map((item, index) => (
                      <tr key={`${item.key}-${index}`}>
                        <td><code>{summaryKey(item.key)}</code></td>
                        <td>${Number(item.amount).toFixed(4)}</td>
                        <td>{item.entries}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="ep-muted">暂无汇总数据</p>
            )}
          </Panel>

          <Panel title="成本明细">
            {entries.length ? (
              <div className="ep-table-wrap">
                <table className="ep-table">
                  <thead>
                    <tr>
                      <th>运行</th>
                      <th>类型</th>
                      <th>数量</th>
                      <th>单价</th>
                      <th>金额</th>
                      <th>币种</th>
                      <th>时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    {entries.map((entry) => (
                      <tr key={entry.id}>
                        <td><code>{entry.execution_id.slice(0, 12)}</code></td>
                        <td>{entry.cost_type}</td>
                        <td>{entry.quantity}</td>
                        <td>${Number(entry.unit_price).toFixed(6)}</td>
                        <td>${Number(entry.amount).toFixed(4)}</td>
                        <td>{entry.currency}</td>
                        <td>{fmtTime(entry.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="ep-muted">暂无成本条目</p>
            )}
          </Panel>

          <div className="ep-grid-2">
            <Panel title="预算">
              {budgets.length ? (
                <div className="ep-table-wrap">
                  <table className="ep-table">
                    <thead>
                      <tr>
                        <th>类型</th>
                        <th>范围</th>
                        <th>限额</th>
                        <th>本周期已用</th>
                        <th>周期</th>
                        <th>预警</th>
                        <th>超额策略</th>
                        <th>本周期</th>
                        <th>状态</th>
                      </tr>
                    </thead>
                    <tbody>
                      {budgets.map((budget) => {
                        const tokens = budget.budget_type === "tokens";
                        const limit = tokens
                          ? Math.round(Number(budget.limit_amount || 0)).toLocaleString()
                          : `$${Number(budget.limit_amount || 0).toFixed(2)}`;
                        const used = tokens
                          ? `${Math.round(Number(budget.spent || 0)).toLocaleString()} tok`
                          : `$${Number(budget.spent || 0).toFixed(4)}`;
                        return (
                          <tr key={budget.id}>
                            <td>{tokens ? "Token" : "金额"}</td>
                            <td>{budget.project_id || "租户"}</td>
                            <td>{limit}</td>
                            <td>{used}</td>
                            <td>{budget.period}</td>
                            <td>{Math.round(Number(budget.warning_threshold) * 100)}%</td>
                            <td>
                              <select
                                className="ep-inline-select"
                                value={budget.policy}
                                disabled={Boolean(busy)}
                                onChange={(event) => void updatePolicy(budget.id, event.target.value)}
                              >
                                {["warn", "pause", "approval"].map((policy) => (
                                  <option key={policy} value={policy}>{BUDGET_POLICY_LABEL[policy]}</option>
                                ))}
                              </select>
                            </td>
                            <td><StatusChip status={budget.state} /></td>
                            <td><StatusChip status={budget.status} /></td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="ep-muted">暂无预算</p>
              )}
            </Panel>

            <Panel title="模型价格">
              {prices.length ? (
                <div className="ep-table-wrap">
                  <table className="ep-table">
                    <thead>
                      <tr>
                        <th>提供方</th>
                        <th>模型</th>
                        <th>版本</th>
                        <th>输入/百万</th>
                        <th>输出/百万</th>
                        <th>币种</th>
                      </tr>
                    </thead>
                    <tbody>
                      {prices.map((price) => (
                        <tr key={price.id}>
                          <td>{price.provider}</td>
                          <td>{price.model}</td>
                          <td>v{price.price_version}</td>
                          <td>${Number(price.input_price_per_million).toFixed(4)}</td>
                          <td>${Number(price.output_price_per_million).toFixed(4)}</td>
                          <td>{price.currency}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="ep-muted">暂无价格</p>
              )}
            </Panel>
          </div>
        </>
      )}
    </section>
  );
}
