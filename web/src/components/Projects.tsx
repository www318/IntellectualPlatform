import { useCallback, useEffect, useMemo, useState } from "react";

import { api } from "../api";
import type { Project, ProjectMember, TaskItem } from "../types";
import { shortId } from "../lib/format";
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
} from "./ui";

const PROJECT_STATUS: Record<string, string> = {
  active: "进行中",
  archived: "已归档",
  paused: "已暂停",
};

const MEMBER_ROLE: Record<string, string> = {
  owner: "负责人",
  member: "成员",
  viewer: "只读",
};

export function Projects({
  isAdmin,
  notify,
  onOpenTasks,
}: {
  isAdmin: boolean;
  notify: (message: string) => void;
  onOpenTasks?: () => void;
}) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [members, setMembers] = useState<ProjectMember[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ name: "", slug: "", description: "" });

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [nextProjects, nextTasks] = await Promise.all([
        api.projects(),
        api.tasks({ limit: 500 }),
      ]);
      setProjects(nextProjects);
      setTasks(nextTasks);
      setSelectedId((current) => current ?? nextProjects[0]?.id ?? null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "项目加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!selectedId) {
      setMembers([]);
      return;
    }
    let cancelled = false;
    void api.projectMembers(selectedId)
      .then((rows) => {
        if (!cancelled) setMembers(rows);
      })
      .catch(() => {
        if (!cancelled) setMembers([]);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId]);

  const selected = projects.find((project) => project.id === selectedId) ?? null;
  const taskCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const task of tasks) counts.set(task.project_id, (counts.get(task.project_id) ?? 0) + 1);
    return counts;
  }, [tasks]);

  async function createProject() {
    if (!form.name.trim()) {
      notify("请输入项目名称");
      return;
    }
    setBusy(true);
    try {
      const created = await api.createProject({
        name: form.name.trim(),
        slug: form.slug.trim() || undefined,
        description: form.description.trim(),
      });
      notify("项目已创建");
      setCreateOpen(false);
      setForm({ name: "", slug: "", description: "" });
      await load();
      setSelectedId(created.id);
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "创建失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="项目"
        subtitle="项目是任务、运行与交付物的归属单位；项目本身不复制租户身份。"
        badge={<CapabilityBadge state="partial" detail="成员管理与运行关联界面尚未提供" />}
        actions={
          isAdmin ? (
            <button className="ipx-button is-primary" type="button" onClick={() => setCreateOpen(true)}>
              新建项目
            </button>
          ) : undefined
        }
      />

      <BoundaryNote title="当前可用范围">
        支持项目列表、成员查看、任务计数与管理员创建项目。项目编辑、成员增删、运行与交付物关联尚未提供界面；任务请在「任务」中管理。
      </BoundaryNote>

      {error ? <ErrorLine message={error} onRetry={() => void load()} /> : null}

      {loading ? (
        <Section title="项目列表">
          <Skeleton lines={6} />
        </Section>
      ) : projects.length === 0 ? (
        <Section title="项目列表">
          <EmptyState
            title="还没有项目"
            description={isAdmin ? "创建第一个项目，再把任务、运行与交付物归到它下面。" : "当前租户还没有项目。请联系管理员创建。"}
            action={isAdmin ? <button className="ipx-button is-primary" type="button" onClick={() => setCreateOpen(true)}>新建项目</button> : undefined}
          />
        </Section>
      ) : (
        <div className="ipx-split">
          <div className="ipx-table-wrap">
            <table className="ipx-table">
              <thead>
                <tr>
                  <th>项目</th>
                  <th>标识</th>
                  <th>状态</th>
                  <th className="num">任务</th>
                  <th>更新时间</th>
                </tr>
              </thead>
              <tbody>
                {projects.map((project) => (
                  <tr
                    key={project.id}
                    className={project.id === selectedId ? "is-selected" : ""}
                    onClick={() => setSelectedId(project.id)}
                  >
                    <td>
                      <button className="ipx-text-button" type="button" onClick={() => setSelectedId(project.id)}>
                        {project.name}
                      </button>
                      <div className="ipx-small">{shortId(project.id)}</div>
                    </td>
                    <td><code>{project.slug}</code></td>
                    <td>{PROJECT_STATUS[project.status] ?? project.status}</td>
                    <td className="num">{taskCounts.get(project.id) ?? 0}</td>
                    <td className="nowrap">{new Date(project.updated_at).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <aside className="ipx-detail-panel">
            {selected ? (
              <>
                <h2>{selected.name}</h2>
                <dl className="ipx-kv">
                  <dt>标识</dt>
                  <dd><code>{selected.slug}</code></dd>
                  <dt>状态</dt>
                  <dd>{PROJECT_STATUS[selected.status] ?? selected.status}</dd>
                  <dt>创建时间</dt>
                  <dd>{new Date(selected.created_at).toLocaleString()}</dd>
                  <dt>更新时间</dt>
                  <dd>{new Date(selected.updated_at).toLocaleString()}</dd>
                  <dt>任务数</dt>
                  <dd>{taskCounts.get(selected.id) ?? 0}</dd>
                </dl>
                <div className="ipx-detail-section">
                  <h3>描述</h3>
                  <p className="ipx-muted">{selected.description || "未填写描述。"}</p>
                </div>
                <div className="ipx-detail-section">
                  <h3>成员</h3>
                  {members.length === 0 ? (
                    <p className="ipx-small">暂无项目成员记录。</p>
                  ) : (
                    <table className="ipx-table">
                      <thead>
                        <tr><th>成员</th><th>角色</th></tr>
                      </thead>
                      <tbody>
                        {members.map((member) => (
                          <tr key={member.id}>
                            <td>{member.display_name || member.email}</td>
                            <td>{MEMBER_ROLE[member.role] ?? member.role}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
                <div className="ipx-detail-section">
                  <h3>关联任务</h3>
                  {onOpenTasks ? (
                    <button className="ipx-text-button" type="button" onClick={onOpenTasks}>
                      在任务工作台查看全部任务
                    </button>
                  ) : null}
                </div>
              </>
            ) : (
              <p className="ipx-muted">选择左侧项目查看详情。</p>
            )}
          </aside>
        </div>
      )}

      <Dialog
        open={createOpen}
        title="新建项目"
        description="项目名称用于日常识别；标识用于 API 与链接，留空时自动生成。"
        onClose={() => setCreateOpen(false)}
        footer={
          <>
            <button className="ipx-button" type="button" onClick={() => setCreateOpen(false)}>取消</button>
            <button className="ipx-button is-primary" type="button" disabled={busy} onClick={() => void createProject()}>
              {busy ? "创建中…" : "创建项目"}
            </button>
          </>
        }
      >
        <div className="ipx-form-grid">
          <Field label="项目名称">
            <input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} placeholder="例如：合同审阅平台" />
          </Field>
          <Field label="标识" hint="小写字母、数字与连字符，2–80 字符">
            <input value={form.slug} onChange={(event) => setForm({ ...form, slug: event.target.value })} placeholder="contract-review" />
          </Field>
          <div className="full">
            <Field label="描述">
              <textarea rows={3} value={form.description} onChange={(event) => setForm({ ...form, description: event.target.value })} />
            </Field>
          </div>
        </div>
      </Dialog>
    </>
  );
}
