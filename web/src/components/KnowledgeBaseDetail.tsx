import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent, type DragEvent, type FormEvent } from "react";

import { api, uploadDocument } from "../api";
import { fileBadge, formatBytes, formatDate, pageLabel } from "../lib/format";
import type { AgentRunResult, Citation, ConversationMessage, Department, DocumentAclEntry, DocumentDiff, DocumentItem, DocumentRelation, DocumentVersionList, KnowledgeBase, KnowledgeGraph, TemplateItem, UserChoice } from "../types";
import { Icon } from "./Icon";
import { KnowledgeGraph as KnowledgeGraphView } from "./KnowledgeGraph";
import type { Notify } from "./Toast";

interface Props {
  kb: KnowledgeBase;
  isAdmin: boolean;
  notify: Notify;
  onClose: () => void;
}

export function KnowledgeBaseDetail({ kb, isAdmin, notify, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [uploading, setUploading] = useState(false);
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [run, setRun] = useState<AgentRunResult | null>(null);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [documentFilter, setDocumentFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [dragging, setDragging] = useState(false);
  const [busyDocument, setBusyDocument] = useState<string | null>(null);
  const [aclDocument, setAclDocument] = useState<DocumentItem | null>(null);
  const [aclEntries, setAclEntries] = useState<DocumentAclEntry[]>([]);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [users, setUsers] = useState<UserChoice[]>([]);
  const [aclTargetType, setAclTargetType] = useState<"department" | "user" | "role">("department");
  const [aclTarget, setAclTarget] = useState("");
  const [savingAcl, setSavingAcl] = useState(false);
  const [metadataDocument, setMetadataDocument] = useState<DocumentItem | null>(null);
  const [metadataDraft, setMetadataDraft] = useState("");
  const [savingMetadata, setSavingMetadata] = useState(false);
  const [linksDocument, setLinksDocument] = useState<DocumentItem | null>(null);
  const [backlinks, setBacklinks] = useState<DocumentRelation[]>([]);
  const [relations, setRelations] = useState<DocumentRelation[]>([]);
  const [linksLoading, setLinksLoading] = useState(false);
  const [relationTargetId, setRelationTargetId] = useState("");
  const [relationType, setRelationType] = useState("references");
  const [savingRelation, setSavingRelation] = useState(false);
  const [graphDocument, setGraphDocument] = useState<DocumentItem | null>(null);
  const [graph, setGraph] = useState<KnowledgeGraph | null>(null);
  const [graphLoading, setGraphLoading] = useState(false);
  const [versionsDocument, setVersionsDocument] = useState<DocumentItem | null>(null);
  const [versions, setVersions] = useState<DocumentVersionList | null>(null);
  const [versionsLoading, setVersionsLoading] = useState(false);
  const [diffFrom, setDiffFrom] = useState(0);
  const [diffTo, setDiffTo] = useState(0);
  const [diff, setDiff] = useState<DocumentDiff | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [restoringVersion, setRestoringVersion] = useState(0);
  const [urlImportOpen, setUrlImportOpen] = useState(false);
  const [importUrl, setImportUrl] = useState("");
  const [importingUrl, setImportingUrl] = useState(false);
  const [templates, setTemplates] = useState<TemplateItem[]>([]);
  const visibleDocuments = useMemo(() => documents.filter((document) =>
    document.filename.toLowerCase().includes(documentFilter.trim().toLowerCase()) &&
    (statusFilter === "all" || document.status === statusFilter)
  ), [documents, documentFilter, statusFilter]);

  // —— Bases 数据视图：排序、分组 ——
  const [viewMode, setViewMode] = useState<"list" | "table">("list");
  const [sortKey, setSortKey] = useState<"filename" | "status" | "byte_size" | "version" | "created_at">("created_at");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [groupBy, setGroupBy] = useState("");

  const sortedDocuments = useMemo(() => {
    const copy = [...visibleDocuments];
    copy.sort((a, b) => {
      let left: string | number = a.created_at;
      let right: string | number = b.created_at;
      if (sortKey === "byte_size") { left = a.byte_size; right = b.byte_size; }
      else if (sortKey === "version") { left = a.version; right = b.version; }
      else if (sortKey === "status") { left = a.status; right = b.status; }
      else if (sortKey === "filename") { left = a.filename; right = b.filename; }
      const cmp = left < right ? -1 : left > right ? 1 : 0;
      return sortDir === "asc" ? cmp : -cmp;
    });
    return copy;
  }, [visibleDocuments, sortKey, sortDir]);

  const groupedDocuments = useMemo(() => {
    if (!groupBy) return null;
    const groups = new Map<string, DocumentItem[]>();
    for (const document of sortedDocuments) {
      const value = (document.metadata ?? {})[groupBy];
      const label = Array.isArray(value)
        ? value.join(", ")
        : (value === undefined || value === null || value === "" ? "(未设置)" : String(value));
      const bucket = groups.get(label) ?? [];
      bucket.push(document);
      groups.set(label, bucket);
    }
    return [...groups.entries()].sort((a, b) => a[0].localeCompare(b[0], "zh-CN"));
  }, [sortedDocuments, groupBy]);

  const groupKeys = useMemo(() => {
    const keys = new Set<string>();
    for (const document of documents) {
      for (const key of Object.keys(document.metadata ?? {})) keys.add(key);
    }
    return [...keys].sort();
  }, [documents]);

  function toggleSort(key: "filename" | "status" | "byte_size" | "version" | "created_at") {
    if (sortKey === key) setSortDir((dir) => (dir === "asc" ? "desc" : "asc"));
    else { setSortKey(key); setSortDir("asc"); }
  }

  const sortIndicator = (key: "filename" | "status" | "byte_size" | "version" | "created_at") =>
    sortKey === key ? (sortDir === "asc" ? " ↑" : " ↓") : "";

  // 后端把「计划」和「执行结果」分开返回：有执行结果时以它为准（带状态），
  // 否则回退到计划里的步骤（只说明将要做什么）。
  const trace = useMemo(() => {
    if (!run) return [] as Array<{ key: string; text: string; detail: string }>;
    if (run.steps?.length) {
      return run.steps.map((step, index) => ({
        key: step.step_id ?? `executed-${index}`,
        text: `步骤 ${index + 1} · ${step.tool ?? "未知工具"} · ${step.status ?? "未知状态"}`,
        detail: step.error ?? "",
      }));
    }
    return (run.plan?.steps ?? []).map((step, index) => ({
      key: step.step_id ?? `planned-${index}`,
      text: `步骤 ${index + 1} · ${step.tool} · 已规划`,
      detail: step.description ?? "",
    }));
  }, [run]);

  const loadDocuments = useCallback(async () => {
    try {
      setDocuments(await api.documents(kb.id));
    } catch (error) {
      notify(error instanceof Error ? error.message : "文档加载失败");
    }
  }, [kb.id, notify]);

  useEffect(() => {
    dialog.current?.showModal();
    void loadDocuments();
  }, [loadDocuments]);

  useEffect(() => {
    const node = dialog.current;
    if (!node) return;
    const handle = () => onClose();
    node.addEventListener("close", handle);
    return () => node.removeEventListener("close", handle);
  }, [onClose]);

  async function uploadFiles(files: File[]) {
    if (!files.length || uploading) return;
    setUploading(true);
    let succeeded = 0;
    const failed: string[] = [];
    for (const file of files) {
      try {
        await uploadDocument(kb.id, file);
        succeeded += 1;
      } catch (error) {
        failed.push(`${file.name}: ${error instanceof Error ? error.message : "上传失败"}`);
      }
    }
    await loadDocuments();
    setUploading(false);
    if (succeeded) notify(`${succeeded} 个文档已上传，正在后台解析${failed.length ? `；${failed.length} 个失败` : ""}`);
    if (failed.length) notify(failed.slice(0, 2).join("；"));
  }

  function onFile(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? []);
    event.target.value = "";
    void uploadFiles(files);
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    void uploadFiles(Array.from(event.dataTransfer.files));
  }

  async function download(document: DocumentItem) {
    try {
      const result = await api.downloadUrl(document.id);
      window.open(result.download_url, "_blank", "noopener");
    } catch (error) {
      notify(error instanceof Error ? error.message : "下载失败");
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
      // Resolve on click so a revoked ACL or an outdated version cannot reuse an old URL.
      const result = await api.sourceLink(citation.document_id, citation.version, citation.chunk_index);
      if (sourceTab) sourceTab.location.replace(result.source_url);
      else window.location.assign(result.source_url);
    } catch (error) {
      sourceTab?.close();
      notify(error instanceof Error ? error.message : "无法打开引用原文");
    }
  }

  async function openAcl(document: DocumentItem) {
    try {
      const [entries, departmentList, userList] = await Promise.all([
        api.documentAcl(document.id), api.departments(), api.users(),
      ]);
      setAclDocument(document);
      setAclEntries(entries);
      setDepartments(departmentList);
      setUsers(userList);
      setAclTarget("");
    } catch (error) {
      notify(error instanceof Error ? error.message : "读取文档权限失败");
    }
  }

  function addAclTarget() {
    const subjectId = aclTarget.trim();
    if (!subjectId) return;
    const entry: DocumentAclEntry = {
      subject_type: aclTargetType === "user" ? "user" : "group",
      subject_id: subjectId,
      permission: "read",
    };
    setAclEntries((current) => current.some((item) => item.subject_type === entry.subject_type && item.subject_id === entry.subject_id)
      ? current : [...current, entry]);
    setAclTarget("");
  }

  async function saveAcl() {
    if (!aclDocument) return;
    setSavingAcl(true);
    try {
      await api.setDocumentAcl(aclDocument.id, aclEntries);
      setAclDocument(null);
      notify(aclEntries.length ? "文档可见范围已更新" : "已恢复源权限或租户默认范围");
    } catch (error) {
      notify(error instanceof Error ? error.message : "保存文档权限失败");
    } finally {
      setSavingAcl(false);
    }
  }

  function aclLabel(entry: DocumentAclEntry) {
    if (entry.subject_type === "user") {
      const user = users.find((item) => item.id === entry.subject_id);
      return user ? `${user.display_name} · ${user.email}` : `用户 ${entry.subject_id}`;
    }
    const department = departments.find((item) => item.id === entry.subject_id);
    return department ? `部门 ${department.name}` : `角色或组 ${entry.subject_id}`;
  }

  async function importFromUrl() {
    if (!importUrl.trim()) return;
    setImportingUrl(true);
    try {
      const result = await api.ingestUrl(kb.id, importUrl.trim());
      notify(`已导入「${result.filename}」并进入解析队列`);
      setImportUrl("");
      setUrlImportOpen(false);
      await loadDocuments();
    } catch (error) {
      notify(error instanceof Error ? error.message : "URL 导入失败");
    } finally {
      setImportingUrl(false);
    }
  }

  async function loadTemplates() {
    try {
      setTemplates(await api.templates());
    } catch (error) {
      notify(error instanceof Error ? error.message : "模板加载失败");
    }
  }

  function applyTemplate(template: TemplateItem) {
    try {
      const current = JSON.parse(metadataDraft.trim() || "{}");
      const merged = { ...(template.definition ?? {}), ...current };
      setMetadataDraft(JSON.stringify(merged, null, 2));
    } catch {
      setMetadataDraft(JSON.stringify(template.definition ?? {}, null, 2));
    }
    notify(`已套用模板「${template.name}」`);
  }

  function openMetadata(document: DocumentItem) {
    setMetadataDocument(document);
    setMetadataDraft(JSON.stringify(document.metadata ?? {}, null, 2));
    void loadTemplates();
  }

  async function saveMetadata() {
    if (!metadataDocument) return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(metadataDraft.trim() || "{}");
    } catch {
      notify("文档属性不是合法的 JSON");
      return;
    }
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      notify("文档属性必须是 JSON 对象");
      return;
    }
    setSavingMetadata(true);
    try {
      await api.documentMetadata(metadataDocument.id, parsed as Record<string, unknown>);
      setMetadataDocument(null);
      notify("文档属性已保存");
      await loadDocuments();
    } catch (error) {
      notify(error instanceof Error ? error.message : "保存文档属性失败");
    } finally {
      setSavingMetadata(false);
    }
  }

  async function openLinks(document: DocumentItem) {
    setLinksDocument(document);
    setLinksLoading(true);
    setRelationTargetId("");
    try {
      const [incoming, outgoing] = await Promise.all([
        api.documentBacklinks(document.id),
        api.documentRelations(document.id),
      ]);
      setBacklinks(incoming);
      setRelations(outgoing);
    } catch (error) {
      notify(error instanceof Error ? error.message : "读取引用关系失败");
    } finally {
      setLinksLoading(false);
    }
  }

  async function createRelation() {
    if (!linksDocument || !relationTargetId.trim()) return;
    setSavingRelation(true);
    try {
      await api.createDocumentRelation(linksDocument.id, {
        target_document_id: relationTargetId.trim(),
        relation_type: relationType.trim() || "references",
      });
      setRelationTargetId("");
      setRelations(await api.documentRelations(linksDocument.id));
      notify("引用关系已建立");
    } catch (error) {
      notify(error instanceof Error ? error.message : "建立引用关系失败");
    } finally {
      setSavingRelation(false);
    }
  }

  async function removeRelation(relation: DocumentRelation) {
    if (!linksDocument) return;
    try {
      await api.deleteDocumentRelation(linksDocument.id, relation.id);
      setRelations(await api.documentRelations(linksDocument.id));
      notify("已删除引用关系");
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除引用关系失败");
    }
  }

  async function openGraph(document: DocumentItem) {
    setGraphDocument(document);
    setGraphLoading(true);
    setGraph(null);
    try {
      setGraph(await api.documentGraph(document.id));
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载知识图谱失败");
    } finally {
      setGraphLoading(false);
    }
  }

  async function runDiff(documentId: string, from: number, to: number) {
    setDiffLoading(true);
    setDiff(null);
    try {
      setDiff(await api.documentDiff(documentId, from, to));
    } catch (error) {
      notify(error instanceof Error ? error.message : "版本对比失败");
    } finally {
      setDiffLoading(false);
    }
  }

  async function openVersions(document: DocumentItem) {
    setVersionsDocument(document);
    setVersionsLoading(true);
    setVersions(null);
    setDiff(null);
    setDiffFrom(0);
    setDiffTo(0);
    try {
      const list = await api.documentVersions(document.id);
      setVersions(list);
      const indexed = list.versions.filter((item) => item.chunk_count > 0).map((item) => item.version);
      if (indexed.length >= 2) {
        const to = indexed[indexed.length - 1];
        const from = indexed[indexed.length - 2];
        setDiffFrom(from);
        setDiffTo(to);
        await runDiff(document.id, from, to);
      }
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载版本历史失败");
    } finally {
      setVersionsLoading(false);
    }
  }

  async function restoreVersion(version: number) {
    if (!versionsDocument) return;
    const next = (versions?.latest_version ?? 0) + 1;
    if (!window.confirm(`将 v${version} 恢复为最新版本（追加为 v${next}）？旧版本不会被覆盖。`)) return;
    setRestoringVersion(version);
    try {
      const result = await api.restoreDocumentVersion(versionsDocument.id, version);
      notify(`已恢复 v${version} → 新版本 v${result.version}，正在重新解析`);
      setRestoringVersion(0);
      await loadDocuments();
      await openVersions(versionsDocument);
    } catch (error) {
      notify(error instanceof Error ? error.message : "恢复版本失败");
      setRestoringVersion(0);
    }
  }

  async function remove(document: DocumentItem) {
    if (!window.confirm(`确定删除「${document.filename}」吗？删除后将无法从知识库检索。`)) return;
    setBusyDocument(document.id);
    try {
      await api.deleteDocument(document.id);
      await loadDocuments();
      notify("文档已删除");
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除失败");
    } finally {
      setBusyDocument(null);
    }
  }

  async function reindex(document: DocumentItem) {
    setBusyDocument(document.id);
    try {
      await api.reindexDocument(document.id);
      await loadDocuments();
      notify("已提交重新索引任务");
    } catch (error) {
      notify(error instanceof Error ? error.message : "重新索引失败");
    } finally {
      setBusyDocument(null);
    }
  }

  async function copyAnswer() {
    const answer = [...messages].reverse().find((message) => message.role === "assistant")?.content;
    if (!answer) return;
    try {
      await navigator.clipboard.writeText(answer);
      notify("回答已复制");
    } catch {
      notify("复制失败，请检查浏览器权限");
    }
  }

  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!question.trim()) return;
    setAsking(true);
    try {
      const result = await api.askAgent(kb.id, { question, conversation_id: conversationId });
      setRun(result);
      setConversationId(result.conversation_id);
      setMessages((await api.conversation(result.conversation_id)).messages);
      setQuestion("");
      if (result.status === "waiting_approval") {
        notify("该问题需要高风险工具，已提交审批");
        return;
      }
      await loadDocuments();
    } catch (error) {
      notify(error instanceof Error ? error.message : "检索失败");
    } finally {
      setAsking(false);
    }
  }

  function docActions(document: DocumentItem) {
    return (
      <>
        {document.status === "failed" && <button className="button subtle doc-reindex" type="button" disabled={busyDocument === document.id} onClick={() => void reindex(document)}>重新索引</button>}
        {isAdmin && <button className="button subtle doc-acl" type="button" onClick={() => void openAcl(document)}>可见范围</button>}
        <button className="doc-meta" type="button" title="编辑文档属性" onClick={() => openMetadata(document)}><Icon name="settings" size={15} /></button>
        <button className="doc-links" type="button" title="引用关系（反向链接）" onClick={() => void openLinks(document)}><Icon name="flow" size={15} /></button>
        <button className="doc-graph" type="button" title="知识图谱" onClick={() => void openGraph(document)}><Icon name="memory" size={15} /></button>
        <button className="doc-versions" type="button" title="版本历史" onClick={() => void openVersions(document)}><Icon name="clock" size={15} /></button>
        <button className="doc-download" type="button" title="下载文档" onClick={() => void download(document)}><Icon name="download" size={15} /></button>
        <button className="doc-remove" type="button" title="删除文档" onClick={() => void remove(document)} disabled={busyDocument === document.id}><Icon name="close" size={15} /></button>
      </>
    );
  }

  function metaChips(document: DocumentItem) {
    const meta = document.metadata ?? {};
    const category = typeof meta.category === "string" ? meta.category : "";
    const tags = (Array.isArray(meta.tags) ? meta.tags : []).filter((tag): tag is string => typeof tag === "string");
    const chips = category ? [category, ...tags] : tags;
    if (chips.length === 0) return <span className="meta-empty">—</span>;
    return (
      <span className="meta-chips">
        {chips.map((chip) => <span key={chip} className="meta-chip">{chip}</span>)}
      </span>
    );
  }

  function diffPageHint(entry: DocumentDiff["changes"]["added"][number] | DocumentDiff["changes"]["changed"][number]): string {
    const start = entry.page_start;
    const end = entry.page_end;
    if (start && end && start !== end) return ` · 第 ${start}–${end} 页`;
    if (start) return ` · 第 ${start} 页`;
    return "";
  }

  return (
    <dialog id="detail-dialog" className="detail-dialog cx-knowledge-detail" ref={dialog}>
      <div className="detail-head">
        <button className="back-button" type="button" onClick={() => dialog.current?.close()}>
          <Icon name="arrow-left" size={15} />
          全部知识库
        </button>
        <button className="icon-button" type="button" onClick={() => dialog.current?.close()} aria-label="关闭">
          <Icon name="close" size={16} />
        </button>
      </div>

      <div className="detail-title">
        <div className="kb-icon large">
          <Icon name="grid" size={19} />
        </div>
        <div>
          <span className="eyebrow">知识库</span>
          <h2>{kb.name}</h2>
          <p>{kb.description || "暂无描述"}</p>
        </div>
      </div>

      <div className="detail-columns">
        <section className="panel">
          <div className="panel-head">
            <div>
              <h3>文档</h3>
              <p>上传 PDF、TXT 或 Markdown，或从网页导入，解析完成后才能被检索</p>
            </div>
            <div className="panel-head-actions">
              <button className="button subtle" type="button" onClick={() => setUrlImportOpen((open) => !open)}>
                <Icon name="paperclip" size={14} />
                导入 URL
              </button>
              <label className="button primary upload-button">
                <Icon name="upload" size={14} />
                {uploading ? "上传中…" : "上传文档"}
                <input
                  id="upload-file"
                  type="file"
                  accept=".pdf,.txt,.md,application/pdf,text/plain,text/markdown"
                  hidden
                  onChange={onFile}
                  disabled={uploading}
                  multiple
                />
              </label>
            </div>
          </div>
          {urlImportOpen && (
            <div className="url-import">
              <input
                aria-label="要导入的网页地址"
                placeholder="粘贴网页 URL，回车导入（自动提取正文、标题与来源）"
                value={importUrl}
                onChange={(event) => setImportUrl(event.target.value)}
                onKeyDown={(event) => { if (event.key === "Enter") void importFromUrl(); }}
              />
              <button className="button primary" type="button" disabled={importingUrl || !importUrl.trim()} onClick={() => void importFromUrl()}>
                {importingUrl ? "抓取中…" : "抓取并入库"}
              </button>
            </div>
          )}
          <div className={`upload-dropzone ${dragging ? "dragging" : ""}`} onDragOver={(event) => { event.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={onDrop}>
            <Icon name="upload" size={18} />
            <span><strong>拖入文件，或点击上方按钮上传</strong><small>支持 PDF、TXT、Markdown · 可一次选择多个文件</small></span>
          </div>
          <div className="document-tools">
            <div className="search-wrap"><Icon name="search" size={14} /><input aria-label="搜索文档" placeholder="搜索文档名称" value={documentFilter} onChange={(event) => setDocumentFilter(event.target.value)} /></div>
            <select aria-label="筛选文档状态" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}><option value="all">全部状态</option><option value="indexed">可检索</option><option value="queued">排队中</option><option value="failed">失败</option></select>
            <div className="view-toggle" role="group" aria-label="文档视图">
              <button type="button" className={viewMode === "list" ? "active" : ""} onClick={() => setViewMode("list")} title="列表视图">列表</button>
              <button type="button" className={viewMode === "table" ? "active" : ""} onClick={() => setViewMode("table")} title="表格视图（Bases）">表格</button>
            </div>
            {viewMode === "table" && (
              <select aria-label="分组字段" value={groupBy} onChange={(event) => setGroupBy(event.target.value)}>
                <option value="">不分组</option>
                {groupKeys.map((key) => <option key={key} value={key}>按 {key}</option>)}
              </select>
            )}
            <button className="button subtle" type="button" onClick={() => void loadDocuments()}>刷新</button>
          </div>
          <div id="documents" className={viewMode === "table" ? "document-table" : "document-list"}>
            {visibleDocuments.length === 0 ? (
              <div className="doc-empty">{documents.length ? "没有匹配的文档" : "上传文档后即可开始检索"}</div>
            ) : viewMode === "table" ? (
              <table className="doc-table">
                <thead>
                  <tr>
                    <th className="sortable" onClick={() => toggleSort("filename")}>文件{sortIndicator("filename")}</th>
                    <th className="sortable" onClick={() => toggleSort("status")}>状态{sortIndicator("status")}</th>
                    <th className="sortable" onClick={() => toggleSort("byte_size")}>大小{sortIndicator("byte_size")}</th>
                    <th className="sortable" onClick={() => toggleSort("version")}>版本{sortIndicator("version")}</th>
                    <th className="sortable" onClick={() => toggleSort("created_at")}>上传时间{sortIndicator("created_at")}</th>
                    <th>属性</th>
                    <th className="col-actions"></th>
                  </tr>
                </thead>
                {groupedDocuments ? (
                  groupedDocuments.map(([group, groupDocs]) => (
                    <tbody key={group}>
                      <tr className="doc-group-row"><td colSpan={7}><span className="group-name">{group}</span><span className="group-count">{groupDocs.length} 个文档</span></td></tr>
                      {groupDocs.map((document) => (
                        <tr key={document.id}>
                          <td className="doc-name"><span className="file-icon sm">{fileBadge(document.filename)}</span><span className="doc-filename">{document.filename}</span></td>
                          <td><span className={`run-status ${document.status}`}>{document.status}</span>{document.index_error && <span className="document-error" title={document.index_error}> · 错误</span>}</td>
                          <td>{formatBytes(document.byte_size)}</td>
                          <td>v{document.version}</td>
                          <td>{formatDate(document.created_at)}</td>
                          <td>{metaChips(document)}</td>
                          <td className="doc-actions">{docActions(document)}</td>
                        </tr>
                      ))}
                    </tbody>
                  ))
                ) : (
                  <tbody>
                    {sortedDocuments.map((document) => (
                      <tr key={document.id}>
                        <td className="doc-name"><span className="file-icon sm">{fileBadge(document.filename)}</span><span className="doc-filename">{document.filename}</span></td>
                        <td><span className={`run-status ${document.status}`}>{document.status}</span>{document.index_error && <span className="document-error" title={document.index_error}> · 错误</span>}</td>
                        <td>{formatBytes(document.byte_size)}</td>
                        <td>v{document.version}</td>
                        <td>{formatDate(document.created_at)}</td>
                        <td>{metaChips(document)}</td>
                        <td className="doc-actions">{docActions(document)}</td>
                      </tr>
                    ))}
                  </tbody>
                )}
              </table>
            ) : (
              visibleDocuments.map((document) => (
                <div key={document.id} className="doc-row">
                  <div className="file-icon">{fileBadge(document.filename)}</div>
                  <div className="doc-info">
                    <strong>
                      {document.filename} · v{document.version}
                    </strong>
                    <small title={`sha256: ${document.checksum}`}>
                      <span className={`run-status ${document.status}`}>{document.status}</span>
                      {" · "}
                      {formatBytes(document.byte_size)} · {document.chunk_count} 片段 · {document.checksum.slice(0, 10)}
                    </small>
                    {document.index_error && <small className="document-error" title={document.index_error}>索引错误：{document.index_error}</small>}
                  </div>
                  <div className="doc-actions">{docActions(document)}</div>
                </div>
              ))
            )}
          </div>
          {isAdmin && aclDocument && (
            <div className="acl-editor" aria-label="文档可见范围设置">
              <div className="acl-editor-head"><div><strong>{aclDocument.filename}</strong><small>明确授权后，仅所列用户、部门或角色可读；管理员仍可管理。</small></div><button className="button subtle" type="button" onClick={() => setAclDocument(null)}>关闭</button></div>
              <div className="acl-chip-list">
                {aclEntries.length === 0 ? <span className="acl-default">未设置专属范围：沿用数据源权限；人工上传文档对租户内用户可见。</span> : aclEntries.map((entry) => (
                  <span className="acl-chip" key={`${entry.subject_type}:${entry.subject_id}`}>{aclLabel(entry)}<button type="button" aria-label={`移除 ${aclLabel(entry)}`} onClick={() => setAclEntries((current) => current.filter((item) => item !== entry))}>×</button></span>
                ))}
              </div>
              <div className="acl-add-row">
                <select aria-label="授权对象类型" value={aclTargetType} onChange={(event) => { setAclTargetType(event.target.value as "department" | "user" | "role"); setAclTarget(""); }}><option value="department">部门</option><option value="user">用户</option><option value="role">角色</option></select>
                {aclTargetType === "role" ? <input aria-label="角色名称" placeholder="输入角色名称" value={aclTarget} onChange={(event) => setAclTarget(event.target.value)} /> : <select aria-label="授权对象" value={aclTarget} onChange={(event) => setAclTarget(event.target.value)}><option value="">选择{aclTargetType === "user" ? "用户" : "部门"}</option>{aclTargetType === "user" ? users.map((user) => <option key={user.id} value={user.id}>{user.display_name} · {user.email}</option>) : departments.map((department) => <option key={department.id} value={department.id}>{department.name}</option>)}</select>}
                <button className="button subtle" type="button" disabled={!aclTarget.trim()} onClick={addAclTarget}>添加</button>
                <button className="button primary" type="button" disabled={savingAcl} onClick={() => void saveAcl()}>{savingAcl ? "保存中…" : "保存范围"}</button>
              </div>
            </div>
          )}
          {metadataDocument && (
            <div className="acl-editor metadata-editor" aria-label="文档属性编辑">
              <div className="acl-editor-head">
                <div><strong>{metadataDocument.filename}</strong><small>以 JSON 形式编辑文档元数据，例如 title、tags、category、source。每个版本独立保存。</small></div>
                <button className="button subtle" type="button" onClick={() => setMetadataDocument(null)}>关闭</button>
              </div>
              {templates.length > 0 && (
                <div className="acl-add-row template-apply">
                  <select aria-label="套用模板" value="" onChange={(event) => {
                    const template = templates.find((item) => item.id === event.target.value);
                    if (template) applyTemplate(template);
                  }}>
                    <option value="" disabled>套用模板…</option>
                    {templates.map((template) => <option key={template.id} value={template.id}>{template.kind} · {template.name}</option>)}
                  </select>
                </div>
              )}
              <textarea className="metadata-json" rows={9} spellCheck={false} aria-label="文档属性 JSON" value={metadataDraft} onChange={(event) => setMetadataDraft(event.target.value)} />
              <div className="acl-add-row">
                <button className="button primary" type="button" disabled={savingMetadata} onClick={() => void saveMetadata()}>{savingMetadata ? "保存中…" : "保存属性"}</button>
              </div>
            </div>
          )}
          {linksDocument && (
            <div className="acl-editor links-editor" aria-label="引用关系">
              <div className="acl-editor-head">
                <div><strong>{linksDocument.filename}</strong><small>反向链接（谁引用了它）与正向引用（它引用了谁）。</small></div>
                <button className="button subtle" type="button" onClick={() => setLinksDocument(null)}>关闭</button>
              </div>
              {linksLoading ? (
                <p className="links-empty">加载中…</p>
              ) : (
                <>
                  <div className="relation-section">
                    <span className="relation-label">反向链接（被引用）</span>
                    {backlinks.length === 0 ? (
                      <p className="links-empty">暂未被其他文档引用</p>
                    ) : (
                      <ul className="relation-list">
                        {backlinks.map((relation) => (
                          <li key={relation.id}>
                            <span className="relation-name">{relation.filename} · v{relation.version}</span>
                            <span className="relation-type">{relation.relation_type}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                  <div className="relation-section">
                    <span className="relation-label">正向引用（引用了谁）</span>
                    {relations.length === 0 ? (
                      <p className="links-empty">本文档尚未引用其他文档</p>
                    ) : (
                      <ul className="relation-list">
                        {relations.map((relation) => (
                          <li key={relation.id}>
                            <span className="relation-name">{relation.filename} · v{relation.version}</span>
                            <span className="relation-type">{relation.relation_type}</span>
                            <button className="relation-remove" type="button" title="删除引用" onClick={() => void removeRelation(relation)}>×</button>
                          </li>
                        ))}
                      </ul>
                    )}
                    <div className="acl-add-row relation-create">
                      <select aria-label="引用目标文档" value={relationTargetId} onChange={(event) => setRelationTargetId(event.target.value)}>
                        <option value="">选择要引用的文档…</option>
                        {documents.filter((document) => document.id !== linksDocument.id).map((document) => <option key={document.id} value={document.id}>{document.filename} · v{document.version}</option>)}
                      </select>
                      <input aria-label="关系类型" placeholder="关系类型（默认 references）" value={relationType} onChange={(event) => setRelationType(event.target.value)} />
                      <button className="button subtle" type="button" disabled={!relationTargetId.trim() || savingRelation} onClick={() => void createRelation()}>添加引用</button>
                    </div>
                  </div>
                </>
              )}
            </div>
          )}
          {graphDocument && (
            <div className="acl-editor graph-editor" aria-label="知识图谱">
              <div className="acl-editor-head">
                <div><strong>{graphDocument.filename}</strong><small>围绕本文档的局部知识图谱：文档关系与共享实体。</small></div>
                <button className="button subtle" type="button" onClick={() => setGraphDocument(null)}>关闭</button>
              </div>
              {graphLoading ? (
                <p className="links-empty">加载图谱中…</p>
              ) : graph && graph.nodes.length > 0 ? (
                <div className="kg-wrap">
                  <KnowledgeGraphView
                    graph={graph}
                    onSelectDocument={(node) => { setGraphDocument(null); setDocumentFilter(node.label); }}
                  />
                  <p className="kg-hint">实体内圈 · 文档外圈；点击文档节点定位到该文档。</p>
                </div>
              ) : (
                <p className="links-empty">该文档暂无可视化的关系</p>
              )}
            </div>
          )}
          {versionsDocument && (
            <div className="acl-editor versions-editor" aria-label="版本历史">
              <div className="acl-editor-head">
                <div><strong>{versionsDocument.filename}</strong><small>同名文件每次上传生成一个新版本，可对比任意两个版本的内容变化。</small></div>
                <button className="button subtle" type="button" onClick={() => setVersionsDocument(null)}>关闭</button>
              </div>
              {versionsLoading ? (
                <p className="links-empty">加载版本中…</p>
              ) : versions && versions.versions.length > 0 ? (
                <>
                  <div className="versions-list">
                    {versions.versions.slice().reverse().map((item) => (
                      <div key={item.version} className="version-row">
                        <span className="version-badge">v{item.version}</span>
                        <span className="version-meta">{formatDate(item.created_at)} · {formatBytes(item.byte_size)} · {item.chunk_count} 片段</span>
                        {item.is_current ? (
                          <span className="version-current">当前</span>
                        ) : (
                          <button className="button subtle version-restore" type="button" disabled={restoringVersion === item.version} onClick={() => void restoreVersion(item.version)}>
                            {restoringVersion === item.version ? "恢复中…" : "恢复"}
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                  <div className="versions-bar">
                    <span>从</span>
                    <select aria-label="对比起始版本" value={diffFrom} onChange={(event) => setDiffFrom(Number(event.target.value))}>
                      {versions.versions.map((item) => <option key={item.version} value={item.version}>v{item.version}{item.is_current ? "（当前）" : ""}</option>)}
                    </select>
                    <span>到</span>
                    <select aria-label="对比目标版本" value={diffTo} onChange={(event) => setDiffTo(Number(event.target.value))}>
                      {versions.versions.map((item) => <option key={item.version} value={item.version}>v{item.version}{item.is_current ? "（当前）" : ""}</option>)}
                    </select>
                    <button className="button subtle" type="button" disabled={diffFrom === diffTo || diffLoading} onClick={() => void runDiff(versionsDocument.id, diffFrom, diffTo)}>对比</button>
                  </div>
                  {diffLoading ? (
                    <p className="links-empty">对比中…</p>
                  ) : diff ? (
                    <div className="diff-view">
                      <p className="diff-summary">{diff.answer.split("\n")[0]}</p>
                      <div className="diff-stats">
                        <span className="diff-count added">+{diff.counts.added} 新增</span>
                        <span className="diff-count removed">-{diff.counts.removed} 删除</span>
                        <span className="diff-count changed">~{diff.counts.changed} 修改</span>
                        <span className="diff-count unchanged">={diff.counts.unchanged} 未变</span>
                        <span className="diff-count sim">相似度 {Math.round(diff.similarity * 100)}%</span>
                      </div>
                      {diff.changes.changed.map((entry, index) => (
                        <div key={`changed-${index}`} className="diff-entry changed">
                          <div className="diff-meta">修改{diffPageHint(entry)}</div>
                          <div className="diff-before">- {entry.before}</div>
                          <div className="diff-after">+ {entry.after}</div>
                        </div>
                      ))}
                      {diff.changes.removed.map((entry, index) => (
                        <div key={`removed-${index}`} className="diff-entry removed">
                          <div className="diff-meta">删除{diffPageHint(entry)}</div>
                          <div className="diff-before">- {entry.text}</div>
                        </div>
                      ))}
                      {diff.changes.added.map((entry, index) => (
                        <div key={`added-${index}`} className="diff-entry added">
                          <div className="diff-meta">新增{diffPageHint(entry)}</div>
                          <div className="diff-after">+ {entry.text}</div>
                        </div>
                      ))}
                      {diff.counts.added === 0 && diff.counts.removed === 0 && diff.counts.changed === 0 && (
                        <p className="links-empty">两个版本没有检测到实质内容变化</p>
                      )}
                    </div>
                  ) : (
                    <p className="links-empty">选择两个不同版本后点击「对比」</p>
                  )}
                </>
              ) : (
                <p className="links-empty">该文档暂无可用的版本历史</p>
              )}
            </div>
          )}
        </section>

        <section className="panel ask-panel">
          <div className="panel-head">
            <div>
              <h3>知识问答</h3>
              <p>回答基于检索到的原文片段，并标注来源</p>
            </div>
          </div>
          <form id="query-form" onSubmit={ask}>
            {!run && <div className="query-suggestions"><span>试试这样问</span>{["这份文档的主要变化是什么？", "请列出适用条件并注明出处"].map((suggestion) => <button key={suggestion} type="button" onClick={() => setQuestion(suggestion)}>{suggestion}</button>)}</div>}
            <textarea
              id="question"
              aria-label="向知识库提问"
              rows={3}
              placeholder="例如：我们的产品如何进行部署？"
              required
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
            />
            <button className="button primary full" type="submit" disabled={asking}>
              <Icon name="spark" size={15} />
              {asking ? "正在检索…" : "检索并回答"}
            </button>
          </form>

          {run && (
            <div id="answer-box" className="answer-box">
              <div className="answer-actions"><button className="button subtle" type="button" onClick={() => void copyAnswer()}>复制回答</button><button className="button subtle" type="button" onClick={() => { setRun(null); setMessages([]); setConversationId(null); setQuestion(""); }}>新对话</button></div>
              <strong>Agent 执行轨迹</strong>
              <ul className="trace-list">
                {trace.map((item) => (
                  <li key={item.key}>
                    {item.text}{item.detail ? ` · ${item.detail}` : ""}
                  </li>
                ))}
                {trace.length === 0 && <li>本次运行没有工具步骤</li>}
              </ul>
              <hr />
              <div className="conversation">
                {messages.map((message, index) => (
                  <div key={`${message.role}-${index}`} className={`conversation-message ${message.role}`}>
                    <strong>{message.role === "user" ? "你" : "IPX Agent"}</strong>
                    <p>{message.content}</p>
                    {message.role === "assistant" &&
                      (message.citations ?? []).map((citation, citationIndex) => (
                        <div key={`${index}-${citationIndex}`} className="citation">
                          <button className="citation-source" type="button" onClick={() => void openCitation(citation)} disabled={!citation.document_id || citation.version == null || citation.chunk_index == null} title="打开原始文档并定位引用页">
                            {citation.filename}{pageLabel(citation.page_start, citation.page_end)} · 片段 {(citation.chunk_index ?? 0) + 1} ↗
                          </button>
                          {citation.text}
                        </div>
                      ))}
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>
      </div>
    </dialog>
  );
}
