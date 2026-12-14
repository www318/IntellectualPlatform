/**
 * Agent 本地写入的差异预览与撤销。
 *
 * 运行时在覆盖文件前会把旧内容备份到系统临时目录，并通过 `file_written`
 * 事件把备份凭证送到界面。这里负责：
 * 1. 右下角显示一条"Agent 修改了 X"的提示（可查看差异 / 撤销 / 关闭）；
 * 2. 差异弹层：备份内容 vs 当前文件内容，按行给出 +/−；
 * 3. 撤销：把备份写回目标文件。
 *
 * 不依赖 git：非 Git 目录也能看到 Agent 改了什么。
 */
import { invoke } from "@tauri-apps/api/core";

import { esc, toast } from "./ui";

export interface FileWriteNotice {
  workspace: string;
  path: string;
  created: boolean;
  bytes: number;
  backup: string | null;
  onReverted?: () => void;
}

export interface RevertLocalWriteResult {
  status?: "reverted" | "conflict";
  reverted?: boolean;
  conflict?: boolean;
  path?: string;
  message?: string;
  before?: string;
  agent?: string | null;
  current?: string | null;
}

type DiffRow = { kind: "same" | "add" | "del"; text: string };

const MAX_DIFF_LINES = 2000;

/** 逐行 LCS；超过上限时退化为"整段替换"，避免大文件把界面卡住。 */
export function lineDiff(before: string, after: string): { rows: DiffRow[]; truncated: boolean } {
  const left = before.split("\n");
  const right = after.split("\n");
  if (left.length > MAX_DIFF_LINES || right.length > MAX_DIFF_LINES) {
    return {
      rows: [
        ...left.map((text) => ({ kind: "del" as const, text })),
        ...right.map((text) => ({ kind: "add" as const, text })),
      ],
      truncated: true,
    };
  }
  const rows: DiffRow[] = [];
  let prefix = 0;
  while (prefix < left.length && prefix < right.length && left[prefix] === right[prefix]) prefix += 1;
  let suffix = 0;
  while (
    suffix < left.length - prefix &&
    suffix < right.length - prefix &&
    left[left.length - 1 - suffix] === right[right.length - 1 - suffix]
  ) {
    suffix += 1;
  }
  for (let index = 0; index < prefix; index += 1) rows.push({ kind: "same", text: left[index] });

  const leftMiddle = left.slice(prefix, left.length - suffix);
  const rightMiddle = right.slice(prefix, right.length - suffix);
  // 中间段用经典 LCS 表；两侧公共前后缀已经削掉，通常很小。
  const table: number[][] = Array.from({ length: leftMiddle.length + 1 }, () =>
    new Array<number>(rightMiddle.length + 1).fill(0),
  );
  for (let i = leftMiddle.length - 1; i >= 0; i -= 1) {
    for (let j = rightMiddle.length - 1; j >= 0; j -= 1) {
      table[i][j] = leftMiddle[i] === rightMiddle[j]
        ? table[i + 1][j + 1] + 1
        : Math.max(table[i + 1][j], table[i][j + 1]);
    }
  }
  let i = 0;
  let j = 0;
  while (i < leftMiddle.length && j < rightMiddle.length) {
    if (leftMiddle[i] === rightMiddle[j]) {
      rows.push({ kind: "same", text: leftMiddle[i] });
      i += 1;
      j += 1;
    } else if (table[i + 1][j] >= table[i][j + 1]) {
      rows.push({ kind: "del", text: leftMiddle[i] });
      i += 1;
    } else {
      rows.push({ kind: "add", text: rightMiddle[j] });
      j += 1;
    }
  }
  while (i < leftMiddle.length) {
    rows.push({ kind: "del", text: leftMiddle[i] });
    i += 1;
  }
  while (j < rightMiddle.length) {
    rows.push({ kind: "add", text: rightMiddle[j] });
    j += 1;
  }
  for (let index = left.length - suffix; index < left.length; index += 1) {
    rows.push({ kind: "same", text: left[index] });
  }
  return { rows, truncated: false };
}

export function diffCounts(rows: DiffRow[]): { added: number; removed: number } {
  return {
    added: rows.filter((row) => row.kind === "add").length,
    removed: rows.filter((row) => row.kind === "del").length,
  };
}

function closeNotice(): void {
  document.getElementById("agent-write-notice")?.remove();
}

function closeDiff(): void {
  document.getElementById("agent-diff-overlay")?.remove();
}

/** 读取备份与当前文件，弹出差异视图。 */
export async function openFileDiff(notice: FileWriteNotice): Promise<void> {
  closeDiff();
  if (!notice.backup && !notice.created) return;
  let before = "";
  let after = "";
  try {
    if (notice.backup) {
      const restored = await invoke<{ content: string }>("read_backup_text", {
        workspace: notice.workspace,
        backup: notice.backup,
      });
      before = restored.content ?? "";
    }
    const current = await invoke<{ content: string }>("run_local_tool", {
      workspace: notice.workspace,
      tool: "local_read_file",
      path: notice.path,
    });
    after = current.content ?? "";
  } catch (error) {
    // 运行详情等没有提示条的入口也要能看到失败原因。
    toast(`无法读取差异：${error instanceof Error ? error.message : String(error)}`, "warn");
    return;
  }

  const { rows, truncated } = lineDiff(before, after);
  renderDiffModal({
    path: notice.path,
    rows,
    truncated,
    created: notice.created,
    onRevert: notice.backup && !notice.created ? () => revertWrite(notice) : undefined,
  });
}

/** 直接用两段文本渲染差异（审批前预览也走这里）。 */
export function openTextDiff(input: {
  path: string;
  before: string;
  after: string;
  created?: boolean;
  note?: string;
  onRevert?: () => void;
}): void {
  closeDiff();
  const { rows, truncated } = lineDiff(input.before, input.after);
  renderDiffModal({
    path: input.path,
    rows,
    truncated,
    created: Boolean(input.created),
    note: input.note,
    onRevert: input.onRevert,
  });
}

function renderDiffModal(input: {
  path: string;
  rows: DiffRow[];
  truncated: boolean;
  created: boolean;
  note?: string;
  onRevert?: () => void;
}): void {
  const { path, rows, truncated, created, note, onRevert } = input;
  const { added, removed } = diffCounts(rows);
  const body = rows
    .map((row) => {
      const mark = row.kind === "add" ? "+" : row.kind === "del" ? "−" : " ";
      return `<div class="agent-diff-line ${row.kind}"><span class="agent-diff-mark">${mark}</span><span class="agent-diff-text">${esc(row.text) || " "}</span></div>`;
    })
    .join("");

  const overlay = document.createElement("div");
  overlay.id = "agent-diff-overlay";
  overlay.className = "agent-diff-overlay";
  overlay.innerHTML = `<section class="agent-diff" role="dialog" aria-label="Agent 文件修改差异">
    <header>
      <div>
        <strong>${esc(path)}</strong>
        <small>${created ? "新建文件" : `+${added} / −${removed}`}${truncated ? " · 文件较大，按整段替换展示" : ""}</small>
      </div>
      <button type="button" class="icon-btn" data-diff-close title="关闭">✕</button>
    </header>
    <div class="agent-diff-body">${body}</div>
    <footer>
      <span>${esc(note || (created ? "这是 Agent 新建的文件" : "左侧为修改前，右侧为当前文件"))}</span>
      <span class="agent-diff-actions">
        ${onRevert ? `<button type="button" class="btn sm" data-diff-revert>撤销这次修改</button>` : ""}
        <button type="button" class="btn sm primary" data-diff-close>关闭</button>
      </span>
    </footer>
  </section>`;
  document.body.append(overlay);
  overlay.addEventListener("click", (event) => {
    const target = event.target as HTMLElement;
    if (target === overlay || target.closest("[data-diff-close]")) closeDiff();
    if (target.closest("[data-diff-revert]")) {
      onRevert?.();
      closeDiff();
    }
  });
}

/**
 * 回滚冲突时的三方视图：先展示“原始版本 → Agent 写入后”，再展示“Agent
 * 写入后 → 当前手工版本”。双栏差异串起来即覆盖备份、Agent 结果和当前文件
 * 三个版本，避免只给一句“冲突了”却无法判断该怎么合并。
 */
function renderConflictModal(input: {
  path: string;
  message: string;
  before: string;
  agent: string | null;
  current: string | null;
}): void {
  closeDiff();
  const agentText = input.agent ?? "";
  const currentText = input.current ?? "";
  const first = lineDiff(input.before, agentText);
  const second = lineDiff(agentText, currentText);
  const rows = (items: DiffRow[]) => items
    .map((row) => {
      const mark = row.kind === "add" ? "+" : row.kind === "del" ? "−" : " ";
      return `<div class="agent-diff-line ${row.kind}"><span class="agent-diff-mark">${mark}</span><span class="agent-diff-text">${esc(row.text) || " "}</span></div>`;
    })
    .join("");

  const overlay = document.createElement("div");
  overlay.id = "agent-diff-overlay";
  overlay.className = "agent-diff-overlay";
  overlay.innerHTML = `<section class="agent-diff agent-conflict" role="dialog" aria-label="回滚冲突：文件已被再次修改">
    <header>
      <div>
        <strong>回滚已暂停 · ${esc(input.path)}</strong>
        <small>未覆盖当前文件</small>
      </div>
      <button type="button" class="icon-btn" data-diff-close title="关闭">✕</button>
    </header>
    <div class="agent-conflict-body">
      <p class="agent-conflict-message">${esc(input.message)}</p>
      <p class="agent-conflict-note">当前文件没有被覆盖。请先比较下面三个版本，手动合并或另存后再决定是否重试回滚。</p>
      <section>
        <h4 class="agent-conflict-heading">① 原始版本 → ② Agent 写入后${input.agent === null ? "（该步骤已删除文件）" : ""}</h4>
        <div class="agent-diff-body">${rows(first.rows)}</div>
      </section>
      <section>
        <h4 class="agent-conflict-heading">② Agent 写入后 → ③ 当前版本${input.current === null ? "（当前文件已不存在）" : "（已被手工修改）"}</h4>
        <div class="agent-diff-body">${rows(second.rows)}</div>
      </section>
    </div>
    <footer>
      <span>已检出冲突，回滚没有修改磁盘。请手动处理三个版本的差异。</span>
      <span class="agent-diff-actions">
        <button type="button" class="btn sm primary" data-diff-close>关闭</button>
      </span>
    </footer>
  </section>`;
  document.body.append(overlay);
  overlay.addEventListener("click", (event) => {
    const target = event.target as HTMLElement;
    if (target === overlay || target.closest("[data-diff-close]")) closeDiff();
  });
}

/** 供运行详情等其他撤销入口复用冲突视图。 */
export function showRevertConflict(
  result: RevertLocalWriteResult,
  fallbackPath: string,
): void {
  renderConflictModal({
    path: result.path ?? fallbackPath,
    message: result.message ?? "文件在 Agent 写入后又被改动过，为保留手工修改，本次没有覆盖当前文件。",
    before: result.before ?? "",
    agent: typeof result.agent === "string" ? result.agent : null,
    current: typeof result.current === "string" ? result.current : null,
  });
}

/** 从设备备份还原一个文件；供"拒绝改动"和撤销提示共用。 */
export async function revertLocalWrite(
  workspace: string,
  path: string,
  backup: string,
): Promise<RevertLocalWriteResult> {
  return invoke<RevertLocalWriteResult>("revert_local_file", { workspace, path, backup });
}

async function revertWrite(notice: FileWriteNotice): Promise<void> {
  if (!notice.backup) return;
  try {
    const result = await revertLocalWrite(notice.workspace, notice.path, notice.backup);
    if (result?.conflict || result?.status === "conflict") {
      showNoticeMessage(`未撤销：${notice.path} 在 Agent 写入后又被改动，当前内容已保留`);
      showRevertConflict(result, notice.path);
      return;
    }
    showNoticeMessage(`已撤销对 ${notice.path} 的修改`);
    closeNotice();
    notice.onReverted?.();
  } catch (error) {
    showNoticeMessage(`撤销失败：${error instanceof Error ? error.message : String(error)}`);
  }
}

function showNoticeMessage(text: string): void {
  const element = document.getElementById("agent-write-notice-message");
  if (element) element.textContent = text;
  else window.setTimeout(() => closeNotice(), 3200);
}

/** 审批前预览：把"将要写入的内容"与本地当前文件做差异，用于批准前确认。 */
export async function previewProposedWrite(input: {
  workspace: string;
  path: string;
  content: string;
}): Promise<void> {
  let before = "";
  let missing = false;
  try {
    const current = await invoke<{ content: string }>("run_local_tool", {
      workspace: input.workspace,
      tool: "local_read_file",
      path: input.path,
    });
    before = current.content ?? "";
  } catch {
    missing = true;
  }
  openTextDiff({
    path: input.path,
    before,
    after: input.content,
    created: missing,
  });
}

export interface PatchEdit {
  old: string;
  new: string;
  replace_all?: boolean;
}

function findAll(content: string, needle: string): number[] {
  const positions: number[] = [];
  let index = content.indexOf(needle);
  while (index >= 0) {
    positions.push(index);
    index = content.indexOf(needle, index + needle.length);
  }
  return positions;
}

/** 行级空白/空行归一化匹配；与 Rust 端 apply_normalized 保持同一语义。 */
function applyNormalized(content: string, edit: PatchEdit): string | null {
  const newline = content.includes("\r\n") ? "\r\n" : "\n";
  const lines = content.split(/\r?\n/);
  const oldLines = edit.old
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (oldLines.length === 0) return null;
  const normalized = lines
    .map((line, index) => ({ index, text: line.trim() }))
    .filter((item) => item.text);
  const starts: number[] = [];
  for (let start = 0; start <= normalized.length - oldLines.length; start += 1) {
    const matched = oldLines.every(
      (line, offset) => normalized[start + offset].text === line,
    );
    if (matched) starts.push(start);
  }
  if (starts.length !== 1) return null;
  const first = normalized[starts[0]].index;
  const last = normalized[starts[0] + oldLines.length - 1].index;
  const replacement = edit.new === "" ? [] : edit.new.split(/\r?\n/);
  lines.splice(first, last - first + 1, ...replacement);
  return lines.join(newline);
}

/**
 * 在本地当前文件上按顺序应用补丁，用于审批前的差异预览。
 *
 * 全成或全不成：任何一条匹配失败都返回错误，`content` 保持原样，避免预览
 * 展示一份实际不会落盘的"部分应用"结果。
 */
export function applyPatchEdits(
  before: string,
  edits: PatchEdit[],
): { content: string; error?: string } {
  let content = before;
  for (let index = 0; index < edits.length; index += 1) {
    const edit = edits[index];
    if (!edit || typeof edit.old !== "string" || edit.old.length === 0) {
      return { content: before, error: `第 ${index + 1} 条编辑缺少 old` };
    }
    if (typeof edit.new !== "string") {
      return { content: before, error: `第 ${index + 1} 条编辑缺少 new` };
    }
    const positions = findAll(content, edit.old);
    if (positions.length === 1) {
      const position = positions[0];
      content =
        content.slice(0, position) + edit.new + content.slice(position + edit.old.length);
      continue;
    }
    if (positions.length > 1) {
      if (!edit.replace_all) {
        return {
          content: before,
          error: `第 ${index + 1} 条编辑匹配到 ${positions.length} 处，需要更长的唯一上下文或 replace_all`,
        };
      }
      content = content.split(edit.old).join(edit.new);
      continue;
    }
    const normalized = applyNormalized(content, edit);
    if (normalized === null) {
      return { content: before, error: `第 ${index + 1} 条编辑未匹配到原文` };
    }
    content = normalized;
  }
  return { content };
}

/** 审批前预览补丁：读取本地当前文件，应用 edits 后展示将要产生的差异。 */
export async function previewProposedPatch(input: {
  workspace: string;
  path: string;
  edits: PatchEdit[];
}): Promise<void> {
  if (!Array.isArray(input.edits) || input.edits.length === 0) {
    toast("这次审批的参数里没有可预览的补丁", "warn");
    return;
  }
  let before = "";
  try {
    const current = await invoke<{ content: string }>("run_local_tool", {
      workspace: input.workspace,
      tool: "local_read_file",
      path: input.path,
    });
    before = current.content ?? "";
  } catch (error) {
    toast(
      `无法读取当前文件：${error instanceof Error ? error.message : String(error)}`,
      "warn",
    );
    return;
  }
  const applied = applyPatchEdits(before, input.edits);
  if (applied.error) {
    toast(`补丁预览失败：${applied.error}`, "warn");
    return;
  }
  openTextDiff({
    path: input.path,
    before,
    after: applied.content,
    note: "左侧为修改前，右侧为批准后的文件内容（基于本地当前文件计算）",
  });
}

/** 右下角提示条：Agent 写入成功后展示，直到用户处理或关闭。 */
export function showFileWriteNotice(notice: FileWriteNotice): void {
  closeNotice();
  const bar = document.createElement("div");
  bar.id = "agent-write-notice";
  bar.className = "agent-write-notice";
  bar.innerHTML = `<span class="agent-write-mark" aria-hidden="true"></span>
    <div class="agent-write-copy">
      <strong>Agent ${notice.created ? "新建" : "修改"}了文件</strong>
      <small id="agent-write-notice-message">${esc(notice.path)}</small>
    </div>
    ${notice.backup || notice.created ? `<button type="button" class="btn sm" data-write-diff>查看差异</button>` : ""}
    ${notice.backup && !notice.created ? `<button type="button" class="btn sm" data-write-revert>撤销</button>` : ""}
    <button type="button" class="icon-btn" data-write-close title="关闭">✕</button>`;
  document.body.append(bar);
  bar.addEventListener("click", (event) => {
    const target = event.target as HTMLElement;
    if (target.closest("[data-write-close]")) closeNotice();
    if (target.closest("[data-write-diff]")) void openFileDiff(notice);
    if (target.closest("[data-write-revert]")) void revertWrite(notice);
  });
}
