import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../api";
import { formatDateTime, shortId } from "../lib/format";
import type {
  AgentSummary,
  ContextBundle,
  ContextConvention,
  Department,
  FeishuChatBinding,
  FeishuUserMapping,
  KnowledgeBase,
  UserChoice,
} from "../types";
import {
  AsideCard,
  ContentPanel,
  FilterTabs,
  InsightBanner,
  PageHeader,
  StatePill,
} from "./content";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";
import "../pages/integrations.css";

interface Props {
  knowledgeBases: KnowledgeBase[];
  notify: Notify;
}

const KIND_LABELS: Record<string, string> = { convention: "规范", experience: "经验" };
const SCOPE_LABELS: Record<string, string> = { tenant: "组织", department: "部门", agent: "Agent" };
const SECTION_LABELS: Record<string, string> = {
  conventions: "企业规范",
  experience: "历史经验",
  preferences: "用户偏好",
  facts: "项目事实",
  skills: "技能",
};

const EMPTY_CONVENTION = {
  kind: "convention" as "convention" | "experience",
  scope: "tenant" as "tenant" | "department" | "agent",
  title: "",
  content: "",
  priority: "50",
  department_id: "",
  agent_id: "",
};

export function Integrations({ knowledgeBases, notify }: Props) {
  const [tab, setTab] = useState<"feishu" | "conventions">("feishu");
  const [busy, setBusy] = useState(false);

  const [bindings, setBindings] = useState<FeishuChatBinding[]>([]);
  const [mappings, setMappings] = useState<FeishuUserMapping[]>([]);
  const [users, setUsers] = useState<UserChoice[]>([]);
  const [chatForm, setChatForm] = useState({ chat_id: "", knowledge_base_id: "", enabled: true });
  const [mappingForm, setMappingForm] = useState({ open_id: "", user_id: "", knowledge_base_id: "" });

  const [conventions, setConventions] = useState<ContextConvention[]>([]);
  const [includeArchived, setIncludeArchived] = useState(false);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [conventionForm, setConventionForm] = useState(EMPTY_CONVENTION);
  const [bundleQuestion, setBundleQuestion] = useState("");
  const [bundleAgentId, setBundleAgentId] = useState("");
  const [bundle, setBundle] = useState<ContextBundle | null>(null);

  const loadFeishu = useCallback(async () => {
    try {
      const [loadedBindings, loadedMappings, loadedUsers] = await Promise.all([
        api.feishuChatBindings(),
        api.feishuUserMappings(),
        api.users(),
      ]);
      setBindings(loadedBindings);
      setMappings(loadedMappings);
      setUsers(loadedUsers);
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载飞书配置失败");
    }
  }, [notify]);

  const loadConventions = useCallback(async () => {
    try {
      const loaded = await api.contextConventions(includeArchived);
      setConventions(loaded);
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载上下文规约失败");
    }
  }, [includeArchived, notify]);

  useEffect(() => {
    if (tab === "feishu") void loadFeishu();
  }, [tab, loadFeishu]);

  useEffect(() => {
    if (tab === "conventions") void loadConventions();
  }, [tab, loadConventions]);

  useEffect(() => {
    void Promise.all([api.departments(), api.agents()])
      .then(([loadedDepartments, loadedAgents]) => {
        setDepartments(loadedDepartments);
        setAgents(loadedAgents);
      })
      .catch(() => {
        setDepartments([]);
        setAgents([]);
      });
  }, []);

  useEffect(() => {
    if (!chatForm.knowledge_base_id && knowledgeBases.length > 0) {
      setChatForm((current) => ({ ...current, knowledge_base_id: knowledgeBases[0].id }));
    }
  }, [chatForm.knowledge_base_id, knowledgeBases]);

  async function bindChat(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    try {
      await api.bindFeishuChat({
        chat_id: chatForm.chat_id.trim(),
        knowledge_base_id: chatForm.knowledge_base_id,
        enabled: chatForm.enabled,
      });
      setChatForm((current) => ({ ...current, chat_id: "" }));
      notify("已保存群绑定");
      await loadFeishu();
    } catch (error) {
      notify(error instanceof Error ? error.message : "保存群绑定失败");
    } finally {
      setBusy(false);
    }
  }

  async function unbindChat(binding: FeishuChatBinding) {
    setBusy(true);
    try {
      await api.unbindFeishuChat(binding.chat_id);
      notify(`已解绑 ${binding.chat_id}`);
      await loadFeishu();
    } catch (error) {
      notify(error instanceof Error ? error.message : "解绑失败");
    } finally {
      setBusy(false);
    }
  }

  async function mapUser(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    try {
      await api.mapFeishuUser({
        open_id: mappingForm.open_id.trim(),
        user_id: mappingForm.user_id,
        default_knowledge_base_id: mappingForm.knowledge_base_id || null,
      });
      setMappingForm((current) => ({ ...current, open_id: "" }));
      notify("已保存身份映射");
      await loadFeishu();
    } catch (error) {
      notify(error instanceof Error ? error.message : "保存身份映射失败");
    } finally {
      setBusy(false);
    }
  }

  async function unmapUser(mapping: FeishuUserMapping) {
    setBusy(true);
    try {
      await api.unmapFeishuUser(mapping.open_id);
      notify(`已解绑 ${mapping.open_id}`);
      await loadFeishu();
    } catch (error) {
      notify(error instanceof Error ? error.message : "解绑失败");
    } finally {
      setBusy(false);
    }
  }

  async function createConvention(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    try {
      await api.createContextConvention({
        kind: conventionForm.kind,
        scope: conventionForm.scope,
        title: conventionForm.title.trim(),
        content: conventionForm.content.trim(),
        priority: Number(conventionForm.priority) || 50,
        department_id: conventionForm.scope === "department" ? conventionForm.department_id : null,
        agent_id: conventionForm.scope === "agent" ? conventionForm.agent_id : null,
      });
      setConventionForm({ ...EMPTY_CONVENTION, kind: conventionForm.kind, scope: conventionForm.scope });
      notify("已新增规约，后续任务会自动注入");
      await loadConventions();
    } catch (error) {
      notify(error instanceof Error ? error.message : "新增规约失败");
    } finally {
      setBusy(false);
    }
  }

  async function toggleConvention(convention: ContextConvention) {
    setBusy(true);
    try {
      await api.updateContextConvention(convention.id, {
        status: convention.status === "active" ? "archived" : "active",
      });
      await loadConventions();
    } catch (error) {
      notify(error instanceof Error ? error.message : "更新状态失败");
    } finally {
      setBusy(false);
    }
  }

  async function removeConvention(convention: ContextConvention) {
    setBusy(true);
    try {
      await api.deleteContextConvention(convention.id);
      notify(`已删除「${convention.title}」`);
      await loadConventions();
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除失败");
    } finally {
      setBusy(false);
    }
  }

  async function loadBundle(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    try {
      setBundle(await api.contextBundle(bundleQuestion.trim(), bundleAgentId || undefined));
    } catch (error) {
      notify(error instanceof Error ? error.message : "构建上下文快照失败");
    } finally {
      setBusy(false);
    }
  }

  function kbName(id: string | null): string {
    if (!id) return "未设置";
    return knowledgeBases.find((kb) => kb.id === id)?.name ?? shortId(id);
  }

  const conventionTargetValid =
    conventionForm.scope === "tenant"
    || (conventionForm.scope === "department" && conventionForm.department_id !== "")
    || (conventionForm.scope === "agent" && conventionForm.agent_id !== "");

  return (
    <section id="integrations" className="cx-integrations">
      <PageHeader
        title="集成配置"
        subtitle="管理消息入口、模型服务与企业业务系统。"
        actions={
          <button className="cx-secondary-button" type="button" onClick={() => void loadFeishu()}>
            <Icon name="clock" size={15} />
            刷新
          </button>
        }
      />

      <InsightBanner
        heading="智能推荐"
        body="根据当前任务和权限，为你推荐合适的集成。绑定与规范会直接影响所有人的检索与回答。"
        action="查看规则"
      />

      <div className="cx-layout cx-integrations-layout">
        <div className="cx-stack">
          <FilterTabs
            tabs={[
              { id: "feishu", label: "飞书集成" },
              { id: "conventions", label: "上下文规约" },
            ]}
            active={tab}
            onChange={(id) => setTab(id)}
          />

          {tab === "feishu" && (
            <>
              <ContentPanel
                title="群与知识库绑定"
                detail="飞书群里 @机器人 提问时，用绑定的知识库检索；未绑定的群会被拒绝。"
                actions={
                  <button className="cx-link" type="button" onClick={() => void loadFeishu()}>
                    刷新
                  </button>
                }
              >
                <div className="integ-grid">
                  <form className="workflow-form" onSubmit={bindChat}>
                    <label>
                      群 chat_id
                      <input
                        required
                        minLength={3}
                        maxLength={160}
                        placeholder="oc_xxxxxxxxxxxxxxxx"
                        value={chatForm.chat_id}
                        onChange={(event) => setChatForm({ ...chatForm, chat_id: event.target.value })}
                      />
                    </label>
                    <label>
                      知识库
                      <select
                        value={chatForm.knowledge_base_id}
                        onChange={(event) => setChatForm({ ...chatForm, knowledge_base_id: event.target.value })}
                      >
                        {knowledgeBases.length === 0 && <option value="">还没有知识库</option>}
                        {knowledgeBases.map((kb) => (
                          <option key={kb.id} value={kb.id}>{kb.name}</option>
                        ))}
                      </select>
                    </label>
                    <label className="integ-check">
                      <input
                        type="checkbox"
                        checked={chatForm.enabled}
                        onChange={(event) => setChatForm({ ...chatForm, enabled: event.target.checked })}
                      />
                      启用
                    </label>
                    <div className="workflow-actions">
                      <button
                        className="cx-primary-button"
                        type="submit"
                        disabled={busy || !chatForm.chat_id.trim() || !chatForm.knowledge_base_id}
                      >
                        保存绑定
                      </button>
                    </div>
                  </form>
                  <div>
                    <h4>已绑定群</h4>
                    <div className="integ-list">
                      {bindings.map((binding) => (
                        <div key={binding.id} className="integ-row">
                          <div className="doc-info">
                            <strong className="mono">{binding.chat_id}</strong>
                            <small>{kbName(binding.knowledge_base_id)} · {formatDateTime(binding.created_at)}</small>
                          </div>
                          <StatePill label={binding.enabled ? "启用" : "停用"} tone={binding.enabled ? "ok" : "neutral"} />
                          <button
                            className="cx-secondary-button"
                            type="button"
                            disabled={busy}
                            onClick={() => void unbindChat(binding)}
                          >
                            解绑
                          </button>
                        </div>
                      ))}
                      {bindings.length === 0 && <p className="muted">还没有绑定任何群。</p>}
                    </div>
                  </div>
                </div>
              </ContentPanel>

              <ContentPanel
                title="身份映射"
                detail="把飞书 open_id 映射到 IPX 账户，权限与审计都按映射后的用户计算。"
              >
                <div className="integ-grid">
                  <form className="workflow-form" onSubmit={mapUser}>
                    <label>
                      飞书 open_id
                      <input
                        required
                        minLength={3}
                        maxLength={160}
                        placeholder="ou_xxxxxxxxxxxxxxxx"
                        value={mappingForm.open_id}
                        onChange={(event) => setMappingForm({ ...mappingForm, open_id: event.target.value })}
                      />
                    </label>
                    <label>
                      IPX 用户
                      <select
                        required
                        value={mappingForm.user_id}
                        onChange={(event) => setMappingForm({ ...mappingForm, user_id: event.target.value })}
                      >
                        <option value="" disabled>选择用户</option>
                        {users.map((user) => (
                          <option key={user.id} value={user.id}>{user.display_name || user.email}</option>
                        ))}
                      </select>
                    </label>
                    <label>
                      默认知识库（可选）
                      <select
                        value={mappingForm.knowledge_base_id}
                        onChange={(event) => setMappingForm({ ...mappingForm, knowledge_base_id: event.target.value })}
                      >
                        <option value="">不设置</option>
                        {knowledgeBases.map((kb) => (
                          <option key={kb.id} value={kb.id}>{kb.name}</option>
                        ))}
                      </select>
                    </label>
                    <div className="workflow-actions">
                      <button
                        className="cx-primary-button"
                        type="submit"
                        disabled={busy || !mappingForm.open_id.trim() || !mappingForm.user_id}
                      >
                        保存映射
                      </button>
                    </div>
                  </form>
                  <div>
                    <h4>已映射身份</h4>
                    <div className="integ-list">
                      {mappings.map((mapping) => (
                        <div key={mapping.id} className="integ-row">
                          <div className="doc-info">
                            <strong>{mapping.display_name || mapping.email}</strong>
                            <small className="mono">{mapping.open_id} · {kbName(mapping.default_knowledge_base_id)}</small>
                          </div>
                          <StatePill label={mapping.enabled ? "启用" : "停用"} tone={mapping.enabled ? "ok" : "neutral"} />
                          <button
                            className="cx-secondary-button"
                            type="button"
                            disabled={busy}
                            onClick={() => void unmapUser(mapping)}
                          >
                            解绑
                          </button>
                        </div>
                      ))}
                      {mappings.length === 0 && <p className="muted">还没有身份映射。</p>}
                    </div>
                  </div>
                </div>
              </ContentPanel>
            </>
          )}

          {tab === "conventions" && (
            <>
              <ContentPanel
                title="规范与经验"
                detail="租户级规范对所有人可见；部门级需要属于该部门；Agent 级只在对应 Agent 运行时注入。"
                actions={
                  <div className="ds-actions">
                    <label className="integ-check">
                      <input
                        type="checkbox"
                        checked={includeArchived}
                        onChange={(event) => setIncludeArchived(event.target.checked)}
                      />
                      含已归档
                    </label>
                    <button className="cx-link" type="button" onClick={() => void loadConventions()}>
                      刷新
                    </button>
                  </div>
                }
              >
                <div className="integ-grid">
                  <form className="workflow-form" onSubmit={createConvention}>
                    <label>
                      类型
                      <select
                        value={conventionForm.kind}
                        onChange={(event) =>
                          setConventionForm({ ...conventionForm, kind: event.target.value as "convention" | "experience" })
                        }
                      >
                        <option value="convention">规范</option>
                        <option value="experience">经验</option>
                      </select>
                    </label>
                    <label>
                      作用域
                      <select
                        value={conventionForm.scope}
                        onChange={(event) =>
                          setConventionForm({
                            ...conventionForm,
                            scope: event.target.value as "tenant" | "department" | "agent",
                          })
                        }
                      >
                        <option value="tenant">组织</option>
                        <option value="department">部门</option>
                        <option value="agent">Agent</option>
                      </select>
                    </label>
                    {conventionForm.scope === "department" && (
                      <label>
                        部门
                        <select
                          required
                          value={conventionForm.department_id}
                          onChange={(event) => setConventionForm({ ...conventionForm, department_id: event.target.value })}
                        >
                          <option value="" disabled>选择部门</option>
                          {departments.map((department) => (
                            <option key={department.id} value={department.id}>{department.name}</option>
                          ))}
                        </select>
                      </label>
                    )}
                    {conventionForm.scope === "agent" && (
                      <label>
                        Agent
                        <select
                          required
                          value={conventionForm.agent_id}
                          onChange={(event) => setConventionForm({ ...conventionForm, agent_id: event.target.value })}
                        >
                          <option value="" disabled>选择 Agent</option>
                          {agents.map((agent) => (
                            <option key={agent.id} value={agent.id}>{agent.name}</option>
                          ))}
                        </select>
                      </label>
                    )}
                    <label>
                      标题
                      <input
                        required
                        minLength={2}
                        maxLength={200}
                        placeholder="例如：对外报表必须先内部复核"
                        value={conventionForm.title}
                        onChange={(event) => setConventionForm({ ...conventionForm, title: event.target.value })}
                      />
                    </label>
                    <label>
                      内容
                      <textarea
                        rows={4}
                        required
                        minLength={2}
                        maxLength={4000}
                        placeholder="写清楚约束与依据，越具体越容易被遵守"
                        value={conventionForm.content}
                        onChange={(event) => setConventionForm({ ...conventionForm, content: event.target.value })}
                      />
                    </label>
                    <label>
                      优先级（0-100，越大越靠前）
                      <input
                        type="number"
                        min={0}
                        max={100}
                        value={conventionForm.priority}
                        onChange={(event) => setConventionForm({ ...conventionForm, priority: event.target.value })}
                      />
                    </label>
                    <div className="workflow-actions">
                      <button
                        className="cx-primary-button"
                        type="submit"
                        disabled={
                          busy
                          || conventionForm.title.trim().length < 2
                          || conventionForm.content.trim().length < 2
                          || !conventionTargetValid
                        }
                      >
                        新增规约
                      </button>
                    </div>
                  </form>
                  <div>
                    <h4>当前规约（{conventions.length}）</h4>
                    <div className="integ-list">
                      {conventions.map((convention) => (
                        <article key={convention.id} className="integ-convention">
                          <header>
                            <strong>{convention.title}</strong>
                            <span className="chip muted">{KIND_LABELS[convention.kind] ?? convention.kind}</span>
                            <span className="chip muted">{SCOPE_LABELS[convention.scope] ?? convention.scope}</span>
                            <StatePill
                              label={convention.status === "active" ? "生效" : "已归档"}
                              tone={convention.status === "active" ? "ok" : "neutral"}
                            />
                          </header>
                          <p>{convention.content}</p>
                          <div className="integ-convention-foot">
                            <small>优先级 {convention.priority} · {formatDateTime(convention.updated_at ?? convention.created_at)}</small>
                            <div className="ds-actions">
                              <button
                                className="cx-secondary-button"
                                type="button"
                                disabled={busy}
                                onClick={() => void toggleConvention(convention)}
                              >
                                {convention.status === "active" ? "归档" : "恢复"}
                              </button>
                              <button
                                className="cx-secondary-button"
                                type="button"
                                disabled={busy}
                                onClick={() => void removeConvention(convention)}
                              >
                                删除
                              </button>
                            </div>
                          </div>
                        </article>
                      ))}
                      {conventions.length === 0 && <p className="muted">还没有规约。新增后会在下一次任务的上下文里出现。</p>}
                    </div>
                  </div>
                </div>
              </ContentPanel>

              <ContentPanel
                title="上下文快照"
                detail="按问题预演一次上下文组装，确认模型实际会看到哪些规范、偏好与事实。"
              >
                <form className="integ-bundle-form" onSubmit={loadBundle}>
                  <input
                    placeholder="输入一个问题，例如：总结本季度经营情况"
                    maxLength={2000}
                    value={bundleQuestion}
                    onChange={(event) => setBundleQuestion(event.target.value)}
                  />
                  <select value={bundleAgentId} onChange={(event) => setBundleAgentId(event.target.value)}>
                    <option value="">不指定 Agent</option>
                    {agents.map((agent) => (
                      <option key={agent.id} value={agent.id}>{agent.name}</option>
                    ))}
                  </select>
                  <button className="cx-primary-button" type="submit" disabled={busy}>
                    <Icon name="spark" size={15} /> 构建快照
                  </button>
                </form>
                {bundle && (
                  <div className="integ-bundle">
                    <p className="muted">
                      生成于 {formatDateTime(bundle.generated_at)} ·{" "}
                      {bundle.empty ? "没有任何上下文" : `${bundle.items.length} 条来源`}
                    </p>
                    <div className="integ-sections">
                      {Object.entries(bundle.sections).map(([name, section]) => (
                        <div key={name} className="integ-section">
                          <span>{SECTION_LABELS[name] ?? name}</span>
                          <strong>{section.count}</strong>
                          <small>
                            {section.chars} 字符{section.dropped > 0 ? ` · 省略 ${section.dropped} 条` : ""}
                          </small>
                        </div>
                      ))}
                    </div>
                    {bundle.items.length > 0 && (
                      <ul className="integ-items">
                        {bundle.items.map((item, index) => (
                          <li key={`${item.section}-${index}`}>
                            <span className="chip muted">{SECTION_LABELS[item.section] ?? item.section}</span>
                            <div>
                              <strong>{item.label || item.source}</strong>
                              <p>{item.text}</p>
                            </div>
                          </li>
                        ))}
                      </ul>
                    )}
                    {bundle.prompt && (
                      <details className="integ-prompt">
                        <summary>查看注入提示词</summary>
                        <pre className="mono">{bundle.prompt}</pre>
                      </details>
                    )}
                  </div>
                )}
              </ContentPanel>
            </>
          )}
        </div>

        <AsideCard
          title="连接状态"
          detail="先查看能力与边界，再启动操作。"
          facts={[
            `已绑定群：${bindings.length} 个`,
            `已映射身份：${mappings.length} 个`,
            `生效规约：${conventions.filter((item) => item.status === "active").length} 条`,
            "凭证：服务端管理",
          ]}
        >
          <p className="cx-integrations-note">
            群绑定决定飞书提问时能检索哪些知识库；身份映射决定权限与审计归属；规约会常驻注入到任务上下文。
          </p>
        </AsideCard>
      </div>
    </section>
  );
}
