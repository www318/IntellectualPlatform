import { useCallback, useEffect, useMemo, useState } from "react";

import { api } from "../api";
import { formatDateTime, formatMoney, shortId } from "../lib/format";
import { budgetPolicy, budgetState, budgetStatus, costStatus } from "../lib/status";
import type {
  Budget,
  CostEntry,
  CostIntegrity,
  CostSummary,
  ModelPrice,
  ModelUsageReport,
  Project,
} from "../types";
import {
  BoundaryNote,
  CapabilityBadge,
  EmptyState,
  ErrorLine,
  PageHeader,
  Section,
  Skeleton,
  StatusChip,
} from "./ui";

const GROUPS = [
  { id: "model", label: "按模型" },
  { id: "project", label: "按项目" },
  { id: "execution", label: "按运行" },
] as const;

const USAGE_RANGES = [7, 14, 30, 90];

const PURPOSE_LABELS: Record<string, string> = {
  answer: "回答",
  planner: "规划",
  rerank: "重排",
  embedding: "嵌入",
  tool: "工具",
};

export function CostsObservatory() {
  const [groupBy, setGroupBy] = useState<"model" | "project" | "execution">("model");
  const [summary, setSummary] = useState<CostSummary[]>([]);
  const [entries, setEntries] = useState<CostEntry[]>([]);
  const [budgets, setBudgets] = useState<Budget[]>([]);
  const [prices, setPrices] = useState<ModelPrice[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [usage, setUsage] = useState<ModelUsageReport | null>(null);
  const [integrity, setIntegrity] = useState<CostIntegrity | null>(null);
  const [usageDays, setUsageDays] = useState(7);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadSummary = useCallback(async () => {
    try {
      setSummary(await api.costSummary(groupBy));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "成本汇总加载失败");
    }
  }, [groupBy]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [nextEntries, nextBudgets, nextPrices, nextProjects, nextUsage, nextIntegrity] =
        await Promise.all([
          api.costs({ limit: 200 }),
          api.budgets(),
          api.modelPrices(),
          api.projects(),
          api.modelUsage(usageDays),
          api.costIntegrity(usageDays),
        ]);
      setEntries(nextEntries);
      setBudgets(nextBudgets);
      setPrices(nextPrices);
      setProjects(nextProjects);
      setUsage(nextUsage);
      setIntegrity(nextIntegrity);
      setSummary(await api.costSummary(groupBy));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "成本数据加载失败");
    } finally {
      setLoading(false);
    }
  }, [groupBy, usageDays]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    void loadSummary();
  }, [loadSummary]);

  const projectNames = useMemo(() => new Map(projects.map((project) => [project.id, project.name])), [projects]);

  function summaryKey(key: string): string {
    if (groupBy === "project") {
      if (!key || key === "00000000-0000-0000-0000-000000000000") return "未归属项目";
      return projectNames.get(key) ?? shortId(key);
    }
    if (groupBy === "execution") return shortId(key);
    return key;
  }

  return (
    <>
      <PageHeader
        title="Token 与成本"
        subtitle="成本来自服务端 ledger：价格版本、用量与计算状态都可追溯。"
        badge={<CapabilityBadge state="partial" detail="只读展示；价格与预算编辑未提供界面" />}
      />

      <BoundaryNote title="当前可用范围">
        支持按模型、项目、运行查看成本汇总，以及模型用量、账本完整性、成本明细、预算与价格目录。金额不在前端换算，币种以条目为准。成本预算只统计已定价的用量：未定价调用会让金额偏低，缺口在「账本完整性」里列出。
      </BoundaryNote>

      {error ? <ErrorLine message={error} onRetry={() => void loadAll()} /> : null}

      {loading ? (
        <Section title="成本概览"><Skeleton lines={6} /></Section>
      ) : (
        <>
          <Section
            title="模型用量"
            detail="按用途与模型统计的调用量、成功率与延迟"
            actions={
              <div className="ipx-inline">
                {USAGE_RANGES.map((range) => (
                  <button
                    key={range}
                    className={`ipx-button is-small${usageDays === range ? " is-primary" : ""}`}
                    type="button"
                    onClick={() => setUsageDays(range)}
                  >
                    近 {range} 天
                  </button>
                ))}
              </div>
            }
          >
            {!usage || usage.items.length === 0 ? (
              <p className="ipx-small">所选时间范围内没有模型调用。</p>
            ) : (
              <div className="ipx-table-wrap">
                <table className="ipx-table">
                  <thead>
                    <tr>
                      <th>用途</th>
                      <th>模型</th>
                      <th className="num">调用</th>
                      <th className="num">成功率</th>
                      <th className="num">平均延迟</th>
                      <th className="num">Token</th>
                    </tr>
                  </thead>
                  <tbody>
                    {usage.items.map((item) => (
                      <tr key={`${item.purpose}-${item.model}`}>
                        <td>{PURPOSE_LABELS[item.purpose] ?? item.purpose}</td>
                        <td>{item.model || "未标注"}</td>
                        <td className="num">{item.calls.toLocaleString()}</td>
                        <td className="num">
                          {item.calls > 0 ? `${Math.round((item.ok_calls / item.calls) * 1000) / 10}%` : "—"}
                        </td>
                        <td className="num">{item.latency_ms} ms</td>
                        <td className="num">{(item.prompt_tokens + item.completion_tokens).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Section>
          <Section
            title="账本完整性"
            detail={`近 ${usageDays} 天；金额只有在每条调用都能定价与计量时才可信`}
            actions={
              integrity ? (
                <StatusChip
                  tone={
                    integrity.state === "complete"
                      ? "ok"
                      : integrity.state === "partial"
                        ? "warn"
                        : "neutral"
                  }
                >
                  {integrity.state === "complete"
                    ? "完整"
                    : integrity.state === "partial"
                      ? "存在缺口"
                      : "暂无数据"}
                </StatusChip>
              ) : null
            }
          >
            {!integrity || integrity.usage_calls === 0 ? (
              <p className="ipx-small">所选时间范围内没有模型调用。</p>
            ) : (
              <>
                <p className="ipx-small">
                  调用 {integrity.usage_calls.toLocaleString()} 次，其中已定价{" "}
                  {integrity.usage_priced.toLocaleString()} 次；未定价{" "}
                  {integrity.usage_unpriced.toLocaleString()} 次，计价失败{" "}
                  {integrity.pricing_errors.toLocaleString()} 次，成功但未上报用量{" "}
                  {integrity.usage_unmetered.toLocaleString()} 次。
                </p>
                <p className="ipx-small">
                  金额合计 {formatMoney(integrity.amount_total)}，其中估算{" "}
                  {formatMoney(integrity.amount_estimated)}、实计{" "}
                  {formatMoney(integrity.amount_actual)}。成本预算只统计已定价条目，缺口期间预算会被低估。
                </p>
                {integrity.missing_prices.length > 0 ? (
                  <div className="ipx-table-wrap">
                    <table className="ipx-table">
                      <thead>
                        <tr>
                          <th>供应商</th>
                          <th>模型</th>
                          <th className="num">未定价调用</th>
                        </tr>
                      </thead>
                      <tbody>
                        {integrity.missing_prices.map((row) => (
                          <tr key={`${row.provider}-${row.model}`}>
                            <td>{row.provider || "未标注"}</td>
                            <td>{row.model || "未标注"}</td>
                            <td className="num">{row.calls}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : null}
              </>
            )}
          </Section>

          <Section
            title="成本汇总"
            actions={
              <div className="ipx-inline">
                {GROUPS.map((group) => (
                  <button
                    key={group.id}
                    className={`ipx-button is-small${groupBy === group.id ? " is-primary" : ""}`}
                    type="button"
                    onClick={() => setGroupBy(group.id)}
                  >
                    {group.label}
                  </button>
                ))}
              </div>
            }
          >
            {summary.length === 0 ? (
              <p className="ipx-small">还没有成本记录。</p>
            ) : (
              <table className="ipx-table">
                <thead>
                  <tr><th>{GROUPS.find((group) => group.id === groupBy)?.label.replace("按", "")}</th><th className="num">金额</th><th className="num">条目</th></tr>
                </thead>
                <tbody>
                  {summary.map((row) => (
                    <tr key={row.key}>
                      <td>{summaryKey(row.key)}</td>
                      <td className="num">{formatMoney(row.amount)}</td>
                      <td className="num">{row.entries}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Section>

          <Section title="成本明细" detail="最近 200 条">
            {entries.length === 0 ? (
              <EmptyState title="还没有成本条目" description="模型调用完成计价后，成本条目会出现在这里。" />
            ) : (
              <div className="ipx-table-wrap">
                <table className="ipx-table">
                  <thead>
                    <tr>
                      <th>时间</th>
                      <th>运行</th>
                      <th>类型</th>
                      <th className="num">数量</th>
                      <th className="num">单价</th>
                      <th className="num">金额</th>
                      <th>计算状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {entries.map((entry) => (
                      <tr key={entry.id}>
                        <td className="nowrap">{formatDateTime(entry.created_at)}</td>
                        <td>{shortId(entry.execution_id)}</td>
                        <td>{entry.cost_type}</td>
                        <td className="num">{entry.quantity}</td>
                        <td className="num">{entry.unit_price}</td>
                        <td className="num">{formatMoney(entry.amount, entry.currency)}</td>
                        <td><StatusChip tone={costStatus(entry.calculation_status).tone}>{costStatus(entry.calculation_status).label}</StatusChip></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Section>

          <Section title="预算">
            {budgets.length === 0 ? (
              <p className="ipx-small">还没有预算。预算写入 API 已存在，但当前页面不提供编辑。</p>
            ) : (
              <>
              <div className="ipx-table-wrap">
                <table className="ipx-table">
                  <thead>
                    <tr>
                      <th>范围</th>
                      <th>类型</th>
                      <th className="num">限额</th>
                      <th className="num">本周期已用</th>
                      <th>周期</th>
                      <th>超额策略</th>
                      <th>预算状态</th>
                      <th>本周期</th>
                    </tr>
                  </thead>
                  <tbody>
                    {budgets.map((budget) => (
                      <tr key={budget.id}>
                        <td>{budget.project_id ? projectNames.get(budget.project_id) ?? shortId(budget.project_id) : "全租户"}</td>
                        <td>{budget.budget_type === "tokens" ? "Token" : "金额"}</td>
                        <td className="num">{formatMoney(budget.limit_amount, budget.currency)}</td>
                        <td className="num">
                          {budget.budget_type === "tokens"
                            ? `${Math.round(budget.spent ?? 0).toLocaleString()} tokens`
                            : formatMoney(budget.spent ?? 0, budget.currency)}
                        </td>
                        <td>{budget.period}</td>
                        <td><StatusChip tone={budgetPolicy(budget.policy).tone}>{budgetPolicy(budget.policy).label}</StatusChip></td>
                        <td><StatusChip tone={budgetStatus(budget.status).tone}>{budgetStatus(budget.status).label}</StatusChip></td>
                        <td><StatusChip tone={budgetState(budget.state).tone}>{budgetState(budget.state).label}</StatusChip></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="ipx-small">
                超额策略为「暂停调用 / 需审批」时，超出限额会拒绝下一次模型调用；「仅告警」只记录，不阻止。
              </p>
              </>
            )}
          </Section>

          <Section title="模型价格" detail="价格版本只读">
            {prices.length === 0 ? (
              <p className="ipx-small">还没有模型价格。未配置价格的调用不会产生可计算金额。</p>
            ) : (
              <div className="ipx-table-wrap">
                <table className="ipx-table">
                  <thead>
                    <tr>
                      <th>供应商</th>
                      <th>模型</th>
                      <th className="num">版本</th>
                      <th className="num">输入 / 百万</th>
                      <th className="num">输出 / 百万</th>
                      <th>生效时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    {prices.map((price) => (
                      <tr key={price.id}>
                        <td>{price.provider || "未标注"}</td>
                        <td>{price.model}</td>
                        <td className="num">v{price.price_version}</td>
                        <td className="num">{formatMoney(price.input_price_per_million, price.currency)}</td>
                        <td className="num">{formatMoney(price.output_price_per_million, price.currency)}</td>
                        <td className="nowrap">{formatDateTime(price.effective_from)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Section>
        </>
      )}
    </>
  );
}
