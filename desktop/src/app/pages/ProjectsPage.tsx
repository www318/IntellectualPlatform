import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import type { Project, ProjectMember, TaskItem } from "../../types";
import { client } from "../api";
import { useAuth } from "../auth";
import { DataTable } from "../ui";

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
      const [project, projectMembers, projectTasks] = await Promise.all([
        client.request<Project>(`/projects/${encodeURIComponent(projectId)}`),
        client.request<ProjectMember[]>(`/projects/${encodeURIComponent(projectId)}/members`),
        client.request<TaskItem[]>(`/tasks?project_id=${encodeURIComponent(projectId)}&limit=100`),
      ]);
      if (request !== detailRequestId.current) return;
      setDetail(project);
      setMembers(projectMembers);
      setTasks(projectTasks);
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

  return (
    <section className="view active" data-panel="projects">
      <header className="page-head">
        <div><h1>项目</h1><p>以项目为边界组织目标、成员与任务，并关联后续运行与交付物。</p></div>
        <div className="actions">
          <button className="btn" type="button" onClick={() => setRefreshKey((value) => value + 1)}>刷新</button>
          {canManage && <button className="btn primary" type="button" onClick={() => setFormOpen((value) => !value)}>{formOpen ? "取消" : "＋ 新建项目"}</button>}
        </div>
      </header>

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
                              <button className="btn small" type="button" disabled={Boolean(busy)} onClick={() => void updateTask(task, next)}>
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
                  {canManage && <form className="ep-inline-form" onSubmit={addTask}><input value={taskTitle} onChange={(event) => setTaskTitle(event.target.value)} required placeholder="新任务标题"/><select name="priority" defaultValue="medium"><option value="medium">中优先级</option><option value="high">高</option><option value="low">低</option></select><button className="btn small" type="submit" disabled={Boolean(busy)}>添加任务</button></form>}
                </section>
              </div>
            )}
          </section>
        </div>
      )}
    </section>
  );
}
