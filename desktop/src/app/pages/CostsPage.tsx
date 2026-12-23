import { useCallback, useEffect, useRef, useState } from "react";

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
import { AdminWorkspaceNav } from "../AdminWorkspaceNav";
import { Button, DataTable, EmptyState, ErrorState, LoadingState, PageHead, Panel, Select, Tabs } from "../ui";

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function StatusChip({ status }: { status: string }) {
  const { label, tone } = statusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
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
  const [selectedBudgetId, setSelectedBudgetId] = useState<string | null>(null);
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
        <PageHead
          title="Token 与成本"
          description="按模型、项目与运行查看 Token 成本，维护预算与价格。"
        />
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
  const selectedBudget = budgets.find((budget) => budget.id === selectedBudgetId) ?? budgets[0] ?? null;
  const integrityBody = integrity && integrity.usage_calls > 0
    ? (
      <div className="panel-body">
        <p className="ep-muted">{`近 ${integrity.days} 天调用 ${integrity.usage_calls.toLocaleString()} 次：已定价 ${integrity.usage_priced.toLocaleString()}，未定价 ${integrity.usage_unpriced.toLocaleString()}，计价失败 ${integrity.pricing_errors.toLocaleString()}，成功但未上报用量 ${integrity.usage_unmetered.toLocaleString()}。`}</p>
        <p className="ep-muted">{`金额合计 $${integrity.amount_total.toFixed(4)}，其中估算 $${integrity.amount_estimated.toFixed(4)}、实计 $${integrity.amount_actual.toFixed(4)}。成本预算只统计已定价条目：未定价期间预算会被低估。`}</p>
        {integrity.missing_prices.length > 0 && (
          <DataTable<CostIntegrity["missing_prices"][number]>
            columns={[
              { key: "provider", header: "提供方", render: (row) => row.provider || "未标注" },
              { key: "model", header: "模型", render: (row) => row.model || "未标注" },
              { key: "calls", header: "未定价调用", render: (row) => row.calls },
            ]}
            rows={integrity.missing_prices}
            rowKey={(row, index) => `${row.provider}-${row.model}-${index}`}
          />
        )}
      </div>
    )
    : (
      <div className="panel-body">
        <EmptyState
          title="近 7 天没有模型调用"
          description={`近 ${integrity?.days ?? 7} 天没有模型调用，暂无完整性数据。运行一次问答后再查看。`}
        />
      </div>
    );

  return (
    <section className="view active" data-panel="costs">
      <PageHead
        title="Token 与成本"
        description="按模型、项目与运行查看用量成本，核对预算与价格版本。"
        actions={<>
          <Button onClick={() => void load()}>刷新</Button>
        </>}
      />

      <AdminWorkspaceNav active="cost" />

      {error && <ErrorState title="成本数据加载失败" message={error} retry={() => void load()} />}

      <Tabs
        items={GROUPS}
        active={groupBy}
        onSelect={(id) => setGroupBy(id as typeof groupBy)}
        ariaLabel="成本分组"
      />

      {loading ? (
        <section className="panel"><div className="panel-body"><LoadingState rows={4} label="正在加载成本数据" /></div></section>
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

          <Panel title="账本完整性" actions={<StatusChip status={integrity?.state ?? "empty"} />}>
            {integrityBody}
          </Panel>

          <Panel title="成本汇总">
            {summary.length ? (
              <DataTable<CostSummary>
                columns={[
                  { key: "key", header: "分组", render: (item) => <code>{summaryKey(item.key)}</code> },
                  { key: "amount", header: "金额", render: (item) => `$${Number(item.amount).toFixed(4)}` },
                  { key: "entries", header: "条目", render: (item) => item.entries },
                ]}
                rows={summary}
                rowKey={(item, index) => `${item.key}-${index}`}
              />
            ) : (
              <div className="panel-body">
                <EmptyState title="暂无汇总数据" description="产生模型调用后，按当前分组查看成本汇总" />
              </div>
            )}
          </Panel>

          <Panel title="成本明细">
            {entries.length ? (
              <DataTable<CostEntry>
                columns={[
                  {
                    key: "execution_id",
                    header: "运行",
                    render: (entry) =>
                      entry.execution_id ? <code>{entry.execution_id.slice(0, 12)}</code> : "未归属运行",
                  },
                  { key: "cost_type", header: "类型", render: (entry) => entry.cost_type },
                  { key: "quantity", header: "数量", render: (entry) => entry.quantity },
                  { key: "unit_price", header: "单价", render: (entry) => `$${Number(entry.unit_price).toFixed(6)}` },
                  { key: "amount", header: "金额", render: (entry) => `$${Number(entry.amount).toFixed(4)}` },
                  { key: "currency", header: "币种", render: (entry) => entry.currency },
                  { key: "created_at", header: "时间", render: (entry) => fmtTime(entry.created_at) },
                ]}
                rows={entries}
                rowKey={(entry) => entry.id}
              />
            ) : (
              <div className="panel-body">
                <EmptyState title="暂无成本条目" description="模型调用产生用量后，成本明细会记录在这里" />
              </div>
            )}
          </Panel>

          <div className="ep-grid-2">
            <Panel title="预算">
              {budgets.length ? (
                <DataTable<Budget>
                  columns={[
                    {
                      key: "budget_type",
                      header: "类型",
                      render: (budget) => (budget.budget_type === "tokens" ? "Token" : "金额"),
                    },
                    { key: "project_id", header: "范围", render: (budget) => budget.project_id || "租户" },
                    {
                      key: "limit_amount",
                      header: "限额",
                      render: (budget) =>
                        budget.budget_type === "tokens"
                          ? Math.round(Number(budget.limit_amount || 0)).toLocaleString()
                          : `$${Number(budget.limit_amount || 0).toFixed(2)}`,
                    },
                    {
                      key: "spent",
                      header: "本周期已用",
                      render: (budget) =>
                        budget.budget_type === "tokens"
                          ? `${Math.round(Number(budget.spent || 0)).toLocaleString()} tok`
                          : `$${Number(budget.spent || 0).toFixed(4)}`,
                    },
                    { key: "period", header: "周期", render: (budget) => budget.period },
                    {
                      key: "warning_threshold",
                      header: "预警",
                      render: (budget) => `${Math.round(Number(budget.warning_threshold) * 100)}%`,
                    },
                    {
                      key: "policy",
                      header: "超额策略",
                      render: (budget) => (
                        <Select
                          inline
                          aria-label={`预算 ${budget.id} 的超额策略`}
                          value={budget.policy}
                          disabled={Boolean(busy)}
                          onChange={(event) => void updatePolicy(budget.id, event.target.value)}
                        >
                          {["warn", "pause", "approval"].map((policy) => (
                            <option key={policy} value={policy}>{BUDGET_POLICY_LABEL[policy]}</option>
                          ))}
                        </Select>
                      ),
                    },
                    { key: "state", header: "本周期", render: (budget) => <StatusChip status={budget.state} /> },
                    { key: "status", header: "状态", render: (budget) => <StatusChip status={budget.status} /> },
                  ]}
                  rows={budgets}
                  rowKey={(budget) => budget.id}
                  onRowClick={(budget) => setSelectedBudgetId(budget.id)}
                  rowClassName={(budget) => budget.id === selectedBudget?.id ? "aw-row-selected" : undefined}
                />
              ) : (
                <div className="panel-body">
                  <EmptyState title="暂无预算" description="在 Web 端或 API 创建租户/项目预算后，这里会显示限额与超额策略" />
                </div>
              )}
            </Panel>

            <Panel title="模型价格">
              {prices.length ? (
                <DataTable<ModelPrice>
                  columns={[
                    { key: "provider", header: "提供方", render: (price) => price.provider },
                    { key: "model", header: "模型", render: (price) => price.model },
                    { key: "price_version", header: "版本", render: (price) => `v${price.price_version}` },
                    {
                      key: "input_price_per_million",
                      header: "输入/百万",
                      render: (price) => `$${Number(price.input_price_per_million).toFixed(4)}`,
                    },
                    {
                      key: "output_price_per_million",
                      header: "输出/百万",
                      render: (price) => `$${Number(price.output_price_per_million).toFixed(4)}`,
                    },
                    { key: "currency", header: "币种", render: (price) => price.currency },
                  ]}
                  rows={prices}
                  rowKey={(price) => price.id}
                />
              ) : (
                <div className="panel-body">
                  <EmptyState title="暂无价格" description="模型价格表为空；配置价格版本后才能计算实际成本" />
                </div>
              )}
            </Panel>
          </div>

          <Panel
            title="预算详情"
            actions={selectedBudget ? <StatusChip status={selectedBudget.state} /> : null}
          >
            {selectedBudget ? (
              <div className="panel-body aw-budget-detail">
                <div className="aw-budget-head">
                  <div>
                    <strong>
                      {selectedBudget.project_id
                        ? projectNames.get(selectedBudget.project_id) ?? selectedBudget.project_id
                        : "租户预算"}
                    </strong>
                    <div className="aw-cap-detail">
                      <code>{selectedBudget.id}</code> · {selectedBudget.period} · 预警 {Math.round(Number(selectedBudget.warning_threshold) * 100)}%
                    </div>
                  </div>
                  <span className="mono aw-budget-ratio">{Math.round(Number(selectedBudget.ratio) * 100)}%</span>
                </div>
                <div className={`aw-meter ${selectedBudget.state === "exceeded" ? "bad" : selectedBudget.state === "warning" ? "warn" : "ok"}`}>
                  <i style={{ width: `${Math.min(100, Number(selectedBudget.ratio) * 100)}%` }} />
                </div>
                <div className="aw-grid-2">
                  <dl className="aw-kv">
                    <dt>类型</dt>
                    <dd>{selectedBudget.budget_type === "tokens" ? "Token" : "金额"}</dd>
                    <dt>本周期已用</dt>
                    <dd>
                      {selectedBudget.budget_type === "tokens"
                        ? `${Math.round(Number(selectedBudget.spent || 0)).toLocaleString()} tok`
                        : `$${Number(selectedBudget.spent || 0).toFixed(4)}`}
                    </dd>
                    <dt>限额</dt>
                    <dd>
                      {selectedBudget.budget_type === "tokens"
                        ? Math.round(Number(selectedBudget.limit_amount || 0)).toLocaleString()
                        : `$${Number(selectedBudget.limit_amount || 0).toFixed(2)}`}
                    </dd>
                    <dt>超额策略</dt>
                    <dd>
                      <Select
                        inline
                        aria-label="预算详情的超额策略"
                        value={selectedBudget.policy}
                        disabled={Boolean(busy)}
                        onChange={(event) => void updatePolicy(selectedBudget.id, event.target.value)}
                      >
                        {["warn", "pause", "approval"].map((policy) => (
                          <option key={policy} value={policy}>{BUDGET_POLICY_LABEL[policy]}</option>
                        ))}
                      </Select>
                    </dd>
                  </dl>
                  <div className="aw-inline-note">
                    预算金额由服务端按当前周期从账本计算，本页不重算。未定价调用不会被计入预算，
                    因此未定价期间预算会被低估。模型价格只能新增版本，不能修改旧版本。
                  </div>
                </div>
              </div>
            ) : (
              <div className="panel-body">
                <EmptyState title="暂无预算" description="创建租户或项目预算后，可在这里查看使用率与超额策略。" />
              </div>
            )}
          </Panel>
        </>
      )}
    </section>
  );
}
