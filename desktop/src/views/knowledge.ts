import type { KnowledgeBase, KnowledgeDocument, KnowledgeQueryResult } from "../types";
import { documentStatusChip, documentStatusMeta, emptyState, esc, fmtBytes, fmtTime } from "../ui";

export interface KnowledgeInput {
  kbs: KnowledgeBase[];
  kbId: string;
  documents: KnowledgeDocument[];
  loading: boolean;
  error: string | null;
  selectedDocId: string | null;
  query: string;
  querying: boolean;
  result: KnowledgeQueryResult | null;
  queryError: string | null;
  elapsedMs: number | null;
}

function paragraphs(text: string): string {
  return esc(text)
    .split(/\n{1,}/)
    .filter(Boolean)
    .map((line) => `<p>${line}</p>`)
    .join("");
}

function kbItem(kb: KnowledgeBase, active: boolean): string {
  return `<button class="kb-item${active ? " active" : ""}" type="button" data-kb-id="${esc(kb.id)}">
    <span class="kb-icon">
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v18H6.5A2.5 2.5 0 0 0 4 23V5.5Z"/></svg>
    </span>
    <span class="kb-meta">
      <strong>${esc(kb.name)}</strong>
      <small>${kb.document_count} 篇文档</small>
    </span>
  </button>`;
}

function citationList(result: KnowledgeQueryResult): string {
  if (result.citations.length === 0) return `<div class="muted-box" style="margin-top:8px">没有命中片段：试试换一个问法，或在 Web 端确认文档已完成索引</div>`;
  const items = result.citations
    .map((item) => {
      const score = typeof item.score === "number" ? item.score.toFixed(2) : "";
      const body = `<div class="cite-top">
          <strong>${esc(item.filename)}</strong>
          ${score ? `<span class="score">相关度 ${score}</span>` : ""}
        </div>
        <p>${esc(item.text.slice(0, 220))}${item.text.length > 220 ? "…" : ""}</p>`;
      return item.document_id
        ? `<button class="cite-card" type="button" data-cite-doc="${esc(item.document_id)}" title="在文档列表中定位">${body}</button>`
        : `<div class="cite-card">${body}</div>`;
    })
    .join("");
  return `<div class="cite-list">${items}</div>`;
}

function resultBlock(input: KnowledgeInput): string {
  if (input.queryError) {
    return `<div class="knowledge-result"><div class="io-block danger">${esc(input.queryError)}</div></div>`;
  }
  if (!input.result) return "";
  const result = input.result;
  return `<div class="knowledge-result">
    <div class="result-head">
      <span class="chip brand">${esc(result.mode || "混合检索")}</span>
      <span class="result-q">${esc(result.question)}</span>
      ${input.elapsedMs !== null ? `<span class="ms">耗时 ${input.elapsedMs}ms</span>` : ""}
    </div>
    <div class="answer">${paragraphs(result.answer || "（没有返回答案）")}</div>
    ${citationList(result)}
  </div>`;
}

function docRow(doc: KnowledgeDocument, selected: boolean): string {
  const meta = documentStatusMeta(doc.status);
  return `<tr class="kdoc-row${selected ? " selected" : ""}" data-doc-id="${esc(doc.id)}" title="${esc(meta.label)}${doc.index_error ? `：${doc.index_error}` : ""}">
    <td>
      <div class="doc-name">${esc(doc.filename)}</div>
      <div class="doc-sub">${esc(doc.media_type || "未知类型")}</div>
    </td>
    <td>${documentStatusChip(doc.status)}</td>
    <td class="num">${doc.chunk_count ?? "—"}</td>
    <td class="num">${esc(fmtBytes(doc.byte_size))}</td>
    <td class="num col-doc-version">v${doc.version}</td>
    <td class="num col-doc-time">${esc(fmtTime(doc.created_at))}</td>
  </tr>`;
}

function docTable(input: KnowledgeInput): string {
  if (input.loading) {
    return `<div class="panel-body muted-box">正在读取文档列表……</div>`;
  }
  if (input.error) {
    return `<div class="panel-body"><div class="io-block danger">${esc(input.error)}</div></div>`;
  }
  if (input.documents.length === 0) {
    return `<div class="panel-body">${emptyState("还没有文档", "在 Web 端上传 PDF、TXT 或 Markdown 后，会在这里看到索引状态与分块数")}</div>`;
  }
  return `<table class="tbl">
    <thead><tr>
      <th>文件</th><th>状态</th><th style="text-align:right">分块</th><th style="text-align:right">大小</th>
      <th class="col-doc-version" style="text-align:right">版本</th><th class="col-doc-time" style="text-align:right">上传时间</th>
    </tr></thead>
    <tbody>${input.documents.map((doc) => docRow(doc, doc.id === input.selectedDocId)).join("")}</tbody>
  </table>`;
}

export function renderKnowledge(input: KnowledgeInput): string {
  const kb = input.kbs.find((item) => item.id === input.kbId) ?? null;

  return `<div class="page-head">
      <div>
        <h1>知识库</h1>
        <p>浏览文档、查看索引状态，并在当前知识库中做带引用的混合检索。</p>
      </div>
      <div class="actions">
        <button class="btn" type="button" data-refresh>刷新</button>
      </div>
    </div>

    ${
      input.kbs.length === 0
        ? `<section class="panel"><div class="panel-body">${emptyState(
            "还没有知识库",
            "知识库与文档在 Web 端管理；创建并完成索引后，桌面端会同步显示",
          )}</div></section>`
        : `<div class="knowledge-body">
      <aside class="panel kb-rail">
        <div class="chat-rail-head">知识库</div>
        <div class="kb-list">${input.kbs.map((item) => kbItem(item, item.id === input.kbId)).join("")}</div>
      </aside>

      <div class="knowledge-main">
        <section class="panel">
          <div class="knowledge-kb-head">
            <div style="min-width:0">
              <h2>${esc(kb?.name ?? "选择一个知识库")}</h2>
              <p>${esc(kb?.description || "未填写描述")}</p>
            </div>
            <span class="chip">${kb?.document_count ?? input.documents.length} 篇文档</span>
          </div>
          <div class="knowledge-search">
            <input id="knowledge-query" spellcheck="false" value="${esc(input.query)}"
              placeholder="${kb ? `在「${esc(kb.name)}」中检索……` : "先选择知识库"}"${kb ? "" : " disabled"} />
            <button class="btn primary" type="button" data-knowledge-search${input.querying || !kb ? " disabled" : ""}>
              ${input.querying ? "检索中…" : "检索"}
            </button>
          </div>
          ${resultBlock(input)}
        </section>

        <section class="panel knowledge-docs">
          <div class="panel-head"><h2>文档</h2><span class="more">索引状态 · 分块 · 版本</span></div>
          ${docTable(input)}
        </section>

        <p class="table-foot">文档按当前账号的 ACL 过滤 · 索引失败的文档可在右侧面板重新索引</p>
      </div>
    </div>`
    }`;
}
