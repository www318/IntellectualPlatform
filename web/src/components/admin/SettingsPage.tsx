import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../../api";
import { formatDateTime, shortId } from "../../lib/format";
import type {
  AgentDelegation,
  AgentSchedule,
  AgentSummary,
  AuditLog,
  KnowledgeBase,
  OAuthConnection,
  Organization,
  SkillCandidate,
} from "../../types";
import {
  ContentPanel,
  DataRow,
  EmptyHint,
  PageHeader,
  PrimaryButton,
  StatePill,
} from "../content";
import { Icon } from "../Icon";
import { SUBSYSTEMS, type SubsystemId } from "../../navigation";
import type { Notify } from "../Toast";

export type SettingsTab = "organization" | "oauth" | "audit" | "learning" | "autonomy" | "delegation";

export const SETTINGS_TABS: { id: SettingsTab; label: string; subsystem: SubsystemId }[] = [
  { id: "organization", label: "组织与部门", subsystem: "enterprise" },
  { id: "oauth", label: "OAuth 连接", subsystem: "connect" },
  { id: "audit", label: "操作审计", subsystem: "guard" },
  { id: "learning", label: "学习候选", subsystem: "skills" },
  { id: "autonomy", label: "定时任务", subsystem: "flow" },
  { id: "delegation", label: "Agent 委派", subsystem: "team" },
];

const ENV_NAME_PATTERN = /^[A-Z][A-Z0-9_]{2,80}$/;

const EMPTY_OAUTH_FORM = {
  provider: "github" as "github" | "google" | "feishu",
  name: "",
  client_id_env: "",
  client_secret_env: "",
  scopes: "",
};

const EMPTY_SCHEDULE_FORM = {
  name: "",
  agent_id: "",
  knowledge_base_id: "",
  question: "",
  interval_seconds: 3600,
  enabled: true,
  allowed_tools: "",
  max_risk_level: "MEDIUM" as "LOW" | "MEDIUM" | "HIGH" | "CRITICAL",
};

const EMPTY_DELEGATION_FORM = {
  parent_agent_id: "",
  target_agent_id: "",
  knowledge_base_id: "",
  question: "",
};

type DialogKind = "org" | "oauth" | "schedule" | "delegation" | null;

const CANDIDATE_STATUS_TONE: Record<string, "ok" | "warn" | "bad" | "neutral"> = {
  published: "ok",
  evaluated: "warn",
  pending: "warn",
  rejected: "bad",
};

export function SettingsPage({
  notify,
  active,
  onActiveChange,
}: {
  notify: Notify;
  active: SettingsTab;
  onActiveChange: (tab: SettingsTab) => void;
}) {
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [audit, setAudit] = useState<AuditLog[]>([]);
  const [showAllAudit, setShowAllAudit] = useState(false);
  const [oauthConnections, setOauthConnections] = useState<OAuthConnection[]>([]);
  const [oauthForm, setOauthForm] = useState(EMPTY_OAUTH_FORM);
  const [candidates, setCandidates] = useState<SkillCandidate[]>([]);
  const [learningRunId, setLearningRunId] = useState("");
  const [schedules, setSchedules] = useState<AgentSchedule[]>([]);
  const [scheduleForm, setScheduleForm] = useState(EMPTY_SCHEDULE_FORM);
  const [delegations, setDelegations] = useState<AgentDelegation[]>([]);
  const [delegationForm, setDelegationForm] = useState(EMPTY_DELEGATION_FORM);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const [dialog, setDialog] = useState<DialogKind>(null);

  const loadAll = useCallback(async () => {
    const [orgs, logs, connections, learning, scheduleList, delegationList, agentList, kbs] = await Promise.all([
      api.organizations(),
      api.auditLogs(30),
      api.oauthConnections(),
      api.learningCandidates(undefined, 50),
      api.agentSchedules(),
      api.agentDelegations(50),
      api.agents(),
      api.knowledgeBases(),
    ]);
    setOrganizations(orgs);
    setAudit(logs);
    setOauthConnections(connections);
    setCandidates(learning);
    setSchedules(scheduleList);
    setDelegations(delegationList);
    setAgents(agentList);
    setKnowledgeBases(kbs);
  }, []);

  useEffect(() => {
    void loadAll().catch((error: unknown) =>
      notify(error instanceof Error ? error.message : "加载系统设置失败"),
    );
  }, [loadAll, notify]);

  async function refresh(loader: () => Promise<void>) {
    try {
      await loader();
    } catch (error) {
      notify(error instanceof Error ? error.message : "刷新失败");
    }
  }

  async function createOrganization(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const name = String(new FormData(form).get("name") ?? "").trim();
    try {
      await api.createOrganization(name);
      form.reset();
      setDialog(null);
      await refresh(async () => setOrganizations(await api.organizations()));
      notify("组织已添加");
    } catch (error) {
      notify(error instanceof Error ? error.message : "添加失败");
    }
  }

  function updateOAuthForm(patch: Partial<typeof EMPTY_OAUTH_FORM>) {
    setOauthForm((current) => ({ ...current, ...patch }));
  }

  const oauthEnvPrefix = oauthForm.provider.toUpperCase();
  const oauthClientIdValid = ENV_NAME_PATTERN.test(oauthForm.client_id_env.trim());
  const oauthClientSecretValid = ENV_NAME_PATTERN.test(oauthForm.client_secret_env.trim());
  const oauthFormValid = oauthForm.name.trim().length > 0 && oauthClientIdValid && oauthClientSecretValid;

  async function createOAuthConnection(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!oauthClientIdValid || !oauthClientSecretValid) {
      notify("Client ID / Secret 环境变量名必须是大写字母开头，且只包含大写字母、数字和下划线");
      return;
    }
    try {
      const created = await api.createOAuthConnection({
        provider: oauthForm.provider,
        name: oauthForm.name.trim(),
        client_id_env: oauthForm.client_id_env.trim(),
        client_secret_env: oauthForm.client_secret_env.trim(),
        scopes: oauthForm.scopes.trim(),
      });
      setOauthForm(EMPTY_OAUTH_FORM);
      setDialog(null);
      await refresh(async () => setOauthConnections(await api.oauthConnections()));
      notify(`OAuth 连接已创建：${created.name}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建 OAuth 连接失败");
    }
  }

  async function authorizeOAuth(connection: OAuthConnection) {
    try {
      const redirectUri = `${window.location.origin}/api/oauth/callback`;
      const result = await api.oauthAuthorizeUrl(connection.id, redirectUri);
      const opened = window.open(result.authorize_url, "_blank", "noopener,noreferrer");
      notify(opened ? "已打开授权页面" : "授权链接已生成，请允许浏览器弹窗");
      await refresh(async () => setOauthConnections(await api.oauthConnections()));
    } catch (error) {
      notify(error instanceof Error ? error.message : "获取授权链接失败");
    }
  }

  async function refreshOAuth(connection: OAuthConnection) {
    try {
      await api.refreshOAuthConnection(connection.id);
      await refresh(async () => setOauthConnections(await api.oauthConnections()));
      notify("OAuth token 已刷新");
    } catch (error) {
      notify(error instanceof Error ? error.message : "刷新 OAuth token 失败");
    }
  }

  async function removeOAuth(connection: OAuthConnection) {
    if (!window.confirm(`删除 OAuth 连接「${connection.name}」？`)) return;
    try {
      await api.deleteOAuthConnection(connection.id);
      await refresh(async () => setOauthConnections(await api.oauthConnections()));
      notify("OAuth 连接已删除");
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除 OAuth 连接失败");
    }
  }

  async function createLearningCandidate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      const result = await api.createLearningCandidate(learningRunId.trim());
      setLearningRunId("");
      await refresh(async () => setCandidates(await api.learningCandidates(undefined, 50)));
      notify(result.created ? "学习候选已生成并评测" : "该运行已存在候选");
    } catch (error) {
      notify(error instanceof Error ? error.message : "生成候选失败");
    }
  }

  async function evaluateCandidate(candidate: SkillCandidate) {
    try {
      await api.evaluateLearningCandidate(candidate.id);
      await refresh(async () => setCandidates(await api.learningCandidates(undefined, 50)));
      notify("候选已重新评测");
    } catch (error) {
      notify(error instanceof Error ? error.message : "评测失败");
    }
  }

  async function decideCandidate(candidate: SkillCandidate, decision: "approved" | "rejected") {
    const reason = window.prompt(decision === "approved" ? "审核说明（可选）" : "拒绝原因", "");
    if (reason === null) return;
    try {
      await api.decideLearningCandidate(candidate.id, {
        decision,
        reason,
        scope: candidate.scope === "enterprise" ? "enterprise" : "agent",
      });
      await refresh(async () => setCandidates(await api.learningCandidates(undefined, 50)));
      notify(decision === "approved" ? "候选已发布为 learned 技能" : "候选已拒绝");
    } catch (error) {
      notify(error instanceof Error ? error.message : "审核失败");
    }
  }

  function updateScheduleForm(patch: Partial<typeof EMPTY_SCHEDULE_FORM>) {
    setScheduleForm((current) => ({ ...current, ...patch }));
  }

  async function createSchedule(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      await api.createAgentSchedule({
        name: scheduleForm.name.trim(),
        agent_id: scheduleForm.agent_id,
        knowledge_base_id: scheduleForm.knowledge_base_id,
        question: scheduleForm.question.trim(),
        interval_seconds: scheduleForm.interval_seconds,
        enabled: scheduleForm.enabled,
        allowed_tools: scheduleForm.allowed_tools.split(",").map((name) => name.trim()).filter(Boolean),
        max_risk_level: scheduleForm.max_risk_level,
      });
      setScheduleForm(EMPTY_SCHEDULE_FORM);
      setDialog(null);
      await refresh(async () => setSchedules(await api.agentSchedules()));
      notify("定时任务已创建");
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建定时任务失败");
    }
  }

  async function toggleSchedule(schedule: AgentSchedule) {
    try {
      await api.updateAgentSchedule(schedule.id, { enabled: !schedule.enabled });
      await refresh(async () => setSchedules(await api.agentSchedules()));
      notify(schedule.enabled ? "定时任务已暂停" : "定时任务已启用");
    } catch (error) {
      notify(error instanceof Error ? error.message : "更新定时任务失败");
    }
  }

  async function runScheduleNow(schedule: AgentSchedule) {
    try {
      const result = await api.runAgentScheduleNow(schedule.id);
      await refresh(async () => setSchedules(await api.agentSchedules()));
      notify(result.run_id ? `已提交运行：${shortId(result.run_id)}` : "已提交运行");
    } catch (error) {
      notify(error instanceof Error ? error.message : "运行失败");
    }
  }

  async function deleteSchedule(schedule: AgentSchedule) {
    if (!window.confirm(`删除定时任务「${schedule.name}」？`)) return;
    try {
      await api.deleteAgentSchedule(schedule.id);
      await refresh(async () => setSchedules(await api.agentSchedules()));
      notify("定时任务已删除");
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除失败");
    }
  }

  function updateDelegationForm(patch: Partial<typeof EMPTY_DELEGATION_FORM>) {
    setDelegationForm((current) => ({ ...current, ...patch }));
  }

  async function delegateToAgent(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (delegationForm.parent_agent_id === delegationForm.target_agent_id) {
      notify("父 Agent 与目标 Agent 不能相同");
      return;
    }
    try {
      const result = await api.delegateToAgent(delegationForm.parent_agent_id, {
        target_agent_id: delegationForm.target_agent_id,
        knowledge_base_id: delegationForm.knowledge_base_id,
        question: delegationForm.question.trim(),
      });
      await refresh(async () => setDelegations(await api.agentDelegations(50)));
      notify(
        result.status === "completed"
          ? `委派完成：${shortId(result.child_run_id)}`
          : `委派状态：${result.status}${result.error ? ` · ${result.error}` : ""}`,
      );
    } catch (error) {
      await refresh(async () => setDelegations(await api.agentDelegations(50)));
      notify(error instanceof Error ? error.message : "委派失败");
    }
  }

  const headerAction = (() => {
    if (active === "organization") {
      return <PrimaryButton onClick={() => setDialog("org")}><Icon name="plus" size={15} />添加组织</PrimaryButton>;
    }
    if (active === "oauth") {
      return <PrimaryButton onClick={() => setDialog("oauth")}><Icon name="plus" size={15} />添加连接</PrimaryButton>;
    }
    if (active === "autonomy") {
      return <PrimaryButton onClick={() => setDialog("schedule")}><Icon name="plus" size={15} />新建定时任务</PrimaryButton>;
    }
    if (active === "delegation") {
      return <PrimaryButton onClick={() => setDialog("delegation")}><Icon name="plus" size={15} />发起委派</PrimaryButton>;
    }
    return (
      <button className="cx-secondary-button" type="button" onClick={() => void refresh(loadAll)}>
        <Icon name="clock" size={15} />
        刷新
      </button>
    );
  })();

  return (
    <section className="cx-admin">
      <PageHeader
        title="系统设置"
        subtitle="管理租户、组织成员、角色和安全策略。"
        actions={headerAction}
      />

      <div className="ipx-settings-layout">
        <nav className="ipx-settings-nav" aria-label="设置分区">
          {SETTINGS_TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              className={`ipx-settings-tab${active === tab.id ? " active" : ""}`}
              aria-current={active === tab.id ? "page" : undefined}
              onClick={() => onActiveChange(tab.id)}
            >
              <span>{tab.label}</span>
              <small>{SUBSYSTEMS[tab.subsystem].name}</small>
            </button>
          ))}
        </nav>

        <div className="ipx-settings-content">

      {active === "organization" ? (
        <ContentPanel title="组织与部门" detail="组织管理、部门归属与审计集中在设置中。">
          <div className="cx-stack-sm">
            {organizations.map((organization) => (
              <DataRow
                key={organization.id}
                name={organization.name}
                detail={`${organization.department_count} 个部门`}
                state="正常"
                tone="ok"
              />
            ))}
            {organizations.length === 0 ? <EmptyHint>还没有组织，点击右上角添加。</EmptyHint> : null}
          </div>
        </ContentPanel>
      ) : null}

      {active === "oauth" ? (
        <ContentPanel
          title="OAuth 连接"
          detail="GitHub、Google、飞书的授权码流程；凭据只引用环境变量。"
          actions={<span className="cx-admin-count">回调 {`${window.location.origin}/api/oauth/callback`}</span>}
        >
          <div className="cx-stack-sm">
            {oauthConnections.map((connection) => (
              <DataRow
                key={connection.id}
                name={connection.name}
                detail={`${connection.provider} · ${connection.client_id_env} / ${connection.client_secret_env} · 过期 ${formatDateTime(connection.expires_at)}`}
                state={connection.status === "connected" || connection.status === "active" ? "已连接" : connection.status}
                tone={connection.status === "connected" || connection.status === "active" ? "ok" : connection.last_error ? "bad" : "neutral"}
                action="授权"
                onAction={() => void authorizeOAuth(connection)}
              >
                <button
                  className="cx-link"
                  type="button"
                  disabled={connection.status !== "connected" && connection.status !== "active"}
                  onClick={() => void refreshOAuth(connection)}
                >
                  刷新
                </button>
                <button className="cx-link" type="button" onClick={() => void removeOAuth(connection)}>
                  删除
                </button>
              </DataRow>
            ))}
            {oauthConnections.length === 0 ? <EmptyHint>还没有 OAuth 连接。</EmptyHint> : null}
          </div>
          <p className="workflow-hint">只保存环境变量名，不保存凭据明文；token 以 IPX_SECRET_KEY 派生的密文存储。</p>
        </ContentPanel>
      ) : null}

      {active === "audit" ? (
        <ContentPanel
          title="操作审计"
          detail="最近的账户与内容操作，修改会进入审计。"
          actions={
            audit.length > 4 ? (
              <button className="cx-link" type="button" onClick={() => setShowAllAudit((value) => !value)}>
                {showAllAudit ? "收起" : `查看全部 ${audit.length} 条`}
              </button>
            ) : null
          }
        >
          <div className="cx-stack-sm">
            {(showAllAudit ? audit : audit.slice(0, 4)).map((entry, index) => (
              <DataRow
                key={`${entry.resource_id}-${index}`}
                name={`${entry.action} · ${entry.resource_type}`}
                detail={`${shortId(entry.resource_id)} · ${formatDateTime(entry.created_at)}`}
              />
            ))}
            {audit.length === 0 ? <EmptyHint>暂无审计记录。</EmptyHint> : null}
          </div>
        </ContentPanel>
      ) : null}

      {active === "learning" ? (
        <ContentPanel title="学习候选" detail="从完成的 Agent 运行提炼候选技能，静态评测后由管理员发布。">
          <form className="inline-form" onSubmit={createLearningCandidate}>
            <input
              value={learningRunId}
              onChange={(event) => setLearningRunId(event.target.value)}
              placeholder="Agent run UUID，从一次已完成的运行生成候选"
              required
            />
            <button className="button subtle" type="submit">生成候选</button>
          </form>
          <div className="cx-stack-sm">
            {candidates.map((candidate) => (
              <div className="cx-admin-card" key={candidate.id}>
                <strong>{candidate.name}</strong>
                <small>
                  score {candidate.score.toFixed(2)} · {candidate.agent_name || "无 Agent"} · run {shortId(candidate.run_id)}
                </small>
                <small>{candidate.description}</small>
                <div className="cx-admin-actions">
                  <StatePill label={candidate.status} tone={CANDIDATE_STATUS_TONE[candidate.status] ?? "neutral"} />
                  <button className="cx-link" type="button" onClick={() => void evaluateCandidate(candidate)}>评测</button>
                  {candidate.status === "evaluated" ? (
                    <button className="cx-link" type="button" onClick={() => void decideCandidate(candidate, "approved")}>批准发布</button>
                  ) : null}
                  {candidate.status !== "published" ? (
                    <button className="cx-link" type="button" onClick={() => void decideCandidate(candidate, "rejected")}>拒绝</button>
                  ) : null}
                </div>
                <details>
                  <summary>候选内容</summary>
                  <pre className="approval-pre">{candidate.content}</pre>
                </details>
              </div>
            ))}
            {candidates.length === 0 ? <EmptyHint>还没有学习候选。</EmptyHint> : null}
          </div>
        </ContentPanel>
      ) : null}

      {active === "autonomy" ? (
        <ContentPanel title="定时任务" detail="定时执行 Agent 知识任务；高风险工具仍需要审批。">
          <div className="cx-stack-sm">
            {schedules.map((schedule) => (
              <DataRow
                key={schedule.id}
                name={schedule.name}
                detail={`${schedule.agent_name || "Agent"} · ${schedule.knowledge_base_name || "知识库"} · 每 ${schedule.interval_seconds}s · 下次 ${formatDateTime(schedule.next_run_at)}`}
                state={schedule.enabled ? "启用" : "暂停"}
                tone={schedule.enabled ? "ok" : "neutral"}
                action="运行一次"
                onAction={() => void runScheduleNow(schedule)}
              >
                <button className="cx-link" type="button" onClick={() => void toggleSchedule(schedule)}>
                  {schedule.enabled ? "暂停" : "启用"}
                </button>
                <button className="cx-link" type="button" onClick={() => void deleteSchedule(schedule)}>
                  删除
                </button>
              </DataRow>
            ))}
            {schedules.length === 0 ? <EmptyHint>还没有定时任务。</EmptyHint> : null}
          </div>
        </ContentPanel>
      ) : null}

      {active === "delegation" ? (
        <ContentPanel title="委派记录" detail="子运行固定 restricted 沙箱：风险上限 MEDIUM、排除需审批工具，并受预算与结果大小限制。">
          <div className="cx-stack-sm">
            {delegations.map((item) => (
              <DataRow
                key={item.id}
                name={`${item.parent_agent_name || "父 Agent"} → ${item.target_agent_name || "目标 Agent"}`}
                detail={`深度 ${item.child_delegation_depth ?? "-"} · ${item.child_sandbox_profile || "standard"} · ${item.duration_ms ?? 0}ms · ${formatDateTime(item.created_at)}`}
                state={item.status}
                tone={item.status === "completed" ? "ok" : item.status === "failed" || item.status === "blocked" ? "bad" : "warn"}
              />
            ))}
            {delegations.length === 0 ? <EmptyHint>还没有委派记录。</EmptyHint> : null}
          </div>
        </ContentPanel>
      ) : null}

        </div>
      </div>

      {dialog === "org" ? (
        <dialog className="cx-admin-dialog" open>
          <form onSubmit={createOrganization}>
            <div className="dialog-head">
              <div>
                <span className="eyebrow">组织</span>
                <h2>添加组织</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setDialog(null)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <label>
              组织名称
              <input name="name" required minLength={2} maxLength={160} placeholder="例如：IPX 华东" />
            </label>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setDialog(null)}>取消</button>
              <button className="button primary" type="submit">添加组织</button>
            </div>
          </form>
        </dialog>
      ) : null}

      {dialog === "oauth" ? (
        <dialog className="cx-admin-dialog" open>
          <form onSubmit={createOAuthConnection}>
            <div className="dialog-head">
              <div>
                <span className="eyebrow">OAuth</span>
                <h2>添加 OAuth 连接</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setDialog(null)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <label>
              Provider
              <select
                value={oauthForm.provider}
                onChange={(event) => updateOAuthForm({ provider: event.target.value as "github" | "google" | "feishu" })}
              >
                <option value="github">GitHub</option>
                <option value="google">Google</option>
                <option value="feishu">飞书</option>
              </select>
            </label>
            <label>
              名称
              <input
                value={oauthForm.name}
                onChange={(event) => updateOAuthForm({ name: event.target.value })}
                required
                maxLength={120}
                placeholder="例如：GitHub 只读"
              />
            </label>
            <div className="ds-grid">
              <label>
                Client ID 环境变量
                <input
                  value={oauthForm.client_id_env}
                  onChange={(event) => updateOAuthForm({ client_id_env: event.target.value.toUpperCase() })}
                  required
                  pattern="[A-Z][A-Z0-9_]{2,80}"
                  title="只填环境变量名，例如 GITHUB_CLIENT_ID"
                  aria-invalid={Boolean(oauthForm.client_id_env) && !oauthClientIdValid}
                  placeholder={`${oauthEnvPrefix}_CLIENT_ID`}
                />
                {oauthForm.client_id_env && !oauthClientIdValid ? (
                  <span className="field-error">只能填大写环境变量名，例如 {oauthEnvPrefix}_CLIENT_ID</span>
                ) : null}
              </label>
              <label>
                Client Secret 环境变量
                <input
                  value={oauthForm.client_secret_env}
                  onChange={(event) => updateOAuthForm({ client_secret_env: event.target.value.toUpperCase() })}
                  required
                  pattern="[A-Z][A-Z0-9_]{2,80}"
                  title="只填环境变量名，例如 GITHUB_CLIENT_SECRET"
                  aria-invalid={Boolean(oauthForm.client_secret_env) && !oauthClientSecretValid}
                  placeholder={`${oauthEnvPrefix}_CLIENT_SECRET`}
                />
                {oauthForm.client_secret_env && !oauthClientSecretValid ? (
                  <span className="field-error">只能填大写环境变量名，例如 {oauthEnvPrefix}_CLIENT_SECRET</span>
                ) : null}
              </label>
            </div>
            <p className="workflow-hint oauth-env-hint">这里填的是环境变量名，不是 Client ID / Secret 本身。实际凭据要配置在 API 容器的环境变量里。</p>
            <label>
              Scopes
              <input
                value={oauthForm.scopes}
                onChange={(event) => updateOAuthForm({ scopes: event.target.value })}
                placeholder="repo read:user（可留空）"
              />
            </label>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setDialog(null)}>取消</button>
              <button className="button primary" type="submit" disabled={!oauthFormValid}>创建连接</button>
            </div>
          </form>
        </dialog>
      ) : null}

      {dialog === "schedule" ? (
        <dialog className="cx-admin-dialog" open>
          <form onSubmit={createSchedule}>
            <div className="dialog-head">
              <div>
                <span className="eyebrow">自主策略</span>
                <h2>新建定时任务</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setDialog(null)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <label>
              名称
              <input
                value={scheduleForm.name}
                onChange={(event) => updateScheduleForm({ name: event.target.value })}
                required
                minLength={2}
                maxLength={120}
                placeholder="例如：每日政策摘要"
              />
            </label>
            <div className="ds-grid">
              <label>
                Agent
                <select value={scheduleForm.agent_id} onChange={(event) => updateScheduleForm({ agent_id: event.target.value })} required>
                  <option value="" disabled>选择 Agent</option>
                  {agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
                </select>
              </label>
              <label>
                知识库
                <select
                  value={scheduleForm.knowledge_base_id}
                  onChange={(event) => updateScheduleForm({ knowledge_base_id: event.target.value })}
                  required
                >
                  <option value="" disabled>选择知识库</option>
                  {knowledgeBases.map((kb) => <option key={kb.id} value={kb.id}>{kb.name}</option>)}
                </select>
              </label>
            </div>
            <label>
              问题
              <textarea
                rows={4}
                value={scheduleForm.question}
                onChange={(event) => updateScheduleForm({ question: event.target.value })}
                required
                placeholder="每次定时运行要问的问题"
              />
            </label>
            <div className="ds-grid">
              <label>
                间隔（秒）
                <input
                  type="number"
                  min={60}
                  max={86400}
                  value={scheduleForm.interval_seconds}
                  onChange={(event) => updateScheduleForm({ interval_seconds: Number(event.target.value) })}
                  required
                />
              </label>
              <label>
                最大工具风险
                <select
                  value={scheduleForm.max_risk_level}
                  onChange={(event) => updateScheduleForm({ max_risk_level: event.target.value as "LOW" | "MEDIUM" | "HIGH" | "CRITICAL" })}
                >
                  <option value="LOW">LOW</option>
                  <option value="MEDIUM">MEDIUM</option>
                  <option value="HIGH">HIGH</option>
                  <option value="CRITICAL">CRITICAL</option>
                </select>
              </label>
            </div>
            <label>
              工具白名单（逗号分隔，可留空）
              <input
                value={scheduleForm.allowed_tools}
                onChange={(event) => updateScheduleForm({ allowed_tools: event.target.value })}
                placeholder="knowledge_search, python-mcp__crm_customer_lookup"
              />
            </label>
            <div className="bind-checks">
              <label>
                <input type="checkbox" checked={scheduleForm.enabled} onChange={(event) => updateScheduleForm({ enabled: event.target.checked })} />
                启用
              </label>
            </div>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setDialog(null)}>取消</button>
              <button className="button primary" type="submit">创建定时任务</button>
            </div>
          </form>
        </dialog>
      ) : null}

      {dialog === "delegation" ? (
        <dialog className="cx-admin-dialog" open>
          <form onSubmit={delegateToAgent}>
            <div className="dialog-head">
              <div>
                <span className="eyebrow">多 Agent</span>
                <h2>发起委派</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setDialog(null)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <div className="ds-grid">
              <label>
                父 Agent
                <select
                  value={delegationForm.parent_agent_id}
                  onChange={(event) => updateDelegationForm({ parent_agent_id: event.target.value })}
                  required
                >
                  <option value="" disabled>选择父 Agent</option>
                  {agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
                </select>
              </label>
              <label>
                目标 Agent
                <select
                  value={delegationForm.target_agent_id}
                  onChange={(event) => updateDelegationForm({ target_agent_id: event.target.value })}
                  required
                >
                  <option value="" disabled>选择目标 Agent</option>
                  {agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
                </select>
              </label>
            </div>
            <label>
              知识库
              <select
                value={delegationForm.knowledge_base_id}
                onChange={(event) => updateDelegationForm({ knowledge_base_id: event.target.value })}
                required
              >
                <option value="" disabled>选择知识库</option>
                {knowledgeBases.map((kb) => <option key={kb.id} value={kb.id}>{kb.name}</option>)}
              </select>
            </label>
            <label>
              委派问题
              <textarea
                rows={4}
                value={delegationForm.question}
                onChange={(event) => updateDelegationForm({ question: event.target.value })}
                required
                placeholder="交给目标 Agent 执行的问题"
              />
            </label>
            <p className="workflow-hint">子运行不会继承父 Agent 的高风险工具；需要人工审批的工具在子运行中不可用。</p>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setDialog(null)}>取消</button>
              <button className="button primary" type="submit">发起委派</button>
            </div>
          </form>
        </dialog>
      ) : null}
    </section>
  );
}
