import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent, type DragEvent, type FormEvent } from "react";

import { api, uploadDocument } from "../api";
import { fileBadge, formatBytes, pageLabel } from "../lib/format";
import type { AgentRunResult, Citation, ConversationMessage, Department, DocumentAclEntry, DocumentItem, KnowledgeBase, UserChoice } from "../types";
import { Icon } from "./Icon";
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
  const visibleDocuments = useMemo(() => documents.filter((document) =>
    document.filename.toLowerCase().includes(documentFilter.trim().toLowerCase()) &&
    (statusFilter === "all" || document.status === statusFilter)
  ), [documents, documentFilter, statusFilter]);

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

  return (
    <dialog id="detail-dialog" className="detail-dialog" ref={dialog}>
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
              <p>上传 PDF、TXT 或 Markdown 文件，解析完成后才能被检索</p>
            </div>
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
          <div className={`upload-dropzone ${dragging ? "dragging" : ""}`} onDragOver={(event) => { event.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={onDrop}>
            <Icon name="upload" size={18} />
            <span><strong>拖入文件，或点击上方按钮上传</strong><small>支持 PDF、TXT、Markdown · 可一次选择多个文件</small></span>
          </div>
          <div className="document-tools">
            <div className="search-wrap"><Icon name="search" size={14} /><input aria-label="搜索文档" placeholder="搜索文档名称" value={documentFilter} onChange={(event) => setDocumentFilter(event.target.value)} /></div>
            <select aria-label="筛选文档状态" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}><option value="all">全部状态</option><option value="indexed">可检索</option><option value="queued">排队中</option><option value="failed">失败</option></select>
            <button className="button subtle" type="button" onClick={() => void loadDocuments()}>刷新</button>
          </div>
          <div id="documents" className="document-list">
            {visibleDocuments.length === 0 ? (
              <div className="doc-empty">{documents.length ? "没有匹配的文档" : "上传文档后即可开始检索"}</div>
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
                  {document.status === "failed" && <button className="button subtle doc-reindex" type="button" disabled={busyDocument === document.id} onClick={() => void reindex(document)}>重新索引</button>}
                  {isAdmin && <button className="button subtle doc-acl" type="button" onClick={() => void openAcl(document)}>可见范围</button>}
                  <button
                    className="doc-download"
                    type="button"
                    title="下载文档"
                    onClick={() => void download(document)}
                  >
                    <Icon name="download" size={15} />
                  </button>
                  <button
                    className="doc-remove"
                    type="button"
                    title="删除文档"
                    onClick={() => void remove(document)}
                    disabled={busyDocument === document.id}
                  >
                    <Icon name="close" size={15} />
                  </button>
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
