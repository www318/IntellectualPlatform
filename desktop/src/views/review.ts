import type { CodeReviewGroup, CodeReviewResult } from "../types";
import type { ReviewFileRender, ReviewHunk } from "../review";
import { esc } from "../ui";

export interface ReviewInput {
  open: boolean;
  loading: boolean;
  loadingDone: number;
  loadingTotal: number;
  analyzing: boolean;
  error: string | null;
  fallback: boolean;
  result: CodeReviewResult | null;
  files: ReviewFileRender[];
  activeGroup: string | null;
  reviewed: Set<string>;
  collapsed: Set<string>;
  branch: string;
  approximate: boolean;
}

const STATUS_LABEL: Record<string, { label: string; tone: string }> = {
  untracked: { label: "未跟踪", tone: "" },
  modified: { label: "已修改", tone: "warn" },
  added: { label: "新增", tone: "ok" },
  deleted: { label: "已删除", tone: "danger" },
  renamed: { label: "重命名", tone: "brand" },
  conflicted: { label: "冲突", tone: "danger" },
  changed: { label: "变更", tone: "" },
};

const GROUP_ICONS = [
  '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="m5 8 4 4-4 4M12 16h7"/></svg>',
  '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><circle cx="12" cy="12" r="3"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1"/></svg>',
  '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 6h6v5H4zM14 13h6v5h-6z"/><path d="M10 8.5h4v7h-4"/></svg>',
  '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4M9 12h6M9 16h4"/></svg>',
];

function stats(additions: number, deletions: number, approximate = false): string {
  const prefix = approximate ? "≈" : "";
  return `<span class="ws-review-add">${prefix}+${additions}</span><span class="ws-review-del">−${deletions}</span>`;
}

function fileStats(file: ReviewFileRender): string {
  if (file.binary) return `<span class="ws-review-binary">二进制</span>`;
  return stats(file.additions, file.deletions, file.approximate);
}

function statusChip(status: string): string {
  const meta = STATUS_LABEL[status] ?? { label: status, tone: "" };
  return `<span class="chip${meta.tone ? ` ${meta.tone}` : ""}">${esc(meta.label)}</span>`;
}

function fileBody(file: ReviewFileRender, collapsed: boolean): string {
  if (collapsed) return "";
  if (file.error) {
    return `<div class="ws-review-file-empty">读取失败：${esc(file.error)}</div>`;
  }
  if (file.binary) {
    return `<div class="ws-review-file-empty">二进制文件，未生成内联差异。</div>`;
  }
  if (file.truncated) {
    return `<div class="ws-review-file-empty">${
      file.approximate ? "文件较大，增删行数为近似值；" : ""
    }差异过大，未内联显示。可点「编辑器」查看单文件 Diff。</div>`;
  }
  if (file.hunks.length === 0) {
    return `<div class="ws-review-file-empty">没有可显示的文本差异。</div>`;
  }
  return `<div class="ws-review-hunks">${file.hunks.map((hunk) => hunkHtml(hunk)).join("")}</div>`;
}

function hunkHtml(hunk: ReviewHunk): string {
  const rows = hunk.rows
    .map((row) => {
      const kindClass = row.kind === "add" ? " add" : row.kind === "del" ? " del" : "";
      return `<div class="ws-review-line${kindClass}">
        <span class="ws-review-no">${row.oldNo ?? ""}</span>
        <span class="ws-review-no">${row.newNo ?? ""}</span>
        <span class="ws-review-sign">${row.kind === "add" ? "+" : row.kind === "del" ? "−" : ""}</span>
        <code class="ws-review-code">${esc(row.text)}</code>
      </div>`;
    })
    .join("");
  return `<div class="ws-review-hunk"><div class="ws-review-hunk-head">${esc(hunk.header)}</div>${rows}</div>`;
}

function fileHtml(input: ReviewInput, file: ReviewFileRender): string {
  const reviewed = input.reviewed.has(file.path);
  const collapsed = input.collapsed.has(file.path);
  const name = file.path.split("/").pop() || file.path;
  const dir = file.path.slice(0, Math.max(0, file.path.length - name.length)).replace(/\/$/, "");
  return `<section class="ws-review-file${reviewed ? " reviewed" : ""}">
    <div class="ws-review-file-head">
      <button class="ws-review-caret${collapsed ? "" : " open"}" type="button" data-ws-review-file="${esc(file.path)}" title="${collapsed ? "展开" : "折叠"}">
        <svg width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" stroke-width="1.4"><path d="m3.5 2 3 3-3 3"/></svg>
      </button>
      <span class="ws-review-file-path" title="${esc(file.path)}">
        <span class="ws-review-file-name">${esc(name)}</span>
        ${dir ? `<span class="ws-review-file-dir">${esc(dir)}</span>` : ""}
      </span>
      ${statusChip(file.status)}
      <span class="ws-review-file-stats">${fileStats(file)}</span>
      <span class="ws-review-file-actions">
        <button class="ws-review-done${reviewed ? " on" : ""}" type="button" data-ws-review-done="${esc(file.path)}" aria-pressed="${reviewed}" title="${reviewed ? "标记为未读" : "标记为已读"}">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="${reviewed ? "M5 12.5 10 17.5 19 7" : "M12 5c-5 0-8 7-8 7s3 7 8 7 8-7 8-7-3-7-8-7Z"}"/><circle cx="12" cy="12" r="2.4"/></svg>
        </button>
        <button class="ws-review-open" type="button" data-ws-review-open-file="${esc(file.path)}" title="在编辑器中查看单文件 Diff">编辑器</button>
      </span>
    </div>
    ${fileBody(file, collapsed)}
  </section>`;
}

function groupCard(input: ReviewInput, group: CodeReviewGroup, index: number): string {
  const active = input.activeGroup === group.id;
  return `<button class="ws-review-card${active ? " active" : ""}" type="button" data-ws-review-group="${esc(group.id)}" aria-pressed="${active}">
    <span class="ws-review-card-icon">${GROUP_ICONS[index % GROUP_ICONS.length]}</span>
    <span class="ws-review-card-title">${esc(group.title)}</span>
    <span class="ws-review-card-meta">${stats(group.additions, group.deletions)}<span class="ws-review-card-files">${group.files.length} files</span></span>
  </button>`;
}

function groupSection(input: ReviewInput, group: CodeReviewGroup, index: number, files: Map<string, ReviewFileRender>): string {
  const rows = group.files
    .map((path) => files.get(path))
    .filter((file): file is ReviewFileRender => Boolean(file))
    .map((file) => fileHtml(input, file))
    .join("");
  return `<section class="ws-review-group">
    <div class="ws-review-group-head">
      <h2><span class="ws-review-group-icon">${GROUP_ICONS[index % GROUP_ICONS.length]}</span>${esc(group.title)}</h2>
      <span class="ws-review-group-meta">${stats(group.additions, group.deletions)}<span>${group.files.length} files</span></span>
    </div>
    ${group.summary ? `<p class="ws-review-summary">${esc(group.summary)}</p>` : ""}
    ${rows}
  </section>`;
}

export function renderReviewPanel(input: ReviewInput): string {
  const branch = input.branch || "detached HEAD";
  const files = input.files;
  const fileMap = new Map(files.map((file) => [file.path, file]));
  const totals = input.result?.totals ?? {
    files: files.length,
    additions: files.reduce((sum, file) => sum + file.additions, 0),
    deletions: files.reduce((sum, file) => sum + file.deletions, 0),
  };
  const reviewedCount = files.filter((file) => input.reviewed.has(file.path)).length;
  const busy = input.loading || input.analyzing;
  const groups = input.result?.groups ?? [];
  const visible = input.activeGroup ? groups.filter((group) => group.id === input.activeGroup) : groups;
  const ungrouped = input.result?.ungrouped ?? [];

  let body: string;
  if (input.loading) {
    body = `<div class="ws-review-loading">
      <div class="ws-review-loading-bar"><span style="width:${input.loadingTotal ? Math.round((input.loadingDone / input.loadingTotal) * 100) : 0}%"></span></div>
      <strong>正在读取变更 ${input.loadingDone}/${input.loadingTotal}</strong>
      <span>本地 git diff，不上传仓库</span>
    </div>`;
  } else if (input.analyzing) {
    body = `<div class="ws-review-loading">
      <div class="ws-review-loading-bar indeterminate"><span></span></div>
      <strong>正在分析变更…</strong>
      <span>由模型按变更意图分组，通常需要几秒</span>
    </div>`;
  } else if (files.length === 0) {
    body = `<div class="ws-review-empty">工作区干净，没有未提交的变更。</div>`;
  } else {
    body = `${visible.map((group) => groupSection(input, group, groups.indexOf(group), fileMap)).join("")}
      ${
        !input.activeGroup && ungrouped.length > 0
          ? `<section class="ws-review-group">
              <div class="ws-review-group-head"><h2><span class="ws-review-group-icon">${GROUP_ICONS[3]}</span>未分组</h2><span class="ws-review-group-meta"><span>${ungrouped.length} files</span></span></div>
              ${ungrouped.map((path) => fileMap.get(path)).filter((file): file is ReviewFileRender => Boolean(file)).map((file) => fileHtml(input, file)).join("")}
            </section>`
          : ""
      }`;
  }

  return `<section class="ws-review-page">
    <header class="ws-review-head">
      <span class="ws-review-branch-icon" aria-hidden="true">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="6" cy="6" r="2.2"/><circle cx="6" cy="18" r="2.2"/><circle cx="18" cy="9" r="2.2"/><path d="M6 8.2v7.6M8.2 6H14a4 4 0 0 1 4 4v-1"/></svg>
      </span>
      <div class="ws-review-head-copy">
        <strong>${esc(branch)} <span>vs HEAD</span></strong>
        <small>工作区未提交变更 · ${totals.files} files${input.result?.model ? ` · ${esc(input.result.model)}` : ""}</small>
      </div>
      <span class="ws-review-head-sum">${stats(totals.additions, totals.deletions, input.approximate)}</span>
    </header>

    <div class="ws-review-toolbar">
      <button class="ws-review-filter${input.activeGroup ? "" : " active"}" type="button" data-ws-review-group="" aria-pressed="${!input.activeGroup}">全部变更</button>
      <span class="ws-review-toolbar-stats">${stats(totals.additions, totals.deletions, input.approximate)}</span>
      <span class="ws-review-progress" title="已读文件 / 总文件"><b>${reviewedCount}</b>/${files.length}</span>
      <span class="ws-review-toolbar-spacer"></span>
      ${input.result && !input.result.model ? `<span class="chip warn">本地列表 · 未生成 AI 摘要</span>` : ""}
      <button class="btn sm" type="button" data-ws-review-commit ${busy || files.length === 0 ? "disabled" : ""}>提交审阅结果</button>
      <button class="btn sm" type="button" data-ws-show-git>源代码管理</button>
      <button class="btn sm" type="button" data-ws-review-refresh ${busy ? "disabled" : ""}>${input.analyzing ? "分析中…" : "重新分析"}</button>
      <button class="btn sm" type="button" data-ws-review-close>关闭</button>
    </div>

    ${input.error ? `<div class="ws-review-notice">
      <div class="io-block danger">${esc(input.error)}</div>
      <div class="ws-review-notice-row">
        <span>以下为本地文件列表，未生成 AI 摘要。</span>
        <button class="btn sm" type="button" data-ws-review-retry ${busy ? "disabled" : ""}>重试</button>
      </div>
    </div>` : ""}

    ${groups.length > 0 ? `<div class="ws-review-groups">${groups.map((group, index) => groupCard(input, group, index)).join("")}</div>` : ""}
    <div class="ws-review-body">${body}</div>
  </section>`;
}
