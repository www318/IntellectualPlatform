import { useCallback, useEffect, useRef, useState } from "react";

import type { KnowledgeBase, KnowledgeDocument, KnowledgeQueryResult } from "../../types";
import { documentStatusMeta, fmtBytes, fmtTime } from "../../ui";
import { client } from "../api";
import { Button, EmptyState, ErrorState, Input, LoadingState, PageHead } from "../ui";
import { ContextWorkspaceNav } from "../ContextWorkspaceNav";

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function documentStatusChip(status: string) {
  const { label, tone } = documentStatusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
}

/**
 * 知识库。
 *
 * 上传不在这里：知识库视图本身没有 file input，导入走连接器/文档管道。
 * 本页负责知识库切换、文档列表、文档选中与一次混合检索（含耗时）。
 *
 * 检索框不做逐键受控，点击检索时读输入框当前值回写状态。
 */
export function KnowledgePage() {
  const [kbs, setKbs] = useState<KnowledgeBase[]>([]);
  const [kbId, setKbId] = useState("");
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedDocId, setSelectedDocId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [querying, setQuerying] = useState(false);
  const [result, setResult] = useState<KnowledgeQueryResult | null>(null);
  const [queryError, setQueryError] = useState<string | null>(null);
  const [elapsedMs, setElapsedMs] = useState<number | null>(null);
  const [docDetail, setDocDetail] = useState<Record<string, unknown> | null>(null);
  const [docDetailLoading, setDocDetailLoading] = useState(false);
  const [docDetailError, setDocDetailError] = useState<string | null>(null);
  const [docNotice, setDocNotice] = useState("");
  const [docBusy, setDocBusy] = useState(false);
  const startedAt = useRef(0);

  const loadDocuments = useCallback(async (id: string, alive: () => boolean = () => true) => {
    if (!id) {
      setDocuments([]);
      return;
    }
    setLoading(true);
    try {
      const rows = await client.request<KnowledgeDocument[]>(
        `/knowledge-bases/${encodeURIComponent(id)}/documents`,
      );
      if (alive()) {
        setDocuments(rows);
        setError(null);
      }
    } catch (cause) {
      if (alive()) setError(messageOf(cause));
    } finally {
      if (alive()) setLoading(false);
    }
  }, []);

  const loadBases = useCallback(async (alive: () => boolean = () => true) => {
    setLoading(true);
    try {
      const list = await client.request<KnowledgeBase[]>("/knowledge-bases");
      if (!alive()) return;
      setKbs(list);
      setKbId((current) => current || list[0]?.id || "");
      setError(null);
    } catch (cause) {
      if (alive()) setError(messageOf(cause));
    } finally {
      if (alive()) setLoading(false);
    }
  }, []);

  useEffect(() => {
    let live = true;
    void loadBases(() => live);
    return () => {
      live = false;
    };
  }, [loadBases]);

  useEffect(() => {
    let live = true;
    void loadDocuments(kbId, () => live);
    return () => {
      live = false;
    };
  }, [kbId, loadDocuments]);

  useEffect(() => {
    if (!selectedDocId) {
      setDocDetail(null);
      setDocDetailError(null);
      return;
    }
    let live = true;
    setDocDetailLoading(true);
    setDocDetailError(null);
    setDocNotice("");
    client
      .request<Record<string, unknown>>(`/documents/${encodeURIComponent(selectedDocId)}`)
      .then((payload) => {
        if (live) setDocDetail(payload);
      })
      .catch((cause) => {
        if (live) {
          setDocDetail(null);
          setDocDetailError(messageOf(cause));
        }
      })
      .finally(() => {
        if (live) setDocDetailLoading(false);
      });
    return () => {
      live = false;
    };
  }, [selectedDocId]);

  async function reindexSelected() {
    if (!selectedDocId || docBusy) return;
    setDocBusy(true);
    setDocNotice("");
    try {
      const result = await client.request<{ status?: string }>(
        `/documents/${encodeURIComponent(selectedDocId)}/reindex`,
        { method: "POST" },
      );
      setDocNotice(`已提交重新索引：${result.status ?? "queued"}`);
      await loadDocuments(kbId);
    } catch (cause) {
      setDocNotice(`重新索引失败：${messageOf(cause)}`);
    } finally {
      setDocBusy(false);
    }
  }

  function docDetailBlock() {
    if (!selectedDocId) return null;
    const detail = docDetail;
    return (
      <section className="panel knowledge-doc-detail">
        <div className="panel-head">
          <h2>选中文档</h2>
          <span className="more">
            <button type="button" className="link-btn" onClick={() => setSelectedDocId(null)}>
              关闭
            </button>
          </span>
        </div>
        {docDetailError ? (
          <div className="panel-body">
            <ErrorState message={docDetailError} retry={() => setSelectedDocId(selectedDocId)} />
          </div>
        ) : docDetailLoading ? (
          <div className="panel-body">
            <LoadingState label="正在读取文档详情" rows={3} />
          </div>
        ) : !detail ? (
          <div className="panel-body">
            <EmptyState title="没有文档详情" description="服务端没有返回该文档记录。" />
          </div>
        ) : (
          <div className="panel-body">
            <dl className="cw-doc-kv">
              <dt>文件</dt>
              <dd>{String(detail.filename ?? "—")}</dd>
              <dt>状态</dt>
              <dd>{documentStatusChip(String(detail.status ?? ""))}</dd>
              <dt>媒体类型</dt>
              <dd>{String(detail.media_type ?? "—")}</dd>
              <dt>大小</dt>
              <dd>{fmtBytes(Number(detail.byte_size) || 0)}</dd>
              <dt>版本</dt>
              <dd>v{Number(detail.version) || 0}</dd>
              <dt>分块</dt>
              <dd>{detail.chunk_count == null ? "—" : String(detail.chunk_count)}</dd>
              <dt>校验和</dt>
              <dd>
                <code>{String(detail.checksum ?? "—")}</code>
              </dd>
              <dt>创建时间</dt>
              <dd>{detail.created_at ? fmtTime(String(detail.created_at)) : "—"}</dd>
              {detail.index_error ? (
                <>
                  <dt>索引错误</dt>
                  <dd className="cw-error">{String(detail.index_error)}</dd>
                </>
              ) : null}
              <dt>ACL</dt>
              <dd>需要管理员权限，本页不自动读取；未展示不代表无限制。</dd>
            </dl>
            {detail.metadata && typeof detail.metadata === "object" ? (
              <details className="cw-doc-meta">
                <summary>文档元数据</summary>
                <pre>{JSON.stringify(detail.metadata, null, 2)}</pre>
              </details>
            ) : null}
            <div className="ep-form-actions">
              <Button onClick={() => void reindexSelected()} disabled={docBusy}>
                {docBusy ? "提交中…" : "重新索引"}
              </Button>
              <span className="cw-note-inline">
                重建索引会走真实文档管道；失败原因以服务端返回为准。
              </span>
            </div>
            {docNotice ? <p className="cw-notice">{docNotice}</p> : null}
          </div>
        )}
      </section>
    );
  }

  async function search() {
    if (!kbId || querying) return;
    const question = query.trim();
    if (!question) return;
    setQuerying(true);
    setQueryError(null);
    startedAt.current = performance.now();
    try {
      const payload = await client.request<KnowledgeQueryResult>(
        `/knowledge-bases/${encodeURIComponent(kbId)}/query`,
        { method: "POST", body: { question, limit: 5 } },
      );
      setResult(payload);
      setElapsedMs(Math.round(performance.now() - startedAt.current));
    } catch (cause) {
      setResult(null);
      setQueryError(messageOf(cause));
    } finally {
      setQuerying(false);
    }
  }

  const kb = kbs.find((item) => item.id === kbId) ?? null;

  function citationList(value: KnowledgeQueryResult) {
    if (value.citations.length === 0) {
      return <div className="muted-box cite-empty">没有命中片段：试试换一个问法，或在 Web 端确认文档已完成索引</div>;
    }
    return (
      <div className="cite-list">
        {value.citations.map((item, index) => {
          const score = typeof item.score === "number" ? item.score.toFixed(2) : "";
          const body = (
            <>
              <div className="cite-top">
                <strong>{item.filename}</strong>
                {score ? <span className="score">相关度 {score}</span> : null}
              </div>
              <p>{item.text.slice(0, 220)}{item.text.length > 220 ? "…" : ""}</p>
            </>
          );
          return item.document_id ? (
            <button
              key={`${item.document_id}-${index}`}
              className="cite-card"
              type="button"
              title="在文档列表中定位"
              onClick={() => setSelectedDocId(item.document_id ?? null)}
            >
              {body}
            </button>
          ) : (
            <div key={`cite-${index}`} className="cite-card">{body}</div>
          );
        })}
      </div>
    );
  }

  function resultBlock() {
    if (queryError) {
      return (
        <div className="knowledge-result">
          <ErrorState title="检索失败" message={queryError} retry={() => void search()} />
        </div>
      );
    }
    if (!result) return null;
    return (
      <div className="knowledge-result">
        <div className="result-head">
          <span className="chip brand">{result.mode || "混合检索"}</span>
          <span className="result-q">{result.question}</span>
          {elapsedMs !== null ? <span className="ms">耗时 {elapsedMs}ms</span> : null}
        </div>
        <div className="answer">
          {(result.answer || "（没有返回答案）").split(/\n{1,}/).filter(Boolean).map((line, index) => (
            <p key={index}>{line}</p>
          ))}
        </div>
        {citationList(result)}
      </div>
    );
  }

  function docTable() {
    if (loading) {
      return <div className="panel-body"><LoadingState label="正在读取文档列表" rows={4} /></div>;
    }
    if (error) {
      return (
        <div className="panel-body">
          <ErrorState message={error} retry={() => void loadDocuments(kbId)} />
        </div>
      );
    }
    if (documents.length === 0) {
      return (
        <div className="panel-body">
          <EmptyState title="还没有文档" description="在 Web 端上传 PDF、TXT 或 Markdown 后，会在这里看到索引状态与分块数" />
        </div>
      );
    }
    return (
      <table className="tbl">
        <thead>
          <tr>
            <th>文件</th>
            <th>状态</th>
            <th className="num">分块</th>
            <th className="num">大小</th>
            <th className="num col-doc-version">版本</th>
            <th className="num col-doc-time">上传时间</th>
          </tr>
        </thead>
        <tbody>
          {documents.map((doc) => {
            const meta = documentStatusMeta(doc.status);
            return (
              <tr
                key={doc.id}
                className={`kdoc-row${doc.id === selectedDocId ? " selected" : ""}`}
                title={`${meta.label}${doc.index_error ? `：${doc.index_error}` : ""}`}
                onClick={() => setSelectedDocId(doc.id)}
              >
                <td>
                  <button
                    className="doc-name doc-name-button"
                    type="button"
                    aria-pressed={doc.id === selectedDocId}
                    onClick={(event) => {
                      event.stopPropagation();
                      setSelectedDocId(doc.id);
                    }}
                  >
                    {doc.filename}
                  </button>
                  <div className="doc-sub">{doc.media_type || "未知类型"}</div>
                </td>
                <td>{documentStatusChip(doc.status)}</td>
                <td className="num">{doc.chunk_count ?? "—"}</td>
                <td className="num">{fmtBytes(doc.byte_size)}</td>
                <td className="num col-doc-version">v{doc.version}</td>
                <td className="num col-doc-time">{fmtTime(doc.created_at)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    );
  }

  return (
    <section className="view active" data-panel="knowledge">
      <PageHead
        title="知识库"
        description="浏览文档、查看索引状态，并在当前知识库中做带引用的混合检索。"
        actions={<>
          <Button
            onClick={() => {
              void loadBases();
              void loadDocuments(kbId);
            }}
          >
            刷新
          </Button>
        </>}
      />

      <ContextWorkspaceNav active="knowledge" />

      {kbs.length === 0 ? (
        <section className="panel">
          <div className="panel-body">
            <EmptyState title="还没有知识库" description="知识库与文档在 Web 端管理；创建并完成索引后，桌面端会同步显示" />
          </div>
        </section>
      ) : (
        <div className="knowledge-body">
          <aside className="panel kb-rail">
            <div className="chat-rail-head">知识库</div>
            <div className="kb-list">
              {kbs.map((item) => (
                <button
                  key={item.id}
                  className={`kb-item${item.id === kbId ? " active" : ""}`}
                  type="button"
                  aria-current={item.id === kbId ? "true" : undefined}
                  onClick={() => {
                    setKbId(item.id);
                    setResult(null);
                    setSelectedDocId(null);
                  }}
                >
                  <span className="kb-icon">
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
                      <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v18H6.5A2.5 2.5 0 0 0 4 23V5.5Z" />
                    </svg>
                  </span>
                  <span className="kb-meta">
                    <strong>{item.name}</strong>
                    <small>{item.document_count} 篇文档</small>
                  </span>
                </button>
              ))}
            </div>
          </aside>

          <div className="knowledge-main">
            <section className="panel">
              <div className="knowledge-kb-head">
                <div className="knowledge-kb-head-main">
                  <h2>{kb?.name ?? "选择一个知识库"}</h2>
                  <p>{kb?.description || "未填写描述"}</p>
                </div>
                <span className="chip">{kb?.document_count ?? documents.length} 篇文档</span>
              </div>
              <div className="knowledge-search">
                <Input
                  id="knowledge-query"
                  aria-label="检索问题"
                  spellCheck={false}
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder={kb ? `在「${kb.name}」中检索……` : "先选择知识库"}
                  disabled={!kb}
                />
                <Button
                  variant="primary"
                  loading={querying}
                  disabled={!kb}
                  onClick={() => void search()}
                >
                  检索
                </Button>
              </div>
              {resultBlock()}
            </section>

            <section className="panel knowledge-docs">
              <div className="panel-head"><h2>文档</h2><span className="more">索引状态 · 分块 · 版本</span></div>
              {docTable()}
            </section>

            {docDetailBlock()}

            <p className="table-foot">文档按当前账号的 ACL 过滤 · 索引失败的文档可在选中文档面板重新索引</p>
          </div>
        </div>
      )}
    </section>
  );
}
