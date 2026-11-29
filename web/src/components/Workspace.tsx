import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { api, session } from "../api";
import { fileBadge, formatBytes } from "../lib/format";
import type { DocumentItem, KnowledgeBase } from "../types";
import { Icon } from "./Icon";
import { KnowledgeBaseDetail } from "./KnowledgeBaseDetail";
import type { Notify } from "./Toast";

interface Props {
  knowledgeBases: KnowledgeBase[];
  isAdmin: boolean;
  onReload: () => Promise<void>;
  notify: Notify;
}

export function Workspace({ knowledgeBases, isAdmin, onReload, notify }: Props) {
  const [filter, setFilter] = useState("");
  const [active, setActive] = useState<KnowledgeBase | null>(null);
  const [recentDocuments, setRecentDocuments] = useState<Array<{ document: DocumentItem; kb: KnowledgeBase }>>([]);
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    let cancelled = false;
    void Promise.allSettled(knowledgeBases.map(async (kb) => ({ kb, documents: await api.documents(kb.id) }))).then((results) => {
      if (cancelled) return;
      const recent = results.flatMap((result) => result.status === "fulfilled"
        ? result.value.documents.map((document) => ({ document, kb: result.value.kb }))
        : []);
      recent.sort((a, b) => b.document.created_at.localeCompare(a.document.created_at));
      setRecentDocuments(recent.slice(0, 5));
    });
    return () => { cancelled = true; };
  }, [knowledgeBases]);

  const visible = useMemo(() => {
    const query = filter.trim().toLowerCase();
    if (!query) return knowledgeBases;
    return knowledgeBases.filter((kb) => `${kb.name} ${kb.description ?? ""}`.toLowerCase().includes(query));
  }, [filter, knowledgeBases]);

  function openCreate() {
    dialog.current?.showModal();
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    try {
      await api.createKnowledgeBase({
        name: String(data.get("name") ?? "").trim(),
        description: String(data.get("description") ?? "").trim(),
      });
      dialog.current?.close();
      form.reset();
      await onReload();
      notify("知识库已创建");
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建失败");
    }
  }

  const totalDocuments = knowledgeBases.reduce((sum, kb) => sum + (kb.document_count ?? 0), 0);

  return (
    <section id="workspace">
      <div className="workspace-hero">
        <div className="hero-copy">
          <span className="hero-kicker">企业知识工作台</span>
          <h2>从一份原文，<br />找到可靠答案。</h2>
          <p>上传资料后即可按权限检索；每个回答都能回到原始文档核对。</p>
          <div className="hero-actions">
            {knowledgeBases[0] && <button className="button hero-primary" onClick={() => setActive(knowledgeBases[0])}><Icon name="search" size={16} /> 查询知识</button>}
            <button className="button hero-secondary" onClick={openCreate}><Icon name="plus" size={15} /> 新建知识库</button>
          </div>
        </div>
        <div className="hero-evidence">
          <span className="evidence-label">最近入库</span>
          {recentDocuments[0] ? <>
            <span className="evidence-type">{fileBadge(recentDocuments[0].document.filename)}</span>
            <strong title={recentDocuments[0].document.filename}>{recentDocuments[0].document.filename}</strong>
            <small>{recentDocuments[0].kb.name}</small>
            <span className={`evidence-status run-status ${recentDocuments[0].document.status}`}>{recentDocuments[0].document.status === "indexed" ? "已建立索引，可检索" : "正在处理"}</span>
          </> : <>
            <Icon name="file" size={24} />
            <strong>从第一份文档开始</strong>
            <small>打开知识库并上传 PDF 或文本资料</small>
          </>}
        </div>
      </div>

      <div className="stat-row">
        <div className="stat">
          <span>知识库</span>
          <strong>{knowledgeBases.length}</strong>
          <small>当前租户可见</small>
        </div>
        <div className="stat">
          <span>文档</span>
          <strong>{totalDocuments}</strong>
          <small>包含处理中的文档</small>
        </div>
        <div className="stat">
          <span>租户</span>
          <strong className="slug">{session.tenantSlug() || "—"}</strong>
          <small>数据按租户隔离</small>
        </div>
      </div>

      <div className="toolbar">
        <div className="section-title">
          <h2>知识库</h2>
          <span id="kb-count" className="count">
            {knowledgeBases.length}
          </span>
        </div>
        <div className="toolbar-right">
          <div className="search-wrap">
            <Icon name="search" size={15} />
            <input
              id="filter-kb"
              aria-label="筛选知识库"
              autoComplete="off"
              placeholder="筛选知识库"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
            />
          </div>
          <button id="new-kb" className="button primary" onClick={openCreate}>
            <Icon name="plus" size={15} />
            新建知识库
          </button>
        </div>
      </div>

      <div id="kb-grid" className="kb-grid">
        {visible.map((kb) => (
          <button
            key={kb.id}
            className="kb-card"
            type="button"
            onClick={() => setActive(kb)}
          >
            <span className="kb-card-top">
              <span className="kb-icon">
                <Icon name="grid" size={16} />
              </span>
              <span className="card-arrow">
                <Icon name="arrow-up-right" size={15} />
              </span>
            </span>
            <span className="kb-card-title">{kb.name}</span>
            <span className="kb-card-description">{kb.description || "暂无描述"}</span>
            <span className="card-meta">
              <span>{kb.document_count} 个文档</span>
              <span>知识库</span>
            </span>
          </button>
        ))}
      </div>

      {knowledgeBases.length === 0 && (
        <div className="empty-state">
          <div className="empty-icon">
            <Icon name="file" size={22} />
          </div>
          <h3>还没有知识库</h3>
          <p>创建一个知识库，开始汇集团队文档。</p>
          <button className="button primary" onClick={openCreate}>
            <Icon name="plus" size={15} />
            创建第一个知识库
          </button>
        </div>
      )}

      {knowledgeBases.length > 0 && visible.length === 0 && (
        <div className="empty-state">
          <div className="empty-icon">
            <Icon name="search" size={22} />
          </div>
          <h3>没有匹配的知识库</h3>
          <p>换个关键词试试，或清空筛选条件。</p>
          <button className="button subtle" onClick={() => setFilter("")}>
            清空筛选
          </button>
        </div>
      )}

      {recentDocuments.length > 0 && (
        <section className="recent-section" aria-label="最近文档">
          <div className="section-heading"><div><h2>最近文档</h2></div><span>打开文档所在知识库，继续浏览或提问</span></div>
          <div className="recent-list">
            {recentDocuments.map(({ document, kb }) => (
              <button key={document.id} className="recent-row" onClick={() => setActive(kb)}>
                <span className="file-icon">{fileBadge(document.filename)}</span>
                <span className="recent-name"><strong>{document.filename}</strong><small>{kb.name} · {formatBytes(document.byte_size)}</small></span>
                <span className={`run-status ${document.status}`}>{document.status === "indexed" ? "可检索" : document.status}</span>
                <Icon name="arrow-up-right" size={15} />
              </button>
            ))}
          </div>
        </section>
      )}

      <dialog id="kb-dialog" ref={dialog}>
        <form id="kb-form" onSubmit={create}>
          <div className="dialog-head">
            <div>
              <span className="eyebrow">整理资料</span>
              <h2>新建知识库</h2>
            </div>
            <button className="icon-button" type="button" onClick={() => dialog.current?.close()} aria-label="关闭">
              <Icon name="close" size={16} />
            </button>
          </div>
          <label>
            名称
            <input name="name" required maxLength={120} placeholder="例如：产品与技术文档" />
          </label>
          <label>
            描述
            <textarea name="description" rows={3} maxLength={1000} placeholder="说明知识库内容和用途" />
          </label>
          <div className="dialog-actions">
            <button className="button subtle" type="button" onClick={() => dialog.current?.close()}>
              取消
            </button>
            <button className="button primary" type="submit">
              创建知识库
            </button>
          </div>
        </form>
      </dialog>

      {active && (
        <KnowledgeBaseDetail
          kb={active}
          isAdmin={isAdmin}
          notify={notify}
          onClose={() => {
            setActive(null);
            void onReload();
          }}
        />
      )}
    </section>
  );
}
