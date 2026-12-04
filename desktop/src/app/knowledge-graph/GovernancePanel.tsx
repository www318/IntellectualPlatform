/** KG-09 实体治理：合并候选、手动合并、撤销、别名与关系证据审核。 */
import { useCallback, useEffect, useState } from "react";

import {
  addEntityAlias,
  createMerge,
  decideMergeCandidate,
  loadEntityAliases,
  loadMergeCandidates,
  loadMergeEvents,
  loadRelationship,
  refreshMergeCandidates,
  removeEntityAlias,
  reviewRelationshipEvidence,
  undoMerge,
} from "./api";
import type { EntityAlias, GraphRelationship, MergeCandidate, MergeEvent } from "./types";
import { DataTable } from "../ui";

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

export function GovernancePanel() {
  const [candidates, setCandidates] = useState<MergeCandidate[]>([]);
  const [events, setEvents] = useState<MergeEvent[]>([]);
  const [reason, setReason] = useState("");
  const [target, setTarget] = useState("");
  const [source, setSource] = useState("");
  const [aliasEntity, setAliasEntity] = useState("");
  const [aliases, setAliases] = useState<EntityAlias[]>([]);
  const [aliasName, setAliasName] = useState("");
  const [aliasDocument, setAliasDocument] = useState("");
  const [relationId, setRelationId] = useState("");
  const [relationship, setRelationship] = useState<GraphRelationship | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadLists = useCallback(async () => {
    try {
      const [pending, history] = await Promise.all([
        loadMergeCandidates("PENDING"),
        loadMergeEvents(),
      ]);
      setCandidates(pending.candidates);
      setEvents(history.events);
    } catch (cause) {
      setError(`加载治理数据：${message(cause)}`);
    }
  }, []);

  useEffect(() => {
    void loadLists();
  }, [loadLists]);

  async function run(label: string, action: () => Promise<unknown>) {
    if (busy) return;
    setBusy(label);
    setError(null);
    try {
      await action();
      await loadLists();
    } catch (cause) {
      setError(`${label}：${message(cause)}`);
    } finally {
      setBusy(null);
    }
  }

  async function loadAliases(entityId: string) {
    if (!entityId.trim()) return;
    setBusy("加载别名");
    setError(null);
    try {
      const result = await loadEntityAliases(entityId.trim());
      setAliasEntity(entityId.trim());
      setAliases(result.aliases);
    } catch (cause) {
      setError(`加载别名：${message(cause)}`);
    } finally {
      setBusy(null);
    }
  }

  async function loadRelation(id: string) {
    if (!id.trim()) return;
    setBusy("加载关系");
    setError(null);
    try {
      setRelationship(await loadRelationship(id.trim()));
    } catch (cause) {
      setError(`加载关系：${message(cause)}`);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="kg-gov-layout">
      {error && <div className="ep-error" role="alert">{error}</div>}
      {busy && <div className="ep-busy" role="status">正在处理：{busy}…</div>}

      <section className="panel ep-panel">
        <div className="panel-head">
          <h2>合并候选</h2>
          <div className="actions">
            <button className="btn small" type="button" disabled={Boolean(busy)}
              onClick={() => void run("刷新候选", () => refreshMergeCandidates(50))}>
              重新检测
            </button>
          </div>
        </div>
        {candidates.length === 0 ? (
          <div className="panel-body ep-muted">没有待审候选。点击「重新检测」按规范化包含关系生成。</div>
        ) : (
          <DataTable<MergeCandidate>
            columns={[
              { key: "source_name", header: "源实体", render: (item) => item.source_name },
              { key: "target_name", header: "目标实体", render: (item) => item.target_name },
              { key: "reason", header: "依据", cellClassName: "ep-muted", render: (item) => item.reason },
              { key: "score", header: "分数", render: (item) => item.score.toFixed(2) },
              {
                key: "actions",
                header: "操作",
                cellClassName: "ep-actions-cell",
                render: (item) => (
                  <>
                    <button className="btn small primary" type="button" disabled={Boolean(busy)}
                      onClick={() => void run("批准合并", () => decideMergeCandidate(item.id, true, reason))}>
                      批准
                    </button>
                    <button className="btn small" type="button" disabled={Boolean(busy)}
                      onClick={() => void run("拒绝合并", () => decideMergeCandidate(item.id, false, reason))}>
                      拒绝
                    </button>
                  </>
                ),
              },
            ]}
            rows={candidates}
            rowKey={(item) => item.id}
          />
        )}
        <div className="panel-body kg-form-body">
          <label className="ep-field">
            <span>决策原因</span>
            <input value={reason} onChange={(event) => setReason(event.target.value)} placeholder="用于审计记录" />
          </label>
        </div>
      </section>

      <section className="panel ep-panel">
        <div className="panel-head"><h2>手动合并</h2></div>
        <div className="panel-body kg-form-body">
          <div className="ep-grid-2">
            <label className="ep-field">
              <span>目标实体 id（保留）</span>
              <input value={target} onChange={(event) => setTarget(event.target.value)} />
            </label>
            <label className="ep-field">
              <span>源实体 id（并入后标记 MERGED）</span>
              <input value={source} onChange={(event) => setSource(event.target.value)} />
            </label>
          </div>
          <div className="ep-form-actions">
            <button className="btn primary" type="button" disabled={Boolean(busy) || !target || !source}
              onClick={() => void run("执行合并", () => createMerge(target.trim(), source.trim(), reason))}>
              执行合并
            </button>
          </div>
        </div>
      </section>

      <section className="panel ep-panel">
        <div className="panel-head"><h2>合并事件</h2></div>
        {events.length === 0 ? (
          <div className="panel-body ep-muted">还没有合并记录。</div>
        ) : (
          <DataTable<MergeEvent>
            columns={[
              { key: "action", header: "动作", render: (event) => <span className="chip">{event.action}</span> },
              { key: "route", header: "源 → 目标", render: (event) => `${event.source_name} → ${event.target_name}` },
              { key: "reason", header: "原因", cellClassName: "ep-muted", render: (event) => event.reason || "—" },
              { key: "created_at", header: "时间", render: (event) => event.created_at ?? "—" },
              {
                key: "actions",
                header: "操作",
                render: (event) => (
                  event.action === "MERGE" && !event.undone_at ? (
                    <button className="btn small danger" type="button" disabled={Boolean(busy)}
                      onClick={() => void run("撤销合并", () => undoMerge(event.id, reason))}>
                      撤销
                    </button>
                  ) : null
                ),
              },
            ]}
            rows={events}
            rowKey={(event) => event.id}
          />
        )}
      </section>

      <section className="panel ep-panel">
        <div className="panel-head"><h2>别名管理</h2></div>
        <div className="panel-body kg-form-body">
          <div className="ep-inline-form">
            <label className="ep-field">
              <span>实体 id</span>
              <input value={aliasEntity} onChange={(event) => setAliasEntity(event.target.value)} />
            </label>
            <button className="btn small" type="button" disabled={Boolean(busy)}
              onClick={() => void loadAliases(aliasEntity)}>加载别名</button>
          </div>
          {aliases.length > 0 && (
            <DataTable<EntityAlias>
              columns={[
                { key: "alias", header: "别名", render: (item) => item.alias },
                { key: "status", header: "状态", render: (item) => <span className="chip">{item.status}</span> },
                {
                  key: "documents",
                  header: "来源文档",
                  render: (item) => item.documents.map((doc) => doc.filename).join("、") || "无来源",
                },
                {
                  key: "actions",
                  header: "操作",
                  render: (item) => (
                    <button className="btn small danger" type="button" disabled={Boolean(busy)}
                      onClick={() => void run("移除别名", async () => {
                        await removeEntityAlias(aliasEntity, item.alias);
                        await loadAliases(aliasEntity);
                      })}>
                      移除
                    </button>
                  ),
                },
              ]}
              rows={aliases}
              rowKey={(item) => item.alias}
            />
          )}
          <div className="ep-inline-form">
            <label className="ep-field">
              <span>新别名</span>
              <input value={aliasName} onChange={(event) => setAliasName(event.target.value)} />
            </label>
            <label className="ep-field">
              <span>来源文档 id（可选）</span>
              <input value={aliasDocument} onChange={(event) => setAliasDocument(event.target.value)} />
            </label>
            <button className="btn small primary" type="button"
              disabled={Boolean(busy) || !aliasEntity.trim() || !aliasName.trim()}
              onClick={() => void run("新增别名", async () => {
                await addEntityAlias(aliasEntity.trim(), {
                  alias: aliasName.trim(),
                  source_document_id: aliasDocument.trim() || undefined,
                  reason,
                });
                setAliasName("");
                setAliasDocument("");
                await loadAliases(aliasEntity);
              })}>
              新增别名
            </button>
          </div>
        </div>
      </section>

      <section className="panel ep-panel">
        <div className="panel-head"><h2>关系审核</h2></div>
        <div className="panel-body kg-form-body">
          <div className="ep-inline-form">
            <label className="ep-field">
              <span>关系 id</span>
              <input value={relationId} onChange={(event) => setRelationId(event.target.value)} />
            </label>
            <button className="btn small" type="button" disabled={Boolean(busy)}
              onClick={() => void loadRelation(relationId)}>加载关系</button>
          </div>
          {relationship && (
            <div className="kg-review">
              <div className="kg-review-head">
                <strong>{relationship.source.label} → {relationship.target.label}</strong>
                <span className="chip">{relationship.type}</span>
                <span className="chip">{relationship.status}</span>
              </div>
              {relationship.evidence.length === 0 ? (
                <p className="ep-muted">没有 ACTIVE 证据；可通过「通过」恢复已撤回证据。</p>
              ) : (
                relationship.evidence.map((item) => (
                  <div className="kg-review-row" key={item.id}>
                    <span>
                      {item.document?.filename ?? item.document_id}
                      {item.excerpt ? ` · ${item.excerpt}` : ""}
                    </span>
                    <span className="actions">
                      <button className="btn small" type="button" disabled={Boolean(busy)}
                        onClick={() => void run("通过证据", async () => {
                          await reviewRelationshipEvidence(relationship.id, {
                            evidence_id: item.id, action: "approve", reason,
                          });
                          await loadRelation(relationship.id);
                        })}>
                        通过
                      </button>
                      <button className="btn small danger" type="button" disabled={Boolean(busy)}
                        onClick={() => void run("撤回证据", async () => {
                          await reviewRelationshipEvidence(relationship.id, {
                            evidence_id: item.id, action: "retract", reason,
                          });
                          await loadRelation(relationship.id);
                        })}>
                        撤回
                      </button>
                    </span>
                  </div>
                ))
              )}
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
