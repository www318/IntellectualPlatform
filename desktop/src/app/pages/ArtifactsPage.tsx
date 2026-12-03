import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import type { Artifact, ArtifactDetail, ArtifactDownload } from "../../types";
import { fmtBytes, fmtTime, toast } from "../../ui";
import { client } from "../api";

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function jsonPreview(value: unknown, limit = 400): string {
  if (value === null || value === undefined || value === "") return "—";
  try {
    const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
    return text.length > limit ? `${text.slice(0, limit)}…` : text;
  } catch {
    return "—";
  }
}

function emptyState(title: string, hint: string) {
  return <div className="empty">
    <div className="empty-mark">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7"><path d="M4 6h16M4 12h16M4 18h10" /></svg>
    </div>
    <strong>{title}</strong>
    <p>{hint}</p>
  </div>;
}

export function ArtifactsPage() {
  const [list, setList] = useState<Artifact[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ArtifactDetail | null>(null);
  const [filter, setFilter] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const listRequestId = useRef(0);
  const detailRequestId = useRef(0);
  const selectedIdRef = useRef(selectedId);
  selectedIdRef.current = selectedId;

  const loadList = useCallback(async () => {
    const request = ++listRequestId.current;
    setLoading(true);
    setError(null);
    try {
      const rows = await client.request<Artifact[]>(
        `/artifacts${filter ? `?artifact_key=${encodeURIComponent(filter)}` : ""}`,
      );
      if (request !== listRequestId.current) return;
      setList(rows);
      const selected = selectedIdRef.current;
      const nextId = selected && rows.some((item) => item.id === selected) ? selected : rows[0]?.id ?? null;
      setSelectedId(nextId);
      if (!nextId) setDetail(null);
    } catch (cause) {
      if (request === listRequestId.current) setError(messageOf(cause));
    } finally {
      if (request === listRequestId.current) setLoading(false);
    }
  }, [filter]);

  const loadDetail = useCallback(async (artifactId: string) => {
    const request = ++detailRequestId.current;
    try {
      const value = await client.request<ArtifactDetail>(`/artifacts/${encodeURIComponent(artifactId)}`);
      if (request === detailRequestId.current) setDetail(value);
    } catch (cause) {
      if (request === detailRequestId.current) {
        setDetail(null);
        setError(messageOf(cause));
      }
    }
  }, []);

  useEffect(() => {
    void loadList();
    return () => { listRequestId.current += 1; };
  }, [loadList, refreshKey]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    void loadDetail(selectedId);
    return () => { detailRequestId.current += 1; };
  }, [selectedId, refreshKey, loadDetail]);

  function applyFilter(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = String(new FormData(event.currentTarget).get("key") ?? "").trim();
    setFilter(value);
    setRefreshKey((current) => current + 1);
  }

  async function publishArtifact(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    const file = fields.get("file");
    if (!(file instanceof File) || !file.name) {
      toast("请选择要发布的文件", "error");
      return;
    }
    const form = new FormData();
    form.append("file", file);
    const name = String(fields.get("name") ?? "").trim();
    const artifactKey = String(fields.get("artifact_key") ?? "").trim();
    const mediaType = String(fields.get("media_type") ?? "").trim();
    if (name) form.append("name", name);
    if (artifactKey) form.append("artifact_key", artifactKey);
    if (mediaType) form.append("media_type", mediaType);
    setBusy("发布产物");
    setError(null);
    try {
      const created = await client.request<Artifact>("/artifacts", { method: "POST", form });
      setFormOpen(false);
      setSelectedId(created.id);
      setRefreshKey((current) => current + 1);
      toast("产物已发布", "ok");
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  async function publishVersion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !detail) return;
    const fields = new FormData(event.currentTarget);
    const artifactId = String(fields.get("artifact_id") ?? "").trim();
    const file = fields.get("file");
    if (!artifactId || !(file instanceof File) || !file.name) {
      toast("请选择新版本文件", "error");
      return;
    }
    const form = new FormData();
    form.append("file", file);
    const name = String(fields.get("name") ?? "").trim();
    if (name) form.append("name", name);
    setBusy("发布新版本");
    setError(null);
    try {
      await client.request<Artifact>(`/artifacts/${encodeURIComponent(artifactId)}/versions`, {
        method: "POST",
        form,
      });
      setRefreshKey((current) => current + 1);
      toast("新版本已发布", "ok");
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  async function downloadArtifact(artifactId: string) {
    if (busy) return;
    setBusy("下载产物");
    try {
      const info = await client.request<ArtifactDownload>(
        `/artifacts/${encodeURIComponent(artifactId)}/download`,
      );
      if (!window.open(info.download_url, "_blank")) {
        const anchor = document.createElement("a");
        anchor.href = info.download_url;
        anchor.download = info.filename;
        anchor.click();
      }
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="view active" data-panel="artifacts">
      <header className="page-head">
        <div><h1>交付产物</h1><p>发布、版本化与下载 Agent 产出的文件，保留发布事件与校验信息。</p></div>
        <div className="actions">
          <button className="btn" type="button" onClick={() => setRefreshKey((current) => current + 1)}>刷新</button>
          <button className="btn primary" type="button" onClick={() => setFormOpen((current) => !current)}>
            {formOpen ? "取消发布" : "＋ 发布产物"}
          </button>
        </div>
      </header>

      {error && <div className="ep-error" role="alert">{error}</div>}
      {busy && <div className="ep-busy" role="status">正在处理：{busy}…</div>}

      {formOpen && (
        <form className="ep-form" onSubmit={publishArtifact}>
          <label className="ep-field"><span>文件</span><input type="file" name="file" required /></label>
          <label className="ep-field"><span>名称</span><input name="name" placeholder="默认使用文件名" /></label>
          <label className="ep-field"><span>产物键</span><input name="artifact_key" placeholder="report.daily" spellCheck={false} /></label>
          <label className="ep-field"><span>媒体类型</span><input name="media_type" placeholder="自动识别" spellCheck={false} /></label>
          <div className="ep-form-actions">
            <button className="btn primary" type="submit" disabled={Boolean(busy)}>上传并发布</button>
          </div>
        </form>
      )}

      <form className="ep-filter" onSubmit={applyFilter}>
        <input name="key" defaultValue={filter} placeholder="按 artifact_key 过滤" />
        <button className="btn" type="submit">筛选</button>
      </form>

      {loading && list.length === 0 ? (
        <section className="panel"><div className="panel-body ep-loading">加载中…</div></section>
      ) : (
        <div className="ep-split wide-left">
          <section className="panel ep-list">
            <div className="panel-head"><h2>产物</h2><span className="more">{list.length}</span></div>
            {list.length === 0 ? (
              <div className="panel-body">{emptyState("还没有交付产物", "上传文件后即可在此版本化与下载")}</div>
            ) : (
              <div className="ep-table-wrap">
                <table className="ep-table">
                  <thead><tr><th>名称</th><th>产物键</th><th>类型</th><th>大小</th><th>发布时间</th></tr></thead>
                  <tbody>
                    {list.map((artifact) => (
                      <tr key={artifact.id} className={artifact.id === selectedId ? "is-active" : ""}>
                        <td>
                          <button className="ep-link" type="button" onClick={() => setSelectedId(artifact.id)}>
                            {artifact.name}
                          </button>
                          <div className="ep-muted">{artifact.filename} · v{artifact.version}</div>
                        </td>
                        <td><code>{artifact.artifact_key || "—"}</code></td>
                        <td>{artifact.media_type}</td>
                        <td>{fmtBytes(artifact.size_bytes)}</td>
                        <td>{fmtTime(artifact.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          <section className="panel ep-detail">
            {!detail ? (
              <div className="ep-detail-body ep-muted">选择产物查看版本与事件</div>
            ) : (
              <div className="ep-detail-body">
                <div className="ep-detail-title"><h2>{detail.name}</h2><span className="chip">v{detail.version}</span></div>
                <div className="ep-meta">{detail.filename} · {fmtBytes(detail.size_bytes)} · {detail.media_type}</div>
                <div className="ep-meta">SHA256 <code>{detail.sha256.slice(0, 16)}…</code></div>
                <div className="ep-actions">
                  <button className="btn primary" type="button" disabled={Boolean(busy)} onClick={() => void downloadArtifact(detail.id)}>下载</button>
                </div>
                <form className="ep-form" onSubmit={publishVersion}>
                  <input type="hidden" name="artifact_id" value={detail.id} />
                  <label className="ep-field"><span>新版本文件</span><input type="file" name="file" required /></label>
                  <label className="ep-field"><span>名称</span><input name="name" placeholder="默认使用文件名" /></label>
                  <div className="ep-form-actions">
                    <button className="btn" type="submit" disabled={Boolean(busy)}>发布新版本</button>
                  </div>
                </form>
                <section className="panel ep-panel">
                  <div className="panel-head"><h2>版本</h2></div>
                  {(detail.versions ?? []).length === 0 ? (
                    <p className="ep-muted">只有一个版本</p>
                  ) : (
                    <div className="ep-table-wrap">
                      <table className="ep-table">
                        <thead><tr><th>版本</th><th>文件</th><th>大小</th><th>创建时间</th></tr></thead>
                        <tbody>
                          {(detail.versions ?? []).map((version) => (
                            <tr key={version.id}>
                              <td>v{version.version}</td>
                              <td>{version.filename}</td>
                              <td>{fmtBytes(version.size_bytes)}</td>
                              <td>{fmtTime(version.created_at)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
                <section className="panel ep-panel">
                  <div className="panel-head"><h2>事件</h2></div>
                  {(detail.events ?? []).length === 0 ? (
                    <p className="ep-muted">暂无事件</p>
                  ) : (
                    <div className="ep-table-wrap">
                      <table className="ep-table">
                        <thead><tr><th>事件</th><th>操作者</th><th>时间</th><th>详情</th></tr></thead>
                        <tbody>
                          {(detail.events ?? []).map((event, index) => (
                            <tr key={`${event.event}-${index}`}>
                              <td>{event.event}</td>
                              <td>{event.actor_user_id || "系统"}</td>
                              <td>{fmtTime(event.created_at)}</td>
                              <td><code>{jsonPreview(event.detail, 160)}</code></td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
              </div>
            )}
          </section>
        </div>
      )}
    </section>
  );
}
