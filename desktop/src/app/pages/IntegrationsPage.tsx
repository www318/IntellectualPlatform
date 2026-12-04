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
import { DataTable } from "../ui";

type Tab = "oauth" | "feishu" | "mapping" | "conventions";

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="panel ep-panel">
      <div className="panel-head"><h2>{title}</h2></div>
      {children}
    </section>
  );
}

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
        <header className="page-head">
          <div><h1>外部系统</h1><p>管理 OAuth 连接、飞书消息入口、身份映射与上下文规范。</p></div>
        </header>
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
                      <button className="btn small" type="button" disabled={Boolean(busy)} onClick={() => void authorize(conn)}>授权</button>
                      <button className="btn small" type="button" disabled={Boolean(busy)} onClick={() => void refreshConnection(conn)}>刷新</button>
                      <button className="btn small danger" type="button" disabled={Boolean(busy)} onClick={() => void deleteConnection(conn)}>删除</button>
                    </>
                  ),
                },
              ]}
              rows={oauth}
              rowKey={(conn) => conn.id}
            />
          ) : <p className="ep-muted">还没有 OAuth 连接</p>}
        </Panel>
        <Panel title="新建连接">
          <form className="ep-form" onSubmit={createOAuth}>
            <label className="ep-field"><span>提供方</span><select name="provider"><option value="github">GitHub</option><option value="google">Google</option><option value="feishu">飞书</option></select></label>
            <label className="ep-field"><span>名称</span><input name="name" required placeholder="GitHub 仓库连接" /></label>
            <label className="ep-field"><span>Client ID 环境变量</span><input name="client_id_env" required placeholder="GITHUB_CLIENT_ID" spellCheck={false} /></label>
            <label className="ep-field"><span>Client Secret 环境变量</span><input name="client_secret_env" required placeholder="GITHUB_CLIENT_SECRET" spellCheck={false} /></label>
            <label className="ep-field"><span>Scopes</span><input name="scopes" placeholder="repo, read:user" /></label>
            <div className="ep-form-actions"><button className="btn primary" type="submit" disabled={Boolean(busy)}>创建连接</button></div>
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
                    <button className="btn small danger" type="button" disabled={Boolean(busy)} onClick={() => void unbindChat(binding)}>解绑</button>
                  ),
                },
              ]}
              rows={bindings}
              rowKey={(binding) => binding.id}
            />
          ) : <p className="ep-muted">还没有绑定</p>}
        </Panel>
        <Panel title="绑定群聊">
          <form className="ep-form" onSubmit={bindChat}>
            <label className="ep-field"><span>群 ID</span><input name="chat_id" required placeholder="oc_xxx" spellCheck={false} /></label>
            <label className="ep-field"><span>知识库</span><select name="knowledge_base_id">{kbOptions}</select></label>
            <div className="ep-form-actions"><button className="btn primary" type="submit" disabled={Boolean(busy)}>绑定</button></div>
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
                    <button className="btn small danger" type="button" disabled={Boolean(busy)} onClick={() => void unmapUser(mapping)}>解除</button>
                  ),
                },
              ]}
              rows={mappings}
              rowKey={(mapping) => mapping.id}
            />
          ) : <p className="ep-muted">还没有身份映射</p>}
        </Panel>
        <Panel title="新增映射">
          <form className="ep-form" onSubmit={createMapping}>
            <label className="ep-field"><span>Open ID</span><input name="open_id" required placeholder="ou_xxx" spellCheck={false} /></label>
            <label className="ep-field"><span>IPX 用户</span><select name="user_id">{userOptions}</select></label>
            <label className="ep-field"><span>默认知识库</span><select name="default_knowledge_base_id"><option value="">不指定</option>{kbOptions}</select></label>
            <div className="ep-form-actions"><button className="btn primary" type="submit" disabled={Boolean(busy)}>保存映射</button></div>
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
                      {item.status !== "archived" && <button className="btn small" type="button" disabled={Boolean(busy)} onClick={() => void archiveConvention(item)}>归档</button>}
                      <button className="btn small danger" type="button" disabled={Boolean(busy)} onClick={() => void deleteConvention(item)}>删除</button>
                    </>
                  ),
                },
              ]}
              rows={conventions}
              rowKey={(item) => item.id}
            />
          ) : <p className="ep-muted">还没有规范</p>}
        </Panel>
        <Panel title="新增规范">
          <form className="ep-form" onSubmit={createConvention}>
            <div className="ep-grid-2">
              <label className="ep-field"><span>类型</span><select name="kind"><option value="convention">规范</option><option value="experience">经验</option></select></label>
              <label className="ep-field"><span>范围</span><select name="scope"><option value="tenant">租户</option><option value="department">部门</option><option value="agent">Agent</option></select></label>
            </div>
            <label className="ep-field"><span>标题</span><input name="title" required /></label>
            <label className="ep-field"><span>内容</span><textarea name="content" rows={4} spellCheck={false} placeholder="例如：涉及客户数据时必须引用授权来源" /></label>
            <label className="ep-field"><span>优先级</span><input name="priority" type="number" min="0" max="100" defaultValue="50" /></label>
            <label className="ep-field"><span>部门（部门范围时填写）</span><select name="department_id"><option value="">不指定</option>{deptOptions}</select></label>
            <div className="ep-form-actions"><button className="btn primary" type="submit" disabled={Boolean(busy)}>保存规范</button></div>
          </form>
        </Panel>
        <Panel title="调整规范">
          <form className="ep-form" onSubmit={updateConvention}>
            <label className="ep-field"><span>规范</span><select name="id" required>{conventions.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
            <div className="ep-grid-2">
              <label className="ep-field"><span>优先级</span><input name="priority" type="number" min="0" max="100" defaultValue="50" /></label>
              <label className="ep-field"><span>状态</span><select name="status"><option value="active">启用</option><option value="archived">归档</option></select></label>
            </div>
            <div className="ep-form-actions"><button className="btn" type="submit" disabled={Boolean(busy)}>更新规范</button></div>
          </form>
        </Panel>
      </>
    );
  }

  return (
    <section className="view active" data-panel="integrations">
      <header className="page-head">
        <div><h1>外部系统</h1><p>管理 OAuth 连接、飞书消息入口、身份映射与上下文规范。</p></div>
        <div className="actions"><button className="btn" type="button" onClick={() => void load()}>刷新</button></div>
      </header>
      {error && <div className="ep-error">{error}</div>}
      {busy && <div className="ep-busy">正在处理：{busy}…</div>}
      <div className="tabs ep-tabs">
        {([
          ["oauth", "OAuth 连接"],
          ["feishu", "飞书集成"],
          ["mapping", "身份映射"],
          ["conventions", "上下文规范"],
        ] as [Tab, string][]).map(([id, label]) => (
          <button key={id} className={`tab${tab === id ? " active" : ""}`} type="button" onClick={() => setTab(id)}>{label}</button>
        ))}
      </div>
      {loading ? <section className="panel"><div className="panel-body ep-loading">加载中…</div></section> : body}
    </section>
  );
}
