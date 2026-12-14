import { useEffect, useRef, useState } from "react";

/** 编辑器 / Diff / 补丁视图的身份；内容变化不改变它，避免重建 Monaco。 */
export type MonacoView =
  | { kind: "none" }
  | { kind: "file"; path: string; value: string }
  | { kind: "diff"; path: string; original: string; modified: string }
  | { kind: "patch"; index: number; text: string };

/** 把绝对路径转成相对工作区根目录的路径；根目录外或未打开时原样返回。 */
export function relativeToRootOf(path: string, root: string | null | undefined): string {
  return root && path.startsWith(`${root}/`) ? path.slice(root.length + 1) : path;
}

/** 停靠宿主由应用壳（标题栏 / 状态栏 / 右侧列）提供。
 *
 *  应用壳可能在登录恢复或 HMR 时整体重挂载并替换宿主节点；若只按 id 取一次，
 *  工具栏会被 portal 进已脱离文档的旧节点而“消失”。这里在 DOM 变动后检测宿主
 *  是否仍在文档中，失效则重新解析，保证工具栏始终跟随当前标题栏。
 */
export function useDockHost(id: string): HTMLElement | null {
  const [host, setHost] = useState<HTMLElement | null>(null);
  const hostRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const resolve = () => {
      const next = document.getElementById(id);
      if (hostRef.current === next) return;
      hostRef.current = next;
      setHost(next);
    };
    resolve();
    const observer = new MutationObserver(() => {
      if (!hostRef.current || !hostRef.current.isConnected) resolve();
    });
    observer.observe(document.body, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [id]);

  return host;
}
