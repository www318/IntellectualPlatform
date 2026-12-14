import { useCallback, useRef, useState } from "react";

import {
  workspaceApi,
  type FileContent,
  type FsEntry,
  type WorkspaceInfo,
} from "../../workspace";

/** 上次打开的目录：重开窗口时目录树不该每次都是空的。 */
const ROOT_KEY = "ipx.workspace.root";
/** 经典界面的 Change Review 通过该键读取当前工作区根路径。 */
const REVIEW_ROOT_KEY = "ipx.desktop.workspace.root";

function rememberRoot(root: string): void {
  try {
    localStorage.setItem(ROOT_KEY, root);
    // 两套界面共用一个根路径，避免 Change Review 读到上一次打开的目录。
    localStorage.setItem(REVIEW_ROOT_KEY, root);
  } catch {
    // 隐私模式或存储被禁用时只是不记忆，不影响打开目录。
  }
}

function forgetRoot(): void {
  try {
    localStorage.removeItem(ROOT_KEY);
    localStorage.removeItem(REVIEW_ROOT_KEY);
  } catch {
    // 存储不可用时忽略。
  }
}

export interface OpenFile {
  path: string;
  content: string;
  baseline: string;
  dirty: boolean;
  binary: boolean;
  bytes: number;
  preview: string | null;
}

/**
 * 工作区的"文件面"状态机：打开目录、展开目录、读文件、保存。
 *
 * 刻意不包含 Git / 终端 / 内嵌浏览器——它们各有独立生命周期，混在一个
 * hook 里会让任何一处刷新都触发整页重算。页面只需要把这份状态喂给
 * `renderWorkspace()`，其余字段由各自 hook 补齐。
 *
 * 所有 Tauri 调用都经 `workspaceApi` 端口，测试可以整模块替换，不需要
 * 真的运行 WebView。
 */
export function useWorkspaceFiles() {
  const [info, setInfo] = useState<WorkspaceInfo | null>(null);
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tree, setTree] = useState<Record<string, FsEntry[]>>({});
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [loadingDirs, setLoadingDirs] = useState<Set<string>>(new Set());
  const [activePath, setActivePath] = useState<string | null>(null);
  const [file, setFile] = useState<OpenFile | null>(null);
  const [fileLoading, setFileLoading] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);

  /** 已加载过的目录不再重复请求；刷新由 reloadDir 显式触发。 */
  const loaded = useRef<Set<string>>(new Set());

  const loadDir = useCallback(async (path: string) => {
    if (loaded.current.has(path)) return;
    setLoadingDirs((current) => new Set(current).add(path));
    try {
      const entries = await workspaceApi.list(path);
      loaded.current.add(path);
      setTree((current) => ({ ...current, [path]: entries }));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoadingDirs((current) => {
        const next = new Set(current);
        next.delete(path);
        return next;
      });
    }
  }, []);

  const open = useCallback(
    async (root: string) => {
      setOpening(true);
      setError(null);
      try {
        const next = await workspaceApi.open(root);
        loaded.current = new Set();
        rememberRoot(next.root);
        setInfo(next);
        setTree({});
        setExpanded(new Set([next.root]));
        setActivePath(null);
        setFile(null);
        await loadDir(next.root);
        return next;
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : String(cause));
        return null;
      } finally {
        setOpening(false);
      }
    },
    [loadDir],
  );

  const toggle = useCallback(
    async (path: string) => {
      const isOpen = expanded.has(path);
      setExpanded((current) => {
        const next = new Set(current);
        if (isOpen) next.delete(path);
        else next.add(path);
        return next;
      });
      if (!isOpen) await loadDir(path);
    },
    [expanded, loadDir],
  );

  /** 清掉某个目录的缓存并重新读取（新建/重命名/删除后调用）。 */
  const refreshDir = useCallback(
    async (path: string) => {
      loaded.current.delete(path);
      await loadDir(path);
    },
    [loadDir],
  );

  /** 重读所有已加载目录；工作区被整体改写（如恢复检查点）后调用。 */
  const refreshLoaded = useCallback(async () => {
    const dirs = [...loaded.current];
    loaded.current = new Set();
    await Promise.all(dirs.map((dir) => loadDir(dir)));
  }, [loadDir]);

  const openFile = useCallback(async (path: string) => {
    setActivePath(path);
    setFileLoading(true);
    setFileError(null);
    try {
      const payload: FileContent = await workspaceApi.read(path);
      setFile({
        path,
        content: payload.content ?? "",
        baseline: payload.content ?? "",
        dirty: false,
        binary: payload.binary,
        bytes: payload.bytes,
        preview: payload.preview ?? null,
      });
    } catch (cause) {
      setFile(null);
      setFileError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setFileLoading(false);
    }
  }, []);

  const updateDraft = useCallback((content: string) => {
    setFile((current) =>
      current ? { ...current, content, dirty: content !== current.baseline } : current,
    );
  }, []);

  const save = useCallback(async () => {
    if (!file || file.binary || !file.dirty) return;
    try {
      await workspaceApi.write(file.path, file.content);
      setFile((current) =>
        current ? { ...current, baseline: current.content, dirty: false } : current,
      );
    } catch (cause) {
      setFileError(cause instanceof Error ? cause.message : String(cause));
    }
  }, [file]);

  /** 关闭当前文件（不退出工作区）：清空选中与编辑内容。 */
  const closeFile = useCallback(() => {
    setActivePath(null);
    setFile(null);
    setFileError(null);
  }, []);

  const close = useCallback(async () => {
    await workspaceApi.close().catch(() => undefined);
    forgetRoot();
    loaded.current = new Set();
    setInfo(null);
    setTree({});
    setExpanded(new Set());
    setActivePath(null);
    setFile(null);
  }, []);

  /**
   * 恢复上次打开的目录。
   *
   * 目录可能已被移动或删除，这时 open 会返回 null：清掉记录，让页面回到
   * 「打开目录」的空状态，而不是每次启动都弹一次同样的错误。
   */
  const restore = useCallback(async () => {
    let saved: string | null = null;
    try {
      saved = localStorage.getItem(ROOT_KEY);
    } catch {
      return null;
    }
    if (!saved) return null;
    const next = await open(saved);
    if (!next) {
      // 上次的目录已经不在了：清掉记录并收起这次静默恢复产生的原始错误，
      // 让页面回到干净的"打开目录"空状态，而不是一启动就甩一条系统路径报错。
      forgetRoot();
      setError(null);
    }
    return next;
  }, [open]);

  return {
    info,
    opening,
    error,
    tree,
    expanded,
    loadingDirs,
    activePath,
    file,
    fileLoading,
    fileError,
    open,
    restore,
    toggle,
    openFile,
    refreshDir,
    refreshLoaded,
    updateDraft,
    save,
    closeFile,
    close,
  };
}
