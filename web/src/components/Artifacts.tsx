import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import "../pages/files.css";
import { api } from "../api";
import { formatBytes, formatDateTime, shortId } from "../lib/format";
import type { Artifact, ArtifactDetail } from "../types";
import { ContentPanel, DataRow, EmptyHint, FactList, PageHeader, PrimaryButton, SearchField } from "./content";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";

interface Props {
  notify: Notify;
}

const statusLabel: Record<string, string> = {
  ready: "可下载",
  pending: "处理中",
  failed: "失败",
};

/** 目录分类：按文件类型分桶，数量来自真实产物。 */
type CategoryId = "all" | "report" | "slides" | "sheet" | "code";

const CATEGORIES: { id: CategoryId; label: string; icon: "layers" | "file" | "monitor" | "database" | "code" }[] = [
  { id: "all", label: "全部产物", icon: "layers" },
  { id: "report", label: "报告", icon: "file" },
  { id: "slides", label: "演示文稿", icon: "monitor" },
  { id: "sheet", label: "表格", icon: "database" },
  { id: "code", label: "代码", icon: "code" },
];

/** 每个分类匹配的文件后缀与媒体类型关键字。 */
const CATEGORY_MATCH: Record<CategoryId, { exts: string[]; media: string[] }> = {
  all: { exts: [], media: [] },
  report: { exts: ["pdf", "doc", "docx", "md", "txt", "rtf"], media: ["pdf", "document", "text"] },
  slides: { exts: ["ppt", "pptx", "key", "odp"], media: ["presentation"] },
  sheet: { exts: ["xls", "xlsx", "csv", "ods"], media: ["sheet", "csv", "excel"] },
  code: {
    exts: ["py", "js", "ts", "tsx", "jsx", "java", "go", "rs", "rb", "sh", "sql", "json", "yaml", "yml", "html", "css"],
    media: ["script", "json", "code"],
  },
};

function extensionOf(filename: string): string {
  const parts = filename.toLowerCase().split(".");
  return parts.length > 1 ? parts[parts.length - 1] ?? "" : "";
}

function inCategory(item: Artifact, category: CategoryId): boolean {
  if (category === "all") return true;
  const match = CATEGORY_MATCH[category];
  const media = item.media_type.toLowerCase();
  return match.exts.includes(extensionOf(item.filename)) || match.media.some((hint) => media.includes(hint));
}

export function Artifacts({ notify }: Props) {
  const [items, setItems] = useState<Artifact[]>([]);
  const [category, setCategory] = useState<CategoryId>("all");
  const [filter, setFilter] = useState("");
  const [detail, setDetail] = useState<ArtifactDetail | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [artifactKey, setArtifactKey] = useState("");
  const [versionFile, setVersionFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const uploadRef = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    try {
      setItems(await api.artifacts());
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载产物失败");
    }
  }, [notify]);

  useEffect(() => {
    void load();
  }, [load]);

  const open = async (artifactId: string) => {
    try {
      setDetail(await api.artifact(artifactId));
      setDetailOpen(false);
    } catch (error) {
      notify(error instanceof Error ? error.message : "读取产物详情失败");
    }
  };

  const publish = async (event: FormEvent) => {
    event.preventDefault();
    if (!file) {
      notify("先选择一个文件");
      return;
    }
    setBusy(true);
    try {
      const created = await api.publishArtifact(file, {
        name: name.trim() || file.name,
        artifact_key: artifactKey.trim(),
        media_type: file.type,
      });
      notify(`已发布 ${created.name} v${created.version}`);
      setFile(null);
      setName("");
      setArtifactKey("");
      setUploadOpen(false);
      await load();
      await open(created.id);
    } catch (error) {
      notify(error instanceof Error ? error.message : "发布失败");
    } finally {
      setBusy(false);
    }
  };

  const addVersion = async (event: FormEvent) => {
    event.preventDefault();
    if (!detail || !versionFile) return;
    setBusy(true);
    try {
      const created = await api.publishArtifactVersion(detail.id, versionFile, {
        name: detail.name,
        media_type: versionFile.type,
      });
      notify(`已发布 v${created.version}`);
      setVersionFile(null);
      await load();
      await open(detail.id);
    } catch (error) {
      notify(error instanceof Error ? error.message : "发布新版本失败");
    } finally {
      setBusy(false);
    }
  };

  const download = async (artifact: Artifact | ArtifactDetail) => {
    try {
      const signed = await api.artifactDownload(artifact.id);
      window.open(signed.download_url, "_blank", "noopener,noreferrer");
    } catch (error) {
      notify(error instanceof Error ? error.message : "获取下载地址失败");
    }
  };

  const counted = useMemo(() => {
    const map = new Map<CategoryId, number>();
    for (const item of items) {
      for (const category of CATEGORIES) {
        if (inCategory(item, category.id)) {
          map.set(category.id, (map.get(category.id) ?? 0) + 1);
        }
      }
    }
    return map;
  }, [items]);

  const visible = useMemo(() => {
    const query = filter.trim().toLocaleLowerCase();
    return items.filter((item) => {
      if (!inCategory(item, category)) return false;
      if (!query) return true;
      return `${item.name} ${item.filename} ${item.artifact_key}`.toLocaleLowerCase().includes(query);
    });
  }, [items, category, filter]);

  const detailFacts = detail
    ? [
        { label: "artifact_key", value: detail.artifact_key || "—" },
        { label: "状态", value: statusLabel[detail.status] ?? detail.status },
        { label: "sha256", value: `${shortId(detail.sha256)}…` },
        { label: "创建", value: formatDateTime(detail.created_at) },
      ]
    : [];

  const previewFacts = detail
    ? [
        { label: "所有者", value: shortId(detail.created_by) },
        { label: "可见范围", value: statusLabel[detail.status] ?? detail.status },
        { label: "引用", value: detail.artifact_key || detail.run_id || detail.workspace_id || "—" },
        { label: "版本", value: `v${detail.version}` },
      ]
    : [
        { label: "所有者", value: "—" },
        { label: "可见范围", value: "—" },
        { label: "引用", value: "—" },
        { label: "版本", value: "—" },
      ];

  return (
    <section className="cx-files">
      <PageHeader
        title="交付产物"
        subtitle="发布文件作为交付物，保留版本历史、校验和与可追溯的下载记录。"
        actions={(
          <PrimaryButton
            onClick={() => {
              setUploadOpen(true);
              uploadRef.current?.scrollIntoView({ block: "nearest" });
            }}
          >
            <Icon name="upload" size={15} />
            上传产物
          </PrimaryButton>
        )}
      />

      <ContentPanel
        title="交付产物"
        detail="从任务追溯生成文件与访问边界。"
      >
        {null}
      </ContentPanel>

      <div className="cx-files-grid">
        <ContentPanel
          title="目录"
          detail="按任务与项目组织"
          actions={<span className="cx-files-count">{items.length} 个产物</span>}
        >
          <ul className="cx-files-nav">
            {CATEGORIES.map((item) => (
              <li key={item.id}>
                <button
                  type="button"
                  className={`cx-files-nav-item${category === item.id ? " is-active" : ""}`}
                  onClick={() => setCategory(item.id)}
                  aria-current={category === item.id}
                >
                  <span className="cx-files-nav-name">
                    <Icon name={item.icon} size={14} />
                    {item.label}
                  </span>
                  <span className="cx-files-nav-meta">{counted.get(item.id) ?? 0} 个产物</span>
                </button>
              </li>
            ))}
          </ul>
        </ContentPanel>

        <ContentPanel
          title="产物列表"
          detail="名称、来源、权限与更新时间"
          actions={<span className="cx-files-count">{visible.length} 个</span>}
        >
          <div ref={uploadRef}>
            {uploadOpen ? (
              <form className="cx-files-form" onSubmit={publish}>
                <label className="cx-files-field">
                  <span>选择文件</span>
                  <span className="cx-files-file">
                    <Icon name="upload" size={15} />
                    <span>{file ? file.name : "选择要发布的文件"}</span>
                    <input
                      type="file"
                      onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                      aria-label="选择要发布的文件"
                    />
                  </span>
                </label>
                <label className="cx-files-field">
                  <span>产物名称</span>
                  <input
                    className="cx-files-input"
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    placeholder="产物名称，可留空"
                    aria-label="产物名称"
                  />
                </label>
                <label className="cx-files-field">
                  <span>artifact_key</span>
                  <input
                    className="cx-files-input"
                    value={artifactKey}
                    onChange={(event) => setArtifactKey(event.target.value)}
                    placeholder="artifact_key，可选"
                    aria-label="artifact_key"
                  />
                </label>
                <div className="cx-files-actions">
                  <PrimaryButton type="submit" disabled={busy || !file}>
                    发布
                  </PrimaryButton>
                  <button className="cx-files-button" type="button" onClick={() => setUploadOpen(false)}>
                    取消
                  </button>
                </div>
              </form>
            ) : null}
          </div>

          <SearchField
            value={filter}
            onChange={setFilter}
            placeholder="按名称、文件名或 artifact_key 过滤"
          />

          {visible.length === 0 ? (
            <EmptyHint>
              {items.length === 0
                ? "还没有产物。选一个文件发布，即可获得可下载地址与版本历史。"
                : "这个分类下还没有产物。"}
            </EmptyHint>
          ) : (
            <ul className="cx-files-list">
              {visible.map((item) => (
                <li key={item.id}>
                  <DataRow
                    name={item.name || item.filename}
                    detail={`${item.filename} · ${formatBytes(item.size_bytes)} · v${item.version} · ${statusLabel[item.status] ?? item.status} · ${formatDateTime(item.created_at)}`}
                    leading={<Icon name="file" size={15} />}
                    action="预览"
                    onAction={() => void open(item.id)}
                  >
                    <button
                      type="button"
                      className="cx-files-row-action"
                      onClick={() => void download(item)}
                    >
                      <Icon name="download" size={13} />
                      下载
                    </button>
                  </DataRow>
                </li>
              ))}
            </ul>
          )}
        </ContentPanel>

        <ContentPanel title="预览与权限" detail="选中文件后展示详情。">
          {detail ? (
            <div className="cx-files-preview cx-files-preview-file">
              <Icon name="file" size={22} />
              <strong>{detail.name || detail.filename}</strong>
              <span>{detail.media_type} · {formatBytes(detail.size_bytes)}</span>
            </div>
          ) : (
            <div className="cx-files-preview cx-files-preview-empty">文件内容预览</div>
          )}

          <FactList facts={previewFacts} />

          <div className="cx-files-aside-action">
            <PrimaryButton onClick={() => setDetailOpen(true)} disabled={!detail}>
              查看完整详情
            </PrimaryButton>
          </div>
        </ContentPanel>
      </div>

      {detailOpen && detail ? (
        <ContentPanel
          title="产物详情"
          detail={`${detail.name || detail.filename} · 版本历史、事件与校验和`}
          actions={(
            <PrimaryButton onClick={() => void download(detail)}>
              <Icon name="download" size={15} />
              下载 v{detail.version}
            </PrimaryButton>
          )}
        >
          <div className="cx-files-detail-grid">
            <div>
              <h4 className="cx-files-section-title">产物信息</h4>
              <FactList facts={detailFacts} />

              <h4 className="cx-files-section-title cx-files-section-title-spaced">版本历史</h4>
              {(detail.versions ?? []).length === 0 ? (
                <EmptyHint>还没有历史版本。</EmptyHint>
              ) : (
                <ul className="cx-files-versions">
                  {(detail.versions ?? []).map((version) => (
                    <li key={version.id} className="cx-files-version">
                      <span>v{version.version}</span>
                      <span>{version.filename}</span>
                      <span>{formatBytes(version.size_bytes)}</span>
                      <span>{formatDateTime(version.created_at)}</span>
                    </li>
                  ))}
                </ul>
              )}

              <form className="cx-files-form" onSubmit={addVersion}>
                <label className="cx-files-field">
                  <span>发布新版本</span>
                  <span className="cx-files-file">
                    <Icon name="upload" size={15} />
                    <span>{versionFile ? versionFile.name : "选择新版本文件"}</span>
                    <input
                      type="file"
                      onChange={(event) => setVersionFile(event.target.files?.[0] ?? null)}
                      aria-label="选择新版本文件"
                    />
                  </span>
                </label>
                <PrimaryButton type="submit" disabled={busy || !versionFile}>
                  发布新版本
                </PrimaryButton>
              </form>
            </div>

            <div>
              <h4 className="cx-files-section-title">事件</h4>
              {(detail.events ?? []).length === 0 ? (
                <EmptyHint>还没有事件记录。</EmptyHint>
              ) : (
                <ul className="cx-files-events">
                  {(detail.events ?? []).map((event, index) => (
                    <li key={`${event.event}-${index}`} className="cx-files-event">
                      <span className="chip">{event.event}</span>
                      <span>{formatDateTime(event.created_at)}</span>
                      <span>{JSON.stringify(event.detail)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </ContentPanel>
      ) : null}
    </section>
  );
}
