/** KG-08 图谱探索工作台：搜索、过滤、子图浏览、路径高亮与证据查看。 */
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";

import { fmtTime } from "../../ui";

/** 知识图谱空状态沿用图谱节点图标，保持迁移前的视觉一致。 */
const GRAPH_EMPTY_ICON = (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
    <circle cx="6" cy="12" r="2" />
    <circle cx="18" cy="6" r="2" />
    <circle cx="18" cy="18" r="2" />
    <path d="M8 11l8-4M8 13l8 4" />
  </svg>
);

import { useAuth } from "../auth";
import {
  findPaths,
  loadAudit,
  loadBuilds,
  loadEntity,
  loadNeighbors,
  loadOverview,
  loadRelationship,
  loadSubgraph,
  searchEntities,
} from "./api";
import { GraphCanvas } from "./GraphCanvas";
import { GovernancePanel } from "./GovernancePanel";
import { OntologyPanel } from "./OntologyPanel";
import type {
  GraphAuditEntry,
  GraphBuildJob,
  GraphEntityDetail,
  GraphEntitySummary,
  GraphNeighbor,
  GraphOverview,
  GraphPathResult,
  GraphRelationship,
  GraphSubgraph,
} from "./types";
import { DataTable, EmptyState } from "../ui";

type Tab = "explore" | "ontology" | "governance" | "builds" | "audit";

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function toggleValue(values: string[], value: string): string[] {
  return values.includes(value) ? values.filter((item) => item !== value) : [...values, value];
}

function TypeFilter({
  title, counts, values, onChange,
}: {
  title: string;
  counts: { type: string; count: number }[];
  values: string[];
  onChange: (next: string[]) => void;
}) {
  return (
    <section className="panel kg-filter-panel">
      <div className="panel-head">
        <h2>{title}</h2>
        {values.length > 0 && (
          <button className="linklike" type="button" onClick={() => onChange([])}>清除</button>
        )}
      </div>
      <div className="kg-filter-list">
        {counts.length === 0 && <p className="ep-muted">暂无可过滤的类型。</p>}
        {counts.map((item) => (
          <label className="ep-check" key={item.type}>
            <input
              type="checkbox"
              checked={values.includes(item.type)}
              onChange={() => onChange(toggleValue(values, item.type))}
            />
            <span>{item.type}</span>
            <small className="ep-muted">{item.count}</small>
          </label>
        ))}
      </div>
    </section>
  );
}

export function KnowledgeGraphPage() {
  const { user } = useAuth();
  const isAdmin = (user?.roles ?? []).includes("admin");

  const [tab, setTab] = useState<Tab>("explore");
  const [overview, setOverview] = useState<GraphOverview | null>(null);
  const [entities, setEntities] = useState<GraphEntitySummary[]>([]);
  const [entityTotal, setEntityTotal] = useState(0);
  const [queryInput, setQueryInput] = useState("");
  const [searchTerm, setSearchTerm] = useState("");
  const [entityTypes, setEntityTypes] = useState<string[]>([]);
  const [relationTypes, setRelationTypes] = useState<string[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<GraphEntityDetail | null>(null);
  const [neighbors, setNeighbors] = useState<GraphNeighbor[]>([]);
  const [relationship, setRelationship] = useState<GraphRelationship | null>(null);
  const [subgraph, setSubgraph] = useState<GraphSubgraph | null>(null);
  const [pathFrom, setPathFrom] = useState<string | null>(null);
  const [pathTo, setPathTo] = useState<string | null>(null);
  const [pathResult, setPathResult] = useState<GraphPathResult | null>(null);
  const [pathIndex, setPathIndex] = useState(0);
  const [loading, setLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadDiscovery = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [summary, page] = await Promise.all([
        loadOverview(),
        searchEntities({ query: searchTerm || undefined, types: entityTypes, limit: 50 }),
      ]);
      setOverview(summary);
      setEntities(page.items);
      setEntityTotal(page.total);
      setSelectedId((current) => current ?? page.items[0]?.id ?? null);
    } catch (cause) {
      setError(`加载图谱：${message(cause)}`);
    } finally {
      setLoading(false);
    }
  }, [searchTerm, entityTypes]);

  useEffect(() => {
    void loadDiscovery();
  }, [loadDiscovery]);

  useEffect(() => {
    if (!selectedId) return;
    let cancelled = false;
    setDetailLoading(true);
    setRelationship(null);
    void Promise.all([loadEntity(selectedId), loadNeighbors(selectedId, { relationTypes })])
      .then(([entity, neighborPage]) => {
        if (cancelled) return;
        setDetail(entity);
        setNeighbors(neighborPage.items);
      })
      .catch((cause) => {
        if (!cancelled) setError(`加载实体：${message(cause)}`);
      })
      .finally(() => {
        if (!cancelled) setDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId, relationTypes]);

  useEffect(() => {
    if (!selectedId) return;
    let cancelled = false;
    void loadSubgraph({
      center: selectedId,
      depth: 2,
      entityTypes: entityTypes.length ? entityTypes : undefined,
      relationTypes: relationTypes.length ? relationTypes : undefined,
    })
      .then((result) => {
        if (!cancelled) setSubgraph(result);
      })
      .catch((cause) => {
        if (!cancelled) setError(`加载子图：${message(cause)}`);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId, entityTypes, relationTypes]);

  useEffect(() => {
    if (!pathFrom || !pathTo) {
      setPathResult(null);
      return;
    }
    let cancelled = false;
    void findPaths(pathFrom, pathTo, {
      maxDepth: 4,
      maxPaths: 5,
      relationTypes: relationTypes.length ? relationTypes : undefined,
    })
      .then((result) => {
        if (cancelled) return;
        setPathResult(result);
        setPathIndex(0);
      })
      .catch((cause) => {
        if (!cancelled) setError(`查询路径：${message(cause)}`);
      });
    return () => {
      cancelled = true;
    };
  }, [pathFrom, pathTo, relationTypes]);

  const highlight = useMemo(() => {
    const path = pathResult?.paths[pathIndex];
    if (!path) return null;
    return {
      nodeIds: path.nodes.map((node) => node.id),
      edgeIds: path.edges.map((edge) => edge.id),
    };
  }, [pathResult, pathIndex]);

  async function openRelationship(relationshipId: string) {
    try {
      setRelationship(await loadRelationship(relationshipId));
    } catch (cause) {
      setError(`加载关系：${message(cause)}`);
    }
  }

  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSearchTerm(queryInput.trim());
  }

  function selectNode(id: string) {
    setSelectedId(id);
  }

  const label = (id: string | null) => {
    if (!id) return "未选择";
    if (detail?.id === id) return detail.name;
    return entities.find((item) => item.id === id)?.name ?? id.slice(0, 8);
  };

  return (
    <section className="view active" data-panel="graph">
      <div className="page-head">
        <div>
          <h1>知识图谱</h1>
          <p>按权限浏览企业实体、关系与来源证据；所有查询在后台完成 ACL 过滤。</p>
        </div>
        <div className="actions">
          <span className="chip">{overview?.entities.total ?? 0} 实体</span>
          <span className="chip">{overview?.relationships.total ?? 0} 关系</span>
          <span className="chip">{overview?.documents.evidence_sources ?? 0} 证据来源</span>
        </div>
      </div>

      <div className="kg-tabs" role="tablist">
        <button
          className={`kg-tab${tab === "explore" ? " active" : ""}`}
          type="button"
          role="tab"
          aria-selected={tab === "explore"}
          onClick={() => setTab("explore")}
        >
          图谱探索
        </button>
        {isAdmin && (
          <button
            className={`kg-tab${tab === "governance" ? " active" : ""}`}
            type="button"
            role="tab"
            aria-selected={tab === "governance"}
            onClick={() => setTab("governance")}
          >
            实体治理
          </button>
        )}
        <button
          className={`kg-tab${tab === "ontology" ? " active" : ""}`}
          type="button"
          role="tab"
          aria-selected={tab === "ontology"}
          onClick={() => setTab("ontology")}
        >
          本体管理
        </button>
        {isAdmin && (
          <button
            className={`kg-tab${tab === "builds" ? " active" : ""}`}
            type="button"
            role="tab"
            aria-selected={tab === "builds"}
            onClick={() => setTab("builds")}
          >
            构建任务
          </button>
        )}
        {isAdmin && (
          <button
            className={`kg-tab${tab === "audit" ? " active" : ""}`}
            type="button"
            role="tab"
            aria-selected={tab === "audit"}
            onClick={() => setTab("audit")}
          >
            审计
          </button>
        )}
      </div>

      {error && <div className="ep-error" role="alert">{error}</div>}

      {tab === "explore" && (
        <div className="kg-layout">
          <aside className="kg-side">
            <form className="ep-filter" onSubmit={submitSearch}>
              <input
                value={queryInput}
                onChange={(event) => setQueryInput(event.target.value)}
                placeholder="搜索实体名称或别名"
                aria-label="搜索实体"
              />
              <button className="btn small" type="submit">搜索</button>
            </form>

            <TypeFilter
              title="实体类型"
              counts={overview?.entities.by_type ?? []}
              values={entityTypes}
              onChange={setEntityTypes}
            />
            <TypeFilter
              title="关系类型"
              counts={overview?.relationships.by_type ?? []}
              values={relationTypes}
              onChange={setRelationTypes}
            />

            <section className="panel kg-result-panel">
              <div className="panel-head">
                <h2>实体</h2>
                <span className="chip">{entityTotal}</span>
              </div>
              {loading ? (
                <div className="panel-body ep-loading">加载中…</div>
              ) : entities.length === 0 ? (
                <div className="panel-body">
                  <EmptyState title="没有匹配的实体" description="换一个关键词，或清除类型过滤。" icon={GRAPH_EMPTY_ICON} />
                </div>
              ) : (
                <div className="ep-list kg-entity-list">
                  {entities.map((item) => (
                    <button
                      key={item.id}
                      className={`ep-row${item.id === selectedId ? " active" : ""}`}
                      type="button"
                      onClick={() => selectNode(item.id)}
                    >
                      <span className="ep-row-main">
                        <strong>{item.name}</strong>
                        <small>{item.entity_type}</small>
                      </span>
                      <span className="ep-row-side">
                        <span className="chip">{item.status}</span>
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </section>
          </aside>

          <div className="kg-stage">
            <GraphCanvas
              nodes={subgraph?.nodes ?? []}
              edges={subgraph?.edges ?? []}
              selectedId={selectedId}
              highlight={highlight}
              onSelectNode={selectNode}
              onSelectEdge={(id) => void openRelationship(id)}
            />

            {(subgraph?.truncated || subgraph?.timed_out) && (
              <div className="ep-note">
                <strong>{subgraph.timed_out ? "查询超出时间预算" : "结果已截断"}</strong>
                <p>只展示预算内的节点与关系；缩小深度或勾选具体类型可减少范围。</p>
              </div>
            )}

            <section className="panel kg-path-panel">
              <div className="panel-head">
                <h2>路径查询</h2>
                <button
                  className="linklike"
                  type="button"
                  onClick={() => { setPathFrom(null); setPathTo(null); }}
                >
                  清除
                </button>
              </div>
              <div className="kg-path-bar">
                <span><small>起点</small>{label(pathFrom)}</span>
                <span className="kg-path-arrow">→</span>
                <span><small>终点</small>{label(pathTo)}</span>
              </div>
              <div className="kg-path-actions">
                <button className="btn small" type="button" disabled={!selectedId}
                  onClick={() => setPathFrom(selectedId)}>设为起点</button>
                <button className="btn small" type="button" disabled={!selectedId}
                  onClick={() => setPathTo(selectedId)}>设为终点</button>
              </div>
              {pathResult && (
                pathResult.paths.length === 0 ? (
                  <p className="ep-muted">当前可见图谱中没有连接这两个实体的路径。</p>
                ) : (
                  <div className="kg-path-list">
                    {pathResult.paths.map((path, index) => (
                      <button
                        key={index}
                        className={`ep-row${index === pathIndex ? " active" : ""}`}
                        type="button"
                        onClick={() => setPathIndex(index)}
                      >
                        <span className="ep-row-main">
                          <strong>{path.length} 跳</strong>
                          <small>{path.nodes.map((node) => node.label).join(" → ")}</small>
                        </span>
                      </button>
                    ))}
                    {pathResult.truncated && <p className="ep-muted">仅返回预算内的路径。</p>}
                  </div>
                )
              )}
            </section>
          </div>

          <aside className="kg-detail">
            {relationship ? (
              <RelationshipPanel
                relationship={relationship}
                onClose={() => setRelationship(null)}
                onOpenNode={(id) => { setSelectedId(id); setRelationship(null); }}
              />
            ) : detailLoading ? (
              <section className="panel"><div className="panel-body ep-loading">加载实体详情…</div></section>
            ) : detail ? (
              <EntityPanel
                detail={detail}
                neighbors={neighbors}
                onOpenNode={(id) => { setSelectedId(id); setRelationship(null); }}
                onOpenRelationship={(id) => void openRelationship(id)}
                onSetFrom={() => setPathFrom(detail.id)}
                onSetTo={() => setPathTo(detail.id)}
              />
            ) : (
              <section className="panel">
                <div className="panel-body">
                  <EmptyState title="选择一个实体" description="从左侧列表或画布节点开始探索。" icon={GRAPH_EMPTY_ICON} />
                </div>
              </section>
            )}
          </aside>
        </div>
      )}

      {tab === "ontology" && <OntologyPanel canManage={isAdmin} />}
      {tab === "governance" && isAdmin && <GovernancePanel />}
      {tab === "builds" && isAdmin && <BuildsPanel />}
      {tab === "audit" && isAdmin && <AuditPanel />}
    </section>
  );
}

function EntityPanel({
  detail, neighbors, onOpenNode, onOpenRelationship, onSetFrom, onSetTo,
}: {
  detail: GraphEntityDetail;
  neighbors: GraphNeighbor[];
  onOpenNode: (id: string) => void;
  onOpenRelationship: (id: string) => void;
  onSetFrom: () => void;
  onSetTo: () => void;
}) {
  const properties = Object.entries(detail.properties ?? {});
  return (
    <section className="panel kg-detail-panel">
      <div className="panel-head">
        <h2>实体详情</h2>
        <span className="chip">{detail.entity_type}</span>
      </div>
      <div className="ep-detail-body">
        <div className="ep-detail-title">
          <h2>{detail.name}</h2>
          <span className="chip">{detail.status}</span>
        </div>
        {detail.description && <p className="ep-meta">{detail.description}</p>}
        <div className="kg-actions">
          <button className="btn small" type="button" onClick={onSetFrom}>设为路径起点</button>
          <button className="btn small" type="button" onClick={onSetTo}>设为路径终点</button>
        </div>

        <h3 className="kg-section-title">属性</h3>
        {properties.length === 0 ? (
          <p className="ep-muted">没有额外属性。</p>
        ) : (
          <dl className="kg-kv">
            {properties.map(([key, value]) => (
              <div key={key}>
                <dt>{key}</dt>
                <dd>{typeof value === "string" ? value : JSON.stringify(value)}</dd>
              </div>
            ))}
          </dl>
        )}

        <h3 className="kg-section-title">别名</h3>
        {detail.aliases.length === 0 ? (
          <p className="ep-muted">没有可见别名。</p>
        ) : (
          <div className="kg-chips">
            {detail.aliases.map((alias) => <span className="chip" key={alias}>{alias}</span>)}
          </div>
        )}

        <h3 className="kg-section-title">来源文档</h3>
        {detail.sources.length === 0 ? (
          <p className="ep-muted">没有可见来源文档。</p>
        ) : (
          <ul className="kg-source-list">
            {detail.sources.map((source) => (
              <li key={source.document_id}>{source.filename}</li>
            ))}
          </ul>
        )}

        <h3 className="kg-section-title">关系（{detail.relationship_count}）</h3>
        {neighbors.length === 0 ? (
          <p className="ep-muted">没有可见关系。</p>
        ) : (
          <div className="kg-neighbor-list">
            {neighbors.map((item) => (
              <div className="kg-neighbor" key={item.relationship.id}>
                <button className="linklike" type="button" onClick={() => onOpenNode(item.node.id)}>
                  {item.node.label}
                </button>
                <span className="ep-muted">
                  {item.direction === "out" ? "→" : "←"} {item.relationship.type}
                </span>
                <button className="linklike" type="button" onClick={() => onOpenRelationship(item.relationship.id)}>
                  证据
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}

function RelationshipPanel({
  relationship, onClose, onOpenNode,
}: {
  relationship: GraphRelationship;
  onClose: () => void;
  onOpenNode: (id: string) => void;
}) {
  return (
    <section className="panel kg-detail-panel">
      <div className="panel-head">
        <h2>关系详情</h2>
        <button className="linklike" type="button" onClick={onClose}>关闭</button>
      </div>
      <div className="ep-detail-body">
        <div className="ep-detail-title">
          <h2>{relationship.type}</h2>
          <span className="chip">{relationship.status}</span>
        </div>
        <p className="ep-meta">
          <button className="linklike" type="button" onClick={() => onOpenNode(relationship.source.id)}>
            {relationship.source.label}
          </button>
          {" → "}
          <button className="linklike" type="button" onClick={() => onOpenNode(relationship.target.id)}>
            {relationship.target.label}
          </button>
        </p>
        <dl className="kg-kv">
          <div><dt>置信度</dt><dd>{relationship.confidence.toFixed(2)}</dd></div>
          <div><dt>本体版本</dt><dd>v{relationship.ontology_version}</dd></div>
          <div><dt>有效时间</dt>
            <dd>
              {relationship.valid_from ? fmtTime(relationship.valid_from) : "不限"}
              {" – "}
              {relationship.valid_to ? fmtTime(relationship.valid_to) : "至今"}
            </dd>
          </div>
        </dl>

        <h3 className="kg-section-title">证据（{relationship.evidence.length}）</h3>
        {relationship.evidence.length === 0 ? (
          <p className="ep-muted">没有可见证据。</p>
        ) : (
          <div className="kg-evidence-list">
            {relationship.evidence.map((evidence) => (
              <article className="kg-evidence" key={evidence.id}>
                <header>
                  <strong>{evidence.document?.filename ?? "来源文档"}</strong>
                  {evidence.document && <span className="chip">v{evidence.document.version}</span>}
                </header>
                {evidence.excerpt && <blockquote>{evidence.excerpt}</blockquote>}
                <footer className="ep-muted">
                  {evidence.page_start ? `第 ${evidence.page_start} 页` : "位置未标注"}
                  {" · 置信度 "}
                  {evidence.confidence.toFixed(2)}
                </footer>
              </article>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}

function BuildsPanel() {
  const [items, setItems] = useState<GraphBuildJob[]>([]);
  const [status, setStatus] = useState("ALL");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    loadBuilds({ status })
      .then((page) => {
        if (!cancelled) setItems(page.items);
      })
      .catch((cause) => {
        if (!cancelled) setError(message(cause));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => { cancelled = true; };
  }, [status]);

  return (
    <section className="panel ep-panel">
      <div className="panel-head">
        <h2>构建任务</h2>
        <select className="ep-inline-select" value={status} onChange={(event) => setStatus(event.target.value)}>
          {["ALL", "PENDING", "RUNNING", "COMPLETED", "FAILED"].map((value) => (
            <option key={value} value={value}>{value}</option>
          ))}
        </select>
      </div>
      {error && <div className="ep-error" role="alert">{error}</div>}
      {loading ? (
        <div className="panel-body ep-loading">加载中…</div>
      ) : items.length === 0 ? (
        <div className="panel-body"><EmptyState title="没有构建任务" description="文档索引完成后会自动写入构建请求。" icon={GRAPH_EMPTY_ICON} /></div>
      ) : (
        <DataTable<GraphBuildJob>
          columns={[
            { key: "document_id", header: "文档", render: (item) => <code>{item.document_id.slice(0, 8)}</code> },
            { key: "document_version", header: "版本", render: (item) => item.document_version ?? "—" },
            { key: "status", header: "状态", render: (item) => <span className="chip">{item.status}</span> },
            { key: "processed", header: "处理 / 错误", render: (item) => `${item.processed_count} / ${item.error_count}` },
            { key: "created_at", header: "创建", render: (item) => fmtTime(item.created_at) },
            { key: "completed_at", header: "完成", render: (item) => fmtTime(item.completed_at) },
          ]}
          rows={items}
          rowKey={(item) => item.id}
        />
      )}
    </section>
  );
}

function AuditPanel() {
  const [items, setItems] = useState<GraphAuditEntry[]>([]);
  const [action, setAction] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    loadAudit({ action: action.trim() || undefined, limit: 100 })
      .then((page) => {
        if (!cancelled) setItems(page.items);
      })
      .catch((cause) => {
        if (!cancelled) setError(message(cause));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => { cancelled = true; };
  }, [action]);

  return (
    <section className="panel ep-panel">
      <div className="panel-head">
        <h2>治理审计</h2>
        <input
          className="ep-inline-select"
          value={action}
          placeholder="按 action 精确过滤"
          onChange={(event) => setAction(event.target.value)}
        />
      </div>
      {error && <div className="ep-error" role="alert">{error}</div>}
      {loading ? (
        <div className="panel-body ep-loading">加载中…</div>
      ) : items.length === 0 ? (
        <div className="panel-body"><EmptyState title="没有审计记录" description="本体变更、实体合并与 ACL 重算会写入这里。" icon={GRAPH_EMPTY_ICON} /></div>
      ) : (
        <DataTable<GraphAuditEntry>
          columns={[
            { key: "action", header: "动作", render: (item) => <code>{item.action}</code> },
            {
              key: "target",
              header: "目标",
              render: (item) => (
                <>
                  {item.target_type} · <code>{item.target_id.slice(0, 8)}</code>
                </>
              ),
            },
            { key: "reason", header: "原因", render: (item) => item.reason || "—" },
            { key: "created_at", header: "时间", render: (item) => fmtTime(item.created_at) },
          ]}
          rows={items}
          rowKey={(item) => item.id}
        />
      )}
    </section>
  );
}
