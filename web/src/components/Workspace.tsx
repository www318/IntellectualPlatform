import { useMemo, useRef, useState, type FormEvent } from "react";

import { api, session } from "../api";
import type { KnowledgeBase } from "../types";
import { Icon } from "./Icon";
import { KnowledgeBaseDetail } from "./KnowledgeBaseDetail";
import type { Notify } from "./Toast";

interface Props {
  knowledgeBases: KnowledgeBase[];
  onReload: () => Promise<void>;
  notify: Notify;
}

export function Workspace({ knowledgeBases, onReload, notify }: Props) {
  const [filter, setFilter] = useState("");
  const [active, setActive] = useState<KnowledgeBase | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);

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
      <div className="stat-row">
        <div className="stat">
          <span>知识库</span>
          <strong>{knowledgeBases.length}</strong>
          <small>当前租户可见</small>
        </div>
        <div className="stat">
          <span>文档</span>
          <strong>{totalDocuments}</strong>
          <small>已被索引、可参与检索</small>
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
          <article
            key={kb.id}
            className="kb-card"
            role="button"
            tabIndex={0}
            onClick={() => setActive(kb)}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                setActive(kb);
              }
            }}
          >
            <div className="kb-card-top">
              <div className="kb-icon">
                <Icon name="grid" size={16} />
              </div>
              <span className="card-arrow">
                <Icon name="arrow-up-right" size={15} />
              </span>
            </div>
            <h3>{kb.name}</h3>
            <p>{kb.description || "暂无描述"}</p>
            <div className="card-meta">
              <span>{kb.document_count} 个文档</span>
              <span>知识库</span>
            </div>
          </article>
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

      <dialog id="kb-dialog" ref={dialog}>
        <form id="kb-form" onSubmit={create}>
          <div className="dialog-head">
            <div>
              <span className="eyebrow">Knowledge Base</span>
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
