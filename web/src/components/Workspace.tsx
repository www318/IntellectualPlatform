import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import "../pages/knowledge.css";
import { api } from "../api";
import { fileBadge, formatBytes, pageLabel } from "../lib/format";
import type {
  AgentRunResult,
  Citation,
  Department,
  DocumentAclEntry,
  DocumentItem,
  KnowledgeBase,
  UserChoice,
} from "../types";
import { ContentPanel, EmptyHint, FilterTabs, PageHeader, PrimaryButton, SearchField } from "./content";
import { Icon } from "./Icon";
import { KnowledgeBaseDetail } from "./KnowledgeBaseDetail";
import type { Notify } from "./Toast";

interface Props {
  knowledgeBases: KnowledgeBase[];
  isAdmin: boolean;
  onReload: () => Promise<void>;
  notify: Notify;
}

/** 一次检索：某个知识库的问答结果。 */
interface SearchRun {
  kb: KnowledgeBase;
  result: AgentRunResult;
}

/** 一条命中：某次检索里的一段引用。 */
interface Hit {
  citation: Citation;
  kb: KnowledgeBase;
}

/** 与 App.tsx 的 NEW_CONVERSATION_EVENT 一致：切到「AI 对话」并开一个新会话。 */
const NEW_CONVERSATION_EVENT = "ipx:new-conversation";

/** 「筛选」里的“全部知识库”。 */
const ALL_SCOPE = "all";

export function Workspace({ knowledgeBases, isAdmin, onReload, notify }: Props) {
  const [filter, setFilter] = useState("");
  const [active, setActive] = useState<KnowledgeBase | null>(null);
  const [recentDocuments, setRecentDocuments] = useState<Array<{ document: DocumentItem; kb: KnowledgeBase }>>([]);
  const dialog = useRef<HTMLDialogElement>(null);

  // 检索区
  const [query, setQuery] = useState("");
  const [scope, setScope] = useState<string>(ALL_SCOPE);
  const [searching, setSearching] = useState(false);
  const [runs, setRuns] = useState<SearchRun[]>([]);
  const [visibility, setVisibility] = useState<Record<string, string>>({});
  const [manageOpen, setManageOpen] = useState(true);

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

  const hits = useMemo<Hit[]>(
    () => runs.flatMap((run) => run.result.citations.map((citation) => ({ citation, kb: run.kb }))),
    [runs],
  );

  /** 综合回答拆成要点：按行切，去掉模型自带的序号。 */
  const conclusions = useMemo(
    () => runs.flatMap((run) => run.result.answer
      .split("\n")
      .map((line) => line.trim().replace(/^\d+[.、)]\s*/, ""))
      .filter(Boolean)
      .map((text) => ({ text, kb: run.kb }))),
    [runs],
  );

  const scopeLabel = scope === ALL_SCOPE
    ? "全部知识库"
    : knowledgeBases.find((kb) => kb.id === scope)?.name ?? "全部知识库";

  function openCreate() {
    if (!isAdmin) return;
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

  /** 引用命中文档的可见范围：读文档 ACL，没有专属授权就是默认范围。 */
  async function loadVisibility(documentIds: string[]) {
    const unique = [...new Set(documentIds.filter((id) => id.length > 0))];
    if (!unique.length) {
      setVisibility({});
      return;
    }
    const [departments, users] = await Promise.allSettled([api.departments(), api.users()]);
    const departmentList: Department[] = departments.status === "fulfilled" ? departments.value : [];
    const userList: UserChoice[] = users.status === "fulfilled" ? users.value : [];
    const loaded = await Promise.all(unique.map(async (id) => {
      try {
        return { id, entries: await api.documentAcl(id) };
      } catch {
        return { id, entries: [] as DocumentAclEntry[] };
      }
    }));
    const labels: Record<string, string> = {};
    for (const item of loaded) {
      labels[item.id] = item.entries.length
        ? describeAcl(item.entries, departmentList, userList)
        : "默认可见范围";
    }
    setVisibility(labels);
  }

  function describeAcl(entries: DocumentAclEntry[], departments: Department[], users: UserChoice[]): string {
    const first = entries[0];
    let label = "角色或组可见";
    if (first.subject_type === "user") {
      label = `${users.find((user) => user.id === first.subject_id)?.display_name ?? "指定用户"}可见`;
    } else {
      const department = departments.find((item) => item.id === first.subject_id);
      if (department) label = `${department.name}可见`;
    }
    return entries.length > 1 ? `${label} 等 ${entries.length} 项` : label;
  }

  async function runSearch() {
    const question = query.trim();
    if (!question) {
      notify("请输入要检索的问题");
      return;
    }
    const targets = scope === ALL_SCOPE
      ? knowledgeBases
      : knowledgeBases.filter((kb) => kb.id === scope);
    if (!targets.length) {
      notify("没有可检索的知识库");
      return;
    }
    setSearching(true);
    setRuns([]);
    try {
      const settled = await Promise.allSettled(targets.map(async (kb) => ({
        kb,
        result: await api.askAgent(kb.id, { question }),
      })));
      const succeeded = settled.flatMap((item) => item.status === "fulfilled" ? [item.value] : []);
      const failed = settled.flatMap((item) => item.status === "rejected" ? [item] : []);
      setRuns(succeeded);
      if (failed.length) {
        const reason: unknown = failed[0].reason;
        notify(`${failed.length} 个知识库检索失败：${reason instanceof Error ? reason.message : "未知错误"}`);
      }
      if (succeeded.some((run) => run.result.status === "waiting_approval")) {
        notify("该问题需要高风险工具，已提交审批");
      }
      await loadVisibility(succeeded.flatMap((run) => run.result.citations.map((citation) => citation.document_id ?? "")));
    } catch (error) {
      notify(error instanceof Error ? error.message : "检索失败");
    } finally {
      setSearching(false);
    }
  }

  async function openCitation(citation: Citation) {
    if (!citation.document_id || citation.version == null || citation.chunk_index == null) {
      notify("此引用缺少原文定位信息");
      return;
    }
    const sourceTab = window.open("about:blank", "_blank");
    if (sourceTab) sourceTab.opener = null;
    try {
      // 点击时才解析地址，避免复用已被撤销的 ACL 或过期版本的链接。
      const result = await api.sourceLink(citation.document_id, citation.version, citation.chunk_index);
      if (sourceTab) sourceTab.location.replace(result.source_url);
      else window.location.assign(result.source_url);
    } catch (error) {
      sourceTab?.close();
      notify(error instanceof Error ? error.message : "无法打开引用原文");
    }
  }

  function continueInChat() {
    window.dispatchEvent(new CustomEvent(NEW_CONVERSATION_EVENT));
  }

  function pageText(citation: Citation): string {
    const label = pageLabel(citation.page_start, citation.page_end).replace(/^\s*·\s*/, "");
    if (label) return label;
    if (citation.chunk_index != null) return `片段 ${citation.chunk_index + 1}`;
    return "未标注页码";
  }

  function canOpen(citation: Citation): boolean {
    return Boolean(citation.document_id) && citation.version != null && citation.chunk_index != null;
  }

  const totalDocuments = knowledgeBases.reduce((sum, kb) => sum + (kb.document_count ?? 0), 0);

  return (
    <section id="workspace" className="cx-knowledge">
      <PageHeader
        title="知识库"
        subtitle="汇集团队知识，通过混合检索与引用溯源获得可靠答案。"
        actions={(
          <span title={isAdmin ? "新建知识库" : "只有管理员可以新建知识库"}>
            <PrimaryButton onClick={openCreate} disabled={!isAdmin}>
              <Icon name="plus" size={15} />
              新建知识库
            </PrimaryButton>
          </span>
        )}
      />

      <div className="cx-knowledge-workbench">
        <aside className="cx-knowledge-col cx-knowledge-col-manage" aria-label="知识库与文档管理">
          <ContentPanel
            title="知识库与文档"
            detail="创建知识库、上传文档、维护可见范围。"
            actions={(
              <button
                type="button"
                className="cx-knowledge-toggle"
                aria-expanded={manageOpen}
                onClick={() => setManageOpen((open) => !open)}
              >
                {manageOpen ? "收起" : "展开"}
              </button>
            )}
          >
            {manageOpen ? (
              <div className="cx-knowledge-manage">
                <div className="workspace-summary" aria-label="知识资产概览">
                  <span><strong>{knowledgeBases.length}</strong> 个知识库</span>
                  <span><strong>{totalDocuments}</strong> 份文档</span>
                </div>

                <div className="toolbar workspace-toolbar">
                  <div className="section-title">
                    <h2>知识资产</h2>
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
                    {isAdmin && <button id="new-kb" className="button primary" onClick={openCreate}>
                      <Icon name="plus" size={15} />
                      新建知识库
                    </button>}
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
                      <span className="kb-icon"><Icon name="book" size={17} /></span>
                      <span className="kb-card-copy"><strong className="kb-card-title">{kb.name}</strong><small className="kb-card-description">{kb.description || "暂无描述"}</small></span>
                      <span className="kb-card-count">{kb.document_count} 份文档</span>
                      <Icon name="chevron-right" size={16} />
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
                    {isAdmin && <button className="button primary" onClick={openCreate}>
                      <Icon name="plus" size={15} />
                      创建第一个知识库
                    </button>}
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
              </div>
            ) : null}
          </ContentPanel>
        </aside>

        <div className="cx-knowledge-col cx-knowledge-col-search">
          <ContentPanel
            title="企业知识检索"
            detail="按身份与文档 ACL 检索，结果显示命中段落、版本和页码。"
          >
            <div className="cx-knowledge-search-row">
              <SearchField
                value={query}
                onChange={setQuery}
                placeholder="搜索制度、产品政策、合同或问题…"
                onSubmit={() => void runSearch()}
              />
              <PrimaryButton onClick={() => void runSearch()} disabled={searching}>
                {searching ? "检索中…" : "搜索"}
              </PrimaryButton>
            </div>
            <div className="cx-knowledge-scope">
              <span className="cx-knowledge-scope-label">筛选</span>
              <FilterTabs
                tabs={[
                  { id: ALL_SCOPE, label: "全部知识库" },
                  ...knowledgeBases.map((kb) => ({ id: kb.id, label: kb.name })),
                ]}
                active={scope}
                onChange={(id) => setScope(id)}
              />
            </div>
          </ContentPanel>

          <ContentPanel
            title="检索结果"
            detail={(
              <>
                <span>混合检索 · 语义 + 关键词</span>
                <span className="cx-knowledge-detail-split">筛选：{scopeLabel}</span>
              </>
            )}
            actions={hits.length ? <span className="cx-knowledge-count">命中 {hits.length} 段</span> : null}
          >
            {hits.length === 0 ? (
              <EmptyHint>
                {searching
                  ? "正在检索，请稍候…"
                  : "输入问题后点击「搜索」，这里会列出命中的段落、版本与出处。"}
              </EmptyHint>
            ) : (
              <ul className="cx-knowledge-hits">
                {hits.map((hit, index) => (
                  <li className="cx-knowledge-hit" key={`${hit.kb.id}-${index}`}>
                    <div className="cx-knowledge-hit-title">{hit.citation.filename}</div>
                    <p className="cx-knowledge-hit-excerpt">{hit.citation.text}</p>
                    <div className="cx-knowledge-hit-foot">
                      <span className="cx-knowledge-hit-source">
                        {fileBadge(hit.citation.filename)}
                        {hit.citation.version != null ? ` · v${hit.citation.version}` : ""}
                        {` · ${pageText(hit.citation)}`}
                        {` · ${visibility[hit.citation.document_id ?? ""] ?? "按数据源权限可见"}`}
                        {scope === ALL_SCOPE ? ` · ${hit.kb.name}` : ""}
                      </span>
                      <button
                        type="button"
                        className="cx-knowledge-hit-open"
                        onClick={() => void openCitation(hit.citation)}
                        disabled={!canOpen(hit.citation)}
                      >
                        打开原文 ↗
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </ContentPanel>

          <ContentPanel title="AI 综合回答" detail="只有引用可核验时才展示结论。">
            <div className="cx-knowledge-aside-body">
              {hits.length === 0 ? (
                <EmptyHint>检索后这里给出带引用的综合结论。</EmptyHint>
              ) : conclusions.length === 0 ? (
                <EmptyHint>本次检索没有可展示的结论要点，请核对右侧的引用原文。</EmptyHint>
              ) : (
                <>
                  <p className="cx-knowledge-points-heading">结论要点</p>
                  <ol className="cx-knowledge-points">
                    {conclusions.map((item, index) => (
                      <li key={`${item.kb.id}-${index}`}>
                        {scope === ALL_SCOPE ? `${item.kb.name}：` : ""}{item.text}
                      </li>
                    ))}
                  </ol>
                </>
              )}

              <PrimaryButton className="cx-knowledge-continue" onClick={continueInChat}>
                继续在 AI 对话中追问
              </PrimaryButton>
            </div>
          </ContentPanel>
        </div>

        <aside className="cx-knowledge-col cx-knowledge-col-context" aria-label="检索上下文">
          <ContentPanel title="检索上下文" detail="检索范围与最新资料。">
            <dl className="cx-knowledge-context">
              <div>
                <dt>检索范围</dt>
                <dd title={scopeLabel}>{scopeLabel}</dd>
              </div>
              <div>
                <dt>命中段落</dt>
                <dd>{hits.length}</dd>
              </div>
              <div>
                <dt>知识库</dt>
                <dd>{knowledgeBases.length}</dd>
              </div>
              <div>
                <dt>可检索文档</dt>
                <dd>{totalDocuments}</dd>
              </div>
            </dl>

            <section className="cx-knowledge-context-section" aria-label="最近文档">
              <h3>最近文档</h3>
              {recentDocuments.length === 0 ? (
                <p className="cx-knowledge-recent-empty">暂无文档。打开知识库后可上传资料。</p>
              ) : (
                <ul className="cx-knowledge-recent-list">
                  {recentDocuments.map(({ document, kb }) => (
                    <li key={document.id}>
                      <button type="button" onClick={() => setActive(kb)}>
                        <span className="cx-knowledge-recent-name">{document.filename}</span>
                        <span className="cx-knowledge-recent-meta">{kb.name} · {formatBytes(document.byte_size)}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="cx-knowledge-context-section" aria-label="引用">
              <h3>引用 {hits.length} 处 · 点击跳原文</h3>
              {hits.length === 0 ? (
                <p className="cx-knowledge-recent-empty">检索后这里列出可核验的原文位置。</p>
              ) : (
                <ul className="cx-knowledge-cite-list">
                  {hits.map((hit, index) => (
                    <li key={`cite-${hit.kb.id}-${index}`}>
                      <button
                        type="button"
                        onClick={() => void openCitation(hit.citation)}
                        disabled={!canOpen(hit.citation)}
                      >
                        {hit.citation.filename} · {pageText(hit.citation)}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </ContentPanel>
        </aside>
      </div>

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
