import { useCallback, useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";

import { api, uploadDocument } from "../api";
import { fileBadge, formatBytes, pageLabel } from "../lib/format";
import type { AgentRunResult, ConversationMessage, DocumentItem, KnowledgeBase } from "../types";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";

interface Props {
  kb: KnowledgeBase;
  notify: Notify;
  onClose: () => void;
}

export function KnowledgeBaseDetail({ kb, notify, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [uploading, setUploading] = useState(false);
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [run, setRun] = useState<AgentRunResult | null>(null);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);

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

  async function onFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setUploading(true);
    try {
      const result = await uploadDocument(kb.id, file);
      await loadDocuments();
      notify(result.status === "queued" ? "文档已上传，正在后台解析" : "文档已上传并解析");
    } catch (error) {
      notify(error instanceof Error ? error.message : "上传失败");
    } finally {
      setUploading(false);
    }
  }

  async function download(document: DocumentItem) {
    try {
      const result = await api.downloadUrl(document.id);
      window.open(result.download_url, "_blank", "noopener");
    } catch (error) {
      notify(error instanceof Error ? error.message : "下载失败");
    }
  }

  async function remove(document: DocumentItem) {
    try {
      await api.deleteDocument(document.id);
      await loadDocuments();
      notify("文档已删除");
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除失败");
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
          <span className="eyebrow">Knowledge Base</span>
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
              />
            </label>
          </div>
          <div id="documents" className="document-list">
            {documents.length === 0 ? (
              <div className="doc-empty">上传文档后即可开始检索</div>
            ) : (
              documents.map((document) => (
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
                  </div>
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
                  >
                    <Icon name="close" size={15} />
                  </button>
                </div>
              ))
            )}
          </div>
        </section>

        <section className="panel ask-panel">
          <div className="panel-head">
            <div>
              <h3>知识问答</h3>
              <p>回答基于检索到的原文片段，并标注来源</p>
            </div>
          </div>
          <form id="query-form" onSubmit={ask}>
            <textarea
              id="question"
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
              <strong>Agent 执行轨迹</strong>
              <ul className="trace-list">
                {run.plan.map((step) => (
                  <li key={step.step}>
                    步骤 {step.step} · {step.action} · {step.status}
                  </li>
                ))}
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
                          <strong>
                            {citation.filename}
                            {pageLabel(citation.page_start, citation.page_end)} · 片段{" "}
                            {(citation.chunk_index ?? 0) + 1}
                          </strong>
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
