import { useEffect, useMemo, useState } from "react";
import { ApiError } from "@ipx/ui-contract";

import type { Project, ProjectRepository, ProjectWorkspace, TeamSummary } from "../../types";
import { runtimeStatus } from "../../local-mcp";
import { inspectRepository, nativeWorkspace, workspaceApi, type GitBranch } from "../../workspace";
import { client } from "../api";
import { Button, Dialog } from "../ui";

interface KnowledgeBase { id: string; name: string }
interface PlannedTask {
  task_key: string;
  title: string;
  instruction: string;
  agent_id: string;
  depends_on: string[];
}
interface BoundWorktree {
  id: string;
  project_id: string;
  repository_id: string;
  workspace_id: string;
  task_id: string;
  device_id: string;
  branch: string;
  base_commit: string;
  status: string;
}

export function CreateTeamRunDialog({
  open,
  onClose,
  onRun,
  onError,
  onRefresh,
}: {
  open: boolean;
  onClose: () => void;
  onRun: (runId: string) => void;
  onError: (message: string) => void;
  onRefresh: () => void;
}) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [teams, setTeams] = useState<TeamSummary[]>([]);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const [projectId, setProjectId] = useState("");
  const [teamId, setTeamId] = useState("");
  const [kbId, setKbId] = useState("");
  const [repository, setRepository] = useState<ProjectRepository | null>(null);
  const [workspaces, setWorkspaces] = useState<ProjectWorkspace[]>([]);
  const [workspaceId, setWorkspaceId] = useState("");
  const [branches, setBranches] = useState<GitBranch[]>([]);
  const [deviceId, setDeviceId] = useState("");
  const [branch, setBranch] = useState("");
  const [objective, setObjective] = useState("");
  const [scopePaths, setScopePaths] = useState("");
  const [allowRead, setAllowRead] = useState(true);
  const [allowWrite, setAllowWrite] = useState(true);
  const [allowDelete, setAllowDelete] = useState(false);
  const [plan, setPlan] = useState<PlannedTask[]>([]);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const selectedTeam = teams.find((team) => team.id === teamId) ?? null;
  const selectedWorkspace = workspaces.find((item) => item.id === workspaceId) ?? null;
  const currentDeviceWorkspaces = useMemo(
    () => workspaces.filter((item) => item.device_id === deviceId),
    [workspaces, deviceId],
  );

  useEffect(() => {
    if (!open) return;
    let alive = true;
    setLoading(true);
    Promise.all([
      client.request<Project[]>("/projects?limit=100"),
      client.request<TeamSummary[]>("/teams"),
      client.request<KnowledgeBase[]>("/knowledge-bases"),
      runtimeStatus(),
    ]).then(([projectRows, teamRows, kbRows, runtime]) => {
      if (!alive) return;
      setProjects(projectRows);
      setTeams(teamRows);
      setKnowledgeBases(kbRows);
      setProjectId(projectRows[0]?.id ?? "");
      setTeamId(teamRows[0]?.id ?? "");
      setKbId(kbRows[0]?.id ?? "");
      setDeviceId(runtime.running ? runtime.device_id ?? "" : "");
      if (!nativeWorkspace) setError("发起受控开发运行需要在 Pegasus Desktop 中操作");
    }).catch((cause: unknown) => {
      if (alive) setError(cause instanceof Error ? cause.message : String(cause));
    }).finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [open]);

  useEffect(() => {
    if (!open || !projectId) return;
    let alive = true;
    setRepository(null);
    setWorkspaces([]);
    setWorkspaceId("");
    setBranch("");
      setBranches([]);
    Promise.all([
      client.request<ProjectRepository>(`/projects/${encodeURIComponent(projectId)}/repository`),
      client.request<ProjectWorkspace[]>(`/projects/${encodeURIComponent(projectId)}/workspaces`),
    ]).then(([repo, rows]) => {
      if (!alive) return;
      setRepository(repo);
      setWorkspaces(rows);
      const local = rows.find((item) => item.device_id === deviceId && item.status === "active")
        ?? rows.find((item) => item.device_id === deviceId && item.status === "dirty");
      setWorkspaceId(local?.id ?? "");
      setBranch(local?.branch ?? repo.default_branch ?? "");
    }).catch((cause: unknown) => {
      if (alive) setError(cause instanceof Error ? cause.message : String(cause));
    });
    return () => { alive = false; };
  }, [open, projectId, deviceId]);

  useEffect(() => {
    const selected = workspaces.find((item) => item.id === workspaceId);
    if (!open || !selected || selected.device_id !== deviceId) {
      setBranches([]);
      return;
    }
    let alive = true;
    workspaceApi.projectGitBranches(selected.git_root).then((rows) => {
      if (!alive) return;
      setBranches(rows);
      const selectedBranch = rows.find((item) => item.name === selected.branch)?.name
        ?? rows.find((item) => item.current)?.name
        ?? "";
      setBranch((current) => current && rows.some((item) => item.name === current) ? current : selectedBranch);
    }).catch((cause: unknown) => {
      if (alive) setError(cause instanceof Error ? cause.message : String(cause));
    });
    return () => { alive = false; };
  }, [open, workspaceId, workspaces, deviceId]);

  function invalidatePlan() {
    setPlan([]);
    setConfirmed(false);
  }

  async function previewPlan() {
    if (!teamId || objective.trim().length < 2) return;
    setBusy(true);
    setError(null);
    invalidatePlan();
    try {
      const result = await client.request<{ tasks: PlannedTask[] }>(`/teams/${encodeURIComponent(teamId)}/plan`, {
        method: "POST", body: { objective: objective.trim() },
      });
      setPlan(result.tasks);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally { setBusy(false); }
  }

  async function launch() {
    const patterns = scopePaths.split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
    if (!nativeWorkspace || !projectId || !repository || !selectedWorkspace || !deviceId || !branch.trim()
      || !teamId || !kbId || !plan.length || !confirmed || !patterns.length || (!allowRead && !allowWrite && !allowDelete)) {
      setError("请完成项目、当前注册设备工作区、分支、文件授权和计划确认");
      return;
    }
    setBusy(true);
    setError(null);
    const runId = crypto.randomUUID();
    const createdPaths: string[] = [];
    const bindings: BoundWorktree[] = [];
    let taskId: string | null = null;
    const root = selectedWorkspace.git_root;
    try {
      const runtime = await runtimeStatus();
      if (!runtime.running || runtime.device_id !== deviceId) throw new Error("本机设备已离线或身份已变化，请重新选择设备");
      if (selectedWorkspace.status !== "active" && selectedWorkspace.status !== "dirty") throw new Error("所选 Workspace 当前不可用");
      const inspected = await inspectRepository(root);
      if (inspected.repository_identity !== repository.repository_identity) throw new Error("本机 Repository Identity 与项目绑定不一致");
      const branchRows = await workspaceApi.projectGitBranches(root);
      if (!branchRows.some((item) => item.name === branch.trim())) throw new Error("所选 Git Branch 已不存在，请刷新后重试");

      const scope = {
        version: 1,
        allowed_paths: patterns,
        denied_paths: [],
        read_permissions: allowRead,
        write_permissions: allowWrite,
        delete_permissions: allowDelete,
      };
      const createdTask = await client.request<{ id: string }>("/tasks", {
        method: "POST",
        body: { project_id: projectId, title: objective.trim().slice(0, 200), description: objective.trim(), priority: "high", files_scope: scope },
      });
      taskId = createdTask.id;

      const suffix = runId.replaceAll("-", "").slice(0, 8);
      const parent = root.replace(/[\\/][^\\/]+$/, "");
      const repoName = root.split(/[\\/]/).filter(Boolean).at(-1) || "repository";
      let baseCommit = "";
      for (const item of plan) {
        const safeKey = item.task_key.replace(/[^A-Za-z0-9._-]/g, "-");
        const childBranch = `ipx/${suffix}/${safeKey}`;
        const localPath = `${parent}/${repoName}-ipx-${suffix}-${safeKey}`;
        const nativeRows = await workspaceApi.projectGitWorktreeCreate(root, localPath, childBranch, branch.trim());
        createdPaths.push(localPath);
        const created = nativeRows.find((row) => row.branch === childBranch);
        if (!created?.head || (baseCommit && created.head !== baseCommit)) {
          throw new Error(`Worktree ${item.task_key} 未能从已确认基线创建`);
        }
        baseCommit = created.head;
        const bound = await client.request<BoundWorktree>(`/projects/${encodeURIComponent(projectId)}/worktrees`, {
          method: "POST",
          body: {
            workspace_id: selectedWorkspace.id,
            task_id: taskId,
            device_id: deviceId,
            path: localPath,
            branch: childBranch,
            base_commit: baseCommit,
          },
        });
        bindings.push(bound);
      }

      // Final client preflight mirrors the server checks before any code run is submitted.
      if (bindings.length !== plan.length || new Set(bindings.map((item) => item.id)).size !== plan.length
        || bindings.some((item) => item.status !== "ready" || item.device_id !== deviceId
          || item.workspace_id !== selectedWorkspace.id || item.repository_id !== repository.id || item.task_id !== taskId)) {
        throw new Error("Worktree 预检失败，未提交 Team Run");
      }
      const confirmation = client.request(`/teams/${encodeURIComponent(teamId)}/runs`, {
        method: "POST",
        body: {
          run_id: runId,
          knowledge_base_id: kbId,
          objective: objective.trim(),
          planned_tasks: plan,
          project_id: projectId,
          repository_id: repository.id,
          workspace_id: selectedWorkspace.id,
          device_id: deviceId,
          task_id: taskId,
          worktree_ids: bindings.map((item) => item.id),
        },
      });
      // Attach to the event stream immediately; the request itself runs until all children settle.
      window.setTimeout(() => onRun(runId), 250);
      void confirmation.then(() => onRefresh()).catch((cause: unknown) => {
        const message = cause instanceof Error ? cause.message : String(cause);
        if (cause instanceof ApiError && cause.status >= 400 && cause.status < 500) {
          void (async () => {
            for (const binding of [...bindings].reverse()) {
              try { await client.request(`/projects/${encodeURIComponent(projectId)}/worktrees/${encodeURIComponent(binding.id)}`, { method: "DELETE" }); } catch { /* visible error takes precedence */ }
            }
            for (const path of [...createdPaths].reverse()) {
              try { await workspaceApi.projectGitWorktreeRemove(root, path); } catch { /* never force-remove user data */ }
            }
            onError(`${message}；服务端拒绝启动，已回滚未使用的 Worktree`);
            onRefresh();
          })();
          return;
        }
        onError(`${message}；无法确认请求是否到达服务端，保留 Worktree 以避免破坏可能正在运行的任务（Run ${runId}）`);
        onRefresh();
      });
      onClose();
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : String(cause);
      for (const binding of bindings.reverse()) {
        try { await client.request(`/projects/${encodeURIComponent(projectId)}/worktrees/${encodeURIComponent(binding.id)}`, { method: "DELETE" }); } catch { /* keep the original failure visible */ }
      }
      for (const path of createdPaths.reverse()) {
        try { await workspaceApi.projectGitWorktreeRemove(root, path); } catch { /* never force-remove user data */ }
      }
      setError(`${message}${taskId ? "；任务记录已保留，未启动 Team Run" : ""}`);
    } finally { setBusy(false); }
  }

  return (
    <Dialog open={open} onClose={onClose} title="创建受控开发运行" size="lg" dismissible={!busy}>
      {loading ? <p className="muted-box">正在读取项目、团队和本机设备…</p> : null}
      {error ? <div className="error-state" role="alert">{error}</div> : null}
      <div className="team-run-form">
        <label>项目<select value={projectId} onChange={(event) => { setProjectId(event.target.value); invalidatePlan(); }}>
          <option value="">选择项目</option>{projects.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
        <label>Agent Team<select value={teamId} onChange={(event) => { setTeamId(event.target.value); invalidatePlan(); }}>
          <option value="">选择团队</option>{teams.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
        <label>知识库<select value={kbId} onChange={(event) => setKbId(event.target.value)}>
          <option value="">选择知识库</option>{knowledgeBases.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
        <label>注册设备<select value={deviceId} onChange={(event) => { setDeviceId(event.target.value); setWorkspaceId(""); invalidatePlan(); }}>
          <option value="">本机未连接注册设备</option>{deviceId ? <option value={deviceId}>当前设备 · {deviceId.slice(0, 8)}</option> : null}
        </select></label>
        <label>Repository / Workspace<select value={workspaceId} onChange={(event) => { setWorkspaceId(event.target.value); setBranch(""); invalidatePlan(); }}>
          <option value="">选择当前设备的 Workspace</option>{currentDeviceWorkspaces.map((item) => <option key={item.id} value={item.id}>{item.local_path} · {item.status}</option>)}
        </select></label>
        <label>Git Branch<select value={branch} onChange={(event) => { setBranch(event.target.value); invalidatePlan(); }}>
          <option value="">选择本机分支</option>{branches.map((item) => <option key={item.name} value={item.name}>{item.name}{item.current ? " · 当前" : ""}</option>)}
        </select></label>
        <label className="team-run-wide">开发需求<textarea value={objective} onChange={(event) => { setObjective(event.target.value); invalidatePlan(); }} rows={4} placeholder="描述要实现的功能、验收条件和约束" /></label>
        <label className="team-run-wide">允许访问的相对路径（每行一项）<textarea value={scopePaths} onChange={(event) => { setScopePaths(event.target.value); invalidatePlan(); }} rows={3} placeholder={'src/**\ntests/**'} /></label>
        <div className="team-run-permissions">
          <label><input type="checkbox" checked={allowRead} onChange={(event) => setAllowRead(event.target.checked)} />读取</label>
          <label><input type="checkbox" checked={allowWrite} onChange={(event) => setAllowWrite(event.target.checked)} />写入</label>
          <label><input type="checkbox" checked={allowDelete} onChange={(event) => setAllowDelete(event.target.checked)} />删除</label>
          <span>Scoped Run 禁用 Shell；工具只能按 Files Scope 访问独立 Worktree。</span>
        </div>
        <Button onClick={() => void previewPlan()} loading={busy && !plan.length} disabled={!teamId || objective.trim().length < 2}>生成任务计划</Button>
      </div>
      {plan.length ? <section className="team-plan-preview">
        <h3>任务 DAG · {plan.length} 个 Worktree</h3>
        {plan.map((item) => <article key={item.task_key}>
          <div><strong>{item.task_key} · {item.title}</strong><span>{selectedTeam?.members.find((member) => member.agent_id === item.agent_id)?.name ?? "未知 Agent"}</span></div>
          <p>{item.instruction}</p>
          <small>依赖：{item.depends_on.length ? item.depends_on.join(", ") : "无"} · Scope：{scopePaths.split(/\r?\n/).map((x) => x.trim()).filter(Boolean).join(", ") || "尚未填写"}</small>
        </article>)}
        <label className="team-plan-confirm"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />我已检查任务拆分、Agent 指派、依赖、Files Scope 和 Worktree 计划，确认启动。</label>
      </section> : null}
      <div className="ui-dialog-footer">
        <Button onClick={onClose} disabled={busy}>取消</Button>
        <Button variant="primary" onClick={() => void launch()} loading={busy} disabled={!plan.length || !confirmed || !selectedWorkspace || !repository}>创建独立 Worktree 并启动</Button>
      </div>
    </Dialog>
  );
}
