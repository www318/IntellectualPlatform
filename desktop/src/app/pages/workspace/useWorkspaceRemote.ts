import { useEffect, useState } from "react";

import { useConfirm } from "../../confirm";
import { toast } from "../../../ui";
import { workspaceApi, type GitPullRequest, type GitRemote } from "../../../workspace";
import { messageOf } from "./errors";
import { maskRemoteUrl } from "./panels/git-remote";

/** 页面侧提供的外部上下文。 */
export interface WorkspaceRemoteOptions {
  /** 当前分支：分支变化后旧的 PR 预览不可信。 */
  branch: string;
  /** 远端变更后重新拉取 Git 快照（页面负责实现，避免 hook 直接依赖状态树）。 */
  reload: () => void | Promise<void>;
}

/** 错误文本里如果回显了远端地址，先去掉其中的凭据。 */
function remoteFailureText(cause: unknown, url: string): string {
  const text = messageOf(cause);
  const trimmed = url.trim();
  return trimmed ? text.split(trimmed).join(maskRemoteUrl(trimmed)) : text;
}

function remoteNameProblem(name: string): string | null {
  if (!name) return "先填写远端名称";
  if (name.length > 100 || name.startsWith("-") || !/^[A-Za-z0-9._-]+$/.test(name)) {
    return "远端名称只能包含字母、数字、点、下划线和短横线，且不能以短横线开头";
  }
  return null;
}

function remoteUrlProblem(url: string): string | null {
  if (!url) return "先填写远端地址";
  const lowered = url.toLowerCase();
  const allowed =
    lowered.startsWith("https://") ||
    lowered.startsWith("http://") ||
    lowered.startsWith("ssh://") ||
    lowered.startsWith("git://") ||
    (lowered.startsWith("git@") && url.includes(":"));
  if (url.length > 500 || url.startsWith("-") || !allowed) {
    return "远端地址需以 https://、http://、ssh://、git:// 或 git@ 开头";
  }
  return null;
}

/**
 * 远端与 Pull Request 预览：表单草稿、增删远端、创建页预览。
 *
 * 只做「登记与打开」——不会自动推送，也不会代替用户在托管平台上创建 PR。
 */
export function useWorkspaceRemote(options: WorkspaceRemoteOptions) {
  const { branch, reload } = options;
  const confirm = useConfirm();

  const [remotes, setRemotes] = useState<GitRemote[]>([]);
  const [remoteError, setRemoteError] = useState<string | null>(null);
  const [nameDraft, setNameDraft] = useState("");
  const [urlDraft, setUrlDraft] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [prBase, setPrBase] = useState("");
  const [prPreview, setPrPreview] = useState<GitPullRequest | null>(null);
  const [prLoading, setPrLoading] = useState(false);
  const [prError, setPrError] = useState<string | null>(null);

  // 分支或目标分支变化后，旧预览已不可信，清掉避免误导。
  useEffect(() => {
    setPrPreview(null);
    setPrError(null);
  }, [branch, prBase]);

  // 远端增删或刷新后，预览里的源/目标信息也可能过期。
  useEffect(() => {
    setPrPreview(null);
    setPrError(null);
  }, [remotes, remoteError]);

  /** Git 快照加载完成后把远端列表交回来，保持与其它快照字段同步。 */
  function applySnapshot(next: GitRemote[], error: string | null) {
    setRemotes(next);
    setRemoteError(error);
  }

  function add() {
    if (busy) return;
    const name = nameDraft.trim();
    const url = urlDraft.trim();
    const nameProblem = remoteNameProblem(name);
    if (nameProblem) {
      setFormError(nameProblem);
      return;
    }
    const urlProblem = remoteUrlProblem(url);
    if (urlProblem) {
      setFormError(urlProblem);
      return;
    }
    if (remotes.some((remote) => remote.name === name)) {
      setFormError(`远端名称 ${name} 已存在`);
      return;
    }
    setFormError(null);
    setBusy("add");
    void workspaceApi
      .gitRemoteAdd(name, url)
      .then(async (list) => {
        setRemotes(list);
        setNameDraft("");
        setUrlDraft("");
        toast(`已添加远端 ${name}`, "ok");
        await reload();
      })
      .catch((cause: unknown) => setFormError(remoteFailureText(cause, url)))
      .finally(() => setBusy(null));
  }

  async function remove(remote: GitRemote) {
    if (busy) return;
    const ok = await confirm({
      title: "移除远端？",
      body: `${remote.name}\n${maskRemoteUrl(remote.url)}\n\n移除后无法再从该远端获取或推送，已有提交不会被删除。`,
      confirmLabel: "移除",
      tone: "danger",
    });
    if (!ok) return;
    setBusy(`remove:${remote.name}`);
    try {
      const list = await workspaceApi.gitRemoteRemove(remote.name);
      setRemotes(list);
      toast(`已移除远端 ${remote.name}`, "ok");
      await reload();
    } catch (cause: unknown) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  function preview() {
    if (prLoading) return;
    setPrLoading(true);
    setPrError(null);
    setPrPreview(null);
    void workspaceApi
      .gitPrPreview(prBase || null)
      .then((result) => setPrPreview(result))
      .catch((cause: unknown) => setPrError(messageOf(cause)))
      .finally(() => setPrLoading(false));
  }

  async function openPr() {
    const current = prPreview;
    if (!current?.url || !current.pushed) return;
    const ok = await confirm({
      title: "打开创建页？",
      body: `${current.head} → ${current.base}\n远端：${current.remote}\n\n只会在浏览器打开 ${
        current.provider === "unknown" ? "托管平台" : current.provider
      } 的 Pull Request 创建页，不会自动创建。`,
      confirmLabel: "打开",
    });
    if (!ok) return;
    void workspaceApi
      .openExternal(current.url)
      .catch((cause: unknown) => toast(messageOf(cause), "error"));
  }

  return {
    remotes,
    remoteError,
    hasRemote: remotes.length > 0,
    remoteCount: remotes.length,
    nameDraft,
    setNameDraft,
    urlDraft,
    setUrlDraft,
    formError,
    busy,
    prBase,
    setPrBase,
    prPreview,
    prLoading,
    prError,
    applySnapshot,
    add,
    remove,
    preview,
    openPr,
  };
}
