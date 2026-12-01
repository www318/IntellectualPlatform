import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import "../pages/files.css";
import { api } from "../api";
import { formatBytes, formatDateTime, shortId } from "../lib/format";
import type { AgentWorkspace, WorkspaceEntry, WorkspaceFileContent, WorkspaceListing } from "../types";
import { ContentPanel, DataRow, EmptyHint, FactList, PageHeader, PrimaryButton } from "./content";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";

interface Props {
  notify: Notify;
}

/** 工作区状态 → 可见范围文案。 */
const VISIBILITY: Record<string, string> = {
  active: "Agent 运行时可读写",
  archived: "已归档，仅保留快照",
};

function visibilityLabel(status: string): string {
  return VISIBILITY[status] ?? status;
}

/** 把 "notes/demo.md" 拆成面包屑片段，父级路径可直接点击回退。 */
function crumbs(path: string): { label: string; path: string }[] {
  const parts = path.split("/").filter(Boolean);
  const trail = [{ label: "根目录", path: "" }];
  parts.forEach((part, index) => {
    trail.push({ label: part, path: parts.slice(0, index + 1).join("/") });
  });
  return trail;
}

export function AgentWorkspaces({ notify }: Props) {
  const [items, setItems] = useState<AgentWorkspace[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [listing, setListing] = useState<WorkspaceListing | null>(null);
  const [path, setPath] = useState("");
  const [preview, setPreview] = useState<WorkspaceFileContent | null>(null);
  const [previewEntry, setPreviewEntry] = useState<WorkspaceEntry | null>(null);
  const [fullPreview, setFullPreview] = useState<WorkspaceFileContent | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [name, setName] = useState("");
  const [draftPath, setDraftPath] = useState("");
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const nameRef = useRef<HTMLInputElement>(null);

  const selected = useMemo(() => items.find((item) => item.id === selectedId) ?? null, [items, selectedId]);
  const entries = listing?.entries ?? [];

  const load = useCallback(async () => {
    try {
      const workspaces = await api.workspaces();
      setItems(workspaces);
      setSelectedId((current) => (workspaces.some((item) => item.id === current) ? current : workspaces[0]?.id ?? ""));
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载工作区失败");
    }
  }, [notify]);

  useEffect(() => {
    void load();
  }, [load]);

  const openPath = useCallback(
    async (workspaceId: string, next: string) => {
      if (!workspaceId) return;
      try {
        const result = await api.workspaceFiles(workspaceId, next);
        setListing(result);
        setPath(next);
        setPreview(null);
        setPreviewEntry(null);
        setFullPreview(null);
        setDetailOpen(false);
      } catch (error) {
        notify(error instanceof Error ? error.message : "读取目录失败");
      }
    },
    [notify],
  );

  useEffect(() => {
    void openPath(selectedId, "");
  }, [selectedId, openPath]);

  const create = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    try {
      const created = await api.createWorkspace(name.trim() ? { name: name.trim() } : {});
      setName("");
      notify(`已创建 ${created.name}`);
      await load();
      setSelectedId(created.id);
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建工作区失败");
    } finally {
      setBusy(false);
    }
  };

  const openEntry = async (entry: WorkspaceEntry) => {
    if (entry.type === "dir") {
      await openPath(selectedId, entry.path);
      return;
    }
    try {
      setPreview(await api.readWorkspaceFile(selectedId, entry.path));
      setPreviewEntry(entry);
      setFullPreview(null);
    } catch (error) {
      notify(error instanceof Error ? error.message : "读取文件失败");
    }
  };

  const write = async (event: FormEvent) => {
    event.preventDefault();
    if (!selected || !draftPath.trim()) return;
    setBusy(true);
    try {
      const result = await api.writeWorkspaceFile(selected.id, {
        path: draftPath.trim(),
        content: draft,
        encoding: "utf8",
        append: false,
      });
      notify(`已写入 ${result.path}（${formatBytes(result.bytes)}）`);
      setDraft("");
      await load();
      await openPath(selected.id, path);
    } catch (error) {
      notify(error instanceof Error ? error.message : "写入文件失败");
    } finally {
      setBusy(false);
    }
  };

  const remove = async (workspace: AgentWorkspace) => {
    if (!window.confirm(`归档工作区「${workspace.name}」？目录会停止可读，但快照保留。`)) return;
    try {
      await api.deleteWorkspace(workspace.id);
      notify("已归档工作区");
      await load();
    } catch (error) {
      notify(error instanceof Error ? error.message : "归档失败");
    }
  };

  const snapshot = async (upload: boolean) => {
    if (!selected) return;
    try {
      const result = await api.snapshotWorkspace(selected.id, upload);
      notify(`快照完成：${result.files} 个文件，${formatBytes(result.bytes)}${result.object_key ? "，已上传对象存储" : ""}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "快照失败");
    }
  };

  const restore = async () => {
    if (!selected) return;
    try {
      const result = await api.restoreWorkspace(selected.id);
      notify(`已从快照恢复 ${result.files} 个文件`);
      await openPath(selected.id, path);
    } catch (error) {
      notify(error instanceof Error ? error.message : "恢复失败");
    }
  };

  /** 「查看完整详情」：用更大的读取上限拿回完整内容，并展开通栏详情。 */
  const openFullDetail = async () => {
    if (!selected || !preview) return;
    setDetailOpen(true);
    try {
      setFullPreview(await api.readWorkspaceFile(selected.id, preview.path, 4 * 1024 * 1024));
    } catch (error) {
      notify(error instanceof Error ? error.message : "读取完整内容失败");
    }
  };

  const previewFacts = [
    { label: "所有者", value: selected ? shortId(selected.owner_user_id) : "—" },
    { label: "可见范围", value: selected ? visibilityLabel(selected.status) : "—" },
    { label: "引用", value: preview ? preview.path : path || "根目录" },
    { label: "更新时间", value: previewEntry ? formatDateTime(previewEntry.modified_at) : "—" },
  ];

  const workspaceFacts = selected
    ? [
        { label: "状态", value: visibilityLabel(selected.status) },
        { label: "文件数", value: `${selected.file_count} / ${selected.quota_files}` },
        { label: "占用", value: `${formatBytes(selected.byte_count)} / ${formatBytes(selected.quota_bytes)}` },
        { label: "过期", value: formatDateSafe(selected.expires_at) },
        { label: "最近活跃", value: formatDateTime(selected.last_activity_at) },
        { label: "Agent", value: selected.agent_id ?? "—" },
        { label: "运行", value: selected.run_id ?? "—" },
      ]
    : [];

  return (
    <section className="cx-files">
      <PageHeader
        title="工作区"
        subtitle="Agent 运行时可读写的目录，带路径边界与配额约束。"
        actions={(
          <PrimaryButton
            onClick={() => {
              nameRef.current?.focus();
              nameRef.current?.scrollIntoView({ block: "nearest" });
            }}
          >
            <Icon name="plus" size={15} />
            创建工作区
          </PrimaryButton>
        )}
      />

      <ContentPanel
        title="Agent 工作区"
        detail="查看受控文件树、执行上下文和最近操作。"
      >
        {null}
      </ContentPanel>

      <div className="cx-files-grid">
        <ContentPanel
          title="目录"
          detail="按任务与项目组织"
          actions={<span className="cx-files-count">{items.length} 个工作区</span>}
        >
          {items.length === 0 ? (
            <EmptyHint>还没有工作区。新建一个即可写入文件。</EmptyHint>
          ) : (
            <ul className="cx-files-nav">
              {items.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    className={`cx-files-nav-item${item.id === selectedId ? " is-active" : ""}`}
                    onClick={() => setSelectedId(item.id)}
                    aria-current={item.id === selectedId}
                  >
                    <span className="cx-files-nav-name">
                      <Icon name="book" size={14} />
                      {item.name}
                    </span>
                    <span className="cx-files-nav-meta">
                      {item.file_count}/{item.quota_files} 文件 · {formatBytes(item.byte_count)} · 活跃{" "}
                      {formatDateTime(item.last_activity_at)}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}

          <form className="cx-files-form" onSubmit={create}>
            <label className="cx-files-field">
              <span>工作区名称</span>
              <input
                ref={nameRef}
                className="cx-files-input"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="工作区名称，可留空"
                aria-label="工作区名称"
              />
            </label>
            <PrimaryButton type="submit" disabled={busy}>
              创建工作区
            </PrimaryButton>
          </form>
        </ContentPanel>

        <ContentPanel
          title="最近文件"
          detail="名称、来源、权限与更新时间"
          actions={selected ? (
            <div className="cx-files-actions">
              <button className="cx-files-button" type="button" onClick={() => void snapshot(false)}>快照</button>
              <button className="cx-files-button" type="button" onClick={() => void snapshot(true)}>快照并上传</button>
              <button className="cx-files-button" type="button" onClick={() => void restore()}>恢复</button>
              <button className="cx-files-button" type="button" onClick={() => void remove(selected)}>归档</button>
            </div>
          ) : null}
        >
          {!selected ? (
            <EmptyHint>选择或新建一个工作区，这里会列出它可以读写的文件。</EmptyHint>
          ) : (
            <>
              <nav className="cx-files-breadcrumb" aria-label="工作区路径">
                {crumbs(path).map((crumb, index, all) => (
                  <span key={crumb.path || "root"}>
                    <button type="button" onClick={() => void openPath(selected.id, crumb.path)}>
                      {crumb.label}
                    </button>
                    {index < all.length - 1 && <span className="cx-files-breadcrumb-sep">/</span>}
                  </span>
                ))}
              </nav>

              {entries.length === 0 ? (
                <EmptyHint>这个目录是空的。</EmptyHint>
              ) : (
                <ul className="cx-files-list">
                  {entries.map((entry) => (
                    <li key={entry.path}>
                      <DataRow
                        name={entry.path.split("/").pop() || entry.path}
                        detail={`${entry.type === "dir" ? "目录" : formatBytes(entry.bytes)} · ${formatDateTime(entry.modified_at)} · ${entry.path}`}
                        leading={<Icon name={entry.type === "dir" ? "book" : "file"} size={15} />}
                        action={entry.type === "dir" ? "打开" : "预览"}
                        onAction={() => void openEntry(entry)}
                      />
                    </li>
                  ))}
                </ul>
              )}

              <form className="cx-files-form" onSubmit={write}>
                <label className="cx-files-field">
                  <span>写入文件</span>
                  <small>路径相对工作区根目录，父目录会自动创建。</small>
                  <input
                    className="cx-files-input"
                    value={draftPath}
                    onChange={(event) => setDraftPath(event.target.value)}
                    placeholder={path ? `${path}/新文件.md` : "notes/todo.md"}
                    aria-label="文件路径"
                  />
                </label>
                <label className="cx-files-field">
                  <span>文件内容</span>
                  <textarea
                    className="cx-files-textarea"
                    value={draft}
                    onChange={(event) => setDraft(event.target.value)}
                    rows={5}
                    placeholder="文件内容"
                    aria-label="文件内容"
                  />
                </label>
                <PrimaryButton type="submit" disabled={busy || !draftPath.trim()}>
                  写入
                </PrimaryButton>
              </form>
            </>
          )}
        </ContentPanel>

        <ContentPanel title="预览与权限" detail="选中文件后展示详情。">
          {preview ? (
            <div className="cx-files-preview">
              <div className="cx-files-preview-head">
                <strong>{preview.path}</strong>
                <span>
                  {formatBytes(preview.bytes)} · {preview.encoding}
                  {preview.truncated ? " · 已截断" : ""}
                </span>
              </div>
              <pre>{preview.content}</pre>
            </div>
          ) : (
            <div className="cx-files-preview cx-files-preview-empty">文件内容预览</div>
          )}

          <FactList facts={previewFacts} />

          <div className="cx-files-aside-action">
            <PrimaryButton onClick={() => void openFullDetail()} disabled={!preview}>
              查看完整详情
            </PrimaryButton>
          </div>
        </ContentPanel>
      </div>

      {detailOpen && selected ? (
        <ContentPanel title="工作区详情" detail={`${selected.name} · 配额与执行上下文`}>
          <div className="cx-files-detail-grid">
            <div>
              <h4 className="cx-files-section-title">工作区信息</h4>
              <FactList facts={workspaceFacts} />
            </div>
            <div>
              <h4 className="cx-files-section-title">完整文件内容</h4>
              {fullPreview ? (
                <div className="cx-files-preview">
                  <div className="cx-files-preview-head">
                    <strong>{fullPreview.path}</strong>
                    <span>
                      {formatBytes(fullPreview.bytes)} · {fullPreview.encoding}
                      {fullPreview.truncated ? " · 已截断" : ""}
                    </span>
                  </div>
                  <pre>{fullPreview.content}</pre>
                </div>
              ) : (
                <EmptyHint>正在读取完整内容…</EmptyHint>
              )}
            </div>
          </div>
        </ContentPanel>
      ) : null}
    </section>
  );
}

function formatDateSafe(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString();
}
