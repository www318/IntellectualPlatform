import { useState } from "react";

import { api } from "../api";
import type { EvaluationReport } from "../types";
import {
  BoundaryNote,
  CapabilityBadge,
  EmptyState,
  ErrorLine,
  Field,
  PageHeader,
  Section,
  StatusChip,
} from "./ui";

const SAMPLE_TEMPLATE = `[
  {
    "id": "sample-1",
    "retrieved": ["doc-1#0", "doc-2#3"],
    "relevant": ["doc-1#0"],
    "claims_supported": [true, true],
    "expected_tool": "knowledge_search",
    "actual_tool": "knowledge_search",
    "latency_ms": 820
  }
]`;

const METRIC_LABELS: Record<string, string> = {
  recall: "召回率 Recall",
  precision: "精确率 Precision",
  mrr: "MRR",
  ndcg: "NDCG",
  faithfulness: "忠实度 Faithfulness",
  tool_accuracy: "工具准确率",
  latency_p95_ms: "P95 延迟（ms）",
};

export function Evaluations({ notify }: { notify: (message: string) => void }) {
  const [samples, setSamples] = useState(SAMPLE_TEMPLATE);
  const [k, setK] = useState("5");
  const [thresholds, setThresholds] = useState("");
  const [report, setReport] = useState<EvaluationReport | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function run() {
    setError("");
    let parsed: unknown;
    let parsedThresholds: Record<string, number> | undefined;
    try {
      parsed = JSON.parse(samples);
    } catch {
      setError("样本 JSON 无法解析，请检查逗号与括号。");
      return;
    }
    if (!Array.isArray(parsed) || parsed.length === 0) {
      setError("样本必须是非空数组。");
      return;
    }
    if (thresholds.trim()) {
      try {
        const value = JSON.parse(thresholds) as Record<string, unknown>;
        if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("invalid");
        parsedThresholds = Object.fromEntries(
          Object.entries(value).map(([key, raw]) => {
            if (typeof raw !== "number") throw new Error("invalid");
            return [key, raw];
          }),
        );
      } catch {
        setError("阈值 JSON 必须是 { 指标名: 数值 } 对象。");
        return;
      }
    }
    const kValue = Number(k);
    if (!Number.isInteger(kValue) || kValue < 1 || kValue > 20) {
      setError("k 必须是 1–20 的整数。");
      return;
    }
    setBusy(true);
    try {
      const next = await api.runEvaluation({ samples: parsed, k: kValue, thresholds: parsedThresholds });
      setReport(next);
      notify(next.passed ? "评估通过" : "评估未达到阈值");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "评估执行失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="评估"
        subtitle="用同一套指标与阈值检查检索质量、忠实度、工具选择与延迟。"
        badge={<CapabilityBadge state="partial" detail="单次无状态评估；结果不保存" />}
      />

      <BoundaryNote title="当前可用范围">
        这里执行一次无状态评估：输入样本，返回指标与阈值判定。结果不会保存，不能创建实验、保存基线或做历史对比；这些能力在「实验」规划中。
      </BoundaryNote>

      <div className="ipx-split">
        <Section title="评估样本" detail="JSON 数组；字段与 /api/evaluations/run 一致">
          <div className="ipx-form-grid">
            <Field label="Top K">
              <input type="number" min={1} max={20} value={k} onChange={(event) => setK(event.target.value)} />
            </Field>
            <Field label="阈值（可选）" hint="留空使用默认阈值">
              <input value={thresholds} onChange={(event) => setThresholds(event.target.value)} placeholder='{"recall": 0.8}' />
            </Field>
            <div className="full">
              <Field label="样本">
                <textarea
                  className="ipx-codearea"
                  value={samples}
                  onChange={(event) => setSamples(event.target.value)}
                  spellCheck={false}
                />
              </Field>
            </div>
          </div>
          {error ? <ErrorLine message={error} /> : null}
          <div className="ipx-inline" style={{ marginTop: "var(--ipx-space-3)" }}>
            <button className="ipx-button is-primary" type="button" disabled={busy} onClick={() => void run()}>
              {busy ? "评估中…" : "运行评估"}
            </button>
          </div>
        </Section>

        <aside className="ipx-detail-panel">
          <h2>评估结果</h2>
          {!report ? (
            <EmptyState
              title="尚未运行评估"
              description="填写左侧样本后运行；结果只保留在当前页面，刷新即丢失。"
            />
          ) : (
            <>
              <div className={`ipx-result-strip ${report.passed ? "is-passed" : "is-failed"}`}>
                <StatusChip tone={report.passed ? "ok" : "bad"}>{report.passed ? "通过阈值" : "低于阈值"}</StatusChip>
                <span>{report.sample_count} 个样本</span>
              </div>
              <table className="ipx-table">
                <thead><tr><th>指标</th><th className="num">值</th></tr></thead>
                <tbody>
                  {Object.entries(report.metrics).map(([name, value]) => (
                    <tr key={name}>
                      <td>{METRIC_LABELS[name] ?? name}</td>
                      <td className="num">{value}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {report.failures.length > 0 ? (
                <div className="ipx-detail-section">
                  <h3>未达标项</h3>
                  <ul className="ipx-list">
                    {report.failures.map((failure) => <li key={failure}>{failure}</li>)}
                  </ul>
                </div>
              ) : null}
            </>
          )}
        </aside>
      </div>
    </>
  );
}
