import { useEffect, useRef, useState } from "react";

import { workspaceApi } from "../../../workspace";
import { toast } from "../../../ui";
import { useConfirm } from "../../confirm";
import type { useWorkspaceFiles } from "../../hooks/useWorkspaceFiles";
import { messageOf } from "./errors";
import type { ContextMenuState } from "./panels";
import type { MonacoView } from "../workspace-page-shared";
import type { useWorkspaceGit } from "./useWorkspaceGit";
import type { useWorkspaceLayout } from "./useWorkspaceLayout";
import type { useWorkspaceOverlays } from "./useWorkspaceOverlays";
import type { useWorkspaceTerminal } from "./useWorkspaceTerminal";

/**
 * 编辑器宿主与文件树的就地操作：Monaco 视图生命周期、光标位置、新建/重命名/
 * 删除文件以及右键菜单状态。
 *
 * Monaco 只在视图身份（文件路径、Diff 内容长度等）变化时重建；输入内容通过
 * updateDraftRef 同步，避免每次击键都重挂编辑器。
 */
export function useWorkspaceEditor(
  files: ReturnType<typeof useWorkspaceFiles>,
  overlays: ReturnType<typeof useWorkspaceOverlays>,
  terminal: ReturnType<typeof useWorkspaceTerminal>,
  layout: ReturnType<typeof useWorkspaceLayout>,
  git: ReturnType<typeof useWorkspaceGit>,
) {
  const confirm = useConfirm();
  const { browser, copyText } = layout;
  const { term } = terminal;
  const { loadGit } = git;
  const {
    stashView, stashViewLoading, diff, diffPath, diffLoading, diffError, setDiffStats,
    hasStash, hasDiff, overlayVisible, hasEditorContent,
  } = overlays;

  const [editorCursor, setEditorCursor] = useState<{ line: number; column: number } | null>(null);

  const [creating, setCreating] = useState<"file" | "dir" | null>(null);
  const [createDraft, setCreateDraft] = useState("");
  const [createDir, setCreateDir] = useState<string | null>(null);
  const [renamePath, setRenamePath] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const [ctxMenu, setCtxMenu] = useState<ContextMenuState | null>(null);

  const monacoHostRef = useRef<HTMLDivElement | null>(null);

  const monacoViewRef = useRef<MonacoView>({ kind: "none" });
  const monacoMountedRef = useRef(false);

  const editorApiRef = useRef<typeof import("../../../editor") | null>(null);

  const updateDraftRef = useRef(files.updateDraft);
  updateDraftRef.current = files.updateDraft;

  const editorVisible = !browser.open && (hasEditorContent || !term.open);
  const mainVisible = hasEditorContent || browser.open || term.open;

  let monacoView: MonacoView = { kind: "none" };
  if (editorVisible && !overlayVisible) {
    if (hasStash) {
      if (!stashViewLoading && stashView) {
        monacoView = { kind: "patch", index: stashView.index, text: stashView.text };
      }
    } else if (hasDiff && diffPath) {
      const chars = diff ? diff.original.length + diff.modified.length : 0;
      if (!diffLoading && !diffError && diff && !diff.binary && chars <= 4_000_000) {
        monacoView = {
          kind: "diff",
          path: diffPath,
          original: diff.original,
          modified: diff.modified,
        };
      }
    } else if (
      files.activePath &&
      files.file &&
      !files.file.binary &&
      !files.fileLoading &&
      !files.fileError
    ) {
      monacoView = {
        kind: "file",
        path: files.activePath,
        value: files.file.content,
      };
    }
  }
  monacoViewRef.current = monacoView;

  const viewKey =
    monacoView.kind === "none"
      ? "none"
      : monacoView.kind === "file"
        ? `file:${monacoView.path}`
        : monacoView.kind === "diff"
          ? `diff:${monacoView.path}:${monacoView.original.length}:${monacoView.modified.length}`
          : `patch:${monacoView.index}:${monacoView.text.length}`;

  useEffect(() => {
    const view = monacoViewRef.current;
    if (view.kind === "none") {
      if (!monacoMountedRef.current) return;
      monacoMountedRef.current = false;
      setEditorCursor(null);
      void import("../../../editor")
        .then((mod) => mod.disposeEditors())
        .catch(() => undefined);
      return;
    }
    const host = monacoHostRef.current;
    if (!host) return;
    let live = true;
    let offCursor: (() => void) | null = null;
    void import("../../../editor")
      .then((mod) => {
        if (!live) return;
        editorApiRef.current = mod;
        monacoMountedRef.current = true;
        if (view.kind === "file") {
          mod.mountEditor(
            host,
            view.value,
            mod.languageOf(view.path),
            (value) => updateDraftRef.current(value),
            view.path,
          );
        } else if (view.kind === "diff") {
          mod.mountDiff(host, view.original, view.modified, mod.languageOf(view.path), (stats) =>
            setDiffStats(stats),
          );
        } else {
          mod.mountPatch(host, view.text);
        }
        offCursor = mod.onEditorCursorChange(setEditorCursor);
        // Diff / 补丁视图没有可编辑光标，避免状态栏继续显示上一个文件的位置。
        if (view.kind !== "file") setEditorCursor(null);
      })
      .catch(() => undefined);
    return () => {
      live = false;
      offCursor?.();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewKey, browser.open]);

  function currentEditorSelection(): { text: string; start: number; end: number } | null {
    try {
      return editorApiRef.current?.readEditorSelection() ?? null;
    } catch {
      return null;
    }
  }

  async function submitCreate() {
    const draft = createDraft.trim();
    if (!draft || !creating) return;
    const base = createDir ?? files.info?.root ?? "";
    const target = draft.startsWith("/") ? draft : `${base}/${draft}`;
    try {
      await workspaceApi.create(target, creating);
      toast(creating === "dir" ? "文件夹已创建" : "文件已创建", "ok");
      setCreating(null);
      setCreateDraft("");
      setCreateDir(null);
      await files.refreshDir(base);
      if (creating === "file") await files.openFile(target);
    } catch (cause) {
      toast(messageOf(cause), "error");
    }
  }

  async function submitRename() {
    if (!renamePath) return;
    const next = renameDraft.trim();
    if (!next) return;
    const parts = renamePath.split(/[\\/]/);
    parts.pop();
    const target = next.includes("/") ? next : `${parts.join("/")}/${next}`;
    if (target === renamePath) {
      setRenamePath(null);
      return;
    }
    try {
      await workspaceApi.rename(renamePath, target);
      toast("已重命名", "ok");
      setRenamePath(null);
      await files.refreshDir(parts.join("/"));
      if (files.activePath === renamePath) await files.openFile(target);
    } catch (cause) {
      toast(messageOf(cause), "error");
    }
  }

  function cancelCreate() {
    setCreating(null);
    setCreateDraft("");
    setCreateDir(null);
  }

  function cancelRename() {
    setRenamePath(null);
    setRenameDraft("");
  }

  async function deleteNode(path: string) {
    setCtxMenu(null);
    const ok = await confirm({
      title: "删除文件？",
      body: `${path}\n\n删除后无法恢复。`,
      confirmLabel: "删除",
      tone: "danger",
    });
    if (!ok) return;
    void workspaceApi
      .remove(path)
      .then(async () => {
        toast("已删除", "ok");
        if (files.activePath === path) files.closeFile();
        await files.open(files.info?.root ?? "");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"));
  }

  function handleContextMenu(path: string, kind: "file" | "dir", x: number, y: number) {
    setCtxMenu({ path, kind, x, y });
  }

  function closeContextMenu() {
    if (ctxMenu) setCtxMenu(null);
  }

  function copyRelativePath(path: string) {
    const root = files.info?.root ?? "";
    const relative = root && path.startsWith(`${root}/`) ? path.slice(root.length + 1) : path;
    copyText(relative);
  }

  useEffect(
    () => () => {
      if (monacoMountedRef.current) {
        monacoMountedRef.current = false;
        void import("../../../editor")
          .then((mod) => mod.disposeEditors())
          .catch(() => undefined);
      }
    },
    [],
  );

  return {
    editorCursor, setEditorCursor, monacoHostRef, monacoViewRef, monacoMountedRef, editorApiRef,
    updateDraftRef, editorVisible, mainVisible, creating, setCreating, createDraft, setCreateDraft,
    createDir, setCreateDir, renamePath, setRenamePath, renameDraft, setRenameDraft, ctxMenu, setCtxMenu,
    submitCreate, submitRename, cancelCreate, cancelRename, deleteNode, handleContextMenu,
    closeContextMenu, copyRelativePath, currentEditorSelection,
  };
}
