import { useEffect, useMemo, useState } from "react";

import { useSessionDiff } from "./hooks/useChangeReviews";

const MONO = "ui-monospace, SFMono-Regular, Menlo, monospace";

function lineTone(line: string): string | undefined {
  if (line.startsWith("@@")) return "#8ab4f8";
  if (line.startsWith("+++") || line.startsWith("---")) return "#c9d1d9";
  if (line.startsWith("+")) return "#7ee2a8";
  if (line.startsWith("-")) return "#ff8b8b";
  return undefined;
}

/**
 * Diff Viewer（B3-07-05）：Unified Diff + 文件导航。
 *
 * 数据：`GET /api/change-reviews/sessions/{sid}/diff`，来自会话冻结的 digest。
 *
 * 这里刻意不使用 Monaco：`src/editor.ts` 的编辑器是全局单例，`mountPatch`
 * 会 `disposeEditors()`，而 WorkspacePage 是常驻挂载的，跨页争用会销毁工作区
 * 编辑器。只读 Unified Diff 用原生渲染即可，也避免把整个页面变成编辑器容器。
 */
export function ChangeReviewDiffPanel({
  sessionId,
  focusPath,
}: {
  sessionId: string | null;
  /** 跨页证据定位：优先展示该文件（不存在时回退首个文件）。 */
  focusPath?: string | null;
}) {
  const { data, loading, error } = useSessionDiff(sessionId);
  const files = data?.files ?? [];
  const [path, setPath] = useState(focusPath ?? "");

  useEffect(() => {
    if (files.length === 0) return;
    const preferred =
      focusPath && files.some((item) => item.path === focusPath) ? focusPath : null;
    if (preferred) {
      if (path !== preferred) setPath(preferred);
      return;
    }
    if (!files.some((item) => item.path === path)) setPath(files[0].path);
  }, [files, path, focusPath]);

  const current = files.find((item) => item.path === path) ?? null;
  const lines = useMemo(() => (current?.diff ?? "").split("\n"), [current]);

  return (
    <section className="panel ep-panel">
      <div className="panel-head">
        <h2>Diff（{files.length} 个文件）</h2>
      </div>
      {error ? (
        <p className="ep-error" role="alert">
          Diff 加载失败：{error}
        </p>
      ) : loading && !data ? (
        <p className="ep-muted">正在加载变更 Diff…</p>
      ) : files.length === 0 ? (
        <p className="ep-muted">该会话的冻结 digest 里没有可展示的 Diff 文本。</p>
      ) : (
        <>
          <label className="ep-field">
            <span>文件</span>
            <select value={path} onChange={(event) => setPath(event.target.value)}>
              {files.map((file) => (
                <option key={file.path} value={file.path}>
                  {file.path || "(未命名文件)"}
                </option>
              ))}
            </select>
          </label>
          <pre
            style={{
              margin: 0,
              marginTop: 8,
              padding: "10px 0",
              overflow: "auto",
              maxHeight: 480,
              fontFamily: MONO,
              fontSize: 12,
              lineHeight: 1.55,
              background: "rgba(0,0,0,0.20)",
              borderRadius: 8,
            }}
          >
            {lines.map((line, index) => (
              <div key={index} style={{ color: lineTone(line), whiteSpace: "pre" }}>
                {line || " "}
              </div>
            ))}
          </pre>
          {focusPath && !files.some((item) => item.path === focusPath) ? (
            <p className="ep-muted" role="status">
              证据文件 {focusPath} 不在本次冻结的 Diff 中，已回退展示首个文件。
            </p>
          ) : null}
          <p className="ep-muted">
            Unified Diff 来自会话冻结的 digest，只读；行号以 @@ 段头为准，不从文本猜测位置。
          </p>
        </>
      )}
    </section>
  );
}
