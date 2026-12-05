import { fmtTime } from "../../../../ui";
import type { GitBlame, GitCommit, GitCommitDetail } from "../../../../workspace";
import { GitChip } from "./shared";
import { EmptyState, ErrorState, LoadingState } from "../../../ui";

export function CommitDetailPanel({
  detail,
  hash,
  loading,
  error,
  onClose,
  onOpenFile,
  onRetry,
}: {
  detail: GitCommitDetail | null;
  hash: string;
  loading: boolean;
  error: string | null;
  onClose(): void;
  onOpenFile(path: string): void;
  onRetry(): void;
}) {
  const commit = detail?.commit ?? null;
  let body;
  if (loading) {
    body = <div className="ws-placeholder"><LoadingState label="正在读取提交详情" rows={4} /></div>;
  } else if (error) {
    body = (
      <div className="ws-placeholder">
        <ErrorState message={error} retry={onRetry} retryLabel="重新读取提交" />
      </div>
    );
  } else if (!detail) {
    body = (
      <div className="ws-placeholder">
        <EmptyState title="没有提交详情" description="从历史记录中选择一个提交；这里只读展示该提交的文件变更。" />
      </div>
    );
  } else if (detail.files.length === 0) {
    body = (
      <div className="ws-placeholder">
        <EmptyState title="空提交" description="这个提交没有文件变更，可能只包含合并信息或空提交。" />
      </div>
    );
  } else {
    body = <>{commit?.parents.length === 0 ? <p className="ws-commit-root-note">根提交：没有父提交，文件列表与空树比较；打开文件 Diff 时原始侧为空。</p> : null}{detail.files.map((file) => {
      const name = file.path.split("/").pop() || file.path;
      const dir = file.path.slice(0, Math.max(0, file.path.length - name.length)).replace(/\/$/, "");
      return (
        <button
          key={file.path}
          className="ws-commit-file"
          type="button"
          title={file.path}
          onClick={() => onOpenFile(file.path)}
        >
          <span className="ws-commit-file-main">
            <span className="ws-commit-file-name">{name}</span>
            <GitChip status={file.status} />
          </span>
          {file.from ? <span className="ws-commit-file-note">来自 {file.from}</span> : dir ? <span className="ws-commit-file-dir">{dir}</span> : null}
          <span className="ws-commit-file-stats">
            {file.binary ? (
              <span className="ws-commit-binary">二进制</span>
            ) : (
              <>
                <span className="add">+{file.added}</span>
                <span className="del">−{file.removed}</span>
              </>
            )}
          </span>
        </button>
      );
    })}</>;
  }
  return (
    <section className="panel ws-editor ws-commit-detail">
      <div className="ws-editor-head">
        <div className="ws-editor-bar">
          <div className="ws-editor-title">
            <span className="chip">提交</span>
            <span className="ws-commit-hash">{commit?.short || hash.slice(0, 8)}</span>
            <span className="ws-commit-subject" title={commit?.subject ?? ""}>
              {commit?.subject ?? ""}
            </span>
          </div>
          <div className="ws-editor-actions">
            <button className="btn sm" type="button" title="关闭提交详情（Esc）" aria-label="关闭提交详情" onClick={onClose}>
              关闭
            </button>
          </div>
        </div>
        {commit ? (
          <div className="ws-commit-meta">
            {commit.author} · {fmtTime(commit.date)} · {commit.hash}
          </div>
        ) : null}
      </div>
      <div className="ws-editor-body">
        <div className="ws-commit-files">{body}</div>
      </div>
    </section>
  );
}

export function FileHistoryPanel({ path, commits, loading, error, onClose, onRetry, onOpenCommit, onOpenBlame }: {
  path: string; commits: GitCommit[] | null; loading: boolean; error: string | null;
  onClose(): void; onRetry(): void; onOpenCommit(hash: string): void; onOpenBlame(): void;
}) {
  const name = path.split("/").pop() || path;
  return <section className="panel ws-editor ws-file-history">
    <div className="ws-editor-head"><div className="ws-editor-bar"><div className="ws-editor-title"><span className="chip">文件历史</span><span className="ws-commit-subject" title={path}>{name}</span></div><div className="ws-editor-actions"><button className="btn sm" type="button" aria-label="查看此文件的 Blame" onClick={onOpenBlame}>Blame</button><button className="btn sm" type="button" aria-label="关闭文件历史" onClick={onClose}>关闭</button></div></div><div className="ws-commit-meta" title={path}>{path}</div></div>
    <div className="ws-editor-body"><div className="ws-commit-files">{loading ? <div className="ws-placeholder"><LoadingState label="正在读取文件历史" rows={4} /></div> : error ? <div className="ws-placeholder"><ErrorState message={error} retry={onRetry} retryLabel="重新读取历史" /></div> : commits === null ? <div className="ws-placeholder"><LoadingState label="正在读取文件历史" /></div> : commits.length === 0 ? <EmptyState title="没有文件历史" description="该文件可能尚未跟踪或尚未提交；提交一次后再回来查看。" /> : commits.map((commit) => <button key={commit.hash} className="ws-history-row" type="button" title="查看此提交中该文件的 Diff" onClick={() => onOpenCommit(commit.hash)}><span className="ws-history-line"><span className="ws-history-hash">{commit.short}</span><span className="ws-history-subject" title={commit.subject}>{commit.subject}</span></span><span className="ws-history-meta">{commit.author} · {fmtTime(commit.date)}</span></button>)}</div></div>
  </section>;
}

export function BlamePanel({ path, blame, loading, error, onClose, onRetry, onOpenHistory }: {
  path: string; blame: GitBlame | null; loading: boolean; error: string | null;
  onClose(): void; onRetry(): void; onOpenHistory(): void;
}) {
  const name = path.split("/").pop() || path;
  return <section className="panel ws-editor ws-blame-panel">
    <div className="ws-editor-head"><div className="ws-editor-bar"><div className="ws-editor-title"><span className="chip">Blame</span><span className="ws-commit-subject" title={path}>{name}</span></div><div className="ws-editor-actions"><button className="btn sm" type="button" aria-label="查看文件历史" onClick={onOpenHistory}>文件历史</button><button className="btn sm" type="button" aria-label="关闭 Blame" onClick={onClose}>关闭</button></div></div><div className="ws-commit-meta" title={path}>{path}</div></div>
    <div className="ws-editor-body">{loading ? <div className="ws-placeholder"><LoadingState label="正在读取 Blame" rows={5} /></div> : error ? <div className="ws-placeholder"><ErrorState message={error} retry={onRetry} retryLabel="重新读取 Blame" /></div> : blame === null ? <div className="ws-placeholder"><LoadingState label="正在读取 Blame" /></div> : blame.lines.length === 0 ? <EmptyState title="空文件" description="该文件没有可显示的行归属；提交后再查看 Blame。" /> : <>{blame.truncated ? <div className="ws-blame-note">仅显示前 4000 行，超出的行未加载。</div> : null}<div className="ws-blame">{blame.lines.map((line) => <div className="ws-blame-row" key={`${line.line}-${line.hash}`}><span className="ws-blame-line">{line.line}</span><span className="ws-blame-hash" title={line.hash}>{line.short}</span><span className="ws-blame-author" title={line.author}>{line.author}</span><span className="ws-blame-date">{fmtTime(new Date(line.time * 1000).toISOString())}</span><span className="ws-blame-content">{line.content}</span></div>)}</div></>}</div>
  </section>;
}
