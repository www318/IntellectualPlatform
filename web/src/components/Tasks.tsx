import { useCallback, useEffect, useMemo, useState } from "react";

import { api } from "../api";
import { formatDateTime } from "../lib/format";
import { taskPriority, taskStatus } from "../lib/status";
import type { Project, TaskDetail, TaskItem, UserChoice } from "../types";
import {
  BoundaryNote,
  CapabilityBadge,
  Dialog,
  EmptyState,
  ErrorLine,
  Field,
  PageHeader,
  Section,
  Skeleton,
  StatusChip,
} from "./ui";

const STATUS_OPTIONS = ["open", "in_progress", "blocked", "done", "cancelled"];
const PRIORITY_OPTIONS = ["low", "medium", "high", "critical"];

const EMPTY_FORM = {
  project_id: "",
  title: "",
  description: "",
  priority: "medium",
  assigned_user_id: "",
  due_at: "",
};

export function Tasks({ notify }: { notify: (message: string) => void }) {
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [users, setUsers] = useState<UserChoice[]>([]);
  const [filterProject, setFilterProject] = useState("");
  const [filterStatus, setFilterStatus] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<TaskDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void Promise.all([api.projects(), api.users()])
      .then(([nextProjects, nextUsers]) => {
        if (cancelled) return;
        setProjects(nextProjects);
        setUsers(nextUsers);
        setForm((current) => current.project_id ? current : { ...current, project_id: nextProjects[0]?.id ?? "" });
      })
      .catch((reason: unknown) => {
        if (!cancelled) setError(reason instanceof Error ? reason.message : "项目或成员加载失败");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const loadTasks = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const rows = await api.tasks({
        project_id: filterProject || undefined,
        status: filterStatus || undefined,
        limit: 500,
      });
      setTasks(rows);
      setSelectedId((current) => current && rows.some((row) => row.id === current) ? current : null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "任务加载失败");
    } finally {
      setLoading(false);
    }
  }, [filterProject, filterStatus]);

  useEffect(() => {
    void loadTasks();
  }, [loadTasks]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    void api.task(selectedId)
      .then((row) => {
        if (!cancelled) setDetail(row);
      })
      .catch((reason: unknown) => {
        if (!cancelled) notify(reason instanceof Error ? reason.message : "任务详情加载失败");
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId, notify]);

  const projectNames = useMemo(
    () => new Map(projects.map((project) => [project.id, project.name])),
    [projects],
  );
  const userNames = useMemo(
    () => new Map(users.map((user) => [user.id, user.display_name || user.email])),
    [users],
  );

  async function createTask() {
    if (!form.project_id) {
      notify("请先选择项目");
      return;
    }
    if (!form.title.trim()) {
      notify("请输入任务标题");
      return;
    }
    setBusy(true);
    try {
      const created = await api.createTask({
        project_id: form.project_id,
        title: form.title.trim(),
        description: form.description.trim(),
        priority: form.priority,
        assigned_user_id: form.assigned_user_id || null,
        due_at: form.due_at ? new Date(form.due_at).toISOString() : null,
      });
      notify("任务已创建");
      setCreateOpen(false);
      setForm({ ...EMPTY_FORM, project_id: form.project_id });
      await loadTasks();
      setSelectedId(created.id);
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "创建任务失败");
    } finally {
      setBusy(false);
    }
  }

  async function saveDetail(patch: { status?: string; priority?: string; assigned_user_id?: string | null }) {
    if (!detail) return;
    setBusy(true);
    try {
      await api.updateTask(detail.id, patch);
      notify("任务已更新");
      await loadTasks();
      setDetail(await api.task(detail.id));
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "更新任务失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="任务"
        subtitle="任务是业务目标，可被多次执行；它不等同于一次 Agent 运行。"
        badge={<CapabilityBadge state="partial" detail="依赖与 Agent 分派暂未提供编辑界面" />}
        actions={
          <button className="ipx-button is-primary" type="button" onClick={() => setCreateOpen(true)}>
            新建任务
          </button>
        }
      />

      <BoundaryNote title="当前可用范围">
        支持任务创建、项目与状态过滤、负责人指派、状态与优先级更新。任务依赖与 Agent 分派 API 已存在，但本轮不提供编辑界面；关联运行只读展示。
      </BoundaryNote>

      <div className="ipx-filter-bar">
        <Field label="项目">
          <select value={filterProject} onChange={(event) => setFilterProject(event.target.value)}>
            <option value="">全部项目</option>
            {projects.map((project) => (
              <option value={project.id} key={project.id}>{project.name}</option>
            ))}
          </select>
        </Field>
        <Field label="状态">
          <select value={filterStatus} onChange={(event) => setFilterStatus(event.target.value)}>
            <option value="">全部状态</option>
            {STATUS_OPTIONS.map((value) => (
              <option value={value} key={value}>{taskStatus(value).label}</option>
            ))}
          </select>
        </Field>
        <button className="ipx-button" type="button" onClick={() => void loadTasks()}>刷新</button>
      </div>

      {error ? <ErrorLine message={error} onRetry={() => void loadTasks()} /> : null}

      {loading ? (
        <Section title="任务列表"><Skeleton lines={8} /></Section>
      ) : tasks.length === 0 ? (
        <Section title="任务列表">
          <EmptyState
            title={filterProject || filterStatus ? "没有符合条件的任务" : "还没有任务"}
            description={filterProject || filterStatus ? "调整项目或状态过滤后再试。" : "创建任务，把业务目标分配给成员或 Agent。"}
            action={<button className="ipx-button" type="button" onClick={() => setCreateOpen(true)}>新建任务</button>}
          />
        </Section>
      ) : (
        <div className="ipx-split">
          <div className="ipx-table-wrap">
            <table className="ipx-table">
              <thead>
                <tr>
                  <th>任务</th>
                  <th>项目</th>
                  <th>状态</th>
                  <th>优先级</th>
                  <th>负责人</th>
                  <th>更新时间</th>
                </tr>
              </thead>
              <tbody>
                {tasks.map((task) => (
                  <tr
                    key={task.id}
                    className={task.id === selectedId ? "is-selected" : ""}
                    onClick={() => setSelectedId(task.id)}
                  >
                    <td>
                      <button className="ipx-text-button" type="button" onClick={() => setSelectedId(task.id)}>
                        {task.title}
                      </button>
                    </td>
                    <td>{projectNames.get(task.project_id) ?? "未知项目"}</td>
                    <td><StatusChip tone={taskStatus(task.status).tone}>{taskStatus(task.status).label}</StatusChip></td>
                    <td><StatusChip tone={taskPriority(task.priority).tone}>{taskPriority(task.priority).label}</StatusChip></td>
                    <td>{task.assigned_user_id ? userNames.get(task.assigned_user_id) ?? "未知成员" : "未指派"}</td>
                    <td className="nowrap">{formatDateTime(task.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <aside className="ipx-detail-panel">
            {!detail ? (
              <p className="ipx-muted">选择左侧任务查看详情。</p>
            ) : (
              <>
                <h2>{detail.title}</h2>
                <dl className="ipx-kv">
                  <dt>项目</dt>
                  <dd>{projectNames.get(detail.project_id) ?? detail.project_id}</dd>
                  <dt>创建人</dt>
                  <dd>{userNames.get(detail.created_by) ?? detail.created_by}</dd>
                  <dt>创建时间</dt>
                  <dd>{formatDateTime(detail.created_at)}</dd>
                  <dt>更新时间</dt>
                  <dd>{formatDateTime(detail.updated_at)}</dd>
                  <dt>截止时间</dt>
                  <dd>{detail.due_at ? formatDateTime(detail.due_at) : "未设置"}</dd>
                </dl>

                <div className="ipx-detail-section">
                  <h3>描述</h3>
                  <p className="ipx-muted">{detail.description || "未填写描述。"}</p>
                </div>

                <div className="ipx-detail-section">
                  <h3>状态与优先级</h3>
                  <div className="ipx-form-grid">
                    <Field label="状态">
                      <select
                        value={detail.status}
                        disabled={busy}
                        onChange={(event) => void saveDetail({ status: event.target.value })}
                      >
                        {STATUS_OPTIONS.map((value) => (
                          <option value={value} key={value}>{taskStatus(value).label}</option>
                        ))}
                      </select>
                    </Field>
                    <Field label="优先级">
                      <select
                        value={detail.priority}
                        disabled={busy}
                        onChange={(event) => void saveDetail({ priority: event.target.value })}
                      >
                        {PRIORITY_OPTIONS.map((value) => (
                          <option value={value} key={value}>{taskPriority(value).label}</option>
                        ))}
                      </select>
                    </Field>
                    <div className="full">
                      <Field label="负责人">
                        <select
                          value={detail.assigned_user_id ?? ""}
                          disabled={busy}
                          onChange={(event) => void saveDetail({ assigned_user_id: event.target.value || null })}
                        >
                          <option value="">未指派</option>
                          {users.map((user) => (
                            <option value={user.id} key={user.id}>{user.display_name || user.email}</option>
                          ))}
                        </select>
                      </Field>
                    </div>
                  </div>
                </div>

                <div className="ipx-detail-section">
                  <h3>关联</h3>
                  <dl className="ipx-kv">
                    <dt>依赖</dt>
                    <dd>{detail.dependencies.length} 条</dd>
                    <dt>Agent 分派</dt>
                    <dd>{detail.assignments.length} 个</dd>
                    <dt>关联运行</dt>
                    <dd>{detail.runs.length} 次</dd>
                  </dl>
                  {detail.runs.length > 0 ? (
                    <p className="ipx-small">运行 ID：{detail.runs.slice(0, 3).join("、")}</p>
                  ) : null}
                </div>
              </>
            )}
          </aside>
        </div>
      )}

      <Dialog
        open={createOpen}
        title="新建任务"
        description="任务需要归属一个项目；负责人可以留空，之后再指派。"
        onClose={() => setCreateOpen(false)}
        footer={
          <>
            <button className="ipx-button" type="button" onClick={() => setCreateOpen(false)}>取消</button>
            <button className="ipx-button is-primary" type="button" disabled={busy} onClick={() => void createTask()}>
              {busy ? "创建中…" : "创建任务"}
            </button>
          </>
        }
      >
        <div className="ipx-form-grid">
          <Field label="项目">
            <select value={form.project_id} onChange={(event) => setForm({ ...form, project_id: event.target.value })}>
              {projects.map((project) => (
                <option value={project.id} key={project.id}>{project.name}</option>
              ))}
            </select>
          </Field>
          <Field label="优先级">
            <select value={form.priority} onChange={(event) => setForm({ ...form, priority: event.target.value })}>
              {PRIORITY_OPTIONS.map((value) => (
                <option value={value} key={value}>{taskPriority(value).label}</option>
              ))}
            </select>
          </Field>
          <div className="full">
            <Field label="标题">
              <input value={form.title} onChange={(event) => setForm({ ...form, title: event.target.value })} />
            </Field>
          </div>
          <div className="full">
            <Field label="描述">
              <textarea rows={3} value={form.description} onChange={(event) => setForm({ ...form, description: event.target.value })} />
            </Field>
          </div>
          <Field label="负责人">
            <select value={form.assigned_user_id} onChange={(event) => setForm({ ...form, assigned_user_id: event.target.value })}>
              <option value="">未指派</option>
              {users.map((user) => (
                <option value={user.id} key={user.id}>{user.display_name || user.email}</option>
              ))}
            </select>
          </Field>
          <Field label="截止时间">
            <input type="datetime-local" value={form.due_at} onChange={(event) => setForm({ ...form, due_at: event.target.value })} />
          </Field>
        </div>
      </Dialog>
    </>
  );
}
