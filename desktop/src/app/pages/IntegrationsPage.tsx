import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import type {
  ContextConvention,
  Department,
  FeishuChatBinding,
  FeishuUserMapping,
  KnowledgeBase,
  OAuthConnection,
  User,
} from "../../types";
import { client } from "../api";
import { useAuth } from "../auth";
import { useConfirm } from "../confirm";
import { fmtTime, statusMeta, toast } from "../../ui";
import { AdminWorkspaceNav } from "../AdminWorkspaceNav";
import { Button, DataTable, EmptyState, ErrorState, Input, LoadingState, PageHead, Panel, Select, Tabs, Textarea } from "../ui";

type Tab = "oauth" | "feishu" | "mapping" | "conventions";

function StatusChip({ status }: { status: string }) {
  const { label, tone } = statusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
}

export function IntegrationsPage() {
  const { user } = useAuth();
  const confirm = useConfirm();
  const canManage = (user?.roles ?? []).includes("admin");
  const [tab, setTab] = useState<Tab>("oauth");
  const [oauth, setOauth] = useState<OAuthConnection[]>([]);
  const [bindings, setBindings] = useState<FeishuChatBinding[]>([]);
  const [mappings, setMappings] = useState<FeishuUserMapping[]>([]);
  const [conventions, setConventions] = useState<ContextConvention[]>([]);
  const [kbs, setKbs] = useState<KnowledgeBase[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const requestId = useRef(0);

  const load = useCallback(async () => {
    const request = ++requestId.current;
    setLoading(true);
    setError(null);
    try {
      const [oauthList, bindingList, mappingList, conventionList, kbList, userList, departmentList] = await Promise.all([
        client.request<OAuthConnection[]>("/oauth/connections"),
        client.request<FeishuChatBinding[]>("/feishu/chat-bindings"),
        client.request<FeishuUserMapping[]>("/feishu/user-mappings"),
        client.request<ContextConvention[]>("/context/conventions?include_archived=false"),
        client.request<KnowledgeBase[]>("/knowledge-bases"),
        client.request<User[]>("/users"),
        client.request<Department[]>("/departments"),
      ]);
      if (request !== requestId.current) return;
      setOauth(oauthList);
      setBindings(bindingList);
      setMappings(mappingList);
      setConventions(conventionList);
      setKbs(kbList);
      setUsers(userList);
      setDepartments(departmentList);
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

  async function createOAuth(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const text = (key: string) => String(form.get(key) ?? "").trim();
    const created = await guard("创建 OAuth 连接", async () => {
      await client.request<OAuthConnection>("/oauth/connections", {
        method: "POST",
        body: {
          provider: (text("provider") || "github") as "github" | "google" | "feishu",
          name: text("name"),
          client_id_env: text("client_id_env"),
          client_secret_env: text("client_secret_env"),
          scopes: text("scopes") || undefined,
        },
      });
      await load();
      toast("连接已创建", "ok");
    });
    if (created) formElement.reset();
  }

  async function authorize(connection: OAuthConnection) {
    try {
      const result = await client.request<{ authorize_url: string; state: string }>(
        `/oauth/connections/${encodeURIComponent(connection.id)}/authorize-url?redirect_uri=${encodeURIComponent(`${window.location.origin}/`)}`,
      );
      window.open(result.authorize_url, "_blank");
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    }
  }

  async function refreshConnection(connection: OAuthConnection) {
    await guard("刷新 OAuth 连接", async () => {
      await client.request<OAuthConnection>(`/oauth/connections/${encodeURIComponent(connection.id)}/refresh`, { method: "POST" });
      await load();
      toast("连接已刷新", "ok");
    });
  }

  async function deleteConnection(connection: OAuthConnection) {
    const ok = await confirm({
      title: "删除 OAuth 连接？",
      body: `将删除连接「${connection.name}」（${connection.provider}）。此操作无法撤销。`,
      confirmLabel: "删除连接",
      tone: "danger",
    });
    if (!ok) return;
    await guard("删除 OAuth 连接", async () => {
      await client.request<null>(`/oauth/connections/${encodeURIComponent(connection.id)}`, { method: "DELETE" });
      await load();
      toast("连接已删除", "ok");
    });
  }

  async function unbindChat(binding: FeishuChatBinding) {
    await guard("解绑飞书群", async () => {
      await client.request<null>(`/feishu/chat-bindings/${encodeURIComponent(binding.chat_id)}`, { method: "DELETE" });
      await load();
      toast("已解绑", "ok");
    });
  }

  async function bindChat(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const chatId = String(form.get("chat_id") ?? "").trim();
    const kbId = String(form.get("knowledge_base_id") ?? "").trim();
    if (!chatId || !kbId) return;
    const created = await guard("绑定飞书群", async () => {
      await client.request("/feishu/chat-bindings", {
        method: "POST",
        body: { chat_id: chatId, knowledge_base_id: kbId, enabled: true },
      });
      await load();
      toast("群已绑定", "ok");
    });
    if (created) formElement.reset();
  }

  async function unmapUser(mapping: FeishuUserMapping) {
    await guard("解除身份映射", async () => {
      await client.request<null>(`/feishu/user-mappings/${encodeURIComponent(mapping.open_id)}`, { method: "DELETE" });
      await load();
      toast("映射已解除", "ok");
    });
  }

  async function createMapping(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const openId = String(form.get("open_id") ?? "").trim();
    const userId = String(form.get("user_id") ?? "").trim();
    if (!openId || !userId) return;
    const created = await guard("保存身份映射", async () => {
      await client.request("/feishu/user-mappings", {
        method: "POST",
        body: {
          open_id: openId,
          user_id: userId,
          default_knowledge_base_id: String(form.get("default_knowledge_base_id") ?? "").trim() || null,
        },
      });
      await load();
      toast("身份映射已保存", "ok");
    });
    if (created) formElement.reset();
  }

  async function archiveConvention(convention: ContextConvention) {
    await guard("归档规范", async () => {
      await client.request(`/context/conventions/${encodeURIComponent(convention.id)}`, {
        method: "PATCH",
        body: { status: "archived" },
      });
      await load();
      toast("规范已归档", "ok");
    });
  }

  async function deleteConvention(convention: ContextConvention) {
    const ok = await confirm({
      title: "删除规范？",
      body: `将删除规范「${convention.title}」。此操作无法撤销。`,
      confirmLabel: "删除规范",
      tone: "danger",
    });
    if (!ok) return;
    await guard("删除规范", async () => {
      await client.request<{ id: string; deleted: boolean }>(`/context/conventions/${encodeURIComponent(convention.id)}`, {
        method: "DELETE",
      });
      await load();
      toast("规范已删除", "ok");
    });
  }

  async function createConvention(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const text = (key: string) => String(form.get(key) ?? "").trim();
    const title = text("title");
    const content = text("content");
    if (!title || !content) {
      toast("请填写标题与内容", "error");
      return;
    }
    const created = await guard("保存规范", async () => {
      await client.request<ContextConvention>("/context/conventions", {
        method: "POST",
        body: {
          kind: (text("kind") || "convention") as "convention" | "experience",
          scope: (text("scope") || "tenant") as "tenant" | "department" | "agent",
          title,
          content,
          priority: Number(text("priority") || 50),
          department_id: text("department_id") || null,
        },
      });
      setTab("conventions");
      await load();
      toast("规范已保存", "ok");
    });
    if (created) formElement.reset();
  }

  async function updateConvention(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const id = String(form.get("id") ?? "").trim();
    if (!id) return;
    await guard("更新规范", async () => {
      await client.request(`/context/conventions/${encodeURIComponent(id)}`, {
        method: "PATCH",
        body: {
          priority: Number(String(form.get("priority") ?? "").trim() || 50),
          status: String(form.get("status") ?? "").trim() || "active",
        },
      });
      await load();
      toast("规范已更新", "ok");
    });
  }

  if (!canManage) {
    return (
      <section className="view active" data-panel="integrations">
        <PageHead
          title="外部系统"
          description="管理 OAuth 连接、飞书消息入口、身份映射与上下文规范。"
        />
        <section className="panel"><div className="panel-body">
          <strong>仅管理员可访问</strong>
          <p className="ep-muted">当前账户没有管理员角色。该页面包含租户级配置或全租户数据，请让管理员在 Web 或桌面端操作。</p>
        </div></section>
      </section>
    );
  }

  const kbOptions = kbs.map((kb) => <option key={kb.id} value={kb.id}>{kb.name}</option>);
  const userOptions = users.map((item) => <option key={item.id} value={item.id}>{item.display_name || item.email}</option>);
  const deptOptions = departments.map((dept) => <option key={dept.id} value={dept.id}>{dept.name}</option>);

  let body: ReactNode = null;
  if (tab === "oauth") {
    body = (
      <>
        <Panel title="连接">
          {oauth.length ? (
            <DataTable<OAuthConnection>
              columns={[
                {
                  key: "name",
                  header: "名称",
                  render: (conn) => (
                    <>
                      <strong>{conn.name}</strong>
                      <div className="ep-muted">{conn.provider}</div>
                    </>
                  ),
                },
                { key: "status", header: "状态", render: (conn) => <StatusChip status={conn.status} /> },
                { key: "client_id_env", header: "Client ID 环境变量", render: (conn) => <code>{conn.client_id_env}</code> },
                { key: "scopes", header: "Scopes", render: (conn) => conn.scopes || "—" },
                { key: "updated_at", header: "更新", render: (conn) => fmtTime(conn.updated_at) },
                {
                  key: "actions",
                  header: "操作",
                  cellClassName: "ep-actions-cell",
                  render: (conn) => (
                    <>
                      <Button size="sm" type="button" disabled={Boolean(busy)} onClick={() => void authorize(conn)}>授权</Button>
                      <Button size="sm" type="button" disabled={Boolean(busy)} onClick={() => void refreshConnection(conn)}>刷新</Button>
                      <Button variant="danger" size="sm" type="button" disabled={Boolean(busy)} onClick={() => void deleteConnection(conn)}>删除</Button>
                    </>
                  ),
                },
              ]}
              rows={oauth}
              rowKey={(conn) => conn.id}
            />
          ) : <EmptyState title="还没有 OAuth 连接" description="在下方新建连接后，才能授权第三方服务" />}
        </Panel>
        <Panel title="新建连接">
          <form className="ep-form" onSubmit={createOAuth}>
            <Select label="提供方" name="provider"><option value="github">GitHub</option><option value="google">Google</option><option value="feishu">飞书</option></Select>
            <Input label="名称" name="name" required placeholder="GitHub 仓库连接" />
            <Input label="Client ID 环境变量" name="client_id_env" required placeholder="GITHUB_CLIENT_ID" spellCheck={false} />
            <Input label="Client Secret 环境变量" name="client_secret_env" required placeholder="GITHUB_CLIENT_SECRET" spellCheck={false} />
            <Input label="Scopes" name="scopes" placeholder="repo, read:user" />
            <div className="ep-form-actions"><Button variant="primary" type="submit" disabled={Boolean(busy)}>创建连接</Button></div>
          </form>
        </Panel>
      </>
    );
  } else if (tab === "feishu") {
    body = (
      <>
        <Panel title="群与知识库绑定">
          {bindings.length ? (
            <DataTable<FeishuChatBinding>
              columns={[
                { key: "chat_id", header: "群 ID", render: (binding) => <code>{binding.chat_id}</code> },
                { key: "knowledge_base_name", header: "知识库", render: (binding) => binding.knowledge_base_name },
                {
                  key: "enabled",
                  header: "状态",
                  render: (binding) =>
                    binding.enabled ? <span className="chip ok">启用</span> : <span className="chip">停用</span>,
                },
                { key: "created_at", header: "创建", render: (binding) => fmtTime(binding.created_at) },
                {
                  key: "actions",
                  header: "操作",
                  render: (binding) => (
                    <Button variant="danger" size="sm" type="button" disabled={Boolean(busy)} onClick={() => void unbindChat(binding)}>解绑</Button>
                  ),
                },
              ]}
              rows={bindings}
              rowKey={(binding) => binding.id}
            />
          ) : <EmptyState title="还没有绑定" description="把飞书群与知识库绑定后，群消息会进入对应知识库" />}
        </Panel>
        <Panel title="绑定群聊">
          <form className="ep-form" onSubmit={bindChat}>
            <Input label="群 ID" name="chat_id" required placeholder="oc_xxx" spellCheck={false} />
            <Select label="知识库" name="knowledge_base_id">{kbOptions}</Select>
            <div className="ep-form-actions"><Button variant="primary" type="submit" disabled={Boolean(busy)}>绑定</Button></div>
          </form>
        </Panel>
      </>
    );
  } else if (tab === "mapping") {
    body = (
      <>
        <Panel title="身份映射">
          {mappings.length ? (
            <DataTable<FeishuUserMapping>
              columns={[
                { key: "open_id", header: "飞书 Open ID", render: (mapping) => <code>{mapping.open_id}</code> },
                { key: "user", header: "IPX 用户", render: (mapping) => mapping.user_email || mapping.user_id },
                {
                  key: "default_knowledge_base_id",
                  header: "默认知识库",
                  render: (mapping) =>
                    mapping.default_knowledge_base_id
                      ? kbs.find((kb) => kb.id === mapping.default_knowledge_base_id)?.name ?? mapping.default_knowledge_base_id
                      : "—",
                },
                { key: "created_at", header: "创建", render: (mapping) => fmtTime(mapping.created_at) },
                {
                  key: "actions",
                  header: "操作",
                  render: (mapping) => (
                    <Button variant="danger" size="sm" type="button" disabled={Boolean(busy)} onClick={() => void unmapUser(mapping)}>解除</Button>
                  ),
                },
              ]}
              rows={mappings}
              rowKey={(mapping) => mapping.id}
            />
          ) : <EmptyState title="还没有身份映射" description="新增映射后，飞书账号会对应到 IPX 用户" />}
        </Panel>
        <Panel title="新增映射">
          <form className="ep-form" onSubmit={createMapping}>
            <Input label="Open ID" name="open_id" required placeholder="ou_xxx" spellCheck={false} />
            <Select label="IPX 用户" name="user_id">{userOptions}</Select>
            <Select label="默认知识库" name="default_knowledge_base_id"><option value="">不指定</option>{kbOptions}</Select>
            <div className="ep-form-actions"><Button variant="primary" type="submit" disabled={Boolean(busy)}>保存映射</Button></div>
          </form>
        </Panel>
      </>
    );
  } else {
    body = (
      <>
        <Panel title="规范与经验">
          {conventions.length ? (
            <DataTable<ContextConvention>
              columns={[
                {
                  key: "title",
                  header: "标题",
                  render: (item) => (
                    <>
                      <strong>{item.title}</strong>
                      <div className="ep-muted">{item.content.slice(0, 80)}</div>
                    </>
                  ),
                },
                { key: "kind", header: "类型", render: (item) => item.kind },
                { key: "scope", header: "范围", render: (item) => item.scope },
                { key: "priority", header: "优先级", render: (item) => item.priority },
                { key: "status", header: "状态", render: (item) => <StatusChip status={item.status} /> },
                {
                  key: "actions",
                  header: "操作",
                  cellClassName: "ep-actions-cell",
                  render: (item) => (
                    <>
                      {item.status !== "archived" && <Button size="sm" type="button" disabled={Boolean(busy)} onClick={() => void archiveConvention(item)}>归档</Button>}
                      <Button variant="danger" size="sm" type="button" disabled={Boolean(busy)} onClick={() => void deleteConvention(item)}>删除</Button>
                    </>
                  ),
                },
              ]}
              rows={conventions}
              rowKey={(item) => item.id}
            />
          ) : <EmptyState title="还没有规范" description="新增规范或经验后，Agent 会按范围与优先级引用" />}
        </Panel>
        <Panel title="新增规范">
          <form className="ep-form" onSubmit={createConvention}>
            <div className="ep-grid-2">
              <Select label="类型" name="kind"><option value="convention">规范</option><option value="experience">经验</option></Select>
              <Select label="范围" name="scope"><option value="tenant">租户</option><option value="department">部门</option><option value="agent">Agent</option></Select>
            </div>
            <Input label="标题" name="title" required />
            <Textarea label="内容" name="content" rows={4} spellCheck={false} placeholder="例如：涉及客户数据时必须引用授权来源" />
            <Input label="优先级" name="priority" type="number" min="0" max="100" defaultValue="50" />
            <Select label="部门（部门范围时填写）" name="department_id"><option value="">不指定</option>{deptOptions}</Select>
            <div className="ep-form-actions"><Button variant="primary" type="submit" disabled={Boolean(busy)}>保存规范</Button></div>
          </form>
        </Panel>
        <Panel title="调整规范">
          <form className="ep-form" onSubmit={updateConvention}>
            <Select label="规范" name="id" required>{conventions.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</Select>
            <div className="ep-grid-2">
              <Input label="优先级" name="priority" type="number" min="0" max="100" defaultValue="50" />
              <Select label="状态" name="status"><option value="active">启用</option><option value="archived">归档</option></Select>
            </div>
            <div className="ep-form-actions"><Button type="submit" disabled={Boolean(busy)}>更新规范</Button></div>
          </form>
        </Panel>
      </>
    );
  }

  return (
    <section className="view active" data-panel="integrations">
      <PageHead
        title="外部系统"
        description="管理 OAuth 连接、飞书消息入口、身份映射与上下文规范。"
        actions={<>
          <Button type="button" onClick={() => void load()}>刷新</Button>
        </>}
      />
      <AdminWorkspaceNav active="integrations" />
      <div className="ep-note">
        <strong>企业身份边界</strong>
        <p>SSO / SAML / OIDC、SCIM 与域名验证尚未提供；本页只管理本地 OAuth 连接、飞书入口、身份映射与上下文规范。</p>
      </div>
      {error && <ErrorState title="外部系统读取失败" message={error} retry={() => void load()} />}
      {busy && <div className="ep-busy" role="status" aria-live="polite">正在处理：{busy}…</div>}
      <Tabs
        items={[
          { id: "oauth", label: "OAuth 连接" },
          { id: "feishu", label: "飞书集成" },
          { id: "mapping", label: "身份映射" },
          { id: "conventions", label: "上下文规范" },
        ]}
        active={tab}
        onSelect={(id) => setTab(id as Tab)}
        ariaLabel="集成分区"
      />
      {loading ? <section className="panel"><div className="panel-body"><LoadingState label="正在读取外部系统配置" rows={3} /></div></section> : body}
    </section>
  );
}
