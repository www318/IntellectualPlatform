import { useCallback, useEffect, useRef, useState } from "react";

import { workspaceApi, type GitBranch, type GitCheckpoint, type GitCommit, type GitFile, type GitStatus, type GitWorktree } from "../../../workspace";
import { toast } from "../../../ui";
import { useConfirm } from "../../confirm";
import type { useWorkspaceFiles } from "../../hooks/useWorkspaceFiles";
import { messageOf } from "./errors";
import { loadGitSnapshot } from "./git-load";
import { gitFilesSignature } from "./review";
import { NO_GIT_SECTIONS, checkoutBlockMessage } from "./workspace-utils";
import { useWorkspaceReview } from "./useWorkspaceReview";
import { useWorkspaceRemote } from "./useWorkspaceRemote";
import type { useWorkspaceOverlays } from "./useWorkspaceOverlays";
import type { GitSectionKey } from "./panels";

/**
 * Git 侧栏的数据与动作：状态快照、暂存/提交、分支、远端、Stash、标签、
 * 工作树与检查点，以及 AI 审阅 / PR 预览所需的上下文。
 *
 * 打开 Diff / Stash 等视图的状态由 `useWorkspaceOverlays` 持有；这里在动作
 * 成功后统一调用 `loadGit` 刷新快照。工作树/检查点的危险操作都会先确认。
 */
export function useWorkspaceGit(
  files: ReturnType<typeof useWorkspaceFiles>,
  overlays: ReturnType<typeof useWorkspaceOverlays>,
) {
  const confirm = useConfirm();
  const { openGitDiff, diffPath, diffMode, stashRequestRef, setStashView } = overlays;

  /** Git 快照序号：每次刷新自增，供审阅等派生逻辑判断「是否已过期」。 */
  const [gitRevision, setGitRevision] = useState(0);
  // 同步/冲突/变基等 Git 动作共用一个忙碌标记，避免重复点击同一条命令。
  const [gitActionBusy, setGitActionBusy] = useState<string | null>(null);
  const [toolError, setToolError] = useState<string | null>(null);
  const [branchError, setBranchError] = useState<string | null>(null);

  const [git, setGit] = useState<GitStatus | null>(null);
  const [branches, setBranches] = useState<GitBranch[] | null>(null);
  const [history, setHistory] = useState<GitCommit[]>([]);

  const [commitMessage, setCommitMessage] = useState("");
  const [committing, setCommitting] = useState(false);
  const [gitLoading, setGitLoading] = useState(false);
  const [gitError, setGitError] = useState<string | null>(null);
  const [gitBusyPath, setGitBusyPath] = useState<string | null>(null);
  const [switchingBranch, setSwitchingBranch] = useState(false);

  const [gitSectionsOpen, setGitSectionsOpen] =
    useState<Record<GitSectionKey, boolean>>(NO_GIT_SECTIONS);

  const [tags, setTags] = useState<Awaited<ReturnType<typeof workspaceApi.gitTags>> | null>(null);
  const [stashes, setStashes] = useState<Awaited<ReturnType<typeof workspaceApi.gitStashList>> | null>(
    null,
  );

  const [tagBusy, setTagBusy] = useState<string | null>(null);
  const [tagDraft, setTagDraft] = useState("");
  const [tagMessageDraft, setTagMessageDraft] = useState("");
  const [stashMessage, setStashMessage] = useState("");
  const [stashPushing, setStashPushing] = useState(false);
  const [stashBusy, setStashBusy] = useState<number | null>(null);
  const [worktrees, setWorktrees] = useState<GitWorktree[] | null>(null);
  const [checkpoints, setCheckpoints] = useState<GitCheckpoint[] | null>(null);
  const [worktreePath, setWorktreePath] = useState("");
  const [worktreeBranch, setWorktreeBranch] = useState("");
  const [worktreeCreating, setWorktreeCreating] = useState(false);
  const [worktreeRemoving, setWorktreeRemoving] = useState<string | null>(null);
  const [checkpointMessage, setCheckpointMessage] = useState("");
  const [checkpointCreating, setCheckpointCreating] = useState(false);
  const [checkpointRestoring, setCheckpointRestoring] = useState<string | null>(null);

  const gitRevisionRef = useRef(0);

  const reviewSignature = gitFilesSignature(git?.files ?? []);
  const review = useWorkspaceReview({
    root: files.info?.root ?? null,
    git,
    gitRevision,
    revisionRef: gitRevisionRef,
    signature: reviewSignature,
    openGitDiff,
    collapseGitSections: () => setGitSectionsOpen(NO_GIT_SECTIONS),
  });

  const loadGit = useCallback(async (root: string | undefined) => {
    if (!root) {
      setGit(null);
      setBranches(null);
      setHistory([]);
      setWorktrees([]);
      setCheckpoints([]);
      remote.applySnapshot([], null);
      setToolError(null);
      setBranchError(null);
      review.reset();
      return;
    }
    setGitLoading(true);
    try {
      const snapshot = await loadGitSnapshot({
        status: async () => {
          const status = await workspaceApi.gitStatus();
          if (!status) throw new Error("Git 状态不可用");
          return status;
        },
        branches: () => workspaceApi.gitBranches(),
        log: () => workspaceApi.gitLog(30),
        tags: () => workspaceApi.gitTags(),
        stash: () => workspaceApi.gitStashList(),
        worktrees: () => workspaceApi.gitWorktrees(),
        checkpoints: () => workspaceApi.gitCheckpoints(),
        remotes: () => workspaceApi.gitRemotes(),
      });
      setGit(snapshot.status);
      setBranches(snapshot.branches);
      setBranchError(snapshot.branchError);
      setHistory(snapshot.history);
      setTags(snapshot.tags);
      setStashes(snapshot.stashes);
      setWorktrees(snapshot.worktrees);
      setCheckpoints(snapshot.checkpoints);
      remote.applySnapshot(snapshot.remotes, snapshot.remoteError);
      setGitError(null);
      setToolError(snapshot.toolError);
      gitRevisionRef.current += 1;
      setGitRevision(gitRevisionRef.current);
    } catch (cause) {
      setGitError(messageOf(cause));
    } finally {
      setGitLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadGit(files.info?.root);
  }, [files.info?.root, loadGit]);

  // 分支变化后旧的 PR 预览不可信。
  const currentGitBranch = git?.branch ?? "";
  const remote = useWorkspaceRemote({
    branch: currentGitBranch,
    reload: () => loadGit(files.info?.root),
  });

  function toggleGitSection(key: GitSectionKey) {
    setGitSectionsOpen((current) => {
      const willOpen = !current[key];
      const next = { ...current };
      for (const item of Object.keys(next) as GitSectionKey[]) next[item] = false;
      next[key] = willOpen;
      return next;
    });
  }

  function stageFile(path: string) {
    setGitBusyPath(path);
    void workspaceApi
      .gitStage(path)
      .then(() => loadGit(files.info?.root))
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setGitBusyPath(null));
  }

  function unstageFile(path: string) {
    setGitBusyPath(path);
    void workspaceApi
      .gitUnstage(path)
      .then(() => loadGit(files.info?.root))
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setGitBusyPath(null));
  }

  function stageAll() {
    void workspaceApi
      .gitStageAll()
      .then(() => loadGit(files.info?.root))
      .catch((cause: unknown) => toast(messageOf(cause), "error"));
  }

  function unstageAll() {
    void workspaceApi
      .gitUnstageAll()
      .then(() => loadGit(files.info?.root))
      .catch((cause: unknown) => toast(messageOf(cause), "error"));
  }

  async function discardFile(file: GitFile) {
    const { path } = file;
    const detail = file.untracked
      ? `${path}\n\n这是未跟踪文件，丢弃会把文件从磁盘删除，且无法恢复。`
      : file.staged
        ? `${path}\n\n只会丢弃工作区中尚未暂存的改动，已暂存的内容会保留；丢弃后无法恢复。`
        : `${path}\n\n该文件未暂存的改动会被永久丢弃，无法恢复。`;
    const ok = await confirm({
      title: "丢弃工作区改动？",
      body: `${detail}\n\n如果要保留改动，请先暂存或提交。`,
      confirmLabel: "丢弃",
      tone: "danger",
    });
    if (!ok) return;
    setGitBusyPath(path);
    void workspaceApi
      .gitDiscard(path)
      .then(async () => {
        toast("已丢弃该文件的工作区改动", "ok");
        await loadGit(files.info?.root);
        if (files.activePath === path) void files.openFile(path);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setGitBusyPath(null));
  }

  function commitChanges() {
    const message = commitMessage.trim();
    if (!message) {
      toast("先填写提交说明", "info");
      return;
    }
    setCommitting(true);
    void workspaceApi
      .gitCommit(message)
      .then(async () => {
        setCommitMessage("");
        toast("已提交", "ok");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setCommitting(false));
  }

  function runGitAction(key: string, action: () => Promise<unknown>, success?: string) {
    if (gitActionBusy) return;
    setGitActionBusy(key);
    void action()
      .then(async () => {
        if (success) toast(success, "ok");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setGitActionBusy(null));
  }

  function fetchRemote() {
    runGitAction("fetch", () => workspaceApi.gitFetch(), "已从远端获取");
  }

  function pullRemote() {
    runGitAction("pull", () => workspaceApi.gitPull(), "已拉取");
  }

  function pushRemote() {
    runGitAction("push", () => workspaceApi.gitPush(), "已推送");
  }

  function refreshGit() {
    void loadGit(files.info?.root);
    void review.loadModels();
  }

  function resolveConflict(path: string, side: "ours" | "theirs" | "mark") {
    runGitAction(`resolve:${path}:${side}`, () => workspaceApi.gitResolveConflict(path, side));
  }

  function abortMerge() {
    runGitAction("merge-abort", () => workspaceApi.gitMergeAbort(), "已中止合并");
  }

  function abortRebase() {
    runGitAction("rebase-abort", () => workspaceApi.gitRebaseAbort(), "已中止变基");
  }

  function continueRebase() {
    runGitAction("rebase-continue", () => workspaceApi.gitRebaseContinue(), "变基已继续");
  }

  function suggestCommit() {
    if (gitActionBusy) return;
    setGitActionBusy("suggest");
    void workspaceApi
      .gitSuggestCommit()
      .then((suggestion) => {
        if (suggestion.message) setCommitMessage(suggestion.message);
        else toast("没有可用的提交说明建议", "info");
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setGitActionBusy(null));
  }

  async function switchBranch(name: string) {
    if (switchingBranch) return;
    setSwitchingBranch(true);
    try {
      const preview = await workspaceApi.gitCheckoutPreview(name);
      // 先让预检查结果说话：有阻断就一次列清楚，不去调用注定失败的 checkout。
      const blocked = checkoutBlockMessage(preview);
      if (blocked) {
        await confirm({
          title: "无法切换分支",
          body: blocked,
          confirmLabel: "知道了",
          cancelLabel: null,
        });
        return;
      }
      await workspaceApi.gitCheckout(name);
      toast(`已切换到 ${name}`, "ok");
      await loadGit(files.info?.root);
      if (files.activePath) void files.openFile(files.activePath);
    } catch (cause: unknown) {
      toast(messageOf(cause), "error");
    } finally {
      setSwitchingBranch(false);
    }
  }

  function popStash(index: number) {
    setStashBusy(index);
    void workspaceApi
      .gitStashPop(index)
      .then(async () => {
        toast("已恢复 Stash", "ok");
        stashRequestRef.current += 1;
        setStashView(null);
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setStashBusy(null));
  }

  async function dropStash(index: number) {
    const ok = await confirm({
      title: "丢弃 Stash？",
      body: `stash@{${index}}\n\n该暂存内容会被删除，无法恢复。`,
      confirmLabel: "丢弃",
      tone: "danger",
    });
    if (!ok) return;
    setStashBusy(index);
    void workspaceApi
      .gitStashDrop(index)
      .then(async () => {
        toast("已丢弃", "ok");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setStashBusy(null));
  }

  function deleteTag(name: string) {
    setTagBusy(name);
    void workspaceApi
      .gitTagDelete(name)
      .then(async () => {
        toast(`已删除标签 ${name}`, "ok");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setTagBusy(null));
  }

  function createTag() {
    const name = tagDraft.trim();
    if (!name) {
      toast("先填写标签名", "info");
      return;
    }
    setTagBusy("create");
    void workspaceApi
      .gitTagCreate(name, tagMessageDraft.trim())
      .then(async () => {
        toast(`已创建标签 ${name}`, "ok");
        setTagDraft("");
        setTagMessageDraft("");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setTagBusy(null));
  }

  function pushStash() {
    setStashPushing(true);
    void workspaceApi
      .gitStashPush(stashMessage.trim())
      .then(async () => {
        toast("已暂存", "ok");
        setStashMessage("");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setStashPushing(false));
  }

  function createWorktree() {
    const path = worktreePath.trim();
    const branch = worktreeBranch.trim();
    if (!path || !branch) {
      toast("先填写工作树目录和分支名", "info");
      return;
    }
    setWorktreeCreating(true);
    void workspaceApi
      .gitWorktreeCreate(path, branch)
      .then(async (list) => {
        setWorktrees(list);
        setWorktreePath("");
        setWorktreeBranch("");
        toast(`已创建工作树 ${branch}`, "ok");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setWorktreeCreating(false));
  }

  async function createCheckpoint() {
    const ok = await confirm({
      title: "保存检查点？",
      body: "会把当前全部改动（含未跟踪文件）写入隐藏引用，并清空暂存区；工作区文件不会被修改。",
      confirmLabel: "保存检查点",
    });
    if (!ok) return;
    setCheckpointCreating(true);
    void workspaceApi
      .gitCheckpointCreate(checkpointMessage.trim())
      .then(async (checkpoint) => {
        setCheckpoints((prev) => [checkpoint, ...(prev ?? [])]);
        setCheckpointMessage("");
        toast("已保存检查点", "ok");
        // 保存流程会重写索引，刷新一次让暂存/未暂存列表反映真实状态。
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setCheckpointCreating(false));
  }

  /**
   * 移除工作树后可选清理 IPX 创建的分支。
   *
   * 只对带 `ipxManaged` 标记的分支给出选项；实际删除由 Rust 侧再次校验
   * 归属与占用，并使用 `git branch -d`，因此未合并分支一定会被保留。
   */
  async function offerWorktreeBranchCleanup(worktree: GitWorktree) {
    if (worktree.detached || !worktree.managed || !worktree.branch) return;
    const remove = await confirm({
      title: "同时删除本地分支？",
      body: `工作树已移除。\n\n分支 ${worktree.branch} 带有 IPX 创建标记。仅当分支已合并进集成分支（origin/HEAD、main 或 master）且未被其他工作树使用时才会删除；未合并分支会保留。`,
      confirmLabel: "删除分支",
      cancelLabel: "保留",
      tone: "danger",
    });
    if (!remove) return;
    try {
      const outcome = await workspaceApi.gitBranchCleanup(worktree.branch);
      toast(
        outcome.removed
          ? `已删除分支 ${outcome.branch}`
          : `分支 ${outcome.branch} 未删除：${outcome.reason ?? "未合并"}`,
        outcome.removed ? "ok" : "error",
      );
    } catch (cause) {
      toast(messageOf(cause), "error");
    }
  }

  async function removeWorktree(worktree: GitWorktree) {
    if (worktree.locked) {
      await confirm({
        title: "无法移除工作树",
        body: `${worktree.path}\n\n该工作树已锁定，请先解锁再移除。`,
        confirmLabel: "知道了",
        cancelLabel: null,
      });
      return;
    }
    const ok = await confirm({
      title: "移除工作树？",
      body: `${worktree.path}\n\n目录会被删除。如果其中还有未提交的改动，本次操作会被拒绝；请先提交、暂存或丢弃。`,
      confirmLabel: "移除",
      tone: "danger",
    });
    if (!ok) return;
    setWorktreeRemoving(worktree.path);
    try {
      const list = await workspaceApi.gitWorktreeRemove(worktree.path, false);
      setWorktrees(list);
      toast("已移除工作树", "ok");
      await loadGit(files.info?.root);
      await offerWorktreeBranchCleanup(worktree);
    } catch (cause) {
      const raw = messageOf(cause);
      const lower = raw.toLowerCase();
      const reason = lower.includes("uncommitted changes")
        ? "工作树里还有未提交的改动。请先提交、暂存或丢弃后再移除。"
        : lower.includes("locked")
          ? "该工作树已锁定，请先解锁再移除。"
          : raw;
      await confirm({
        title: "无法移除工作树",
        body: `${worktree.path}\n\n${reason}`,
        confirmLabel: "知道了",
        cancelLabel: null,
      });
    } finally {
      setWorktreeRemoving(null);
    }
  }

  async function restoreCheckpoint(checkpoint: GitCheckpoint) {
    const ok = await confirm({
      title: "恢复检查点？",
      body: `${checkpoint.message || "（无说明）"}\n\n恢复会用检查点还原工作区文件：检查点保存时记录的内容（包括当时的未跟踪文件）会被覆盖，之后新建且未被记录的文件不受影响。\n当前未提交的改动会被覆盖且无法撤销；建议先检查当前改动，必要时另存一个检查点。`,
      confirmLabel: "恢复",
      tone: "danger",
    });
    if (!ok) return;
    setCheckpointRestoring(checkpoint.id);
    try {
      await workspaceApi.gitCheckpointRestore(checkpoint.id);
      toast("已恢复检查点", "ok");
      await loadGit(files.info?.root);
      // 工作区内容已被整体改写：刷新目录树与打开的 Diff，避免显示旧内容。
      await files.refreshLoaded();
      if (diffPath && diffMode !== "commit") openGitDiff(diffPath, diffMode);
      if (files.activePath) {
        if (files.file?.dirty) {
          toast("编辑器里未保存的内容保持原样，请确认是否继续保留", "info");
        } else {
          void files.openFile(files.activePath);
        }
      }
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setCheckpointRestoring(null);
    }
  }

  const changed = git?.files.length ?? 0;
  const branch = git?.branch ?? files.info?.git?.branch ?? null;
  const enabledReviewModels = (review.models ?? []).filter((profile) => profile.enabled);
  const reviewBlockReason = !changed
    ? "没有可审阅的未提交变更"
    : review.phase === "preparing"
      ? "正在准备审阅范围…"
      : review.phase === "running"
        ? "审阅进行中"
        : review.models === null
          ? "正在读取模型配置…"
          : review.modelsError
            ? "模型配置读取失败，点上方「刷新」重试"
            : enabledReviewModels.length === 0
              ? "未配置启用的 Model Profile"
              : "";

  return {
    git, setGit, branches, setBranches, history, setHistory, commitMessage, setCommitMessage,
    committing, setCommitting, gitLoading, setGitLoading, gitError, setGitError, gitBusyPath,
    setGitBusyPath, switchingBranch, setSwitchingBranch, gitRevision, setGitRevision, gitActionBusy,
    setGitActionBusy, toolError, setToolError, branchError, setBranchError, gitSectionsOpen,
    setGitSectionsOpen, tags, setTags, stashes, setStashes, tagBusy, setTagBusy, tagDraft, setTagDraft,
    tagMessageDraft, setTagMessageDraft, stashMessage, setStashMessage, stashPushing, setStashPushing,
    stashBusy, setStashBusy, worktrees, setWorktrees, checkpoints, setCheckpoints, worktreePath,
    setWorktreePath, worktreeBranch, setWorktreeBranch, worktreeCreating, setWorktreeCreating,
    worktreeRemoving, setWorktreeRemoving, checkpointMessage, setCheckpointMessage, checkpointCreating,
    setCheckpointCreating, checkpointRestoring, setCheckpointRestoring, review, remote, changed, branch,
    enabledReviewModels, reviewBlockReason, loadGit, toggleGitSection, stageFile, unstageFile, stageAll,
    unstageAll, discardFile, commitChanges, runGitAction, fetchRemote, pullRemote, pushRemote, refreshGit,
    resolveConflict, abortMerge, abortRebase, continueRebase, suggestCommit, switchBranch, popStash,
    dropStash, deleteTag, createTag, pushStash, createWorktree, createCheckpoint,
    offerWorktreeBranchCleanup, removeWorktree, restoreCheckpoint,
  };
}
