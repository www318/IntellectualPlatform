import { useEffect, useMemo, useRef, useState } from "react";

import { EmptyState, ErrorState, LoadingState, Select } from "./ui";
import { useSessionDiff } from "./hooks/useChangeReviews";
import type { SessionDiff } from "./change-reviews-api";

type DiffFile = SessionDiff["files"][number];

export type DiffViewMode = "unified" | "split";

export interface DiffHighlight {
  startLine: number;
  endLine: number;
  label?: string;
}

interface DiffLine {
  kind: "context" | "add" | "del" | "hunk" | "meta";
  text: string;
  oldNo: number | null;
  newNo: number | null;
}

interface SplitRow {
  type: "line" | "hunk";
  text?: string;
  left: DiffLine | null;
  right: DiffLine | null;
}

const HUNK_RE = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;

/**
 * 解析 Unified Diff 的行号。
 *
 * 只依据 `@@ -a,b +c,d @@` 段头推进行号：缺失的文件内容不会被推断或补全，
 * 二进制 / 仅改名文件没有文本行时返回空数组。
 */
export function parseUnifiedDiff(diff: string): DiffLine[] {
  const result: DiffLine[] = [];
  let oldLine = 0;
  let newLine = 0;
  let inHunk = false;

  for (const raw of diff.split("\n")) {
    if (raw === "" && result.length > 0) continue;
    if (raw.startsWith("@@")) {
      const match = HUNK_RE.exec(raw);
      if (match) {
        oldLine = Number(match[1]);
        newLine = Number(match[2]);
        inHunk = true;
      }
      result.push({ kind: "hunk", text: raw, oldNo: null, newNo: null });
      continue;
    }
    if (!inHunk) {
      result.push({ kind: "meta", text: raw, oldNo: null, newNo: null });
      continue;
    }
    if (raw.startsWith("+")) {
      result.push({ kind: "add", text: raw, oldNo: null, newNo: newLine });
      newLine += 1;
      continue;
    }
    if (raw.startsWith("-")) {
      result.push({ kind: "del", text: raw, oldNo: oldLine, newNo: null });
      oldLine += 1;
      continue;
    }
    if (raw.startsWith("\\")) {
      result.push({ kind: "meta", text: raw, oldNo: null, newNo: null });
      continue;
    }
    result.push({ kind: "context", text: raw, oldNo: oldLine, newNo: newLine });
    oldLine += 1;
    newLine += 1;
  }
  return result;
}

/** 把 Unified 行按 hunk 配对成左右两栏；没有对应行的一侧留空，不复制内容。 */
function buildSplitRows(lines: DiffLine[]): SplitRow[] {
  const rows: SplitRow[] = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (line.kind === "hunk" || line.kind === "meta") {
      rows.push({ type: "hunk", text: line.text, left: null, right: null });
      index += 1;
      continue;
    }
    if (line.kind === "context") {
      rows.push({ type: "line", left: line, right: line });
      index += 1;
      continue;
    }
    const dels: DiffLine[] = [];
    const adds: DiffLine[] = [];
    while (index < lines.length && lines[index].kind === "del") {
      dels.push(lines[index]);
      index += 1;
    }
    while (index < lines.length && lines[index].kind === "add") {
      adds.push(lines[index]);
      index += 1;
    }
    const count = Math.max(dels.length, adds.length);
    for (let offset = 0; offset < count; offset += 1) {
      rows.push({ type: "line", left: dels[offset] ?? null, right: adds[offset] ?? null });
    }
  }
  return rows;
}

function inRange(line: DiffLine | null, highlight: DiffHighlight | null): boolean {
  if (!line || !highlight) return false;
  const value = line.newNo ?? line.oldNo;
  if (value == null) return false;
  return value >= highlight.startLine && value <= highlight.endLine;
}

function fileStats(diff: string): { additions: number; deletions: number } {
  let additions = 0;
  let deletions = 0;
  for (const line of diff.split("\n")) {
    if (line.startsWith("+") && !line.startsWith("+++")) additions += 1;
    else if (line.startsWith("-") && !line.startsWith("---")) deletions += 1;
  }
  return { additions, deletions };
}

export interface ChangeReviewDiffPanelProps {
  /** 独立使用（会话页由自己管理文件时传 null，避免重复请求）。 */
  sessionId?: string | null;
  /** 受控模式：由父级传入文件与当前选择。 */
  files?: DiffFile[];
  path?: string;
  onSelectPath?: (path: string) => void;
  loading?: boolean;
  error?: string;
  reload?: () => void;
  mode?: DiffViewMode;
  onModeChange?: (mode: DiffViewMode) => void;
  /** 跨页证据定位：文件不在冻结 Diff 中时回退首个文件。 */
  focusPath?: string | null;
  highlight?: DiffHighlight | null;
}

/**
 * Diff Viewer（UX-27）：双行号 Unified / Split + Finding 行级高亮。
 *
 * 数据来自 `GET /api/change-reviews/sessions/{sid}/diff` 的冻结 digest；
 * 行号由 `@@` 段头推进，高亮范围来自 Finding 的 startLine / endLine。
 * 这里刻意不挂 Monaco：`src/editor.ts` 是全局单例，跨页挂载会销毁工作区
 * 编辑器；只读文本用原生渲染即可。
 */
export function ChangeReviewDiffPanel({
  sessionId = null,
  files,
  path,
  onSelectPath,
  loading,
  error,
  reload,
  mode,
  onModeChange,
  focusPath,
  highlight,
}: ChangeReviewDiffPanelProps) {
  // 受控模式由父级提供 files；独立模式（旧调用点）自己读 diff。
  const internal = useSessionDiff(files === undefined ? sessionId : null);
  const sourceFiles = files ?? internal.data?.files ?? [];
  const sourceLoading = files === undefined ? internal.loading : Boolean(loading);
  const sourceError = files === undefined ? internal.error : error ?? "";
  const sourceReload = files === undefined ? () => void internal.reload() : reload ?? (() => undefined);

  const [internalPath, setInternalPath] = useState("");
  const [internalMode, setInternalMode] = useState<DiffViewMode>("unified");
  const appliedFocus = useRef<string | null>(null);

  const currentPath = path ?? internalPath;
  const currentMode = mode ?? internalMode;

  useEffect(() => {
    if (sourceFiles.length === 0) return;
    if (files === undefined) {
      if (focusPath && appliedFocus.current !== focusPath) {
        appliedFocus.current = focusPath;
        if (sourceFiles.some((item) => item.path === focusPath)) {
          if (internalPath !== focusPath) setInternalPath(focusPath);
          return;
        }
      }
      if (!sourceFiles.some((item) => item.path === internalPath)) {
        setInternalPath(sourceFiles[0].path);
      }
      return;
    }
    if (!sourceFiles.some((item) => item.path === currentPath)) {
      onSelectPath?.(sourceFiles[0].path);
    }
  }, [sourceFiles, files, focusPath, internalPath, currentPath, onSelectPath]);

  const current = sourceFiles.find((item) => item.path === currentPath) ?? sourceFiles[0] ?? null;
  const lines = useMemo(() => (current ? parseUnifiedDiff(current.diff) : []), [current]);
  const splitRows = useMemo(
    () => (currentMode === "split" ? buildSplitRows(lines) : []),
    [lines, currentMode],
  );
  const scrollRef = useRef<HTMLDivElement | null>(null);

  // 选中 Finding 后只滚动一次到首个高亮行；不改变文件选择，也不影响用户手动滚动。
  useEffect(() => {
    if (!highlight || !scrollRef.current) return;
    const node = scrollRef.current.querySelector('[data-hl="true"]') as HTMLElement | null;
    if (!node) return;
    const frame = requestAnimationFrame(() => {
      node.scrollIntoView?.({ block: "center" });
    });
    return () => cancelAnimationFrame(frame);
  }, [highlight, currentPath, currentMode]);

  const stats = useMemo(() => {
    if (!current) return { additions: 0, deletions: 0 };
    return fileStats(current.diff);
  }, [current]);

  function selectPath(next: string) {
    if (files === undefined) setInternalPath(next);
    else onSelectPath?.(next);
  }

  function selectMode(next: DiffViewMode) {
    if (mode === undefined) setInternalMode(next);
    onModeChange?.(next);
  }

  return (
    <section className="panel ep-panel cr-diff-panel">
      <div className="panel-head cr-diff-head">
        <h2>Diff（{sourceFiles.length} 个文件）</h2>
        <div className="cr-diff-tools">
          <span className="cr-diffstat">
            <b className="add">+{stats.additions}</b>
            <b className="del">-{stats.deletions}</b>
          </span>
          <div className="cr-segmented" role="group" aria-label="Diff 模式">
            <button
              type="button"
              aria-pressed={currentMode === "unified"}
              className={currentMode === "unified" ? "on" : ""}
              onClick={() => selectMode("unified")}
            >
              Unified
            </button>
            <button
              type="button"
              aria-pressed={currentMode === "split"}
              className={currentMode === "split" ? "on" : ""}
              onClick={() => selectMode("split")}
            >
              Split
            </button>
          </div>
        </div>
      </div>
      {sourceError ? (
        <ErrorState message={`Diff 加载失败：${sourceError}`} retry={sourceReload} />
      ) : sourceLoading && sourceFiles.length === 0 ? (
        <LoadingState label="正在加载变更 Diff" rows={4} />
      ) : sourceFiles.length === 0 ? (
        <EmptyState
          title="没有可展示的 Diff"
          description="该会话冻结的 digest 中没有文本差异；二进制或仅路径变更不会生成 Unified Diff。"
        />
      ) : (
        <>
          <Select
            label={files === undefined ? "文件" : "当前文件"}
            className="cr-diff-select"
            value={current?.path ?? ""}
            options={sourceFiles.map((file) => ({
              value: file.path,
              label: file.path || "(未命名文件)",
            }))}
            onChange={(event) => selectPath(event.target.value)}
          />
          <div
            className={currentMode === "split" ? "cr-diff cr-diff-split" : "cr-diff"}
            role="group"
            aria-label={currentMode === "split" ? "Split Diff" : "Unified Diff"}
            ref={scrollRef}
          >
            {currentMode === "unified"
              ? lines.map((line, index) => {
                  const hl = inRange(line, highlight ?? null);
                  const classes = ["cr-diff-line", `is-${line.kind}`];
                  if (hl) classes.push("is-hl");
                  return (
                    <div
                      key={`${index}-${line.oldNo}-${line.newNo}`}
                      className={classes.join(" ")}
                      data-hl={hl ? "true" : undefined}
                      data-line={line.newNo ?? line.oldNo ?? undefined}
                    >
                      <span className="no">{line.oldNo ?? ""}</span>
                      <span className="no">{line.newNo ?? ""}</span>
                      <span className="tx">
                        {line.text || " "}
                        {hl && highlight?.label ? (
                          <span className="cr-fmark">{highlight.label}</span>
                        ) : null}
                      </span>
                    </div>
                  );
                })
              : splitRows.map((row, index) => {
                  if (row.type === "hunk") {
                    return (
                      <div key={`h-${index}`} className="cr-split-hunk">
                        {row.text}
                      </div>
                    );
                  }
                  const leftHl = inRange(row.left, highlight ?? null);
                  const rightHl = inRange(row.right, highlight ?? null);
                  return (
                    <div key={`r-${index}`} className="cr-split-row">
                      <div
                        className={[
                          "cr-split-half",
                          row.left ? `is-${row.left.kind}` : "is-blank",
                          leftHl ? "is-hl" : "",
                        ].join(" ")}
                        data-hl={leftHl ? "true" : undefined}
                      >
                        <span className="no">{row.left?.oldNo ?? ""}</span>
                        <span className="tx">{row.left ? row.left.text || " " : ""}</span>
                      </div>
                      <div
                        className={[
                          "cr-split-half",
                          row.right ? `is-${row.right.kind}` : "is-blank",
                          rightHl ? "is-hl" : "",
                        ].join(" ")}
                        data-hl={rightHl ? "true" : undefined}
                      >
                        <span className="no">{row.right?.newNo ?? ""}</span>
                        <span className="tx">
                          {row.right ? row.right.text || " " : ""}
                          {rightHl && highlight?.label ? (
                            <span className="cr-fmark">{highlight.label}</span>
                          ) : null}
                        </span>
                      </div>
                    </div>
                  );
                })}
          </div>
          {focusPath && !sourceFiles.some((item) => item.path === focusPath) ? (
            <p className="ep-muted" role="status">
              证据文件 {focusPath} 不在本次冻结的 Diff 中，已回退展示首个文件。
            </p>
          ) : null}
          <p className="ep-muted">
            行号按 `@@` 段头推进；高亮范围来自 Finding 的 startLine / endLine。
            文本只读，不补全未提供的文件内容。
          </p>
        </>
      )}
    </section>
  );
}
