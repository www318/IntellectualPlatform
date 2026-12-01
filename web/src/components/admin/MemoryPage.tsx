import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";

import { api } from "../../api";
import { formatDate, pageLabel } from "../../lib/format";
import type { ContextEntity, ContextFact } from "../../types";
import {
  ContentPanel,
  DataRow,
  EmptyHint,
  FactList,
  FilterTabs,
  InsightBanner,
  PageHeader,
  PrimaryButton,
  SearchField,
  StatePill,
} from "../content";
import type { Tone } from "../content";
import { Icon } from "../Icon";
import type { Notify } from "../Toast";

const PREDICATE_LABELS: Record<string, string> = {
  RESPONSIBLE_FOR: "负责",
  HOLDS_POSITION: "担任",
};

const FACT_STATUS: Record<string, { label: string; tone: Tone }> = {
  active: { label: "正常", tone: "ok" },
  superseded: { label: "已替代", tone: "neutral" },
  pending: { label: "待确认", tone: "warn" },
  rejected: { label: "已拒绝", tone: "bad" },
};

function predicateLabel(predicate: string): string {
  return PREDICATE_LABELS[predicate] ?? predicate;
}

function statusMeta(status: string): { label: string; tone: Tone } {
  return FACT_STATUS[status] ?? { label: status, tone: "neutral" };
}

export function MemoryPage({ notify }: { notify: Notify }) {
  const [facts, setFacts] = useState<ContextFact[]>([]);
  const [entities, setEntities] = useState<ContextEntity[]>([]);
  const [filters, setFilters] = useState({ entity: "", predicate: "", as_of: "" });
  const [entityQuery, setEntityQuery] = useState("");
  const [tab, setTab] = useState("all");
  const [selectedFactId, setSelectedFactId] = useState("");
  const [selectedEntityId, setSelectedEntityId] = useState("");
  const [aliasInput, setAliasInput] = useState("");
  const [mergeSourceId, setMergeSourceId] = useState("");

  const loadFacts = useCallback(async (next: { entity: string; predicate: string; as_of: string }) => {
    setFacts(
      await api.contextFacts({
        entity: next.entity || undefined,
        predicate: next.predicate || undefined,
        as_of: next.as_of || undefined,
      }),
    );
  }, []);

  const loadEntities = useCallback(async (q = "") => {
    setEntities(await api.contextEntities(q, 50));
  }, []);

  useEffect(() => {
    void Promise.all([loadFacts({ entity: "", predicate: "", as_of: "" }), loadEntities("")]).catch(
      (error: unknown) => notify(error instanceof Error ? error.message : "加载长期记忆失败"),
    );
  }, [loadEntities, loadFacts, notify]);

  const statuses = useMemo(() => Array.from(new Set(facts.map((fact) => fact.status))), [facts]);
  const tabs = useMemo(
    () => [
      { id: "all", label: "全部" },
      ...statuses.map((status) => ({ id: status, label: statusMeta(status).label })),
    ],
    [statuses],
  );
  const visible = tab === "all" ? facts : facts.filter((fact) => fact.status === tab);
  const selected = visible.find((fact) => fact.id === selectedFactId) ?? visible[0] ?? null;
  const selectedEntity = entities.find((entity) => entity.id === selectedEntityId) ?? null;

  async function searchFacts(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      await loadFacts(filters);
    } catch (error) {
      notify(error instanceof Error ? error.message : "查询事实失败");
    }
  }

  async function clearFilters() {
    const empty = { entity: "", predicate: "", as_of: "" };
    setFilters(empty);
    try {
      await loadFacts(empty);
    } catch (error) {
      notify(error instanceof Error ? error.message : "查询事实失败");
    }
  }

  async function addAlias(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const alias = aliasInput.trim();
    if (!selectedEntityId || !alias) return;
    try {
      await api.addEntityAlias(selectedEntityId, alias);
      setAliasInput("");
      await loadEntities(entityQuery);
      notify("别名已添加");
    } catch (error) {
      notify(error instanceof Error ? error.message : "添加别名失败");
    }
  }

  async function mergeSelectedEntity(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedEntityId || !mergeSourceId) return;
    if (!window.confirm("合并会把源实体的事实、文档关联和别名迁移到目标实体，并删除源实体。继续？")) return;
    try {
      const result = await api.mergeEntity(selectedEntityId, mergeSourceId);
      setMergeSourceId("");
      await Promise.all([loadEntities(entityQuery), loadFacts(filters)]);
      notify(`合并完成，迁移 ${result.facts_repointed} 条事实`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "合并实体失败");
    }
  }

  return (
    <section className="cx-admin">
      <PageHeader
        title="长期记忆"
        subtitle="管理有来源、作用域和有效期的企业记忆。"
        actions={
          <PrimaryButton
            onClick={() => {
              void loadFacts(filters).catch((error: unknown) =>
                notify(error instanceof Error ? error.message : "查询失败"),
              );
            }}
          >
            <Icon name="search" size={15} />
            查询事实
          </PrimaryButton>
        }
      />

      <InsightBanner
        heading="安全提示"
        body="决策前请查看操作快照、权限范围与原始依据。"
        action="查看规则"
        onAction={() => notify("事实必须带有可回溯的证据文档；合并实体会迁移别名与文档关联，并写入审计。")}
      />

      <div className="cx-layout">
        <div className="cx-stack">
          <ContentPanel
            title="长期记忆"
            detail="仅保留有来源、作用域和有效期的事实。"
            actions={<span className="cx-admin-count">{facts.length} 条事实</span>}
          >
            <form className="cx-admin-filters" onSubmit={searchFacts}>
              <label>
                实体
                <input
                  value={filters.entity}
                  onChange={(event) => setFilters((current) => ({ ...current, entity: event.target.value }))}
                  placeholder="例如：IPX 项目"
                />
              </label>
              <label>
                谓词
                <input
                  value={filters.predicate}
                  onChange={(event) => setFilters((current) => ({ ...current, predicate: event.target.value }))}
                  placeholder="RESPONSIBLE_FOR"
                />
              </label>
              <label>
                时间点
                <span className="cx-admin-filter-actions">
                  <input
                    type="date"
                    value={filters.as_of}
                    onChange={(event) => setFilters((current) => ({ ...current, as_of: event.target.value }))}
                  />
                  <button className="button subtle" type="submit">查询</button>
                  <button className="button subtle" type="button" onClick={() => void clearFilters()}>清除</button>
                </span>
              </label>
            </form>

            <FilterTabs tabs={tabs} active={tab} onChange={setTab} />

            <ul className="cx-admin-list">
              {visible.map((fact) => (
                <li key={fact.id} className={selected?.id === fact.id ? "is-active" : undefined}>
                  <DataRow
                    name={`${fact.subject} ${predicateLabel(fact.predicate)} ${fact.object || ""}`}
                    detail={`${formatDate(fact.valid_from)} 起 · 置信度 ${fact.confidence.toFixed(2)} · ${fact.evidence.length} 处证据`}
                    state={statusMeta(fact.status).label}
                    tone={statusMeta(fact.status).tone}
                    action="核对"
                    onAction={() => setSelectedFactId(fact.id)}
                  />
                </li>
              ))}
              {visible.length === 0 ? (
                <EmptyHint>{facts.length === 0 ? "还没有符合条件的事实。" : "当前筛选下没有事实。"}</EmptyHint>
              ) : null}
            </ul>
          </ContentPanel>

          <ContentPanel
            title="实体与别名"
            detail="合并重复实体，补充别名以提升检索与消歧质量。"
            actions={<span className="cx-admin-count">{entities.length} 个实体</span>}
          >
            <SearchField
              value={entityQuery}
              onChange={setEntityQuery}
              placeholder="搜索实体或别名"
              onSubmit={() => void loadEntities(entityQuery)}
            />
            <ul className="cx-admin-list" style={{ marginTop: 12 }}>
              {entities.map((entity) => (
                <li key={entity.id} className={selectedEntityId === entity.id ? "is-active" : undefined}>
                  <DataRow
                    name={entity.name}
                    detail={`${entity.type} · ${entity.aliases.length} 个别名`}
                    action="选择"
                    onAction={() => {
                      setSelectedEntityId(entity.id);
                      setMergeSourceId("");
                    }}
                  />
                </li>
              ))}
              {entities.length === 0 ? <EmptyHint>没有实体。</EmptyHint> : null}
            </ul>

            {selectedEntity ? (
              <div className="cx-admin-card" style={{ marginTop: 14 }}>
                <strong>{selectedEntity.name}</strong>
                <small>{selectedEntity.aliases.length ? `别名：${selectedEntity.aliases.join("、")}` : "暂无别名"}</small>
                <form className="inline-form" onSubmit={addAlias} style={{ marginTop: 10, marginBottom: 10 }}>
                  <input
                    value={aliasInput}
                    onChange={(event) => setAliasInput(event.target.value)}
                    placeholder="新增别名"
                  />
                  <button className="button subtle" type="submit" disabled={!aliasInput.trim()}>添加</button>
                </form>
                <form className="workflow-form" onSubmit={mergeSelectedEntity}>
                  <label>
                    合并源实体
                    <select value={mergeSourceId} onChange={(event) => setMergeSourceId(event.target.value)}>
                      <option value="">选择要合并的实体</option>
                      {entities.filter((entity) => entity.id !== selectedEntity.id).map((entity) => (
                        <option key={entity.id} value={entity.id}>{entity.name}</option>
                      ))}
                    </select>
                  </label>
                  <div className="workflow-actions">
                    <button className="button subtle" type="submit" disabled={!mergeSourceId}>
                      合并到「{selectedEntity.name}」
                    </button>
                  </div>
                </form>
              </div>
            ) : null}
          </ContentPanel>
        </div>

        <div className="cx-stack">
          <ContentPanel title="事实详情" detail="事实可编辑、撤销与审计。">
            {selected === null ? (
              <EmptyHint>在左侧选择一条事实。</EmptyHint>
            ) : (
              <>
                <FactList
                  facts={[
                    { label: "来源", value: selected.evidence[0]?.filename ?? "无证据" },
                    { label: "作用域", value: selected.subject },
                    { label: "谓词", value: selected.predicate },
                    { label: "有效期", value: `${formatDate(selected.valid_from)}${selected.valid_to ? ` — ${formatDate(selected.valid_to)}` : " 起长期"}` },
                    { label: "置信度", value: selected.confidence.toFixed(2) },
                    { label: "冲突检查", value: <StatePill label={statusMeta(selected.status).label} tone={statusMeta(selected.status).tone} /> },
                  ]}
                />
                <ul className="cx-admin-evidence">
                  {selected.evidence.map((item) => (
                    <li key={`${item.document_id}-${item.page_start}`}>
                      {item.quote}
                      <small>{item.filename}{pageLabel(item.page_start, item.page_end)}</small>
                    </li>
                  ))}
                  {selected.evidence.length === 0 ? <li>这条事实暂无证据文档。</li> : null}
                </ul>
                <div className="cx-admin-actions">
                  <button
                    className="cx-link"
                    type="button"
                    onClick={() => {
                      const entity = entities.find((item) => item.name === selected.subject);
                      if (entity) setSelectedEntityId(entity.id);
                      else notify("这条事实的主体实体不在当前实体列表中。");
                    }}
                  >
                    查看引用来源
                  </button>
                </div>
              </>
            )}
          </ContentPanel>
        </div>
      </div>
    </section>
  );
}
