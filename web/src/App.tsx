import { useCallback, useEffect, useState } from "react";

import { api, onUnauthorized, session } from "./api";
import { AdminWorkspace } from "./components/AdminWorkspace";
import { AuthPanel } from "./components/AuthPanel";
import { Employees } from "./components/Employees";
import { Icon } from "./components/Icon";
import { ProfileDialog } from "./components/ProfileDialog";
import { Teams } from "./components/Teams";
import { Toast, useToast } from "./components/Toast";
import { Workbench } from "./components/Workbench";
import { Workspace } from "./components/Workspace";
import type { KnowledgeBase, User } from "./types";

type View = "workbench" | "workspace" | "employees" | "teams" | "index" | "admin";

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [view, setView] = useState<View>("workbench");
  const [focusAgentId, setFocusAgentId] = useState("");
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const [booting, setBooting] = useState(Boolean(session.token()));
  const [profileOpen, setProfileOpen] = useState(false);
  const { message, notify } = useToast();

  const logout = useCallback(() => {
    session.clear();
    setUser(null);
    setKnowledgeBases([]);
    setView("workbench");
    setProfileOpen(false);
  }, []);

  const loadKnowledgeBases = useCallback(async () => {
    setKnowledgeBases(await api.knowledgeBases());
  }, []);

  const enter = useCallback(
    async (authenticated: User) => {
      setUser(authenticated);
      setView("workbench");
      await loadKnowledgeBases();
    },
    [loadKnowledgeBases],
  );

  useEffect(() => {
    onUnauthorized(logout);
    return () => onUnauthorized(null);
  }, [logout]);

  useEffect(() => {
    if (!session.token()) return;
    let cancelled = false;
    (async () => {
      try {
        const current = await api.me();
        if (!cancelled) await enter(current);
      } catch {
        if (!cancelled) logout();
      } finally {
        if (!cancelled) setBooting(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [enter, logout]);

  const isAdmin = (user?.roles ?? []).includes("admin");
  const showAdmin = view === "admin" && isAdmin;
  const showIndex = view === "index" && isAdmin;
  return (
    <main className="shell">
      <a className="skip-link" href="#main-content">跳转到主要内容</a>
      <aside className="sidebar">
        <div className="brand">
          <div className="mark">IP</div>
          <div>
            <strong>Intellectual Platform</strong>
            <small>企业知识工作台</small>
          </div>
        </div>

        {user && (
          <>
        <div className="side-label">工作区</div>
            <button className={`nav${view === "workbench" ? " active" : ""}`} onClick={() => setView("workbench")}>
              <Icon name="spark" size={16} />
              工作台
            </button>
            <button
              className={`nav${view === "workspace" ? " active" : ""}`}
              onClick={() => setView("workspace")}
            >
              <Icon name="grid" size={16} />
              知识库
            </button>
            <button className={`nav${view === "employees" ? " active" : ""}`} onClick={() => setView("employees")}>
              <Icon name="user" size={16} />
              数字员工
            </button>
            <button className={`nav${view === "teams" ? " active" : ""}`} onClick={() => setView("teams")}>
              <Icon name="team" size={16} />
              Agent 团队
            </button>
            {isAdmin && (
              <button className={`nav${showIndex ? " active" : ""}`} onClick={() => setView("index")}>
                <Icon name="database" size={16} />
                索引管理
              </button>
            )}
            {isAdmin && (
              <button
                id="admin-nav"
                className={`nav${view === "admin" ? " active" : ""}`}
                onClick={() => setView("admin")}
              >
                <Icon name="settings" size={16} />
                企业管理
              </button>
            )}
          </>
        )}

        <div className="side-label bottom-label">平台</div>
        <div className="platform-note">
          <span className="status-dot" />
          <span>本地工作区</span>
        </div>

        <div className="profile">
          <div className="avatar">{user?.avatar_url ? <img src={user.avatar_url} alt="" /> : (user?.display_name ?? "IP").slice(0, 2).toUpperCase()}</div>
          <div>
            <strong id="profile-name">{user ? user.display_name : "欢迎使用"}</strong>
            <small id="profile-email">{user ? user.email : "请先创建账户"}</small>
          </div>
          {user && (
            <div className="profile-actions">
              <button className="icon-button" type="button" title="编辑个人资料" aria-label="编辑个人资料" onClick={() => setProfileOpen(true)}><Icon name="user" size={16} /></button>
              <button id="logout" className="icon-button" type="button" title="退出登录" aria-label="退出登录" onClick={logout}><Icon name="arrow-left" size={16} /></button>
            </div>
          )}
        </div>
      </aside>

      <section className="main" id="main-content" tabIndex={-1}>
        <header>
          <div>
            <h1>{showIndex ? "索引管理" : showAdmin ? "企业管理" : view === "workbench" ? "智能工作台" : view === "employees" ? "数字员工" : view === "teams" ? "Agent 团队" : "知识工作区"}</h1>
            <p>
              {showIndex ? "连接数据源，增量同步内容并查看索引任务。" : showAdmin
                ? "组织、审计与工作流编排，全部操作留痕。"
                : view === "workbench"
                  ? "描述任务，IPX 组织 Agent 与工具完成，并给出可溯源的答案。"
                  : view === "employees"
                    ? "每个数字员工有独立的工具、技能与执行边界，任务可追溯到每一步调用。"
                    : view === "teams"
                      ? "把总体目标交给一个 Agent 团队：Supervisor 拆解、成员并行执行、结果汇总。"
                      : "汇集团队知识，通过混合检索与引用溯源获得可靠答案。"}
            </p>
          </div>
          <div className="header-actions" />
        </header>

        {booting && (
          <div className="empty-state">
            <div className="empty-icon">
              <Icon name="clock" size={22} />
            </div>
            <h3>正在恢复会话</h3>
            <p>校验登录状态并加载工作区…</p>
          </div>
        )}

        {!booting && !user && (
          <AuthPanel
            onAuthenticated={(current) =>
              void enter(current).catch((error: unknown) =>
                notify(error instanceof Error ? error.message : "加载失败"),
              )
            }
          />
        )}

        {!booting && user && view === "workbench" && (
          <Workbench knowledgeBases={knowledgeBases} notify={notify} initialAgentId={focusAgentId} />
        )}

        {!booting && user && view === "employees" && (
          <Employees
            isAdmin={isAdmin}
            notify={notify}
            onUseAgent={(agentId) => {
              setFocusAgentId(agentId);
              setView("workbench");
            }}
          />
        )}

        {!booting && user && view === "teams" && (
          <Teams knowledgeBases={knowledgeBases} isAdmin={isAdmin} notify={notify} />
        )}

        {!booting && user && view === "workspace" && (
          <Workspace
            knowledgeBases={knowledgeBases}
            isAdmin={isAdmin}
            notify={notify}
            onReload={async () => {
              try {
                await loadKnowledgeBases();
              } catch (error) {
                notify(error instanceof Error ? error.message : "刷新失败");
              }
            }}
          />
        )}

        {!booting && user && showAdmin && <AdminWorkspace notify={notify} userId={user.id} />}
        {!booting && user && showIndex && <AdminWorkspace notify={notify} userId={user.id} mode="index" />}
      </section>

      <Toast message={message} />
      {user && profileOpen && <ProfileDialog user={user} notify={notify} onUpdated={setUser} onClose={() => setProfileOpen(false)} />}
    </main>
  );
}
