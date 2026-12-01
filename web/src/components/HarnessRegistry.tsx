import { useCallback, useEffect, useState } from "react";

import { api } from "../api";
import { formatDateTime } from "../lib/format";
import { harnessKind } from "../lib/status";
import type { HarnessInfo } from "../types";
import {
  BoundaryNote,
  CapabilityBadge,
  EmptyState,
  ErrorLine,
  JsonBlock,
  PageHeader,
  Section,
  Skeleton,
  StatusChip,
} from "./ui";

export function HarnessRegistry() {
  const [harnesses, setHarnesses] = useState<HarnessInfo[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [health, setHealth] = useState<Record<string, { healthy: boolean; status: string; detail?: string }>>({});
  const [checking, setChecking] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const rows = await api.harnesses();
      setHarnesses(rows);
      setSelectedId((current) => current ?? rows[0]?.id ?? null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Harness 加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const selected = harnesses.find((item) => item.id === selectedId) ?? null;

  async function checkHealth(harness: HarnessInfo) {
    setChecking(true);
    try {
      const result = await api.harnessHealth(harness.id);
      setHealth((current) => ({ ...current, [harness.id]: result }));
    } catch (reason) {
      setHealth((current) => ({
        ...current,
        [harness.id]: {
          healthy: false,
          status: "unreachable",
          detail: reason instanceof Error ? reason.message : "健康检查失败",
        },
      }));
    } finally {
      setChecking(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Harness 注册表"
        subtitle="Harness 决定 Agent 如何运行；模型供应商只决定调用哪个模型。"
        badge={<CapabilityBadge state="partial" detail="Web 只读；创建与编辑在 IPX Desktop 完成" />}
      />

      <BoundaryNote title="Web 与 Desktop 的边界">
        这里只提供注册表的只读视图与健康检查。创建、编辑 Harness、配置模型 Profile 以及 external Harness 的 <code>read_only</code> 限制处理，均在 IPX Desktop 的 Harness Center 完成；Web 不提供写入按钮。
      </BoundaryNote>

      {error ? <ErrorLine message={error} onRetry={() => void load()} /> : null}

      {loading ? (
        <Section title="注册表"><Skeleton lines={6} /></Section>
      ) : harnesses.length === 0 ? (
        <Section title="注册表">
          <EmptyState
            title="还没有 Harness"
            description="在 IPX Desktop 的 Harness Center 注册第一个 Harness，再把 Agent 绑定到它。"
          />
        </Section>
      ) : (
        <div className="ipx-split">
          <div className="ipx-table-wrap">
            <table className="ipx-table">
              <thead>
                <tr>
                  <th>名称</th>
                  <th>类型</th>
                  <th>版本</th>
                  <th>默认模型</th>
                  <th>能力</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                {harnesses.map((harness) => (
                  <tr
                    key={harness.id}
                    className={harness.id === selectedId ? "is-selected" : ""}
                    onClick={() => setSelectedId(harness.id)}
                  >
                    <td>
                      <button className="ipx-text-button" type="button" onClick={() => setSelectedId(harness.id)}>
                        {harness.name}
                      </button>
                      <div className="ipx-small">{harness.version}</div>
                    </td>
                    <td>{harnessKind(harness.kind)}</td>
                    <td>{harness.version}</td>
                    <td>{harness.default_model_profile_name ?? "未绑定"}</td>
                    <td className="num">{harness.capabilities.length}</td>
                    <td>
                      <StatusChip tone={harness.enabled ? "ok" : "neutral"}>
                        {harness.enabled ? "已启用" : "已停用"}
                      </StatusChip>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <aside className="ipx-detail-panel">
            {!selected ? (
              <p className="ipx-muted">选择左侧 Harness 查看详情。</p>
            ) : (
              <>
                <h2>{selected.name}</h2>
                <dl className="ipx-kv">
                  <dt>类型</dt>
                  <dd>{harnessKind(selected.kind)}</dd>
                  <dt>版本</dt>
                  <dd>{selected.version}</dd>
                  <dt>默认模型</dt>
                  <dd>{selected.default_model_profile_name ?? "未绑定"}</dd>
                  <dt>更新时间</dt>
                  <dd>{formatDateTime(selected.updated_at)}</dd>
                </dl>
                <div className="ipx-detail-section">
                  <h3>描述</h3>
                  <p className="ipx-muted">{selected.description || "未填写描述。"}</p>
                </div>
                <div className="ipx-detail-section">
                  <h3>能力</h3>
                  {selected.capabilities.length === 0 ? (
                    <p className="ipx-small">未声明能力。</p>
                  ) : (
                    <ul className="ipx-list">
                      {selected.capabilities.map((capability) => <li key={capability}>{capability}</li>)}
                    </ul>
                  )}
                </div>
                <div className="ipx-detail-section">
                  <h3>配置（只读）</h3>
                  <JsonBlock value={selected.config} summary="查看配置 JSON" />
                </div>
                <div className="ipx-detail-section">
                  <h3>健康检查</h3>
                  <button className="ipx-button" type="button" disabled={checking} onClick={() => void checkHealth(selected)}>
                    {checking ? "检查中…" : "检查可用性"}
                  </button>
                  {health[selected.id] ? (
                    <p className="ipx-inline" style={{ marginTop: "var(--ipx-space-2)" }}>
                      <StatusChip tone={health[selected.id].healthy ? "ok" : "bad"}>
                        {health[selected.id].healthy ? "可用" : "不可用"}
                      </StatusChip>
                      <span className="ipx-small">{health[selected.id].detail || health[selected.id].status}</span>
                    </p>
                  ) : null}
                </div>
              </>
            )}
          </aside>
        </div>
      )}
    </>
  );
}
