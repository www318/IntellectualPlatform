import { useState, type FormEvent } from "react";

import type { EvaluationReport } from "../../types";
import { toast } from "../../ui";
import { client } from "../api";

const DEFAULT_SAMPLES = `[
  {
    "id": "s1",
    "retrieved": ["doc-a"],
    "relevant": ["doc-a"],
    "claims_supported": [true],
    "expected_tool": "search",
    "actual_tool": "search",
    "latency_ms": 120
  }
]`;

const SAMPLES_PLACEHOLDER =
  '[{"id":"s1","retrieved":["doc-a"],"relevant":["doc-a"],"claims_supported":[true],"expected_tool":"search","actual_tool":"search","latency_ms":120}]';

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

export function EvaluationsPage() {
  const [report, setReport] = useState<EvaluationReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function runEvaluation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const samplesRaw = String(form.get("samples") ?? "").trim() || "[]";
    let samples: unknown[];
    try {
      samples = JSON.parse(samplesRaw) as unknown[];
    } catch {
      toast("样本不是合法 JSON", "error");
      return;
    }
    if (!Array.isArray(samples) || samples.length === 0) {
      setError("样本必须是非空 JSON 数组");
      toast("样本必须是非空 JSON 数组", "error");
      return;
    }
    const thresholdsRaw = String(form.get("thresholds") ?? "").trim();
    let thresholds: Record<string, number> = {};
    if (thresholdsRaw) {
      try {
        thresholds = JSON.parse(thresholdsRaw) as Record<string, number>;
      } catch {
        toast("阈值不是合法 JSON", "error");
        return;
      }
    }
    setBusy(true);
    setError(null);
    try {
      const result = await client.request<EvaluationReport>("/evaluations/run", {
        method: "POST",
        body: { samples, k: Number(form.get("k") || 5), thresholds },
      });
      setReport(result);
      toast("评估完成", "ok");
    } catch (cause) {
      const text = message(cause);
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="view active" data-panel="evaluations">
      <div className="page-head">
        <div>
          <h1>评估</h1>
          <p>执行一次无状态评估：输入样本、k 值与阈值，查看指标与失败原因。</p>
        </div>
      </div>

      <div className="ep-note">
        <strong>当前可用范围</strong>
        <p>评估结果不会持久化，也无法创建实验或对比历史基线；实验页仍为规划中。</p>
      </div>

      {error && <div className="ep-error" role="alert">{error}</div>}

      <form className="ep-form" onSubmit={runEvaluation}>
        <label className="ep-field">
          <span>样本（JSON 数组）</span>
          <textarea
            name="samples"
            rows={8}
            spellCheck={false}
            placeholder={SAMPLES_PLACEHOLDER}
            defaultValue={DEFAULT_SAMPLES}
          />
        </label>
        <div className="ep-grid-2">
          <label className="ep-field">
            <span>k（检索条数）</span>
            <input name="k" type="number" min={1} max={20} defaultValue={5} />
          </label>
          <label className="ep-field">
            <span>阈值（JSON，可选）</span>
            <textarea
              name="thresholds"
              rows={3}
              spellCheck={false}
              placeholder={'{"precision":0.6}'}
            />
          </label>
        </div>
        <div className="ep-form-actions">
          <button className="btn primary" type="submit" disabled={busy}>
            {busy ? "评估中…" : "运行评估"}
          </button>
        </div>
      </form>

      {report && (
        <>
          <div className="ep-kpi-grid">
            <div className="ep-kpi">
              <span>结论</span>
              <strong>{report.passed ? "通过" : "未通过"}</strong>
              <small>样本 {report.sample_count}</small>
            </div>
            {Object.entries(report.metrics ?? {}).map(([key, value]) => (
              <div key={key} className="ep-kpi">
                <span>{key}</span>
                <strong>{Number(value).toFixed(4)}</strong>
                <small>指标</small>
              </div>
            ))}
          </div>
          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>失败原因</h2>
            </div>
            {report.failures?.length ? (
              <ul className="ep-bullets">
                {report.failures.map((failure, index) => (
                  <li key={index}>{failure}</li>
                ))}
              </ul>
            ) : (
              <p className="ep-muted">没有失败样本。</p>
            )}
          </section>
        </>
      )}
    </section>
  );
}
