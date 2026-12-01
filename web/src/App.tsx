import { useCallback, useEffect, useRef, useState } from "react";

import { api, onUnauthorized, session } from "./api";
import { Activity } from "./components/Activity";
import { AdminWorkspace } from "./components/AdminWorkspace";
import { AgentWorkspaces } from "./components/AgentWorkspaces";
import { Artifacts } from "./components/Artifacts";
import { AuditLogs } from "./components/AuditLogs";
import { AuthPanel } from "./components/AuthPanel";
import { Automations } from "./components/Automations";
import { Collaborations } from "./components/Collaborations";
import { CostsObservatory } from "./components/CostsObservatory";
import { Employees } from "./components/Employees";
import { Evaluations } from "./components/Evaluations";
import { HarnessRegistry } from "./components/HarnessRegistry";
import { HomePanel } from "./components/HomePanel";
import { Icon } from "./components/Icon";
import { Integrations } from "./components/Integrations";
import { A2APlan, ExperimentsPlan, KnowledgeGraphPlan } from "./components/PlannedPages";
import { Policies } from "./components/Policies";
import { ProfileDialog } from "./components/ProfileDialog";
import { Projects } from "./components/Projects";
import { RunsObservatory } from "./components/RunsObservatory";
import { Sidebar } from "./components/Sidebar";
import { Tasks } from "./components/Tasks";
import { Teams } from "./components/Teams";
import { Toast, useToast } from "./components/Toast";
import { Workbench } from "./components/Workbench";
import { Workspace } from "./components/Workspace";
import {
  NAV,
  VIEWS,
  planeForView,
  subsystemForView,
  workbenchForView,
  type View,
} from "./navigation";
import type { KnowledgeBase, User } from "./types";

/** 需要管理员身份才能打开的分区；普通成员看到的是说明而不是报错。 */
const PRODUCT_ADMIN_VIEWS: View[] = ["automations", "costs", "audit", "policies"];

const ADMIN_VIEWS: View[] = [
  "datasources", "workflows", "memory", "skills", "market", "approvals", "devices", "monitor", "templates", "plugins", "intelligence", "settings",
  ...PRODUCT_ADMIN_VIEWS,
];

/**
 * 桌面端外壳（标题栏、命令面板、快捷键）通过这两个 window 事件驱动工作区，
 * 这样外壳不需要复制一份路由状态，两端也始终指向同一批视图。
 */
export const NAVIGATE_EVENT = "ipx:navigate";
export const TOGGLE_SIDEBAR_EVENT = "ipx:toggle-sidebar";
export const NEW_CONVERSATION_EVENT = "ipx:new-conversation";

/** 管理分区的视图到 AdminWorkspace 模块的映射（数据源走 mode="index"）。 */
const ADMIN_TABS: Partial<Record<View, "workflows" | "context" | "skills"
  | "tools" | "approvals" | "devices" | "usage" | "organization"
  | "plugins" | "templates" | "intelligence">> = {
  workflows: "workflows",
  memory: "context",
  skills: "skills",
  market: "tools",
  approvals: "approvals",
  devices: "devices",
  monitor: "usage",
  plugins: "plugins",
  templates: "templates",
  intelligence: "intelligence",
  settings: "organization",
};

const HEADINGS: Record<View, { title: string; subtitle: string }> = {
  home: { title: "", subtitle: "" },
  chat: { title: "AI 对话", subtitle: "描述任务，IPX 选择 Agent 与工具完成，答案附带原文引用。" },
  projects: { title: "项目", subtitle: "项目是任务、运行与交付物的归属单位。" },
  tasks: { title: "任务", subtitle: "业务目标可分派给成员或 Agent，并可关联多次运行。" },
  collaborations: { title: "协作运行", subtitle: "把目标编译成任务图，按能力分配 Agent，由 Reviewer 裁决是否通过。" },
  activity: { title: "待办", subtitle: "需要你确认、审批或处理的条目都收在这里。" },
  artifacts: { title: "交付产物", subtitle: "发布文件作为交付物，保留版本历史、校验和与可追溯的下载记录。" },
  workspace: { title: "知识库", subtitle: "汇集团队知识，通过混合检索与引用溯源获得可靠答案。" },
  memory: { title: "上下文与记忆", subtitle: "组织范围内长期有效的事实、约束与执行经验。" },
  graph: { title: "知识图谱", subtitle: "企业级实体、关系与血缘的查询和治理。" },
  skills: { title: "技能中心", subtitle: "从执行经验中沉淀可复用的技能。" },
  intelligence: { title: "每日情报", subtitle: "按天汇总执行、用量、新知识与决策，建立组织每日记录。" },
  employees: { title: "Agent 注册表", subtitle: "每个 Agent 有独立的工具、技能与执行边界，任务可追溯到每一步调用。" },
  teams: { title: "Agent 团队", subtitle: "把总体目标交给一个 Agent 团队：拆解、并行执行、结果汇总。" },
  harnesses: { title: "Harness 注册表", subtitle: "Harness 决定 Agent 如何运行；创建与编辑在 Desktop 完成。" },
  "agent-workspaces": { title: "Agent 工作区", subtitle: "Agent 运行时可读写的目录，带路径边界与配额约束。" },
  workflows: { title: "工作流", subtitle: "编排 Agent、工具与人工审批，发布后重复使用。" },
  automations: { title: "自动化", subtitle: "按固定间隔重复执行 Agent 问题，并限制工具与风险级别。" },
  approvals: { title: "审批中心", subtitle: "高风险操作在执行前需要人工确认，全程留痕。" },
  runs: { title: "运行与 Trace", subtitle: "统一运行记录、事件流、调用链与成本。" },
  monitor: { title: "服务健康", subtitle: "模型网关、工具、数据源与审批队列的健康巡检。" },
  costs: { title: "Token 与成本", subtitle: "价格版本、用量与成本计算状态。" },
  evaluations: { title: "评估", subtitle: "用指标与阈值检查检索质量、忠实度与工具选择。" },
  experiments: { title: "实验", subtitle: "评估集、基线、实验对比与回放。" },
  datasources: { title: "数据源", subtitle: "连接企业数据源，增量同步后自动解析、索引。" },
  market: { title: "MCP 工具", subtitle: "注册、绑定与审计可被 Agent 调用的工具。" },
  a2a: { title: "A2A", subtitle: "Agent 之间的标准协议发现、委派与结果交换。" },
  integrations: { title: "外部系统", subtitle: "飞书群与身份绑定，以及会常驻注入任务上下文的企业规范与经验。" },
  devices: { title: "本地设备", subtitle: "用户自己的电脑上运行只读运行时，服务端把本地工具调用转交过去。" },
  settings: { title: "系统设置", subtitle: "组织、成员、角色与资源权限。" },
  policies: { title: "策略与安全", subtitle: "Guard 能力的现状与入口。" },
  audit: { title: "审计日志", subtitle: "谁在何时对什么资源做了什么。" },
  templates: { title: "模板管理", subtitle: "定义知识文档、Agent、工作流等资源的元数据结构，创建时一键套用。" },
  plugins: { title: "插件管理", subtitle: "登记扩展 IPX 产品能力的插件，统一启停与治理。" },
};

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [view, setView] = useState<View>("home");
  const [seed, setSeed] = useState<{ question: string; agentId: string; autoSubmit: boolean; nonce: number }>({
    question: "",
    agentId: "",
    autoSubmit: false,
    nonce: 0,
  });
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const [booting, setBooting] = useState(Boolean(session.token()));
  const [profileOpen, setProfileOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [newSessionToken, setNewSessionToken] = useState(0);
  const [focusRunId, setFocusRunId] = useState<string | null>(null);
  /** 切换工作台时保留移动端抽屉，让用户继续挑页面。 */
  const keepDrawerOpen = useRef(false);
  const { message, notify } = useToast();

  const logout = useCallback(() => {
    session.clear();
    setUser(null);
    setKnowledgeBases([]);
    setView("home");
    setProfileOpen(false);
  }, []);

  const loadKnowledgeBases = useCallback(async () => {
    setKnowledgeBases(await api.knowledgeBases());
  }, []);

  const enter = useCallback(
    async (authenticated: User) => {
      setUser(authenticated);
      setView("home");
      await loadKnowledgeBases();
    },
    [loadKnowledgeBases],
  );

  useEffect(() => {
    onUnauthorized(logout);
    return () => onUnauthorized(null);
  }, [logout]);

  useEffect(() => {
    const onNavigate = (event: Event) => {
      const target = (event as CustomEvent<{ view?: string }>).detail?.view;
      // 外部事件可能来自旧版本的外壳：只认当前导航表里确实存在的视图。
      if (target && VIEWS.has(target)) setView(target as View);
    };
    const onToggle = () => setSidebarCollapsed((collapsed) => !collapsed);
    const onNewConversation = () => {
      setView("chat");
      setNewSessionToken((token) => token + 1);
    };
    window.addEventListener(NAVIGATE_EVENT, onNavigate);
    window.addEventListener(TOGGLE_SIDEBAR_EVENT, onToggle);
    window.addEventListener(NEW_CONVERSATION_EVENT, onNewConversation);
    return () => {
      window.removeEventListener(NAVIGATE_EVENT, onNavigate);
      window.removeEventListener(TOGGLE_SIDEBAR_EVENT, onToggle);
      window.removeEventListener(NEW_CONVERSATION_EVENT, onNewConversation);
    };
  }, []);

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
  const heading = HEADINGS[view];
  const currentWorkbench = workbenchForView(view);
  const currentPlane = planeForView(view);
  const currentSubsystem = subsystemForView(view);
  const currentViewLabel = NAV.find((item) => item.id === view)?.label ?? heading.title;
  const currentNavLabel = currentViewLabel;

  function navigate(next: View) {
    if (next !== "runs") setFocusRunId(null);
    setView(next);
  }

  /** 切换工作台：移动端抽屉保持打开，用户接着挑页面。 */
  function switchWorkbench(next: View) {
    if (next !== view) keepDrawerOpen.current = true;
    navigate(next);
  }

  function openRun(runId: string) {
    setFocusRunId(runId);
    setView("runs");
  }

  useEffect(() => {
    if (keepDrawerOpen.current) {
      keepDrawerOpen.current = false;
      return;
    }
    setDrawerOpen(false);
  }, [view]);

  function startChat(question: string, agentId?: string, autoSubmit = false) {
    if (knowledgeBases.length === 0 && question) {
      notify("还没有知识库，请先在「知识库」里创建一个");
      return;
    }
    setSeed((previous) => ({
      question,
      agentId: agentId ?? "",
      autoSubmit,
      nonce: previous.nonce + 1,
    }));
    setView("chat");
  }

  return (
    <div className="app">
      <a className="skip-link" href="#main-content">跳转到主要内容</a>

      {user && (
        <div className="app-mobilebar">
          <button
            className="app-icon-button"
            type="button"
            aria-label="打开导航"
            aria-expanded={drawerOpen}
            onClick={() => setDrawerOpen(true)}
          >
            <Icon name="grid" size={18} />
          </button>
          <strong>{currentNavLabel}</strong>
        </div>
      )}

      <div className={`app-body${user ? "" : " signed-out"}${sidebarCollapsed ? " sidebar-collapsed" : ""}`}>
        {user && (
          <Sidebar
            view={view}
            drawerOpen={drawerOpen}
            user={user}
            onToggle={() => setSidebarCollapsed((collapsed) => !collapsed)}
            onNavigate={(target) => {
              navigate(target);
              setDrawerOpen(false);
            }}
            onSwitchWorkbench={switchWorkbench}
            onOpenProfile={() => setProfileOpen(true)}
            onLogout={logout}
          />
        )}
        {user && drawerOpen && (
          <div className="app-drawer-backdrop" role="presentation" onClick={() => setDrawerOpen(false)} />
        )}

        {user && sidebarCollapsed && (
          <button
            className="app-sidebar-expand"
            type="button"
            data-toggle-sidebar
            title="展开侧边栏"
            aria-label="展开侧边栏"
            onClick={() => setSidebarCollapsed(false)}
          >
            <Icon name="chevron-right" size={15} />
          </button>
        )}

        <section className="main" id="main-content" tabIndex={-1} data-workbench={currentWorkbench.id} data-plane={currentPlane} data-subsystem={currentSubsystem}>
          {booting && (
            <div className="empty-state">
              <div className="empty-icon"><Icon name="clock" size={22} /></div>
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

          {!booting && user && view === "home" && (
            <HomePanel
              knowledgeBases={knowledgeBases}
              isAdmin={isAdmin}
              notify={notify}
              onStart={startChat}
              onNavigate={setView}
            />
          )}

          {!booting && user && view === "chat" && (
            <Workbench
              key={`chat-${seed.nonce}`}
              knowledgeBases={knowledgeBases}
              notify={notify}
              initialAgentId={seed.agentId}
              initialQuestion={seed.question}
              initialAutoSubmit={seed.autoSubmit}
              newSessionToken={newSessionToken}
            />
          )}

          {!booting && user && view === "projects" && (
            <Projects isAdmin={isAdmin} notify={notify} onOpenTasks={() => navigate("tasks")} />
          )}

          {!booting && user && view === "tasks" && <Tasks notify={notify} />}

          {!booting && user && view === "activity" && (
            <Activity
              notify={notify}
              onNavigate={(target) => navigate(target as View)}
              onOpenRun={openRun}
            />
          )}

          {!booting && user && view === "graph" && <KnowledgeGraphPlan onNavigate={(target) => navigate(target as View)} />}

          {!booting && user && view === "harnesses" && <HarnessRegistry />}

          {!booting && user && view === "automations" && (
            isAdmin ? (
              <Automations knowledgeBases={knowledgeBases} notify={notify} />
            ) : (
              <AdminOnly title="自动化" />
            )
          )}

          {!booting && user && view === "runs" && (
            <RunsObservatory focusRunId={focusRunId} notify={notify} />
          )}

          {!booting && user && view === "costs" && (
            isAdmin ? <CostsObservatory /> : <AdminOnly title="Token 与成本" />
          )}

          {!booting && user && view === "evaluations" && <Evaluations notify={notify} />}

          {!booting && user && view === "experiments" && <ExperimentsPlan onNavigate={(target) => navigate(target as View)} />}

          {!booting && user && view === "a2a" && <A2APlan onNavigate={(target) => navigate(target as View)} />}

          {!booting && user && view === "policies" && (
            isAdmin ? (
              <Policies onNavigate={(target) => navigate(target as View)} />
            ) : (
              <AdminOnly title="策略与安全" />
            )
          )}

          {!booting && user && view === "audit" && (
            isAdmin ? <AuditLogs isAdmin /> : <AdminOnly title="审计日志" />
          )}

          {!booting && user && view === "employees" && (
            <Employees
              isAdmin={isAdmin}
              notify={notify}
              onUseAgent={(agentId) => startChat("", agentId)}
            />
          )}

          {!booting && user && view === "teams" && (
            <Teams knowledgeBases={knowledgeBases} isAdmin={isAdmin} notify={notify} />
          )}

          {!booting && user && view === "collaborations" && <Collaborations notify={notify} />}

          {!booting && user && view === "integrations" && (
            isAdmin ? (
              <Integrations knowledgeBases={knowledgeBases} notify={notify} />
            ) : (
              <div className="empty-state">
                <div className="empty-icon"><Icon name="shield" size={22} /></div>
                <h3>集成配置仅对管理员开放</h3>
                <p>飞书绑定与企业规约会直接影响所有人的检索与回答，需要管理员角色才能修改。</p>
              </div>
            )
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

          {!booting && user && view === "agent-workspaces" && <AgentWorkspaces notify={notify} />}

          {!booting && user && view === "artifacts" && <Artifacts notify={notify} />}

          {!booting && user && ADMIN_VIEWS.includes(view) && !PRODUCT_ADMIN_VIEWS.includes(view) && (
            isAdmin ? (
              <AdminWorkspace
                key={view}
                notify={notify}
                userId={user.id}
                mode={view === "datasources" ? "index" : "admin"}
                tab={ADMIN_TABS[view]}
              />
            ) : (
              <div className="empty-state">
                <div className="empty-icon"><Icon name="shield" size={22} /></div>
                <h3>{heading.title}仅对管理员开放</h3>
                <p>当前账户没有管理员角色。需要访问时请联系组织管理员分配权限；你的个人任务与记忆仍在「AI 对话」中。</p>
              </div>            )
          )}
        </section>
      </div>

      <Toast message={message} />
      {user && profileOpen && (
        <ProfileDialog user={user} notify={notify} onUpdated={setUser} onClose={() => setProfileOpen(false)} />
      )}
    </div>
  );
}

function AdminOnly({ title }: { title: string }) {
  return (
    <div className="empty-state">
      <div className="empty-icon"><Icon name="shield" size={22} /></div>
      <h3>{title}仅对管理员开放</h3>
      <p>当前账户没有管理员角色。需要访问时请联系组织管理员分配权限；你的个人任务与记忆仍在「AI 对话」中。</p>
    </div>
  );
}
