import { useEffect, useMemo, useRef, useState } from "react";

import { EmptyState, ErrorState, LoadingState, Select } from "./ui";
import { useSessionDiff } from "./hooks/useChangeReviews";

function lineClass(line: string): string | undefined {
  if (line.startsWith("@@")) return "is-hunk";
  if (line.startsWith("+++") || line.startsWith("---")) return "is-meta";
  if (line.startsWith("+")) return "is-add";
  if (line.startsWith("-")) return "is-del";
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
  const { data, loading, error, reload } = useSessionDiff(sessionId);
  const files = data?.files ?? [];
  const [path, setPath] = useState(focusPath ?? "");
  // 跨页定位只应用一次：否则用户切到其他文件后，effect 会再次把选择
  // 强制拉回证据文件，文件下拉框等于被锁死。
  const appliedFocus = useRef<string | null>(null);

  useEffect(() => {
    if (files.length === 0) return;
    if (focusPath && appliedFocus.current !== focusPath) {
      appliedFocus.current = focusPath;
      if (files.some((item) => item.path === focusPath)) {
        if (path !== focusPath) setPath(focusPath);
        return;
      }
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
        <ErrorState message={`Diff 加载失败：${error}`} retry={() => void reload()} />
      ) : loading && !data ? (
        <LoadingState label="正在加载变更 Diff" rows={4} />
      ) : files.length === 0 ? (
        <EmptyState
          title="没有可展示的 Diff"
          description="该会话冻结的 digest 中没有文本差异；二进制或仅路径变更不会生成 Unified Diff。"
        />
      ) : (
        <>
          <Select
            label="文件"
            className="cr-diff-select"
            value={path}
            options={files.map((file) => ({
              value: file.path,
              label: file.path || "(未命名文件)",
            }))}
            onChange={(event) => setPath(event.target.value)}
          />
          <div className="cr-diff" role="group" aria-label="Unified Diff">
            {lines.map((line, index) => {
              const tone = lineClass(line);
              return (
                <div
                  key={index}
                  className={tone ? `cr-diff-line ${tone}` : "cr-diff-line"}
                >
                  {line || " "}
                </div>
              );
            })}
          </div>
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
