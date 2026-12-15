import { useState } from "react";
import type { TeamBoard } from "../types";
import { nativeWorkspace, workspaceApi } from "../workspace";
import type { RunDeliveryAttempt } from "./pages/RunDeliveries";
import { Button } from "./ui";

type ManifestFile = { path: string; bytes: number; sha256: string };

function validFile(value: unknown): value is ManifestFile {
  const file = value as Partial<ManifestFile> | null;
  return typeof file?.path === "string" && !/[\\:\0]/.test(file.path)
    && file.path.split("/").every(part => part && ![".", "..", ".git"].includes(part))
    && typeof file.bytes === "number" && Number.isSafeInteger(file.bytes) && file.bytes >= 0
    && file.bytes <= 2 * 1024 * 1024 && typeof file.sha256 === "string" && /^[a-f0-9]{64}$/.test(file.sha256);
}

// Only compare the explicitly open folder. Never open or create a server-provided path.
export async function compareOpenFiles(branch: string, files: unknown, api = workspaceApi): Promise<string> {
  if (!Array.isArray(files) || !files.length || files.length > 100 || !files.every(validFile)
    || new Set(files.map(file => file.path)).size !== files.length) {
    return "文件清单缺失、不完整或超出核对范围，无法确认本地内容。";
  }
  try {
    const current = (await api.gitWorktrees()).find(tree => tree.is_current);
    if (!current || current.detached || current.branch !== branch) {
      return "当前目录或分支不匹配，请在工作台手动打开原工作树。";
    }
    for (const file of files) {
      const row = await api.read(file.path);
      if (row.binary || row.content === null || row.path !== file.path) {
        return "存在无法核对的文件，请手动检查原工作树。";
      }
      const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(row.content));
      const hex = Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("");
      if (row.bytes !== file.bytes || hex !== file.sha256) {
        return "当前文件与交付清单不一致，已保留本地内容。请查看差异并重新验证。";
      }
    }
    const final = (await api.gitWorktrees()).find(tree => tree.is_current);
    if (!final || final.detached || final.path !== current.path || final.branch !== branch || final.head !== current.head) {
      return "核对期间工作树已切换，请重新核对。";
    }
    return "当前分支与清单内文件摘要一致，仅核对已落盘文件，未重跑测试。";
  } catch {
    return "工作树或文件不存在、不可读或过大。请检查原目录，不会自动创建或修改文件。";
  }
}

export function RecoveryFiles({ board, attempt }: { board: TeamBoard; attempt: RunDeliveryAttempt }) {
  const [notice, setNotice] = useState("");
  const [checking, setChecking] = useState(false);
  const build = attempt.build;
  if (!build?.worktreeId) return <p>缺少工作树标识，无法核对本地文件。</p>;
  const tree = board.tasks.find(task => task.worktree?.id === build.worktreeId)?.worktree;
  if (!tree || ["removed", "cleanup_pending"].includes(tree.status)) {
    return <p role="status">原工作树已移除、待清理或无法定位。仅展示历史记录，不会创建目录。</p>;
  }
  if (!tree.branch || tree.branch !== build.branch) {
    return <p role="status">工作树分支与构建记录不匹配，请人工核对。</p>;
  }
  if (!nativeWorkspace) return <p>请在桌面端打开原工作树后核对文件。</p>;
  return (
    <>
      <Button disabled={checking} onClick={async () => {
        setChecking(true);
        setNotice("");
        const manifest = build.manifest as { files?: unknown } | undefined;
        setNotice(await compareOpenFiles(tree.branch, manifest?.files));
        setChecking(false);
      }}>{checking ? "核对中…" : "只读核对当前目录"}</Button>
      {notice && <p role="status">{notice}</p>}
    </>
  );
}
