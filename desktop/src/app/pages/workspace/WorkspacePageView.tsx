import { nativeWorkspace } from "../../../workspace";
import { EmptyState } from "../../ui";
import type { WorkspacePageModel } from "../workspace-page-model";
import { ChatPanel } from "./ChatPanel";
import { PageHead } from "./PageHead";
import { WorkspaceMainView } from "./WorkspaceMainView";

/** 工作区入口：桌面端能力检查、未打开目录时的打开面板；打开后交给主界面。 */
export function WorkspacePageView({ model }: { model: WorkspacePageModel }) {
  const {
    hidden, files, chatOpen, setChatOpen, chatSide, changeChatSide, startChatResize,
    openGitDiff, setSidebarTab, pathDraft, setPathDraft, openTypedPath, openDirectory,
  } = model;

  if (!nativeWorkspace) {
    return (
      <div className="view active" data-panel="workspace" hidden={hidden}>
        <div className="ws-page">
          <PageHead native={false} />
          <section className="panel">
            <div className="panel-body">
              <EmptyState
                title="工作空间需要桌面端窗口"
                description="文件读写与 Git 走 Tauri 本机命令；用 npm run tauri dev 启动桌面端后即可打开本地目录。"
              />
            </div>
          </section>
        </div>
      </div>
    );
  }

  if (!files.info) {
    return (
      <div className="view active" data-panel="workspace" hidden={hidden}>
        <div className="ws-page">
          <PageHead native />
          <div className={`ws-open-cols${chatOpen ? " with-chat" : ""}`}>
          <section className="panel ws-open">
            <div className="panel-body">
              <div className="ws-open-mark">
                <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.6}>
                  <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2h7A1.5 1.5 0 0 1 19 9.5v8A1.5 1.5 0 0 1 17.5 19h-13A1.5 1.5 0 0 1 3 17.5v-10Z" />
                </svg>
              </div>
              <h2>打开本地工作区</h2>
              <p>选择一个项目目录。编辑、Diff 与 Git 提交都限制在这个目录内。</p>
              <div className="ws-open-row">
                <div className="ws-open-field">
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
                    <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2h7A1.5 1.5 0 0 1 19 9.5v8A1.5 1.5 0 0 1 17.5 19h-13A1.5 1.5 0 0 1 3 17.5v-10Z" />
                  </svg>
                  <input
                    spellCheck={false}
                    aria-label="项目目录路径"
                    placeholder="/Users/you/project"
                    value={pathDraft}
                    onChange={(event) => setPathDraft(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        openTypedPath();
                      }
                    }}
                  />
                </div>
                <button
                  className="btn primary"
                  type="button"
                  disabled={files.opening}
                  onClick={openTypedPath}
                >
                  {files.opening ? "打开中…" : "打开"}
                </button>
                <button className="btn" type="button" disabled={files.opening} onClick={openDirectory}>
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
                    <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2h7A1.5 1.5 0 0 1 19 9.5v8A1.5 1.5 0 0 1 17.5 19h-13A1.5 1.5 0 0 1 3 17.5v-10Z" />
                  </svg>
                  选择文件夹…
                </button>
              </div>
              {files.error ? (
                <div className="io-block danger" style={{ marginTop: 12 }}>
                  {files.error}
                </div>
              ) : null}
              <p className="ws-hint ws-open-hint">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
                  <path d="M12 3l7 3v6c0 4-3 7-7 9-4-2-7-5-7-9V6z" />
                  <path d="m9 12 2 2 4-4" />
                </svg>
                <span>设备通道中的 Agent 运行时仍然只有只读工具；界面写入会追加本地审计日志。</span>
              </p>
            </div>
          </section>
            {chatOpen ? (
              <ChatPanel
                onClose={() => setChatOpen(false)}
                side={chatSide}
                onSideChange={changeChatSide}
                activePath={files.activePath}
                activeContent={!files.file?.binary ? files.file?.content ?? null : null}
                activeBinary={Boolean(files.file?.binary)}
                onResizeStart={startChatResize}
                workspaceName={null}
                workspaceRoot={null}
                gitBranch={null}
                changedFiles={[]}
                dirty={false}
                onOpenChangedFile={(path) => openGitDiff(path, "worktree")}
                onShowGit={() => setSidebarTab("git")}
              />
            ) : null}
          </div>
        </div>
      </div>
    );
  }

  return <WorkspaceMainView model={model} />;
}
