import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import type {
  AgentDelegation,
  Department,
  Organization,
  SkillCandidate,
  User,
} from "../../types";
import { client } from "../api";
import { useAuth } from "../auth";
import { fmtTime, statusMeta, toast } from "../../ui";
import { Button, DataTable, EmptyState, ErrorState, Input, LoadingState, PageHead, Panel, Tabs } from "../ui";
import { AdminWorkspaceNav } from "../AdminWorkspaceNav";

type Tab = "organization" | "delegation" | "learning" | "account";

function StatusChip({ status }: { status: string }) {
  const { label, tone } = statusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
}

export function SettingsPage() {
  const { user } = useAuth();
  const canManage = (user?.roles ?? []).includes("admin");
  const [tab, setTab] = useState<Tab>("organization");
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [delegations, setDelegations] = useState<AgentDelegation[]>([]);
  const [candidates, setCandidates] = useState<SkillCandidate[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const requestId = useRef(0);

  const load = useCallback(async () => {
    const request = ++requestId.current;
    setLoading(true);
    setError(null);
    try {
      const [organizationList, departmentList, userList, delegationList, candidateList] = await Promise.all([
        client.request<Organization[]>("/organizations"),
        client.request<Department[]>("/departments"),
        client.request<User[]>("/users"),
        client.request<AgentDelegation[]>("/agent/delegations?limit=50"),
        client.request<SkillCandidate[]>("/learning/candidates?limit=50"),
      ]);
      if (request !== requestId.current) return;
      setOrganizations(organizationList);
      setDepartments(departmentList);
      setUsers(userList);
      setDelegations(delegationList);
      setCandidates(candidateList);
    } catch (cause) {
      if (request === requestId.current) setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (request === requestId.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!canManage) return;
    void load();
    return () => { requestId.current += 1; };
  }, [canManage, load]);

  async function guard(label: string, action: () => Promise<void>): Promise<boolean> {
    if (busy) return false;
    setBusy(label);
    setError(null);
    try {
      await action();
      return true;
    } catch (cause) {
      const text = cause instanceof Error ? cause.message : String(cause);
      const message = `${label}：${text}`;
      setError(message);
      toast(message, "error");
      return false;
    } finally {
      setBusy(null);
    }
  }

  async function createOrganization(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const formElement = event.currentTarget;
    const name = String(new FormData(formElement).get("name") ?? "").trim();
    if (!name) return;
    const created = await guard("创建组织", async () => {
      await client.request<Organization>("/organizations", { method: "POST", body: { name } });
      await load();
      toast("组织已创建", "ok");
    });
    if (created) formElement.reset();
  }

  async function evaluateCandidate(candidate: SkillCandidate) {
    await guard("评估候选", async () => {
      await client.request<SkillCandidate>(`/learning/candidates/${encodeURIComponent(candidate.id)}/evaluate`, { method: "POST" });
      await load();
      toast("评估完成", "ok");
    });
  }

  async function approveCandidate(candidate: SkillCandidate) {
    await guard("批准候选", async () => {
      await client.request(`/learning/candidates/${encodeURIComponent(candidate.id)}/decision`, {
        method: "POST",
        body: { decision: "approved", reason: "桌面端批准", scope: "enterprise" },
      });
      await load();
      toast("候选已批准并发布", "ok");
    });
  }

  async function rejectCandidate(candidate: SkillCandidate) {
    await guard("驳回候选", async () => {
      await client.request(`/learning/candidates/${encodeURIComponent(candidate.id)}/decision`, {
        method: "POST",
        body: { decision: "rejected", reason: "桌面端驳回", scope: "enterprise" },
      });
      await load();
      toast("候选已驳回", "ok");
    });
  }

  async function createCandidate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const formElement = event.currentTarget;
    const runId = String(new FormData(formElement).get("run_id") ?? "").trim();
    if (!runId) return;
    const created = await guard("提取候选", async () => {
      await client.request("/learning/candidates", { method: "POST", body: { run_id: runId } });
      await load();
      toast("候选已提取", "ok");
    });
    if (created) formElement.reset();
  }

  if (!canManage) {
    return (
      <section className="view active" data-panel="settings">
        <PageHead
          title="系统设置"
          description="组织、成员、委派与经验学习的租户级配置。"
        />
        <section className="panel"><div className="panel-body">
          <strong>仅管理员可访问</strong>
          <p className="ep-muted">当前账户没有管理员角色。该页面包含租户级配置或全租户数据，请让管理员在 Web 或桌面端操作。</p>
        </div></section>
      </section>
    );
  }

  let body: ReactNode = null;
  if (tab === "organization") {
    body = (
      <>
        <div className="ep-grid-2">
          <Panel title="组织">
            {organizations.length ? (
              <DataTable<Organization>
                columns={[
                  { key: "name", header: "名称", render: (org) => <strong>{org.name}</strong> },
                  { key: "department_count", header: "部门数", render: (org) => org.department_count },
                  { key: "id", header: "ID", render: (org) => <code>{org.id}</code> },
                ]}
                rows={organizations}
                rowKey={(org) => org.id}
              />
            ) : (
              <div className="panel-body">
                <EmptyState title="还没有组织" description="创建组织后，成员与部门会归入该组织" />
              </div>
            )}
          </Panel>
          <Panel title="新建组织">
            <form className="ep-form" onSubmit={createOrganization}>
              <Input label="组织名称" name="name" required />
              <div className="ep-form-actions">
                <Button variant="primary" type="submit" disabled={Boolean(busy)}>创建组织</Button>
              </div>
            </form>
          </Panel>
        </div>
        <Panel title="部门" actions={<span className="ep-muted">GET /departments（扁平）</span>}>
          {departments.length ? (
            <DataTable<Department>
              columns={[
                { key: "name", header: "名称", render: (item) => <strong>{item.name}</strong> },
                {
                  key: "organization_id",
                  header: "组织",
                  render: (item) =>
                    organizations.find((org) => org.id === item.organization_id)?.name ?? item.organization_id,
                },
                { key: "id", header: "部门 ID", render: (item) => <code>{item.id}</code> },
                {
                  key: "parent",
                  header: "父级",
                  render: () => <span className="aw-missing">接口未返回</span>,
                },
              ]}
              rows={departments}
              rowKey={(item) => item.id}
            />
          ) : (
            <div className="panel-body">
              <EmptyState title="暂无可读部门" description="部门创建与层级维护在身份服务；当前桌面端只读取扁平部门列表。" />
            </div>
          )}
          <div className="panel-body aw-inline-note">
            部门树与部门成员端点存在于身份服务，但当前 edge 未代理 <code>/api/v1/organizations</code>；
            本页不展示层级，也不提供成员分配动作。
          </div>
        </Panel>
        <Panel title="成员">
          {users.length ? (
            <DataTable<User>
              columns={[
                { key: "display_name", header: "显示名", render: (item) => item.display_name || "—" },
                { key: "email", header: "邮箱", render: (item) => item.email },
                {
                  key: "roles",
                  header: "角色",
                  render: (item) => {
                    const roles = item.roles ?? [];
                    return roles.length ? roles.map((role, index) => (
                      <span key={`${role}-${index}`}>{index > 0 ? " " : ""}<span className="chip">{role}</span></span>
                    )) : <span className="aw-missing">接口未返回</span>;
                  },
                },
              ]}
              rows={users}
              rowKey={(item) => item.id}
            />
          ) : (
            <div className="panel-body">
              <EmptyState title="暂无成员" description="在 Web 端邀请成员后，这里会显示成员与角色" />
            </div>
          )}
        </Panel>
      </>
    );
  } else if (tab === "delegation") {
    body = (
      <>
        <div className="ep-note">
          <strong>沙箱边界</strong>
          <p>子运行固定使用 restricted 沙箱：风险上限 MEDIUM、排除需审批工具，并受预算与结果大小限制。</p>
        </div>
        <Panel title="最近委派">
          {delegations.length ? (
            <DataTable<AgentDelegation>
              columns={[
                { key: "question", header: "问题", render: (item) => item.question },
                { key: "status", header: "状态", render: (item) => <StatusChip status={item.status} /> },
                { key: "target_agent_id", header: "目标 Agent", render: (item) => <code>{item.target_agent_id.slice(0, 12)}</code> },
                { key: "duration_ms", header: "耗时", render: (item) => (item.duration_ms === null ? "—" : `${item.duration_ms}ms`) },
                { key: "created_at", header: "创建", render: (item) => fmtTime(item.created_at) },
              ]}
              rows={delegations}
              rowKey={(item) => item.id}
            />
          ) : (
            <div className="panel-body">
              <EmptyState title="暂无委派记录" description="主 Agent 委派子任务后，这里会显示委派目标与耗时" />
            </div>
          )}
        </Panel>
      </>
    );
  } else if (tab === "learning") {
    body = (
      <>
        <Panel title="候选技能">
          {candidates.length ? (
            <DataTable<SkillCandidate>
              columns={[
                {
                  key: "name",
                  header: "候选",
                  render: (candidate) => (
                    <>
                      <strong>{candidate.name}</strong>
                      <div className="ep-muted">{candidate.description}</div>
                    </>
                  ),
                },
                { key: "status", header: "状态", render: (candidate) => <StatusChip status={candidate.status} /> },
                { key: "score", header: "得分", render: (candidate) => candidate.score.toFixed(2) },
                {
                  key: "source",
                  header: "来源",
                  render: (candidate) => candidate.agent_name || (candidate.run_id ?? "").slice(0, 8) || "—",
                },
                {
                  key: "actions",
                  header: "操作",
                  cellClassName: "ep-actions-cell",
                  render: (candidate) => (
                    <>
                      {candidate.status === "pending" && <Button size="sm" disabled={Boolean(busy)} onClick={() => void evaluateCandidate(candidate)}>评估</Button>}
                      {candidate.status !== "published" && candidate.status !== "rejected" ? (
                        <>
                          <Button size="sm" disabled={Boolean(busy)} onClick={() => void approveCandidate(candidate)}>批准</Button>
                          <Button size="sm" variant="danger" disabled={Boolean(busy)} onClick={() => void rejectCandidate(candidate)}>驳回</Button>
                        </>
                      ) : "—"}
                    </>
                  ),
                },
              ]}
              rows={candidates}
              rowKey={(candidate) => candidate.id}
            />
          ) : (
            <div className="panel-body">
              <EmptyState title="暂无候选" description="从已完成的运行中提取候选技能后，可在此评估与审批" />
            </div>
          )}
        </Panel>
        <Panel title="从运行创建候选">
          <form className="ep-form" onSubmit={createCandidate}>
            <Input label="运行 ID" name="run_id" required placeholder="已完成运行的 ID" spellCheck={false} />
            <div className="ep-form-actions">
              <Button type="submit" disabled={Boolean(busy)}>提取候选</Button>
            </div>
          </form>
        </Panel>
      </>
    );
  } else {
    body = user ? (
      <Panel title="当前账户">
        <div className="ep-grid-2">
          <Input label="显示名" value={user.display_name} readOnly />
          <Input label="邮箱" value={user.email} readOnly />
          <Input label="租户" value={user.tenant_id} readOnly />
          <Input label="角色" value={(user.roles ?? []).join(", ") || "member"} readOnly />
        </div>
        <p className="ep-muted">显示名、简介与头像可点击左下角账户菜单修改。</p>
      </Panel>
    ) : (
      <div className="panel-body">
        <EmptyState title="未获取到当前账户信息" description="重新登录后再打开此页" />
      </div>
    );
  }

  return (
    <section className="view active" data-panel="settings">
      <PageHead
        title="系统设置"
        description="组织、成员、委派与经验学习的租户级配置。"
        actions={<>
          <Button onClick={() => void load()}>刷新</Button>
        </>}
      />
      <AdminWorkspaceNav active="organization" />
      {error && <ErrorState title="设置加载失败" message={error} retry={() => void load()} />}
      {busy && <div className="ep-busy" role="status" aria-live="polite">正在处理：{busy}…</div>}
      <Tabs
        items={[
          { id: "organization", label: "组织与成员" },
          { id: "delegation", label: "Agent 委派" },
          { id: "learning", label: "学习候选" },
          { id: "account", label: "当前账户" },
        ]}
        active={tab}
        onSelect={(id) => setTab(id as Tab)}
        ariaLabel="设置分区"
      />
      {loading ? (
        <section className="panel"><div className="panel-body"><LoadingState rows={3} label="正在加载设置" /></div></section>
      ) : body}
    </section>
  );
}
