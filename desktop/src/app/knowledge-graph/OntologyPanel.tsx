/** KG-09 本体管理：版本列表、创建草稿、激活/退役与版本差异。 */
import { useCallback, useEffect, useState } from "react";

import {
  activateOntology,
  createOntology,
  diffOntology,
  loadOntologies,
  loadOntology,
  retireOntology,
} from "./api";
import type { OntologyDetail, OntologyDiff, OntologySummary } from "./types";
import { DataTable } from "../ui";

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

const EMPTY_SCHEMA = '{\n  "entity_types": {},\n  "relation_types": {}\n}';

export function OntologyPanel({ canManage }: { canManage: boolean }) {
  const [list, setList] = useState<OntologySummary[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<OntologyDetail | null>(null);
  const [draft, setDraft] = useState(EMPTY_SCHEMA);
  const [newName, setNewName] = useState("");
  const [activate, setActivate] = useState(true);
  const [reason, setReason] = useState("");
  const [fromVersion, setFromVersion] = useState(1);
  const [toVersion, setToVersion] = useState(1);
  const [diff, setDiff] = useState<OntologyDiff | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadList = useCallback(async () => {
    try {
      const result = await loadOntologies();
      setList(result.ontologies);
      setSelected((current) => current ?? result.ontologies[0]?.name ?? null);
    } catch (cause) {
      setError(`加载本体：${message(cause)}`);
    }
  }, []);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  useEffect(() => {
    if (!selected) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    void loadOntology(selected)
      .then((result) => {
        if (cancelled) return;
        setDetail(result);
        const source = result.versions.find((item) => item.status === "ACTIVE") ?? result.versions[0];
        setDraft(JSON.stringify(source?.schema ?? {}, null, 2));
        setFromVersion(Math.max(1, result.latest_version - 1));
        setToVersion(result.latest_version);
        setDiff(null);
      })
      .catch((cause) => {
        if (!cancelled) setError(`加载本体版本：${message(cause)}`);
      });
    return () => { cancelled = true; };
  }, [selected]);

  async function run(label: string, action: () => Promise<unknown>, reload = true) {
    if (busy) return;
    setBusy(label);
    setError(null);
    try {
      await action();
      if (reload) {
        await loadList();
        if (selected) setDetail(await loadOntology(selected));
        setDiff(null);
      }
    } catch (cause) {
      setError(`${label}：${message(cause)}`);
    } finally {
      setBusy(null);
    }
  }

  function parseDraft(): Record<string, unknown> | null {
    try {
      const value = JSON.parse(draft);
      if (!value || typeof value !== "object" || Array.isArray(value)) {
        setError("本体定义必须是 JSON 对象");
        return null;
      }
      return value as Record<string, unknown>;
    } catch {
      setError("本体定义不是合法 JSON");
      return null;
    }
  }

  async function saveVersion() {
    const name = newName.trim() || selected;
    if (!name) {
      setError("请填写本体名称");
      return;
    }
    const schema = parseDraft();
    if (!schema) return;
    await run("保存本体版本", async () => {
      await createOntology({ name, schema, activate, reason });
      setSelected(name);
      setFormOpen(false);
      setNewName("");
    });
  }

  return (
    <div className="kg-gov-layout">
      <section className="panel ep-panel">
        <div className="panel-head">
          <h2>本体</h2>
          <div className="actions">
            <button className="btn small" type="button" onClick={() => void loadList()}>刷新</button>
            {canManage && (
              <button className="btn small primary" type="button" onClick={() => setFormOpen((value) => !value)}>
                {formOpen ? "取消" : "新建版本"}
              </button>
            )}
          </div>
        </div>
        {error && <div className="ep-error" role="alert">{error}</div>}
        {busy && <div className="ep-busy" role="status">正在处理：{busy}…</div>}
        {list.length === 0 ? (
          <div className="panel-body ep-muted">还没有本体。管理员可创建第一个版本。</div>
        ) : (
          <DataTable<OntologySummary>
            columns={[
              { key: "name", header: "名称", render: (item) => <strong>{item.name}</strong> },
              { key: "active_version", header: "激活", render: (item) => item.active_version ?? "—" },
              { key: "latest_version", header: "最新", render: (item) => item.latest_version },
              { key: "versions", header: "版本数", render: (item) => item.versions },
              { key: "entity_types", header: "实体类型", render: (item) => item.entity_types },
              { key: "relation_types", header: "关系类型", render: (item) => item.relation_types },
              { key: "updated_at", header: "更新", render: (item) => item.updated_at ?? "—" },
            ]}
            rows={list}
            rowKey={(item) => item.name}
            rowClassName={(item) => (item.name === selected ? "kg-selected-row" : undefined)}
            onRowClick={(item) => setSelected(item.name)}
          />
        )}
      </section>

      {formOpen && canManage && (
        <section className="panel ep-panel">
          <div className="panel-head"><h2>新的本体版本</h2></div>
          <div className="panel-body kg-form-body">
            <label className="ep-field">
              <span>本体名称</span>
              <input value={newName} onChange={(event) => setNewName(event.target.value)}
                placeholder={selected ?? "ipx-core"} />
            </label>
            <label className="ep-field">
              <span>定义（JSON）</span>
              <textarea rows={10} value={draft} spellCheck={false}
                onChange={(event) => setDraft(event.target.value)} />
            </label>
            <label className="ep-check">
              <input type="checkbox" checked={activate} onChange={(event) => setActivate(event.target.checked)} />
              保存后立即激活
            </label>
            <label className="ep-field">
              <span>变更原因</span>
              <input value={reason} onChange={(event) => setReason(event.target.value)} />
            </label>
            <div className="ep-form-actions">
              <button className="btn primary" type="button" disabled={Boolean(busy)} onClick={() => void saveVersion()}>
                保存版本
              </button>
            </div>
          </div>
        </section>
      )}

      {detail && (
        <section className="panel ep-panel">
          <div className="panel-head">
            <h2>{detail.name} · 版本</h2>
            <span className="chip">激活 {detail.active_version ?? "无"}</span>
          </div>
          <DataTable<OntologyDetail["versions"][number]>
            columns={[
              { key: "version", header: "版本", render: (version) => `v${version.version}` },
              { key: "status", header: "状态", render: (version) => <span className="chip">{version.status}</span> },
              { key: "created_at", header: "创建", render: (version) => version.created_at ?? "—" },
              {
                key: "actions",
                header: "操作",
                render: (version) => (
                  <>
                    {canManage && version.status !== "ACTIVE" && (
                      <button className="btn small" type="button" disabled={Boolean(busy)}
                        onClick={() => void run(`激活 v${version.version}`, () => activateOntology(detail.name, version.version, reason))}>
                        激活
                      </button>
                    )}
                    {canManage && version.status === "ACTIVE" && (
                      <button className="btn small danger" type="button" disabled={Boolean(busy)}
                        onClick={() => void run(`退役 v${version.version}`, () => retireOntology(detail.name, version.version, reason))}>
                        退役
                      </button>
                    )}
                  </>
                ),
              },
            ]}
            rows={detail.versions}
            rowKey={(version) => version.id}
          />
          <div className="panel-body kg-form-body">
            <label className="ep-field">
              <span>操作原因</span>
              <input value={reason} onChange={(event) => setReason(event.target.value)} />
            </label>
            <div className="ep-inline-form">
              <label className="ep-field">
                <span>从</span>
                <input type="number" min={1} value={fromVersion}
                  onChange={(event) => setFromVersion(Number(event.target.value))} />
              </label>
              <label className="ep-field">
                <span>到</span>
                <input type="number" min={1} value={toVersion}
                  onChange={(event) => setToVersion(Number(event.target.value))} />
              </label>
              <button className="btn small" type="button" disabled={Boolean(busy)}
                onClick={() => void run("比较版本", async () => setDiff(await diffOntology(detail.name, fromVersion, toVersion)), false)}>
                比较版本
              </button>
            </div>
            {diff && <pre className="doc-code kg-json">{JSON.stringify(diff.diff, null, 2)}</pre>}
          </div>
        </section>
      )}
    </div>
  );
}
