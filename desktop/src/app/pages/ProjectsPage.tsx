import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError } from "@ipx/ui-contract";

import type { Project, ProjectMember, ProjectRepository, ProjectWorkspace, TaskItem } from "../../types";
import {
  chooseRepositoryDirectory,
  inspectRepository,
  nativeWorkspace,
  type RepositoryInspection,
} from "../../workspace";
import { client } from "../api";
import { useAuth } from "../auth";
import { DataTable, PageHead } from "../ui";
import { runtimeStatus } from "../../local-mcp";

function date(value: string | null | undefined): string {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.valueOf()) ? value : parsed.toLocaleString();
}

function statusLabel(status: string): string {
  return ({ active: "进行中", archived: "已归档", completed: "已完成" } as Record<string, string>)[status] ?? status;
}

export function ProjectsPage() {
  const { user } = useAuth();
  const canManage = (user?.roles ?? []).includes("admin");
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<Project | null>(null);
  const [members, setMembers] = useState<ProjectMember[]>([]);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [repository, setRepository] = useState<ProjectRepository | null>(null);
  const [workspaces, setWorkspaces] = useState<ProjectWorkspace[]>([]);
  const [draft, setDraft] = useState<RepositoryInspection | null>(null);
  const [defaultBranch, setDefaultBranch] = useState("main");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [taskTitle, setTaskTitle] = useState("");
  const projectsRequestId = useRef(0);
  const detailRequestId = useRef(0);
  const selectedIdRef = useRef(selectedId);
  selectedIdRef.current = selectedId;

  const loadProjects = useCallback(async () => {
    const request = ++projectsRequestId.current;
    setLoading(true);
    setError(null);
    try {
      const list = await client.request<Project[]>("/projects?limit=50");
      if (request !== projectsRequestId.current) return;
      setProjects(list);
      const selected = selectedIdRef.current;
      const nextId = selected && list.some((item) => item.id === selected) ? selected : list[0]?.id ?? null;
      setSelectedId(nextId);
      if (!nextId) {
        setDetail(null);
        setMembers([]);
        setTasks([]);
        setRepository(null);
        setWorkspaces([]);
        setDraft(null);
      }
    } catch (cause) {
      if (request === projectsRequestId.current) setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (request === projectsRequestId.current) setLoading(false);
    }
  }, []);

  const loadProject = useCallback(async (projectId: string) => {
    const request = ++detailRequestId.current;
    setLoading(true);
    setError(null);
    try {
      const [project, projectMembers, projectTasks, projectRepository, projectWorkspaces] = await Promise.all([
        client.request<Project>(`/projects/${encodeURIComponent(projectId)}`),
        client.request<ProjectMember[]>(`/projects/${encodeURIComponent(projectId)}/members`),
        client.request<TaskItem[]>(`/tasks?project_id=${encodeURIComponent(projectId)}&limit=100`),
        client.request<ProjectRepository>(`/projects/${encodeURIComponent(projectId)}/repository`).catch((cause) => {
          if (cause instanceof ApiError && cause.status === 404) return null;
          throw cause;
        }),
        client.request<ProjectWorkspace[]>(`/projects/${encodeURIComponent(projectId)}/workspaces`),
      ]);
      if (request !== detailRequestId.current) return;
      setDetail(project);
      setMembers(projectMembers);
      setTasks(projectTasks);
      setRepository(projectRepository);
      setWorkspaces(projectWorkspaces);
      setDraft(null);
    } catch (cause) {
      if (request === detailRequestId.current) setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (request === detailRequestId.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadProjects();
    return () => { projectsRequestId.current += 1; };
  }, [loadProjects, refreshKey]);

  useEffect(() => {
    if (selectedId) void loadProject(selectedId);
  }, [selectedId, loadProject, refreshKey]);

  async function createProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const name = String(form.get("name") ?? "").trim();
    if (!name) return;
    setBusy("创建项目");
    setError(null);
    try {
      const created = await client.request<Project>("/projects", {
        method: "POST",
        body: {
          name,
          slug: String(form.get("slug") ?? "").trim() || undefined,
          description: String(form.get("description") ?? "").trim() || undefined,
        },
      });
      setFormOpen(false);
      setSelectedId(created.id);
      setRefreshKey((value) => value + 1);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function addTask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedId || !taskTitle.trim() || busy) return;
    const form = new FormData(event.currentTarget);
    setBusy("添加任务");
    try {
      await client.request<TaskItem>("/tasks", {
        method: "POST",
        body: { project_id: selectedId, title: taskTitle.trim(), priority: String(form.get("priority") ?? "medium") },
      });
      setTaskTitle("");
      await loadProject(selectedId);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function updateTask(task: TaskItem, status: string) {
    if (busy) return;
    setBusy("更新任务");
    try {
      await client.request<TaskItem>(`/tasks/${encodeURIComponent(task.id)}`, { method: "PATCH", body: { status } });
      if (selectedId) await loadProject(selectedId);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function chooseRepository() {
    if (!nativeWorkspace) {
      setError("绑定本地仓库需要在 Pegasus Desktop 中操作");
      return;
    }
    setBusy("检测本地仓库");
    setError(null);
    try {
      const directory = await chooseRepositoryDirectory();
      if (!directory) return;
      const inspected = await inspectRepository(directory);
      setDraft(inspected);
      setDefaultBranch(inspected.default_branch || "main");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function bindSelectedRepository() {
    if (!selectedId || !draft || busy) return;
    setBusy("绑定仓库");
    setError(null);
    try {
      const runtime = await runtimeStatus();
      if (!runtime.running || !runtime.device_id) {
        throw new Error("请先启动一台已注册的本地设备，再绑定设备工作区");
      }
      await client.request<ProjectRepository>(`/projects/${encodeURIComponent(selectedId)}/repository`, {
        method: "PUT",
        body: {
          provider: "local_git",
          repository_url: draft.repository_url,
          repository_identity: draft.repository_identity,
          default_branch: defaultBranch.trim() || "main",
        },
      });
      await client.request<ProjectWorkspace>(`/projects/${encodeURIComponent(selectedId)}/workspaces`, {
        method: "POST",
        body: {
          device_id: runtime.device_id,
          local_path: draft.local_path,
          git_root: draft.git_root,
          branch: draft.current_branch,
          status: draft.clean ? "active" : "dirty",
        },
      });
      setDraft(null);
      await loadProject(selectedId);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function bindCurrentDevice() {
    if (!selectedId || !repository || busy) return;
    setBusy("绑定当前设备");
    setError(null);
    try {
      const runtime = await runtimeStatus();
      if (!runtime.running || !runtime.device_id) {
        throw new Error("请先启动一台已注册的本地设备，再绑定设备工作区");
      }
      const directory = await chooseRepositoryDirectory();
      if (!directory) return;
      const inspected = await inspectRepository(directory);
      if (inspected.repository_identity !== repository.repository_identity) {
        throw new Error("选择的目录与项目仓库不是同一个仓库");
      }
      await client.request<ProjectWorkspace>(`/projects/${encodeURIComponent(selectedId)}/workspaces`, {
        method: "POST",
        body: {
          device_id: runtime.device_id,
          local_path: inspected.local_path,
          git_root: inspected.git_root,
          branch: inspected.current_branch,
          status: inspected.clean ? "active" : "dirty",
        },
      });
      await loadProject(selectedId);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function recheckWorkspace(workspace: ProjectWorkspace) {
    if (!selectedId || !repository || busy) return;
    setBusy("校验工作区");
    setError(null);
    try {
      let body: Record<string, unknown>;
      let inspected: RepositoryInspection | null = null;
      let inspectionError: string | null = null;
      try {
        inspected = await inspectRepository(workspace.local_path);
      } catch (cause) {
        inspected = null;
        inspectionError = cause instanceof Error ? cause.message : String(cause);
      }
      if (!inspected) {
        const missing = /no such file|does not exist|cannot find|not found/i.test(inspectionError ?? "");
        body = { status: missing ? "missing" : "error" };
      } else {
        if (inspected.repository_identity !== repository.repository_identity) {
          throw new Error("该目录已不是项目绑定的仓库");
        }
        body = {
          local_path: inspected.local_path,
          git_root: inspected.git_root,
          branch: inspected.current_branch,
          status: inspected.clean ? "active" : "dirty",
        };
      }
      await client.request<ProjectWorkspace>(
        `/projects/${encodeURIComponent(selectedId)}/workspaces/${encodeURIComponent(workspace.id)}`,
        { method: "PATCH", body },
      );
      await loadProject(selectedId);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function unbindWorkspace(workspace: ProjectWorkspace) {
    if (!selectedId || busy) return;
    setBusy("解除工作区");
    try {
      await client.request(`/projects/${encodeURIComponent(selectedId)}/workspaces/${encodeURIComponent(workspace.id)}`, { method: "DELETE" });
      await loadProject(selectedId);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function unbindRepository() {
    if (!selectedId || busy) return;
    setBusy("解除仓库");
    try {
      await client.request(`/projects/${encodeURIComponent(selectedId)}/repository`, { method: "DELETE" });
      setDraft(null);
      await loadProject(selectedId);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  function workspaceStatusLabel(status: ProjectWorkspace["status"]): string {
    return ({ active: "可用", missing: "目录缺失", dirty: "有未提交改动", error: "检测失败" } as Record<string, string>)[status] ?? status;
  }

  return (
    <section className="view active" data-panel="projects">
      <PageHead
        title="项目"
        description="以项目为边界组织目标、成员与任务，并关联后续运行与交付物。"
        actions={<>
          <button className="btn" type="button" onClick={() => setRefreshKey((value) => value + 1)}>刷新</button>
          {canManage && <button className="btn primary" type="button" onClick={() => setFormOpen((value) => !value)}>{formOpen ? "取消" : "＋ 新建项目"}</button>}
        </>}
      />

      {error && <div className="ep-error" role="alert">{error}</div>}
      {busy && <div className="ep-busy" role="status">正在处理：{busy}…</div>}
      {formOpen && canManage && (
        <form className="ep-form panel" onSubmit={createProject}>
          <label className="ep-field"><span>项目名称</span><input name="name" required placeholder="例如：Q4 客户洞察" /></label>
          <label className="ep-field"><span>标识</span><input name="slug" placeholder="customer-insight" spellCheck={false} /></label>
          <label className="ep-field"><span>描述</span><textarea name="description" rows={3} placeholder="项目目标、范围与交付物" /></label>
          <div className="ep-form-actions"><button className="btn primary" type="submit" disabled={Boolean(busy)}>创建项目</button></div>
        </form>
      )}

      {loading && projects.length === 0 ? (
        <section className="panel"><div className="panel-body ep-loading">加载中…</div></section>
      ) : projects.length === 0 ? (
        <section className="panel"><div className="panel-body">
          <strong>还没有项目</strong><p className="ep-muted">创建项目后可以在这里管理成员与任务。</p>
          {canManage && <button className="btn primary" type="button" onClick={() => setFormOpen(true)}>＋ 新建项目</button>}
        </div></section>
      ) : (
        <div className="ep-split">
          <section className="panel ep-list">
            <div className="panel-head"><h2>全部项目</h2><span className="more">{projects.length}</span></div>
            {projects.map((project) => (
              <button key={project.id} className={`ep-row${project.id === selectedId ? " active" : ""}`} type="button" onClick={() => setSelectedId(project.id)}>
                <span className="ep-row-main"><strong>{project.name}</strong><small>{project.description || "暂无描述"}</small></span>
                <span className="ep-row-side"><span className="chip">{statusLabel(project.status)}</span></span>
              </button>
            ))}
          </section>
          <section className="panel ep-detail">
            {!detail ? <div className="ep-detail-body ep-muted">{loading ? "正在加载项目…" : "从左侧选择一个项目查看成员与任务"}</div> : (
              <div className="ep-detail-body">
                <div className="ep-detail-title"><h2>{detail.name}</h2><span className="chip">{detail.slug}</span></div>
                <p className="ep-muted">{detail.description || "暂无描述"}</p>
                <p className="ep-meta">创建于 {date(detail.created_at)} · 更新于 {date(detail.updated_at)}</p>
                <section className="ep-panel">
                  <div className="panel-head"><h2>代码仓库</h2><span className="more">{repository ? repository.provider : "未绑定"}</span></div>
                  {draft ? (
                    <div className="ep-repo-draft">
                      <p className="ep-muted">已检测到 Git 仓库：<strong>{draft.git_root}</strong></p>
                      <p className="ep-meta">
                        远端：{draft.repository_url || "本地仓库（无远端）"} · 当前分支：{draft.current_branch} · {draft.clean ? "工作区干净" : "有未提交改动"}
                      </p>
                      <label className="ep-field">
                        <span>默认分支</span>
                        <input value={defaultBranch} onChange={(event) => setDefaultBranch(event.target.value)} spellCheck={false} />
                      </label>
                      <div className="ep-form-actions">
                        <button className="btn primary" type="button" disabled={Boolean(busy)} onClick={() => void bindSelectedRepository()}>绑定仓库与当前设备</button>
                        <button className="btn" type="button" onClick={() => setDraft(null)}>取消</button>
                      </div>
                    </div>
                  ) : repository ? (
                    <>
                      <p className="ep-meta">仓库：{repository.repository_url || repository.repository_identity}</p>
                      <p className="ep-meta">默认分支：{repository.default_branch} · 状态：{repository.status}</p>
                      <div className="ep-form-actions">
                        {canManage && <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void bindCurrentDevice()}>绑定当前设备</button>}
                        {canManage && <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void unbindRepository()}>解除仓库</button>}
                      </div>
                      {workspaces.length ? (
                        <DataTable<ProjectWorkspace>
                          columns={[
                            { key: "device", header: "设备", render: (workspace) => <span title={workspace.device_id}>{workspace.device_id.slice(0, 8)}</span> },
                            { key: "path", header: "本地目录", render: (workspace) => <span className="ep-muted" title={workspace.local_path}>{workspace.git_root}</span> },
                            { key: "branch", header: "分支", render: (workspace) => workspace.branch || "—" },
                            {
                              key: "status",
                              header: "状态",
                              render: (workspace) => (
                                <span className={`chip${workspace.status === "active" ? " ok" : workspace.status === "missing" ? " danger" : " warn"}`}>
                                  {workspaceStatusLabel(workspace.status)}
                                </span>
                              ),
                            },
                            { key: "verified", header: "最近校验", render: (workspace) => date(workspace.last_verified_at) },
                            {
                              key: "actions",
                              header: "操作",
                              render: (workspace) => canManage ? (
                                <span className="ep-inline-actions">
                                  <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void recheckWorkspace(workspace)}>校验</button>
                                  <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void unbindWorkspace(workspace)}>解除</button>
                                </span>
                              ) : <span className="ep-muted">—</span>,
                            },
                          ]}
                          rows={workspaces}
                          rowKey={(workspace) => workspace.id}
                        />
                      ) : <p className="ep-muted">还没有设备工作区。绑定当前设备后，运行会继承这个项目仓库。</p>}
                    </>
                  ) : (
                    <>
                      <p className="ep-muted">绑定后，任务、运行与审查会继承同一个项目仓库上下文。</p>
                      {!nativeWorkspace && <p className="ep-muted">浏览器预览无法读取本地目录，请在 Pegasus Desktop 中绑定。</p>}
                      {canManage && <button className="btn primary sm" type="button" disabled={Boolean(busy) || !nativeWorkspace} onClick={() => void chooseRepository()}>＋ 选择本地仓库</button>}
                    </>
                  )}
                </section>
                <section className="ep-panel"><div className="panel-head"><h2>成员</h2><span className="more">{members.length}</span></div>
                  {members.length ? (
                    <DataTable<ProjectMember>
                      columns={[
                        { key: "member", header: "成员", render: (member) => member.display_name || member.email },
                        { key: "role", header: "角色", render: (member) => <span className="chip">{member.role}</span> },
                        { key: "created_at", header: "加入时间", render: (member) => date(member.created_at) },
                      ]}
                      rows={members}
                      rowKey={(member) => member.id}
                    />
                  ) : <p className="ep-muted">暂无成员记录</p>}
                </section>
                <section className="ep-panel"><div className="panel-head"><h2>任务</h2><span className="more">{tasks.length}</span></div>
                  {tasks.length ? (
                    <DataTable<TaskItem>
                      columns={[
                        {
                          key: "title",
                          header: "任务",
                          render: (task) => (
                            <>
                              <strong>{task.title}</strong>
                              {task.description && <div className="ep-muted">{task.description}</div>}
                            </>
                          ),
                        },
                        { key: "status", header: "状态", render: (task) => <span className="chip">{statusLabel(task.status)}</span> },
                        { key: "priority", header: "优先级", render: (task) => task.priority || "—" },
                        { key: "due_at", header: "截止", render: (task) => date(task.due_at) },
                        {
                          key: "actions",
                          header: "操作",
                          render: (task) => {
                            const next = task.status === "done" ? null : task.status === "in_progress" ? "done" : "in_progress";
                            return next ? (
                              <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void updateTask(task, next)}>
                                {next === "done" ? "完成" : task.status === "blocked" ? "恢复" : "开始"}
                              </button>
                            ) : <span className="chip ok">已完成</span>;
                          },
                        },
                      ]}
                      rows={tasks}
                      rowKey={(task) => task.id}
                    />
                  ) : <p className="ep-muted">还没有任务</p>}
                  {canManage && <form className="ep-inline-form" onSubmit={addTask}><input value={taskTitle} onChange={(event) => setTaskTitle(event.target.value)} required placeholder="新任务标题"/><select name="priority" defaultValue="medium"><option value="medium">中优先级</option><option value="high">高</option><option value="low">低</option></select><button className="btn sm" type="submit" disabled={Boolean(busy)}>添加任务</button></form>}
                </section>
              </div>
            )}
          </section>
        </div>
      )}
    </section>
  );
}
