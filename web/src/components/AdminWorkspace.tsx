import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { api } from "../api";
import { formatDate, formatDateTime, pageLabel, shortId } from "../lib/format";
import type {
  AgentDelegation,
  AgentSchedule,
  AgentSummary,
  AgentToolBinding,
  AuditLog,
  ConnectorKind,
  ContextEntity,
  ContextFact,
  DataSource,
  DataSourceRun,
  KnowledgeBase,
  Department,
  McpEndpoint,
  ModelUsageReport,
  OAuthConnection,
  Organization,
  SkillCandidate,
  SkillDefinition,
  SkillPreview,
  SkillScope,
  SkillStatus,
  SkillVersion,
  ToolApproval,
  ToolDefinition,
  ToolExecution,
  WorkflowRun,
  WorkflowSummary,
} from "../types";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";
import { WorkflowCanvas } from "./WorkflowCanvas";

const SAMPLE_WORKFLOW = {
  nodes: [
    { id: "crm", type: "DATA_SET", data: { value: 10 } },
    { id: "erp", type: "DATA_SET", data: { value: 7 } },
    { id: "sum", type: "DATA_SUM", depends_on: ["crm", "erp"] },
    {
      id: "approved",
      type: "DATA_SET",
      depends_on: ["sum"],
      condition: { source: "sum", operator: "equals", value: 17 },
      data: { value: "条件满足" },
    },
  ],
};

const SKILL_SCOPE_LABELS: Record<SkillScope, string> = {
  personal: "个人",
  agent: "Agent",
  department: "部门",
  enterprise: "企业",
  public: "公开",
};

const SKILL_STATUS_LABELS: Record<SkillStatus, string> = {
  draft: "草稿",
  published: "已发布",
  archived: "已归档",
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

/** OAuth connections store env var names, never the credential itself. */
const ENV_NAME_PATTERN = /^[A-Z][A-Z0-9_]{2,80}$/;

const EMPTY_OAUTH_FORM = {
  provider: "github" as "github" | "google" | "feishu",
  name: "",
  client_id_env: "",
  client_secret_env: "",
  scopes: "",
};

const EMPTY_SKILL_FORM = {
  name: "",
  description: "",
  content: "",
  enabled: true,
  scope: "enterprise" as SkillScope,
  status: "published" as SkillStatus,
  agent_id: "",
  department_id: "",
  change_note: "",
};

const PURPOSE_LABELS: Record<string, string> = {
  answer: "回答",
  planner: "规划",
  rerank: "重排",
  embedding: "嵌入",
  tool: "工具",
};

const PREDICATE_LABELS: Record<string, string> = {
  RESPONSIBLE_FOR: "负责",
  HOLDS_POSITION: "担任",
};

const CONNECTOR_LABELS: Record<ConnectorKind, string> = {
  filesystem: "文件系统 / NAS",
  s3: "S3 / RustFS / MinIO",
  webdav: "WebDAV",
  postgres: "PostgreSQL 查询",
  github: "GitHub 仓库",
  feishu_wiki: "飞书知识库",
};

const CONNECTOR_TEMPLATES: Record<ConnectorKind, Record<string, unknown>> = {
  filesystem: { root: "/app/data/demo-docs" },
  s3: { bucket: "ipx-documents", prefix: "" },
  webdav: { url: "https://dav.example.com/", username_env: "WEBDAV_USERNAME", password_env: "WEBDAV_PASSWORD" },
  postgres: {
    dsn_env: "SOURCE_DATABASE_URL",
    query: "SELECT id, title, content, updated_at FROM articles",
    id_column: "id",
    title_column: "title",
    content_column: "content",
    updated_at_column: "updated_at",
  },
  github: { owner: "your-org", repo: "your-repo", path: "", token_env: "GITHUB_TOKEN" },
  feishu_wiki: { space_id: "your-space-id" },
};

interface Props {
  notify: Notify;
  userId: string;
  mode?: "admin" | "index";
}

type AdminModule = "organization" | "audit" | "tools" | "approvals" | "context" | "oauth" | "usage" | "skills" | "learning" | "autonomy" | "delegation" | "workflows";

const ADMIN_MODULES: Array<{ id: AdminModule; label: string }> = [
  { id: "organization", label: "组织" }, { id: "audit", label: "操作审计" },
  { id: "tools", label: "工具与 MCP" }, { id: "approvals", label: "审批中心" },
  { id: "context", label: "上下文事实" }, { id: "oauth", label: "OAuth 连接" },
  { id: "usage", label: "模型用量" }, { id: "skills", label: "技能管理" },
  { id: "learning", label: "Learning Loop" },
  { id: "autonomy", label: "Autonomy" },
  { id: "delegation", label: "Agent 委派" },
  { id: "workflows", label: "工作流" },
];

export function AdminWorkspace({ notify, userId, mode = "admin" }: Props) {
  const [activeModule, setActiveModule] = useState<AdminModule>("organization");
  const visibleModule = mode === "index" ? "connectors" : activeModule;
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [audit, setAudit] = useState<AuditLog[]>([]);
  const [showAllAudit, setShowAllAudit] = useState(false);
  const [workflows, setWorkflows] = useState<WorkflowSummary[]>([]);
  const [definition, setDefinition] = useState(() => JSON.stringify(SAMPLE_WORKFLOW, null, 2));
  const [dataSources, setDataSources] = useState<DataSource[]>([]);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const [connectorKind, setConnectorKind] = useState<ConnectorKind>("filesystem");
  const [connectorConfig, setConnectorConfig] = useState(() => JSON.stringify(CONNECTOR_TEMPLATES.filesystem, null, 2));
  const [sourceDetail, setSourceDetail] = useState<DataSource | null>(null);
  const [sourceRuns, setSourceRuns] = useState<DataSourceRun[]>([]);
  const [mcpEndpoints, setMcpEndpoints] = useState<McpEndpoint[]>([]);
  const [tools, setTools] = useState<ToolDefinition[]>([]);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [selectedAgentId, setSelectedAgentId] = useState("");
  const [agentTools, setAgentTools] = useState<AgentToolBinding[]>([]);
  const [mcpMode, setMcpMode] = useState<"register" | "discover">("register");
  const [approvals, setApprovals] = useState<ToolApproval[]>([]);
  const [executions, setExecutions] = useState<ToolExecution[]>([]);
  const [showAllExecutions, setShowAllExecutions] = useState(false);
  const [approvalReasons, setApprovalReasons] = useState<Record<string, string>>({});
  const [factFilters, setFactFilters] = useState({ entity: "", predicate: "", as_of: "" });
  const [facts, setFacts] = useState<ContextFact[]>([]);
  const [entities, setEntities] = useState<ContextEntity[]>([]);
  const [entityQuery, setEntityQuery] = useState("");
  const [selectedEntityId, setSelectedEntityId] = useState("");
  const [aliasInput, setAliasInput] = useState("");
  const [mergeSourceId, setMergeSourceId] = useState("");
  const [oauthConnections, setOauthConnections] = useState<OAuthConnection[]>([]);
  const [oauthForm, setOauthForm] = useState(EMPTY_OAUTH_FORM);
  const [usageDays, setUsageDays] = useState(7);
  const [usage, setUsage] = useState<ModelUsageReport | null>(null);
  const [skills, setSkills] = useState<SkillDefinition[]>([]);
  const [skillMasterEnabled, setSkillMasterEnabled] = useState(false);
  const [skillDepartments, setSkillDepartments] = useState<Department[]>([]);
  const [editingSkillId, setEditingSkillId] = useState("");
  const [skillForm, setSkillForm] = useState(EMPTY_SKILL_FORM);
  const [selectedSkillId, setSelectedSkillId] = useState("");
  const [skillVersions, setSkillVersions] = useState<SkillVersion[]>([]);
  const [previewQuestion, setPreviewQuestion] = useState("");
  const [skillPreview, setSkillPreview] = useState<SkillPreview | null>(null);
  const [importJson, setImportJson] = useState("");
  const [learningCandidates, setLearningCandidates] = useState<SkillCandidate[]>([]);
  const [learningRunId, setLearningRunId] = useState("");
  const [schedules, setSchedules] = useState<AgentSchedule[]>([]);
  const [scheduleForm, setScheduleForm] = useState(EMPTY_SCHEDULE_FORM);
  const [delegations, setDelegations] = useState<AgentDelegation[]>([]);
  const [delegationForm, setDelegationForm] = useState(EMPTY_DELEGATION_FORM);
  const [detail, setDetail] = useState<WorkflowRun | null>(null);
  const [follow, setFollow] = useState<{ workflowId: string; runId: string } | null>(null);
  const pollTimer = useRef<number | null>(null);

  const loadOrganizations = useCallback(async () => {
    setOrganizations(await api.organizations());
  }, []);

  const loadAudit = useCallback(async () => {
    setAudit(await api.auditLogs(30));
  }, []);

  const loadWorkflows = useCallback(async () => {
    setWorkflows(await api.workflows());
  }, []);

  const loadDataSources = useCallback(async () => {
    setDataSources(await api.dataSources());
  }, []);

  const loadKnowledgeBases = useCallback(async () => {
    setKnowledgeBases(await api.knowledgeBases());
  }, []);

  const loadMcpEndpoints = useCallback(async () => {
    setMcpEndpoints(await api.mcpEndpoints());
  }, []);

  const loadTools = useCallback(async () => {
    setTools(await api.tools());
  }, []);

  const loadAgents = useCallback(async () => {
    setAgents(await api.agents());
  }, []);

  const loadAgentTools = useCallback(async (agentId: string) => {
    setAgentTools(await api.agentTools(agentId));
  }, []);

  const loadApprovals = useCallback(async () => {
    setApprovals(await api.toolApprovals());
  }, []);

  const loadExecutions = useCallback(async () => {
    setExecutions(await api.toolExecutions(50));
  }, []);

  const loadFacts = useCallback(async (filters: { entity: string; predicate: string; as_of: string }) => {
    setFacts(
      await api.contextFacts({
        entity: filters.entity || undefined,
        predicate: filters.predicate || undefined,
        as_of: filters.as_of || undefined,
      }),
    );
  }, []);

  const loadEntities = useCallback(async (q = "") => {
    setEntities(await api.contextEntities(q, 50));
  }, []);

  const loadOAuthConnections = useCallback(async () => {
    setOauthConnections(await api.oauthConnections());
  }, []);

  const loadModelUsage = useCallback(async (days: number) => {
    setUsage(await api.modelUsage(days));
  }, []);

  const loadSkills = useCallback(async () => {
    const result = await api.skills();
    setSkills(result.skills);
    setSkillMasterEnabled(result.master_enabled);
  }, []);

  const loadSkillDepartments = useCallback(async () => {
    setSkillDepartments(await api.departments());
  }, []);

  const loadLearningCandidates = useCallback(async () => {
    setLearningCandidates(await api.learningCandidates(undefined, 50));
  }, []);

  const loadSchedules = useCallback(async () => {
    setSchedules(await api.agentSchedules());
  }, []);

  const loadDelegations = useCallback(async () => {
    setDelegations(await api.agentDelegations(50));
  }, []);

  const loadRun = useCallback(
    async (workflowId: string, runId: string) => {
      const run = await api.workflowRun(runId);
      setDetail(run);
      if (["QUEUED", "RUNNING"].includes(run.status)) setFollow({ workflowId, runId });
      else setFollow(null);
    },
    [],
  );

  useEffect(() => {
    void Promise.all([
      loadOrganizations(),
      loadAudit(),
      loadWorkflows(),
      loadDataSources(),
      loadKnowledgeBases(),
      loadMcpEndpoints(),
      loadTools(),
      loadAgents(),
      loadApprovals(),
      loadExecutions(),
      loadFacts({ entity: "", predicate: "", as_of: "" }),
      loadEntities(""),
      loadOAuthConnections(),
      loadModelUsage(7),
      loadSkills(),
      loadSkillDepartments(),
      loadLearningCandidates(),
      loadSchedules(),
      loadDelegations(),
    ]).catch((error: unknown) => notify(error instanceof Error ? error.message : "加载失败"));
  }, [
    loadAgents,
    loadApprovals,
    loadAudit,
    loadDataSources,
    loadDelegations,
    loadEntities,
    loadExecutions,
    loadFacts,
    loadKnowledgeBases,
    loadLearningCandidates,
    loadMcpEndpoints,
    loadModelUsage,
    loadOAuthConnections,
    loadOrganizations,
    loadSchedules,
    loadSkillDepartments,
    loadSkills,
    loadTools,
    loadWorkflows,
    notify,
  ]);

  useEffect(() => {
    if (!selectedAgentId && agents.length > 0) setSelectedAgentId(agents[0].id);
  }, [agents, selectedAgentId]);

  useEffect(() => {
    if (!selectedAgentId) {
      setAgentTools([]);
      return;
    }
    void loadAgentTools(selectedAgentId).catch((error: unknown) =>
      notify(error instanceof Error ? error.message : "加载 Agent 工具失败"),
    );
  }, [loadAgentTools, notify, selectedAgentId]);

  useEffect(() => {
    if (!follow) return;
    pollTimer.current = window.setTimeout(() => {
      void loadRun(follow.workflowId, follow.runId).catch(() => setFollow(null));
    }, 1500);
    return () => {
      if (pollTimer.current) window.clearTimeout(pollTimer.current);
    };
  }, [follow, loadRun]);

  function readDefinition(): unknown {
    let parsed: unknown;
    try {
      parsed = JSON.parse(definition);
    } catch {
      throw new Error("定义不是合法 JSON");
    }
    const nodes = (parsed as { nodes?: unknown }).nodes;
    if (!Array.isArray(nodes) || nodes.length === 0) throw new Error("定义必须包含非空 nodes 数组");
    return parsed;
  }

  async function createOrganization(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const name = String(new FormData(form).get("name") ?? "").trim();
    try {
      await api.createOrganization(name);
      form.reset();
      await Promise.all([loadOrganizations(), loadAudit()]);
      notify("组织已添加");
    } catch (error) {
      notify(error instanceof Error ? error.message : "添加失败");
    }
  }

  async function createWorkflow(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    try {
      const parsed = readDefinition();
      const created = await api.createWorkflow({
        name: String(data.get("name") ?? "").trim(),
        description: String(data.get("description") ?? "").trim(),
        definition: parsed,
      });
      const published = await api.publishWorkflow(created.id, parsed);
      await loadWorkflows();
      notify(`工作流已发布为 v${published.version}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建工作流失败");
    }
  }

  async function runWorkflow(workflow: WorkflowSummary) {
    try {
      const started = await api.runWorkflow(workflow.id);
      notify("工作流已提交到 Temporal");
      await loadRun(workflow.id, started.run_id);
      await loadWorkflows();
    } catch (error) {
      notify(error instanceof Error ? error.message : "启动失败");
    }
  }

  async function history(workflow: WorkflowSummary) {
    try {
      const runs = await api.workflowRuns(workflow.id, 20);
      if (runs.length === 0) {
        setDetail(null);
        notify("暂无运行记录");
        return;
      }
      await loadRun(workflow.id, runs[0].id);
    } catch (error) {
      notify(error instanceof Error ? error.message : "查询失败");
    }
  }

  function knowledgeBaseName(id: string): string {
    return knowledgeBases.find((kb) => kb.id === id)?.name ?? shortId(id);
  }

  function connectorLabel(kind: string): string {
    return CONNECTOR_LABELS[kind as ConnectorKind] ?? kind;
  }

  function readConnectorConfig(): Record<string, unknown> {
    let parsed: unknown;
    try {
      parsed = JSON.parse(connectorConfig);
    } catch {
      throw new Error("连接器配置不是合法 JSON");
    }
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("连接器配置必须是 JSON 对象");
    }
    return parsed as Record<string, unknown>;
  }

  function changeConnectorKind(kind: ConnectorKind) {
    setConnectorKind(kind);
    setConnectorConfig(JSON.stringify(CONNECTOR_TEMPLATES[kind], null, 2));
  }

  async function createDataSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    try {
      const created = await api.createDataSource({
        name: String(data.get("name") ?? "").trim(),
        kind: connectorKind,
        config: readConnectorConfig(),
        knowledge_base_id: String(data.get("knowledge_base_id") ?? ""),
        sync_mode: String(data.get("sync_mode") ?? "incremental") as "full" | "incremental",
        schedule: String(data.get("schedule") ?? "").trim() || "manual",
      });
      form.reset();
      changeConnectorKind("filesystem");
      await loadDataSources();
      notify(`数据源已创建：${created.name}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建数据源失败");
    }
  }

  async function showSourceRuns(source: DataSource) {
    try {
      const runs = await api.dataSourceRuns(source.id, 20);
      setSourceDetail(source);
      setSourceRuns(runs);
      if (runs.length === 0) notify("暂无同步记录");
    } catch (error) {
      notify(error instanceof Error ? error.message : "查询同步记录失败");
    }
  }

  async function syncSource(source: DataSource, background: boolean) {
    try {
      if (background) {
        const queued = await api.queueDataSourceSync(source.id);
        notify(`已提交后台同步：${queued.workflow_id}`);
      } else {
        const result = await api.syncDataSource(source.id);
        notify(`同步 ${result.status}：新增 ${result.report.added}，更新 ${result.report.modified}`);
      }
      const [sources, runs] = await Promise.all([api.dataSources(), api.dataSourceRuns(source.id, 20)]);
      setDataSources(sources);
      setSourceDetail(sources.find((item) => item.id === source.id) ?? source);
      setSourceRuns(runs);
    } catch (error) {
      notify(error instanceof Error ? error.message : "同步失败");
    }
  }

  async function toggleSource(source: DataSource) {
    const next = source.status === "active" ? "paused" : "active";
    try {
      await api.updateDataSource(source.id, { status: next });
      await loadDataSources();
      notify(next === "paused" ? "数据源已暂停" : "数据源已恢复");
    } catch (error) {
      notify(error instanceof Error ? error.message : "状态更新失败");
    }
  }

  async function removeSource(source: DataSource) {
    if (!window.confirm(`删除数据源「${source.name}」？已进入知识库的文档不会被删除。`)) return;
    try {
      await api.deleteDataSource(source.id);
      if (sourceDetail?.id === source.id) {
        setSourceDetail(null);
        setSourceRuns([]);
      }
      await loadDataSources();
      notify("数据源已删除");
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除失败");
    }
  }

  async function registerMcp(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const name = String(data.get("name") ?? "").trim();
    const endpointUrl = String(data.get("endpoint_url") ?? "").trim();
    const credential = String(data.get("credential_env") ?? "").trim();
    const protocolVersion = String(data.get("protocol_version") ?? "").trim();
    try {
      if (mcpMode === "discover") {
        const result = await api.registerMcpServer({ name, endpoint_url: endpointUrl, auth_env: credential });
        notify(`已注册并发现 ${result.tools.length} 个工具`);
      } else {
        await api.registerMcpEndpoint({ name, endpointUrl, authSecretRef: credential, protocolVersion });
        notify("MCP 端点已登记");
      }
      form.reset();
      setMcpMode("register");
      await loadMcpEndpoints();
    } catch (error) {
      notify(error instanceof Error ? error.message : "注册 MCP 端点失败");
    }
  }

  async function probeEndpoint(endpoint: McpEndpoint) {
    try {
      const result = await api.probeMcpEndpoint(endpoint.id);
      notify(result.healthy ? "探测成功" : `探测失败：${result.last_error || result.status}`);
      await loadMcpEndpoints();
    } catch (error) {
      notify(error instanceof Error ? error.message : "探测失败");
    }
  }

  async function syncEndpoint(endpoint: McpEndpoint) {
    try {
      const result = await api.syncMcpEndpoint(endpoint.id);
      notify(`工具同步：新增 ${result.created}，版本更新 ${result.versioned}，停用 ${result.disabled}`);
      await Promise.all([loadMcpEndpoints(), loadTools()]);
    } catch (error) {
      notify(error instanceof Error ? error.message : "同步工具失败");
    }
  }

  async function createAgent(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    try {
      const created = await api.createAgent({
        name: String(data.get("name") ?? "").trim(),
        description: String(data.get("description") ?? "").trim(),
        max_steps: 8,
      });
      form.reset();
      setAgents(await api.agents());
      setSelectedAgentId(created.id);
      notify(`Agent 已创建：${created.name}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建 Agent 失败");
    }
  }

  async function bindTool(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedAgentId) {
      notify("请先选择 Agent");
      return;
    }
    const data = new FormData(event.currentTarget);
    const toolId = String(data.get("tool_id") ?? "");
    if (!toolId) {
      notify("请选择工具");
      return;
    }
    try {
      await api.bindAgentTool(selectedAgentId, toolId, {
        enabled: data.get("enabled") === "on",
        requires_approval: data.get("requires_approval") === "on",
      });
      await Promise.all([loadAgentTools(selectedAgentId), loadTools()]);
      notify("工具绑定已更新");
    } catch (error) {
      notify(error instanceof Error ? error.message : "绑定失败");
    }
  }

  async function disableBinding(item: AgentToolBinding) {
    if (!selectedAgentId) return;
    try {
      await api.bindAgentTool(selectedAgentId, item.tool_id, {
        enabled: false,
        requires_approval: item.requires_approval,
      });
      await Promise.all([loadAgentTools(selectedAgentId), loadTools()]);
      notify("已停用该绑定");
    } catch (error) {
      notify(error instanceof Error ? error.message : "停用失败");
    }
  }

  function userLabel(id: string | null | undefined, email: string | null | undefined): string {
    return email || (id ? shortId(id) : "-");
  }

  function feishuDelivery(approval: ToolApproval): string {
    if (!approval.feishu_origin) return "非飞书";
    if (approval.feishu_notified_at) return `已回传 ${formatDateTime(approval.feishu_notified_at)}`;
    return "待回传";
  }

  function resolverLabel(approval: ToolApproval): string {
    if (approval.resolved_email) return approval.resolved_email;
    if (approval.approver_email) return approval.approver_email;
    if (approval.resolved_by) return shortId(approval.resolved_by);
    if (approval.approver_user_id) return shortId(approval.approver_user_id);
    return "-";
  }

  async function decideApproval(approval: ToolApproval, decision: "approved" | "rejected") {
    try {
      await api.decideToolApproval(approval.id, {
        decision,
        reason: approvalReasons[approval.id] ?? "",
      });
      setApprovalReasons((current) => {
        const next = { ...current };
        delete next[approval.id];
        return next;
      });
      await Promise.all([loadApprovals(), loadExecutions()]);
      notify(decision === "approved" ? "审批已通过，等待工具执行" : "审批已拒绝");
    } catch (error) {
      notify(error instanceof Error ? error.message : "审批失败");
    }
  }

  async function searchFacts(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      await loadFacts(factFilters);
    } catch (error) {
      notify(error instanceof Error ? error.message : "查询事实失败");
    }
  }

  async function clearFactFilters() {
    const empty = { entity: "", predicate: "", as_of: "" };
    setFactFilters(empty);
    try {
      await loadFacts(empty);
    } catch (error) {
      notify(error instanceof Error ? error.message : "查询事实失败");
    }
  }

  async function searchEntities(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      await loadEntities(entityQuery);
    } catch (error) {
      notify(error instanceof Error ? error.message : "搜索实体失败");
    }
  }

  async function addAlias(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const alias = aliasInput.trim();
    if (!selectedEntityId || !alias) return;
    try {
      await api.addEntityAlias(selectedEntityId, alias);
      setAliasInput("");
      await loadEntities(entityQuery);
      notify("别名已添加");
    } catch (error) {
      notify(error instanceof Error ? error.message : "添加别名失败");
    }
  }

  async function mergeSelectedEntity(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedEntityId || !mergeSourceId) return;
    if (!window.confirm("合并会把源实体的事实、文档关联和别名迁移到目标实体，并删除源实体。继续？")) return;
    try {
      const result = await api.mergeEntity(selectedEntityId, mergeSourceId);
      setMergeSourceId("");
      await Promise.all([loadEntities(entityQuery), loadFacts(factFilters)]);
      notify(`合并完成，迁移 ${result.facts_repointed} 条事实`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "合并实体失败");
    }
  }

  function updateOAuthForm(patch: Partial<typeof EMPTY_OAUTH_FORM>) {
    setOauthForm((current) => ({ ...current, ...patch }));
  }

  async function createOAuthConnection(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ENV_NAME_PATTERN.test(oauthForm.client_id_env.trim())
      || !ENV_NAME_PATTERN.test(oauthForm.client_secret_env.trim())) {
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
      await loadOAuthConnections();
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
      await loadOAuthConnections();
    } catch (error) {
      notify(error instanceof Error ? error.message : "获取授权链接失败");
    }
  }

  async function refreshOAuth(connection: OAuthConnection) {
    try {
      await api.refreshOAuthConnection(connection.id);
      await loadOAuthConnections();
      notify("OAuth token 已刷新");
    } catch (error) {
      notify(error instanceof Error ? error.message : "刷新 OAuth token 失败");
    }
  }

  async function removeOAuth(connection: OAuthConnection) {
    if (!window.confirm(`删除 OAuth 连接「${connection.name}」？`)) return;
    try {
      await api.deleteOAuthConnection(connection.id);
      await loadOAuthConnections();
      notify("OAuth 连接已删除");
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除 OAuth 连接失败");
    }
  }

  async function changeUsageDays(days: number) {
    setUsageDays(days);
    try {
      await loadModelUsage(days);
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载模型用量失败");
    }
  }

  function updateSkillForm(patch: Partial<typeof EMPTY_SKILL_FORM>) {
    setSkillForm((current) => ({ ...current, ...patch }));
  }

  function resetSkillForm() {
    setEditingSkillId("");
    setSkillForm(EMPTY_SKILL_FORM);
  }

  async function startEditSkill(skill: SkillDefinition) {
    try {
      const detail = await api.skill(skill.id);
      setEditingSkillId(detail.id);
      setSkillForm({
        name: detail.name,
        description: detail.description,
        content: detail.content ?? "",
        enabled: detail.enabled,
        scope: detail.scope,
        status: detail.status,
        agent_id: detail.agent_id ?? "",
        department_id: detail.department_id ?? "",
        change_note: "",
      });
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载技能失败");
    }
  }

  async function saveSkill(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      const payload = {
        name: skillForm.name.trim(),
        description: skillForm.description.trim(),
        content: skillForm.content,
        enabled: skillForm.enabled,
        scope: skillForm.scope,
        status: skillForm.status,
        agent_id: skillForm.scope === "agent" ? skillForm.agent_id || null : null,
        department_id: skillForm.scope === "department" ? skillForm.department_id || null : null,
        change_note: skillForm.change_note.trim(),
      };
      if (editingSkillId) await api.updateSkill(editingSkillId, payload);
      else await api.createSkill(payload);
      resetSkillForm();
      await loadSkills();
      notify(editingSkillId ? "技能已更新" : "技能已创建");
    } catch (error) {
      notify(error instanceof Error ? error.message : "保存技能失败");
    }
  }

  async function toggleSkill(skill: SkillDefinition) {
    try {
      await api.updateSkill(skill.id, { enabled: !skill.enabled });
      await loadSkills();
      notify(skill.enabled ? "技能已停用" : "技能已启用");
    } catch (error) {
      notify(error instanceof Error ? error.message : "更新技能失败");
    }
  }

  async function deleteSkill(skill: SkillDefinition) {
    if (!window.confirm(`删除技能「${skill.name}」？版本历史会一并删除。`)) return;
    try {
      await api.deleteSkill(skill.id);
      if (selectedSkillId === skill.id) {
        setSelectedSkillId("");
        setSkillVersions([]);
      }
      await loadSkills();
      notify("技能已删除");
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除技能失败");
    }
  }

  async function showSkillVersions(skill: SkillDefinition) {
    try {
      setSelectedSkillId(skill.id);
      setSkillVersions(await api.skillVersions(skill.id));
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载版本历史失败");
    }
  }

  async function rollbackSkillVersion(version: number) {
    if (!selectedSkillId) return;
    if (!window.confirm(`回滚到 v${version}？会生成一个新版本，不会覆盖历史。`)) return;
    try {
      await api.rollbackSkill(selectedSkillId, version);
      await loadSkills();
      setSkillVersions(await api.skillVersions(selectedSkillId));
      notify(`已回滚到 v${version}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "回滚失败");
    }
  }

  async function runSkillPreview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      setSkillPreview(
        await api.previewSkills({
          question: previewQuestion,
          agent_id: skillForm.agent_id || undefined,
          limit: 10,
        }),
      );
    } catch (error) {
      notify(error instanceof Error ? error.message : "预览失败");
    }
  }

  async function exportSkills() {
    try {
      const data = await api.exportSkills();
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "ipx-skills.json";
      anchor.click();
      URL.revokeObjectURL(url);
      notify(`已导出 ${data.skills.length} 个技能`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "导出失败");
    }
  }

  async function importSkills() {
    try {
      const parsed = JSON.parse(importJson) as { skills?: Record<string, unknown>[] } | Record<string, unknown>[];
      const items = Array.isArray(parsed) ? parsed : parsed.skills;
      if (!Array.isArray(items) || items.length === 0) throw new Error("没有可导入的 skills");
      const result = await api.importSkills(items);
      setImportJson("");
      await loadSkills();
      notify(`导入完成：新增 ${result.created}，更新 ${result.updated}，跳过 ${result.skipped}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "导入失败");
    }
  }

  async function createLearningCandidate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      const result = await api.createLearningCandidate(learningRunId.trim());
      setLearningRunId("");
      await loadLearningCandidates();
      notify(result.created ? "学习候选已生成并评测" : "该运行已存在候选");
    } catch (error) {
      notify(error instanceof Error ? error.message : "生成候选失败");
    }
  }

  async function evaluateLearningCandidate(candidate: SkillCandidate) {
    try {
      await api.evaluateLearningCandidate(candidate.id);
      await loadLearningCandidates();
      notify("候选已重新评测");
    } catch (error) {
      notify(error instanceof Error ? error.message : "评测失败");
    }
  }

  async function decideLearningCandidate(candidate: SkillCandidate, decision: "approved" | "rejected") {
    const reason = window.prompt(
      decision === "approved" ? "审核说明（可选）" : "拒绝原因",
      "",
    );
    if (reason === null) return;
    try {
      await api.decideLearningCandidate(candidate.id, {
        decision,
        reason,
        scope: candidate.scope === "enterprise" ? "enterprise" : "agent",
      });
      await Promise.all([loadLearningCandidates(), loadSkills()]);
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
        allowed_tools: scheduleForm.allowed_tools
          .split(",")
          .map((name) => name.trim())
          .filter(Boolean),
        max_risk_level: scheduleForm.max_risk_level,
      });
      setScheduleForm({ ...EMPTY_SCHEDULE_FORM });
      await loadSchedules();
      notify("定时任务已创建");
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建定时任务失败");
    }
  }

  async function toggleSchedule(schedule: AgentSchedule) {
    try {
      await api.updateAgentSchedule(schedule.id, { enabled: !schedule.enabled });
      await loadSchedules();
      notify(schedule.enabled ? "定时任务已暂停" : "定时任务已启用");
    } catch (error) {
      notify(error instanceof Error ? error.message : "更新定时任务失败");
    }
  }

  async function runScheduleNow(schedule: AgentSchedule) {
    try {
      const result = await api.runAgentScheduleNow(schedule.id);
      await loadSchedules();
      notify(result.run_id ? `已提交运行：${shortId(result.run_id)}` : "已提交运行");
    } catch (error) {
      notify(error instanceof Error ? error.message : "运行失败");
    }
  }

  async function deleteSchedule(schedule: AgentSchedule) {
    if (!window.confirm(`删除定时任务「${schedule.name}」？`)) return;
    try {
      await api.deleteAgentSchedule(schedule.id);
      await loadSchedules();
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
      await loadDelegations();
      notify(
        result.status === "completed"
          ? `委派完成：${shortId(result.child_run_id)}`
          : `委派状态：${result.status}${result.error ? ` · ${result.error}` : ""}`,
      );
    } catch (error) {
      await loadDelegations();
      notify(error instanceof Error ? error.message : "委派失败");
    }
  }

  function predicateLabel(predicate: string): string {
    return PREDICATE_LABELS[predicate] ?? predicate;
  }

  function purposeLabel(purpose: string): string {
    return PURPOSE_LABELS[purpose] ?? purpose;
  }

  const pendingApprovals = approvals.filter((approval) => approval.status === "pending" && approval.requested_by !== userId && (!approval.approver_user_id || approval.approver_user_id === userId));
  const oauthEnvPrefix = oauthForm.provider.toUpperCase();
  const oauthClientIdValid = ENV_NAME_PATTERN.test(oauthForm.client_id_env.trim());
  const oauthClientSecretValid = ENV_NAME_PATTERN.test(oauthForm.client_secret_env.trim());
  const oauthFormValid =
    oauthForm.name.trim().length > 0 && oauthClientIdValid && oauthClientSecretValid;
  const selectedEntity = entities.find((entity) => entity.id === selectedEntityId) ?? null;
  const selectedSkill = skills.find((skill) => skill.id === selectedSkillId) ?? null;
  const usageTotalTokens = usage ? usage.total_prompt_tokens + usage.total_completion_tokens : 0;
  const usageAvgLatency =
    usage && usage.total_calls > 0
      ? Math.round(usage.items.reduce((sum, item) => sum + item.latency_ms, 0) / usage.total_calls)
      : 0;

  return (
    <section id="admin-workspace" className={mode === "admin" ? "admin-page" : "index-page"}>
      <div className="toolbar">
        <div className="section-title">
          <h2>{mode === "index" ? "数据源与索引" : "企业管理"}</h2>
          <span className="count">{mode === "index" ? "工作区" : "管理员"}</span>
        </div>
      </div>

      {mode === "admin" && <nav className="admin-module-nav" aria-label="企业管理模块">{ADMIN_MODULES.map((module) => <button key={module.id} type="button" className={`admin-module-tab ${activeModule === module.id ? "active" : ""}`} aria-current={activeModule === module.id ? "page" : undefined} onClick={() => setActiveModule(module.id)}>{module.label}</button>)}</nav>}

      <div className="detail-columns admin-single-panel" hidden={visibleModule !== "organization" && visibleModule !== "audit"}>
        <section className="panel" hidden={visibleModule !== "organization"}>
          <div className="panel-head">
            <div>
              <h3>组织</h3>
              <p>管理当前租户的组织单位</p>
            </div>
          </div>
          <form id="org-form" className="inline-form" onSubmit={createOrganization}>
            <input name="name" required minLength={2} maxLength={160} placeholder="组织名称" />
            <button className="button primary" type="submit">
              添加组织
            </button>
          </form>
          <div id="org-list" className="document-list">
            {organizations.length === 0 ? (
              <div className="doc-empty">还没有组织</div>
            ) : (
              organizations.map((organization) => (
                <div key={organization.id} className="doc-row">
                  <div className="kb-icon">⌂</div>
                  <div className="doc-info">
                    <strong>{organization.name}</strong>
                    <small>{organization.department_count} 个部门</small>
                  </div>
                </div>
              ))
            )}
          </div>
        </section>

        <section className="panel" hidden={visibleModule !== "audit"}>
          <div className="panel-head">
            <div>
              <h3>操作审计</h3>
              <p>最近的账户与内容操作</p>
            </div>
            {audit.length > 4 && <button className="button subtle history-toggle" type="button" onClick={() => setShowAllAudit((value) => !value)}>{showAllAudit ? "收起" : `查看全部 ${audit.length} 条`}</button>}
          </div>
          <div id="audit-list" className={`document-list compact-history ${showAllAudit ? "expanded" : ""}`}>
            {audit.length === 0 ? (
              <div className="doc-empty">暂无审计记录</div>
            ) : (
              (showAllAudit ? audit : audit.slice(0, 4)).map((entry, index) => (
                <div key={`${entry.resource_id}-${index}`} className="doc-row">
                  <div className="file-icon">
                    <Icon name="clock" size={15} />
                  </div>
                  <div className="doc-info">
                    <strong title={entry.resource_id}>
                      {entry.action} · {entry.resource_type}
                    </strong>
                    <small>
                      {shortId(entry.resource_id)} · {formatDateTime(entry.created_at)}
                    </small>
                  </div>
                </div>
              ))
            )}
          </div>
        </section>
      </div>

      <section className="panel workflow-panel" hidden={visibleModule !== "connectors"}>
        <div className="panel-head">
          <div>
            <h3>数据源与连接器</h3>
            <p>文件系统、S3、WebDAV、PostgreSQL、GitHub、飞书知识库；增量检查点与失败重试。</p>
          </div>
          <button
            className="button subtle"
            type="button"
            onClick={() =>
              void Promise.all([loadDataSources(), loadKnowledgeBases()]).catch((error: unknown) =>
                notify(error instanceof Error ? error.message : "刷新失败"),
              )
            }
          >
            刷新
          </button>
        </div>

        <div className="workflow-layout">
          <div>
            <form className="workflow-form" onSubmit={createDataSource}>
              <label>
                名称
                <input name="name" required minLength={2} maxLength={120} placeholder="例如：公司政策目录" />
              </label>
              <label>
                连接器
                <select value={connectorKind} onChange={(event) => changeConnectorKind(event.target.value as ConnectorKind)}>
                  {(Object.keys(CONNECTOR_LABELS) as ConnectorKind[]).map((kind) => (
                    <option key={kind} value={kind}>
                      {CONNECTOR_LABELS[kind]}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                目标知识库
                <select name="knowledge_base_id" required defaultValue="">
                  <option value="" disabled>
                    选择知识库
                  </option>
                  {knowledgeBases.map((kb) => (
                    <option key={kb.id} value={kb.id}>
                      {kb.name}
                    </option>
                  ))}
                </select>
              </label>
              <div className="ds-grid">
                <label>
                  同步模式
                  <select name="sync_mode" defaultValue="incremental">
                    <option value="incremental">增量</option>
                    <option value="full">全量</option>
                  </select>
                </label>
                <label>
                  调度
                  <input name="schedule" defaultValue="manual" placeholder="manual / cron" />
                </label>
              </div>
              <label>
                连接器配置 JSON
                <textarea
                  rows={11}
                  spellCheck={false}
                  required
                  value={connectorConfig}
                  onChange={(event) => setConnectorConfig(event.target.value)}
                />
              </label>
              <div className="workflow-actions">
                <button className="button primary" type="submit" disabled={knowledgeBases.length === 0}>
                  创建数据源
                </button>
              </div>
            </form>
            <p className="workflow-hint">
              凭证只写环境变量名（如 token_env、dsn_env），不要写明文；创建后可用“同步”立即拉取，或用“后台”交给 Temporal。
            </p>
            {knowledgeBases.length === 0 && <p className="workflow-hint">还没有知识库，请先在知识库页创建。</p>}
          </div>

          <div>
            <h4>已配置数据源</h4>
            <div className="document-list">
              {dataSources.length === 0 ? (
                <div className="doc-empty">还没有数据源</div>
              ) : (
                dataSources.map((source) => (
                  <div key={source.id} className="ds-row">
                    <div className="doc-info">
                      <strong>{source.name}</strong>
                      <small>
                        {connectorLabel(source.kind)} · {knowledgeBaseName(source.knowledge_base_id)} · {source.resource_count} 个资源
                      </small>
                      <small>
                        {source.status === "active" ? "启用" : "暂停"} · 最近同步 {formatDateTime(source.last_sync_at)}
                        {source.checkpoint_cursor ? ` · 检查点 ${shortId(source.checkpoint_cursor)}` : ""}
                      </small>
                      {source.last_error && <small className="ds-error">{source.last_error}</small>}
                    </div>
                    <div className="ds-actions">
                      <button className="button primary" type="button" onClick={() => void syncSource(source, false)}>
                        同步
                      </button>
                      <button className="button subtle" type="button" onClick={() => void syncSource(source, true)}>
                        后台
                      </button>
                      {source.last_error && (
                        <button className="button subtle" type="button" onClick={() => void syncSource(source, false)}>
                          重试
                        </button>
                      )}
                      <button className="button subtle" type="button" onClick={() => void showSourceRuns(source)}>
                        历史
                      </button>
                      <button className="button subtle" type="button" onClick={() => void toggleSource(source)}>
                        {source.status === "active" ? "暂停" : "恢复"}
                      </button>
                      <button className="button subtle" type="button" onClick={() => void removeSource(source)}>
                        删除
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>

            <h4 className="runs-heading">同步运行</h4>
            <div className="run-detail">
              {sourceDetail === null ? (
                "选择一个数据源查看同步记录。"
              ) : sourceRuns.length === 0 ? (
                "暂无同步记录。"
              ) : (
                <>
                  <div className="run-summary">
                    <strong>{sourceDetail.name}</strong>
                    <small>{connectorLabel(sourceDetail.kind)}</small>
                  </div>
                  <div className="ds-run-list">
                    {sourceRuns.map((run) => (
                      <div key={run.id} className="ds-run">
                        <div className="ds-run-head">
                          <span className={`run-status ${run.status}`}>{run.status}</span>
                          <small>
                            {formatDateTime(run.started_at)} · {run.duration_ms}ms
                          </small>
                        </div>
                        <div className="ds-run-metrics">
                          发现 {run.discovered} · 新增 {run.added} · 更新 {run.modified} · 删除 {run.deleted} · 跳过 {run.skipped} · 失败 {run.failed}
                        </div>
                        {run.error && <div className="run-error">{run.error}</div>}
                      </div>
                    ))}
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      </section>

      <section className="panel workflow-panel" hidden={visibleModule !== "tools"}>
        <div className="panel-head">
          <div>
            <h3>工具与 MCP</h3>
            <p>注册远程 MCP 端点、探测健康、同步工具，并把工具绑定到 Agent。</p>
          </div>
          <button
            className="button subtle"
            type="button"
            onClick={() =>
              void Promise.all([loadMcpEndpoints(), loadTools(), loadAgents()]).catch((error: unknown) =>
                notify(error instanceof Error ? error.message : "刷新失败"),
              )
            }
          >
            刷新
          </button>
        </div>

        <div className="workflow-layout">
          <div>
            <h4>注册 MCP 端点</h4>
            <form className="workflow-form" onSubmit={registerMcp}>
              <label>
                名称
                <input name="name" required minLength={2} maxLength={100} placeholder="例如：crm-tools" />
              </label>
              <label>
                Endpoint URL
                <input name="endpoint_url" required placeholder="https://mcp.example.com/mcp" />
              </label>
              <label>
                凭证环境变量
                <input name="credential_env" placeholder="IPX_MCP_TOKEN_DEMO（可留空）" />
              </label>
              <div className="ds-grid">
                <label>
                  注册方式
                  <select
                    value={mcpMode}
                    onChange={(event) => setMcpMode(event.target.value as "register" | "discover")}
                  >
                    <option value="register">仅登记，稍后探测</option>
                    <option value="discover">立即发现工具</option>
                  </select>
                </label>
                <label>
                  协议版本
                  <input
                    name="protocol_version"
                    placeholder="2025-06-18（可选）"
                    disabled={mcpMode === "discover"}
                  />
                </label>
              </div>
              <div className="workflow-actions">
                <button className="button primary" type="submit">
                  注册端点
                </button>
              </div>
            </form>
            <p className="workflow-hint">
              仅登记支持 <code>IPX_TOOL_SECRET_*</code> 或 <code>IPX_MCP_TOKEN_*</code>；立即发现要求{" "}
              <code>IPX_MCP_TOKEN_*</code> 且服务可达。
            </p>
          </div>

          <div>
            <h4>MCP 端点</h4>
            <div className="document-list">
              {mcpEndpoints.length === 0 ? (
                <div className="doc-empty">还没有 MCP 端点</div>
              ) : (
                mcpEndpoints.map((endpoint) => (
                  <div key={endpoint.id} className="ds-row">
                    <div className="doc-info">
                      <strong>{endpoint.name}</strong>
                      <small>{endpoint.endpoint_url}</small>
                      <small>
                        {endpoint.protocol_version || "未探测"} · {endpoint.tool_count} 个工具 · 凭证{" "}
                        {endpoint.credential_configured ? "已配置" : "无"}
                      </small>
                      <small>
                        <span className={`run-status ${(endpoint.endpoint_health_status || "UNKNOWN").toLowerCase()}`}>
                          {endpoint.endpoint_health_status || "UNKNOWN"}
                        </span>{" "}
                        连续失败 {endpoint.endpoint_consecutive_failures}
                        {endpoint.circuit_open ? " · 熔断中" : ""}
                        {endpoint.endpoint_last_checked_at ? ` · ${formatDateTime(endpoint.endpoint_last_checked_at)}` : ""}
                      </small>
                      {endpoint.endpoint_last_error && <small className="ds-error">{endpoint.endpoint_last_error}</small>}
                    </div>
                    <div className="ds-actions">
                      <button className="button primary" type="button" onClick={() => void probeEndpoint(endpoint)}>
                        探测
                      </button>
                      <button className="button subtle" type="button" onClick={() => void syncEndpoint(endpoint)}>
                        同步工具
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>

        <h4 className="runs-heading">工具清单</h4>
        <div className="tool-list">
          {tools.length === 0 ? (
            <div className="doc-empty">还没有工具</div>
          ) : (
            tools.map((tool) => (
              <div key={tool.tool_id} className="tool-row">
                <div className="doc-info">
                  <strong>
                    {tool.name} <span className="tool-version">v{tool.version}</span>
                  </strong>
                  <small>{tool.description || "无描述"}</small>
                </div>
                <span className={`run-status ${tool.risk_level.toLowerCase()}`}>{tool.risk_level}</span>
                <span className="tool-meta">
                  {tool.transport}
                  {tool.remote_name ? ` · ${tool.remote_name}` : ""}
                </span>
                <span className="tool-meta">{tool.binding_count} 个绑定</span>
              </div>
            ))
          )}
        </div>

        <h4 className="runs-heading">Agent 工具绑定</h4>
        <div className="workflow-layout">
          <div>
            <details className="agent-create">
              <summary>新建 Agent</summary>
              <form className="workflow-form" onSubmit={createAgent}>
                <div className="ds-grid">
                  <label>
                    名称
                    <input name="name" required minLength={2} maxLength={120} placeholder="例如：政策助手" />
                  </label>
                  <label>
                    描述
                    <input name="description" maxLength={1000} placeholder="用途（可选）" />
                  </label>
                </div>
                <div className="workflow-actions">
                  <button className="button subtle" type="submit">
                    创建 Agent
                  </button>
                </div>
              </form>
            </details>

            <form className="workflow-form" onSubmit={bindTool}>
              <label>
                Agent
                <select value={selectedAgentId} onChange={(event) => setSelectedAgentId(event.target.value)}>
                  {agents.length === 0 && <option value="">还没有 Agent</option>}
                  {agents.map((agent) => (
                    <option key={agent.id} value={agent.id}>
                      {agent.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                工具
                <select name="tool_id" required defaultValue="">
                  <option value="" disabled>
                    选择工具
                  </option>
                  {tools.filter((tool) => tool.enabled).map((tool) => (
                    <option key={tool.tool_id} value={tool.tool_id}>
                      {tool.name} · {tool.risk_level}
                    </option>
                  ))}
                </select>
              </label>
              <div className="bind-checks">
                <label>
                  <input type="checkbox" name="enabled" defaultChecked /> 启用
                </label>
                <label>
                  <input type="checkbox" name="requires_approval" /> 需要审批
                </label>
              </div>
              <div className="workflow-actions">
                <button className="button primary" type="submit" disabled={!selectedAgentId}>
                  绑定 / 更新
                </button>
              </div>
            </form>
          </div>

          <div>
            <h4>当前绑定</h4>
            <div className="document-list">
              {selectedAgentId === "" ? (
                <div className="doc-empty">先创建一个 Agent</div>
              ) : agentTools.length === 0 ? (
                <div className="doc-empty">该 Agent 还没有绑定工具</div>
              ) : (
                agentTools.map((item) => (
                  <div key={item.tool_id} className="tool-row">
                    <div className="doc-info">
                      <strong>{item.name}</strong>
                      <small>{item.description || item.transport}</small>
                    </div>
                    <span className={`run-status ${item.risk_level.toLowerCase()}`}>{item.risk_level}</span>
                    <span className="tool-meta">
                      {item.enabled ? "启用" : "停用"}
                      {item.requires_approval ? " · 需审批" : ""}
                    </span>
                    <button
                      className="button subtle"
                      type="button"
                      disabled={!item.enabled}
                      onClick={() => void disableBinding(item)}
                    >
                      停用
                    </button>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </section>

      <section className="panel workflow-panel" hidden={visibleModule !== "approvals"}>
        <div className="panel-head">
          <div>
            <h3>审批中心</h3>
            <p>高风险工具调用的审批、执行结果与飞书回传状态。</p>
          </div>
          <div className="ds-actions">
            <span className="count">{pendingApprovals.length} 待审批</span>
            <button
              className="button subtle"
              type="button"
              onClick={() =>
                void Promise.all([loadApprovals(), loadExecutions()]).catch((error: unknown) =>
                  notify(error instanceof Error ? error.message : "刷新失败"),
                )
              }
            >
              刷新
            </button>
          </div>
        </div>

        <h4>待我审批</h4>
        <div className="document-list">
          {pendingApprovals.length === 0 ? (
            <div className="doc-empty">没有待审批请求</div>
          ) : (
            pendingApprovals.map((approval) => (
              <div key={approval.id} className="approval-card">
                <div className="approval-main">
                  <div className="doc-info">
                    <strong>
                      {approval.tool_name}{" "}
                      <span className={`run-status ${(approval.risk_level || "").toLowerCase()}`}>
                        {approval.risk_level || "UNKNOWN"}
                      </span>
                    </strong>
                    <small>
                      申请人 {userLabel(approval.requested_by, approval.requested_email)} · 指定审批人{" "}
                      {userLabel(approval.approver_user_id, approval.approver_email)}
                    </small>
                    <small>
                      提交 {formatDateTime(approval.created_at)} · 截止 {formatDateTime(approval.expires_at)} · 飞书{" "}
                      {feishuDelivery(approval)}
                    </small>
                    <details>
                      <summary>参数</summary>
                      <pre className="approval-pre">{JSON.stringify(approval.arguments, null, 2)}</pre>
                    </details>
                  </div>
                  <div className="approval-actions">
                    <input
                      value={approvalReasons[approval.id] ?? ""}
                      placeholder="拒绝原因（可选）"
                      onChange={(event) =>
                        setApprovalReasons((current) => ({ ...current, [approval.id]: event.target.value }))
                      }
                    />
                    <div className="ds-actions">
                      <button className="button primary" type="button" onClick={() => void decideApproval(approval, "approved")}>
                        批准
                      </button>
                      <button className="button subtle" type="button" onClick={() => void decideApproval(approval, "rejected")}>
                        拒绝
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            ))
          )}
        </div>

        <div className="workflow-layout">
          <div>
            <h4 className="runs-heading">审批记录</h4>
            <div className="document-list">
              {approvals.length === 0 ? (
                <div className="doc-empty">还没有审批记录</div>
              ) : (
                approvals.map((approval) => (
                  <div key={approval.id} className="tool-row">
                    <div className="doc-info">
                      <strong>
                        {approval.tool_name}{" "}
                        <span className={`run-status ${approval.status}`}>{approval.status}</span>
                      </strong>
                      <small>
                        {userLabel(approval.requested_by, approval.requested_email)} → {resolverLabel(approval)} ·{" "}
                        {formatDateTime(approval.created_at)}
                      </small>
                      <small>
                        执行 {approval.execution_status || "-"} · 飞书 {feishuDelivery(approval)}
                      </small>
                      {approval.reason && <small>原因：{approval.reason}</small>}
                      {approval.execution_error && <small className="ds-error">{approval.execution_error}</small>}
                    </div>
                    <span className={`run-status ${(approval.risk_level || "").toLowerCase()}`}>
                      {approval.risk_level || "-"}
                    </span>
                    <span className="tool-meta">{approval.execution_status || "-"}</span>
                    <details>
                      <summary>结果</summary>
                      <pre className="approval-pre">{JSON.stringify(approval.execution_result ?? {}, null, 2)}</pre>
                    </details>
                  </div>
                ))
              )}
            </div>
          </div>

          <div>
            <div className="history-heading"><h4 className="runs-heading">执行记录</h4>{executions.length > 4 && <button className="button subtle history-toggle" type="button" onClick={() => setShowAllExecutions((value) => !value)}>{showAllExecutions ? "收起" : `查看全部 ${executions.length} 条`}</button>}</div>
            <div className={`document-list compact-history ${showAllExecutions ? "expanded" : ""}`}>
              {executions.length === 0 ? (
                <div className="doc-empty">还没有工具执行记录</div>
              ) : (
                (showAllExecutions ? executions : executions.slice(0, 4)).map((execution) => (
                  <div key={execution.id} className="tool-row">
                    <div className="doc-info">
                      <strong>
                        {execution.tool_name}{" "}
                        <span className={`run-status ${execution.status}`}>{execution.status}</span>
                      </strong>
                      <small>
                        {formatDateTime(execution.created_at)} · {execution.duration_ms ?? "-"}ms ·{" "}
                        {execution.endpoint_url || execution.transport || "-"}
                      </small>
                      {execution.error && <small className="ds-error">{execution.error}</small>}
                    </div>
                    <span className="tool-meta">{execution.tool_version || "-"}</span>
                    <span className="tool-meta">{execution.agent_id ? shortId(execution.agent_id) : "-"}</span>
                    <details>
                      <summary>结果</summary>
                      <pre className="approval-pre">{JSON.stringify(execution.result ?? {}, null, 2)}</pre>
                    </details>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </section>

      <section className="panel workflow-panel" hidden={visibleModule !== "context"}>
        <div className="panel-head">
          <div>
            <h3>上下文事实</h3>
            <p>时序事实、as_of 历史查询、实体别名与人工合并。</p>
          </div>
          <button
            className="button subtle"
            type="button"
            onClick={() =>
              void Promise.all([loadFacts(factFilters), loadEntities(entityQuery)]).catch((error: unknown) =>
                notify(error instanceof Error ? error.message : "刷新失败"),
              )
            }
          >
            刷新
          </button>
        </div>

        <form className="workflow-form" onSubmit={searchFacts}>
          <div className="fact-filters">
            <label>
              实体
              <input
                value={factFilters.entity}
                onChange={(event) => setFactFilters((current) => ({ ...current, entity: event.target.value }))}
                placeholder="例如：IPX 项目"
              />
            </label>
            <label>
              谓词
              <input
                value={factFilters.predicate}
                onChange={(event) => setFactFilters((current) => ({ ...current, predicate: event.target.value }))}
                placeholder="RESPONSIBLE_FOR"
              />
            </label>
            <label>
              as_of
              <input
                type="date"
                value={factFilters.as_of}
                onChange={(event) => setFactFilters((current) => ({ ...current, as_of: event.target.value }))}
              />
            </label>
            <div className="ds-actions">
              <button className="button primary" type="submit">
                查询
              </button>
              <button className="button subtle" type="button" onClick={() => void clearFactFilters()}>
                清除
              </button>
            </div>
          </div>
        </form>

        <div className="workflow-layout">
          <div>
            <h4>
              事实 <span className="count">{facts.length}</span>
            </h4>
            <div className="document-list">
              {facts.length === 0 ? (
                <div className="doc-empty">没有符合条件的事实</div>
              ) : (
                facts.map((fact) => (
                  <div key={fact.id} className="tool-row">
                    <div className="doc-info">
                      <strong>
                        {fact.subject} {predicateLabel(fact.predicate)} {fact.object || ""}
                      </strong>
                      <small>
                        {formatDate(fact.valid_from)} 起
                        {fact.valid_to ? ` · ${formatDate(fact.valid_to)} 止` : ""} · {fact.status} · 置信度{" "}
                        {fact.confidence.toFixed(2)}
                      </small>
                      <small>
                        {fact.evidence
                          .map((item) => `${item.filename}${pageLabel(item.page_start, item.page_end)}`)
                          .join("；") || "无证据"}
                      </small>
                    </div>
                    <span className={`run-status ${fact.status}`}>{fact.status}</span>
                    <span className="tool-meta">{fact.predicate}</span>
                    <details>
                      <summary>证据</summary>
                      <pre className="approval-pre">{JSON.stringify(fact.evidence, null, 2)}</pre>
                    </details>
                  </div>
                ))
              )}
            </div>
          </div>

          <div>
            <h4>实体与别名</h4>
            <form className="inline-form" onSubmit={searchEntities}>
              <input
                value={entityQuery}
                onChange={(event) => setEntityQuery(event.target.value)}
                placeholder="搜索实体或别名"
              />
              <button className="button subtle" type="submit">
                搜索
              </button>
            </form>
            <div className="document-list entity-list">
              {entities.length === 0 ? (
                <div className="doc-empty">没有实体</div>
              ) : (
                entities.map((entity) => (
                  <button
                    key={entity.id}
                    type="button"
                    className={`entity-row${selectedEntityId === entity.id ? " selected" : ""}`}
                    onClick={() => {
                      setSelectedEntityId(entity.id);
                      setMergeSourceId("");
                    }}
                  >
                    <span className="doc-info">
                      <strong>{entity.name}</strong>
                      <small>
                        {entity.type} · {entity.aliases.length} 个别名
                      </small>
                    </span>
                  </button>
                ))
              )}
            </div>
            {selectedEntity && (
              <div className="entity-detail">
                <h5>{selectedEntity.name}</h5>
                <p className="workflow-hint">
                  {selectedEntity.aliases.length
                    ? `别名：${selectedEntity.aliases.join("、")}`
                    : "暂无别名"}
                </p>
                <form className="inline-form" onSubmit={addAlias}>
                  <input
                    value={aliasInput}
                    onChange={(event) => setAliasInput(event.target.value)}
                    placeholder="新增别名"
                  />
                  <button className="button subtle" type="submit" disabled={!aliasInput.trim()}>
                    添加
                  </button>
                </form>
                <form className="workflow-form" onSubmit={mergeSelectedEntity}>
                  <label>
                    合并源实体
                    <select value={mergeSourceId} onChange={(event) => setMergeSourceId(event.target.value)}>
                      <option value="">选择要合并的实体</option>
                      {entities
                        .filter((entity) => entity.id !== selectedEntity.id)
                        .map((entity) => (
                          <option key={entity.id} value={entity.id}>
                            {entity.name}
                          </option>
                        ))}
                    </select>
                  </label>
                  <div className="workflow-actions">
                    <button className="button subtle" type="submit" disabled={!mergeSourceId}>
                      合并到「{selectedEntity.name}」
                    </button>
                  </div>
                </form>
                <p className="workflow-hint">合并会把源实体的事实、文档关联和别名迁到目标，并删除源实体。</p>
              </div>
            )}
          </div>
        </div>
      </section>

      <section className="panel workflow-panel" hidden={visibleModule !== "oauth"}>
        <div className="panel-head">
          <div>
            <h3>OAuth 连接</h3>
            <p>GitHub、Google、飞书的授权码流程；凭据只引用环境变量。</p>
          </div>
          <button
            className="button subtle"
            type="button"
            onClick={() =>
              void loadOAuthConnections().catch((error: unknown) =>
                notify(error instanceof Error ? error.message : "刷新失败"),
              )
            }
          >
            刷新
          </button>
        </div>

        <p className="workflow-hint">
          回调地址：<code>{`${window.location.origin}/api/oauth/callback`}</code>，需在对应平台的应用设置中登记。
        </p>

        <div className="workflow-layout">
          <div>
            <form className="workflow-form" onSubmit={createOAuthConnection}>
              <label>
                Provider
                <select
                  value={oauthForm.provider}
                  onChange={(event) =>
                    updateOAuthForm({ provider: event.target.value as "github" | "google" | "feishu" })
                  }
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
                  minLength={1}
                  maxLength={120}
                  placeholder="例如：GitHub 只读"
                />
              </label>
              <div className="ds-grid">
                <label>
                  Client ID 环境变量
                  <input
                    value={oauthForm.client_id_env}
                    onChange={(event) =>
                      updateOAuthForm({ client_id_env: event.target.value.toUpperCase() })
                    }
                    required
                    pattern="[A-Z][A-Z0-9_]{2,80}"
                    title="只填环境变量名，例如 GITHUB_CLIENT_ID"
                    aria-invalid={Boolean(oauthForm.client_id_env) && !oauthClientIdValid}
                    placeholder={`${oauthEnvPrefix}_CLIENT_ID`}
                  />
                  {oauthForm.client_id_env && !oauthClientIdValid && (
                    <span className="field-error">
                      只能填大写环境变量名，例如 {oauthEnvPrefix}_CLIENT_ID
                    </span>
                  )}
                </label>
                <label>
                  Client Secret 环境变量
                  <input
                    value={oauthForm.client_secret_env}
                    onChange={(event) =>
                      updateOAuthForm({ client_secret_env: event.target.value.toUpperCase() })
                    }
                    required
                    pattern="[A-Z][A-Z0-9_]{2,80}"
                    title="只填环境变量名，例如 GITHUB_CLIENT_SECRET"
                    aria-invalid={Boolean(oauthForm.client_secret_env) && !oauthClientSecretValid}
                    placeholder={`${oauthEnvPrefix}_CLIENT_SECRET`}
                  />
                  {oauthForm.client_secret_env && !oauthClientSecretValid && (
                    <span className="field-error">
                      只能填大写环境变量名，例如 {oauthEnvPrefix}_CLIENT_SECRET
                    </span>
                  )}
                </label>
              </div>
              <p className="workflow-hint oauth-env-hint">
                这里填的是环境变量名，不是 Client ID / Secret 本身。实际凭据要配置在 API 容器的环境变量里。
              </p>
              <label>
                Scopes
                <input
                  value={oauthForm.scopes}
                  onChange={(event) => updateOAuthForm({ scopes: event.target.value })}
                  placeholder="repo read:user（可留空）"
                />
              </label>
              <div className="workflow-actions">
                <button className="button primary" type="submit" disabled={!oauthFormValid}>
                  创建连接
                </button>
              </div>
            </form>
            <p className="workflow-hint">
              只保存环境变量名，不保存凭据明文；token 以 IPX_SECRET_KEY 派生的密文存储。
            </p>
          </div>

          <div>
            <h4>已配置连接</h4>
            <div className="document-list">
              {oauthConnections.length === 0 ? (
                <div className="doc-empty">还没有 OAuth 连接</div>
              ) : (
                oauthConnections.map((connection) => (
                  <div key={connection.id} className="ds-row">
                    <div className="doc-info">
                      <strong>
                        {connection.name}{" "}
                        <span className={`run-status ${connection.status}`}>{connection.status}</span>
                      </strong>
                      <small>
                        {connection.provider} · {connection.client_id_env} / {connection.client_secret_env}
                      </small>
                      <small>
                        Scopes {connection.scopes || "-"} · 过期 {formatDateTime(connection.expires_at)}
                      </small>
                      {connection.last_error && <small className="ds-error">{connection.last_error}</small>}
                    </div>
                    <div className="ds-actions">
                      <button className="button primary" type="button" onClick={() => void authorizeOAuth(connection)}>
                        授权
                      </button>
                      <button
                        className="button subtle"
                        type="button"
                        disabled={connection.status !== "connected"}
                        onClick={() => void refreshOAuth(connection)}
                      >
                        刷新
                      </button>
                      <button className="button subtle" type="button" onClick={() => void removeOAuth(connection)}>
                        删除
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </section>

      <section className="panel workflow-panel" hidden={visibleModule !== "usage"}>
        <div className="panel-head">
          <div>
            <h3>模型用量</h3>
            <p>按租户统计 LLM 调用、token 与耗时。</p>
          </div>
          <div className="ds-actions">
            <select
              className="usage-days"
              value={usageDays}
              onChange={(event) => void changeUsageDays(Number(event.target.value))}
            >
              <option value={7}>近 7 天</option>
              <option value={14}>近 14 天</option>
              <option value={30}>近 30 天</option>
              <option value={90}>近 90 天</option>
            </select>
            <button
              className="button subtle"
              type="button"
              onClick={() =>
                void loadModelUsage(usageDays).catch((error: unknown) =>
                  notify(error instanceof Error ? error.message : "刷新失败"),
                )
              }
            >
              刷新
            </button>
          </div>
        </div>

        {usage === null ? (
          <div className="doc-empty">加载中…</div>
        ) : (
          <>
            <div className="usage-metrics">
              <div className="usage-metric">
                <span>总调用</span>
                <strong>{usage.total_calls.toLocaleString()}</strong>
              </div>
              <div className="usage-metric">
                <span>输入 tokens</span>
                <strong>{usage.total_prompt_tokens.toLocaleString()}</strong>
              </div>
              <div className="usage-metric">
                <span>输出 tokens</span>
                <strong>{usage.total_completion_tokens.toLocaleString()}</strong>
              </div>
              <div className="usage-metric">
                <span>平均耗时</span>
                <strong>{usageAvgLatency} ms</strong>
              </div>
            </div>

            <div className="usage-list">
              {usage.items.length === 0 ? (
                <div className="doc-empty">所选时间范围内没有模型调用</div>
              ) : (
                usage.items.map((item) => {
                  const tokens = item.prompt_tokens + item.completion_tokens;
                  const share = usageTotalTokens > 0 ? Math.round((tokens / usageTotalTokens) * 100) : 0;
                  return (
                    <div key={`${item.purpose}-${item.model}`} className="usage-row">
                      <div className="doc-info">
                        <strong>
                          {purposeLabel(item.purpose)}{" "}
                          <span className="tool-version">{item.model || "unknown"}</span>
                        </strong>
                        <small>
                          {item.calls} 次调用 · 成功 {item.ok_calls} · 平均{" "}
                          {Math.round(item.latency_ms / Math.max(item.calls, 1))}ms
                        </small>
                        <div className="usage-bar" aria-label={`token 占比 ${share}%`}>
                          <span style={{ width: `${share}%` }} />
                        </div>
                      </div>
                      <span className="tool-meta">{item.prompt_tokens.toLocaleString()} in</span>
                      <span className="tool-meta">{item.completion_tokens.toLocaleString()} out</span>
                      <span className="tool-meta">{share}%</span>
                    </div>
                  );
                })
              )}
            </div>
          </>
        )}
      </section>

      <section className="panel workflow-panel" hidden={visibleModule !== "skills"}>
        <div className="panel-head">
          <div>
            <h3>技能管理</h3>
            <p>租户级技能、作用域、版本历史、回滚与命中预览。</p>
          </div>
          <div className="ds-actions">
            <span className={`run-status ${skillMasterEnabled ? "connected" : "unknown"}`}>
              总开关 {skillMasterEnabled ? "开" : "关"}
            </span>
            <button className="button subtle" type="button" onClick={() => void exportSkills()}>
              导出
            </button>
            <button
              className="button subtle"
              type="button"
              onClick={() =>
                void loadSkills().catch((error: unknown) =>
                  notify(error instanceof Error ? error.message : "刷新失败"),
                )
              }
            >
              刷新
            </button>
          </div>
        </div>

        <div className="workflow-layout">
          <div>
            <h4>{editingSkillId ? "编辑技能" : "新建技能"}</h4>
            <form className="workflow-form" onSubmit={saveSkill}>
              <div className="ds-grid">
                <label>
                  名称
                  <input
                    value={skillForm.name}
                    onChange={(event) => updateSkillForm({ name: event.target.value })}
                    required
                    minLength={2}
                    maxLength={120}
                    placeholder="policy-answer"
                  />
                </label>
                <label>
                  作用域
                  <select
                    value={skillForm.scope}
                    onChange={(event) => updateSkillForm({ scope: event.target.value as SkillScope })}
                  >
                    {(Object.keys(SKILL_SCOPE_LABELS) as SkillScope[]).map((scope) => (
                      <option key={scope} value={scope}>
                        {SKILL_SCOPE_LABELS[scope]}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <label>
                描述
                <input
                  value={skillForm.description}
                  onChange={(event) => updateSkillForm({ description: event.target.value })}
                  maxLength={500}
                  placeholder="用于词法匹配的触发描述"
                />
              </label>
              {skillForm.scope === "agent" && (
                <label>
                  Agent
                  <select
                    value={skillForm.agent_id}
                    onChange={(event) => updateSkillForm({ agent_id: event.target.value })}
                    required
                  >
                    <option value="" disabled>
                      选择 Agent
                    </option>
                    {agents.map((agent) => (
                      <option key={agent.id} value={agent.id}>
                        {agent.name}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {skillForm.scope === "department" && (
                <label>
                  部门
                  <select
                    value={skillForm.department_id}
                    onChange={(event) => updateSkillForm({ department_id: event.target.value })}
                    required
                  >
                    <option value="" disabled>
                      选择部门
                    </option>
                    {skillDepartments.map((department) => (
                      <option key={department.id} value={department.id}>
                        {department.name}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {skillForm.scope === "personal" && (
                <p className="workflow-hint">个人技能归属于当前管理员账户。</p>
              )}
              <label>
                内容
                <textarea
                  className="skill-content"
                  rows={9}
                  required
                  value={skillForm.content}
                  onChange={(event) => updateSkillForm({ content: event.target.value })}
                  placeholder="# 回答规范&#10;&#10;- 先给结论&#10;- 数字必须与原文一致"
                />
              </label>
              <div className="ds-grid">
                <label>
                  状态
                  <select
                    value={skillForm.status}
                    onChange={(event) => updateSkillForm({ status: event.target.value as SkillStatus })}
                  >
                    {(Object.keys(SKILL_STATUS_LABELS) as SkillStatus[]).map((status) => (
                      <option key={status} value={status}>
                        {SKILL_STATUS_LABELS[status]}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  变更说明
                  <input
                    value={skillForm.change_note}
                    onChange={(event) => updateSkillForm({ change_note: event.target.value })}
                    maxLength={500}
                    placeholder="例如：增加表格规则"
                  />
                </label>
              </div>
              <div className="bind-checks">
                <label>
                  <input
                    type="checkbox"
                    checked={skillForm.enabled}
                    onChange={(event) => updateSkillForm({ enabled: event.target.checked })}
                  />{" "}
                  启用
                </label>
              </div>
              <div className="workflow-actions">
                <button className="button primary" type="submit">
                  {editingSkillId ? "保存新版本" : "创建技能"}
                </button>
                {editingSkillId && (
                  <button className="button subtle" type="button" onClick={resetSkillForm}>
                    取消编辑
                  </button>
                )}
              </div>
            </form>
          </div>

          <div>
            <h4>
              技能列表 <span className="count">{skills.length}</span>
            </h4>
            <div className="document-list">
              {skills.length === 0 ? (
                <div className="doc-empty">还没有技能</div>
              ) : (
                skills.map((skill) => (
                  <div key={skill.id} className="ds-row">
                    <div className="doc-info">
                      <strong>
                        {skill.name}{" "}
                        <span className={`run-status ${skill.status}`}>{SKILL_STATUS_LABELS[skill.status]}</span>
                      </strong>
                      <small>
                        {SKILL_SCOPE_LABELS[skill.scope]} · v{skill.version} · {skill.enabled ? "启用" : "停用"} ·{" "}
                        {skill.source}
                      </small>
                      <small>
                        {skill.scope === "personal"
                          ? skill.owner_email || "个人"
                          : skill.scope === "agent"
                            ? skill.agent_name || "Agent"
                            : skill.scope === "department"
                              ? skill.department_name || "部门"
                              : "全租户"}
                      </small>
                      <small>{skill.description || "无描述"}</small>
                    </div>
                    <div className="ds-actions">
                      <button className="button subtle" type="button" onClick={() => void startEditSkill(skill)}>
                        编辑
                      </button>
                      <button className="button subtle" type="button" onClick={() => void showSkillVersions(skill)}>
                        历史
                      </button>
                      <button className="button subtle" type="button" onClick={() => void toggleSkill(skill)}>
                        {skill.enabled ? "停用" : "启用"}
                      </button>
                      <button className="button subtle" type="button" onClick={() => void deleteSkill(skill)}>
                        删除
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>

        <div className="workflow-layout">
          <div>
            <h4 className="runs-heading">
              版本历史{selectedSkill ? ` · ${selectedSkill.name}` : ""}
            </h4>
            <div className="document-list">
              {selectedSkillId === "" ? (
                <div className="doc-empty">选择一个技能查看版本。</div>
              ) : skillVersions.length === 0 ? (
                <div className="doc-empty">暂无版本记录。</div>
              ) : (
                skillVersions.map((version) => (
                  <div key={version.id} className="ds-run">
                    <div className="ds-run-head">
                      <span className={`run-status ${version.status}`}>
                        v{version.version} · {SKILL_STATUS_LABELS[version.status]}
                      </span>
                      <small>{formatDateTime(version.created_at)}</small>
                    </div>
                    <div className="ds-run-metrics">{version.change_note || "无变更说明"}</div>
                    <div className="ds-actions">
                      <button
                        className="button subtle"
                        type="button"
                        disabled={version.version === selectedSkill?.version}
                        onClick={() => void rollbackSkillVersion(version.version)}
                      >
                        回滚到此版本
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          <div>
            <h4 className="runs-heading">匹配预览</h4>
            <form className="inline-form" onSubmit={runSkillPreview}>
              <input
                value={previewQuestion}
                onChange={(event) => setPreviewQuestion(event.target.value)}
                placeholder="输入问题，预览会命中哪些技能"
                required
              />
              <button className="button subtle" type="submit">
                预览
              </button>
            </form>
            {skillPreview === null ? (
              <div className="doc-empty">还没有预览结果</div>
            ) : (
              <div className="document-list">
                <small className="workflow-hint">
                  总开关 {skillPreview.master_enabled ? "已开启" : "已关闭"} · 命中 {skillPreview.matches.length}
                </small>
                {skillPreview.matches.map((match) => (
                  <div key={match.id} className="tool-row">
                    <div className="doc-info">
                      <strong>{match.name}</strong>
                      <small>
                        {SKILL_SCOPE_LABELS[match.scope]} · v{match.version} · {match.description || "无描述"}
                      </small>
                    </div>
                    <span className="tool-meta">score {match.score}</span>
                  </div>
                ))}
              </div>
            )}

            <details className="agent-create">
              <summary>导入技能 JSON</summary>
              <textarea
                className="skill-import"
                rows={6}
                value={importJson}
                onChange={(event) => setImportJson(event.target.value)}
                placeholder='粘贴导出内容：{"skills":[...]}'
              />
              <div className="workflow-actions">
                <button className="button subtle" type="button" onClick={() => void importSkills()}>
                  导入
                </button>
              </div>
            </details>
          </div>
        </div>
      </section>

      <section className="panel workflow-panel" hidden={visibleModule !== "autonomy"}>
        <div className="panel-head">
          <div>
            <h3>Autonomy</h3>
            <p>定时执行 Agent 知识任务；v1 不启用浏览器、终端或沙箱工具。</p>
          </div>
          <button
            className="button subtle"
            type="button"
            onClick={() =>
              void loadSchedules().catch((error: unknown) =>
                notify(error instanceof Error ? error.message : "刷新失败"),
              )
            }
          >
            刷新
          </button>
        </div>

        <div className="workflow-layout">
          <div>
            <h4>新建定时任务</h4>
            <form className="workflow-form" onSubmit={createSchedule}>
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
                  <select
                    value={scheduleForm.agent_id}
                    onChange={(event) => updateScheduleForm({ agent_id: event.target.value })}
                    required
                  >
                    <option value="" disabled>
                      选择 Agent
                    </option>
                    {agents.map((agent) => (
                      <option key={agent.id} value={agent.id}>
                        {agent.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  知识库
                  <select
                    value={scheduleForm.knowledge_base_id}
                    onChange={(event) => updateScheduleForm({ knowledge_base_id: event.target.value })}
                    required
                  >
                    <option value="" disabled>
                      选择知识库
                    </option>
                    {knowledgeBases.map((kb) => (
                      <option key={kb.id} value={kb.id}>
                        {kb.name}
                      </option>
                    ))}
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
                    onChange={(event) =>
                      updateScheduleForm({ interval_seconds: Number(event.target.value) })
                    }
                    required
                  />
                </label>
                <label>
                  最大工具风险
                  <select
                    value={scheduleForm.max_risk_level}
                    onChange={(event) =>
                      updateScheduleForm({
                        max_risk_level: event.target.value as "LOW" | "MEDIUM" | "HIGH" | "CRITICAL",
                      })
                    }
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
                  <input
                    type="checkbox"
                    checked={scheduleForm.enabled}
                    onChange={(event) => updateScheduleForm({ enabled: event.target.checked })}
                  />{" "}
                  启用
                </label>
              </div>
              <div className="workflow-actions">
                <button className="button primary" type="submit">
                  创建定时任务
                </button>
              </div>
            </form>
            <p className="workflow-hint">
              定时运行仍走正常 Agent 链路；高风险工具需要审批，不会被自动批准。
            </p>
          </div>

          <div>
            <h4>
              定时任务 <span className="count">{schedules.length}</span>
            </h4>
            <div className="document-list">
              {schedules.length === 0 ? (
                <div className="doc-empty">还没有定时任务</div>
              ) : (
                schedules.map((schedule) => (
                  <div key={schedule.id} className="ds-row">
                    <div className="doc-info">
                      <strong>
                        {schedule.name}{" "}
                        <span className={`run-status ${schedule.enabled ? "active" : "paused"}`}>
                          {schedule.enabled ? "启用" : "暂停"}
                        </span>
                      </strong>
                      <small>
                        {schedule.agent_name || "Agent"} · {schedule.knowledge_base_name || "知识库"} · 每{" "}
                        {schedule.interval_seconds}s · ≤{schedule.max_risk_level}
                      </small>
                      <small>
                        工具：{schedule.allowed_tools.length ? schedule.allowed_tools.join(", ") : "风险上限内全部"}
                      </small>
                      <small>
                        下次 {formatDateTime(schedule.next_run_at)} · 上次{" "}
                        {formatDateTime(schedule.last_run_at)}
                        {schedule.last_run_id ? ` · run ${shortId(schedule.last_run_id)}` : ""}
                      </small>
                      <small>{schedule.question}</small>
                      {schedule.last_error && <small className="ds-error">{schedule.last_error}</small>}
                    </div>
                    <div className="ds-actions">
                      <button className="button primary" type="button" onClick={() => void runScheduleNow(schedule)}>
                        运行一次
                      </button>
                      <button className="button subtle" type="button" onClick={() => void toggleSchedule(schedule)}>
                        {schedule.enabled ? "暂停" : "启用"}
                      </button>
                      <button className="button subtle" type="button" onClick={() => void deleteSchedule(schedule)}>
                        删除
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </section>

      <section className="panel workflow-panel" hidden={visibleModule !== "delegation"}>
        <div className="panel-head">
          <div>
            <h3>Agent 委派</h3>
            <p>
              父 Agent 显式委派目标 Agent；子运行固定 restricted 沙箱：风险上限 MEDIUM、排除需审批工具，并受工具调用预算与结果大小限制。
            </p>
          </div>
          <button
            className="button subtle"
            type="button"
            onClick={() =>
              void loadDelegations().catch((error: unknown) =>
                notify(error instanceof Error ? error.message : "刷新失败"),
              )
            }
          >
            刷新
          </button>
        </div>

        <div className="workflow-layout">
          <div>
            <h4>发起委派</h4>
            <form className="workflow-form" onSubmit={delegateToAgent}>
              <div className="ds-grid">
                <label>
                  父 Agent
                  <select
                    value={delegationForm.parent_agent_id}
                    onChange={(event) => updateDelegationForm({ parent_agent_id: event.target.value })}
                    required
                  >
                    <option value="" disabled>
                      选择父 Agent
                    </option>
                    {agents.map((agent) => (
                      <option key={agent.id} value={agent.id}>
                        {agent.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  目标 Agent
                  <select
                    value={delegationForm.target_agent_id}
                    onChange={(event) => updateDelegationForm({ target_agent_id: event.target.value })}
                    required
                  >
                    <option value="" disabled>
                      选择目标 Agent
                    </option>
                    {agents.map((agent) => (
                      <option key={agent.id} value={agent.id}>
                        {agent.name}
                      </option>
                    ))}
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
                  <option value="" disabled>
                    选择知识库
                  </option>
                  {knowledgeBases.map((kb) => (
                    <option key={kb.id} value={kb.id}>
                      {kb.name}
                    </option>
                  ))}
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
              <div className="workflow-actions">
                <button className="button primary" type="submit">
                  发起委派
                </button>
              </div>
            </form>
            <p className="workflow-hint">
              子运行不会继承父 Agent 的高风险工具；需要人工审批的工具在子运行中不可用，父运行只记录编排结果。
            </p>
          </div>

          <div>
            <h4>
              委派记录 <span className="count">{delegations.length}</span>
            </h4>
            <div className="document-list">
              {delegations.length === 0 ? (
                <div className="doc-empty">还没有委派记录</div>
              ) : (
                delegations.map((item) => (
                  <div key={item.id} className="ds-row">
                    <div className="doc-info">
                      <strong>
                        {item.parent_agent_name || "父 Agent"} → {item.target_agent_name || "目标 Agent"}{" "}
                        <span className={`run-status ${item.status}`}>{item.status}</span>
                      </strong>
                      <small>
                        深度 {item.child_delegation_depth ?? "-"} · {item.child_sandbox_profile || "standard"} ·{" "}
                        {item.duration_ms ?? 0}ms · {formatDateTime(item.created_at)}
                      </small>
                      <small>
                        parent {shortId(item.parent_run_id)} · child {shortId(item.child_run_id)}
                      </small>
                      <small>{item.question}</small>
                      {item.answer && <small>答案：{item.answer.slice(0, 200)}</small>}
                      {item.error && <small className="ds-error">{item.error}</small>}
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </section>

      <section className="panel workflow-panel" hidden={visibleModule !== "learning"}>
        <div className="panel-head">
          <div>
            <h3>Learning Loop</h3>
            <p>从完成的 Agent 运行提炼候选技能，静态评测后由管理员发布。</p>
          </div>
          <button
            className="button subtle"
            type="button"
            onClick={() =>
              void loadLearningCandidates().catch((error: unknown) =>
                notify(error instanceof Error ? error.message : "刷新失败"),
              )
            }
          >
            刷新
          </button>
        </div>

        <form className="inline-form" onSubmit={createLearningCandidate}>
          <input
            value={learningRunId}
            onChange={(event) => setLearningRunId(event.target.value)}
            placeholder="Agent run UUID，从一次已完成的运行生成候选"
            required
          />
          <button className="button subtle" type="submit">
            生成候选
          </button>
        </form>

        <div className="document-list">
          {learningCandidates.length === 0 ? (
            <div className="doc-empty">还没有学习候选</div>
          ) : (
            learningCandidates.map((candidate) => (
              <div key={candidate.id} className="ds-row">
                <div className="doc-info">
                  <strong>
                    {candidate.name}{" "}
                    <span className={`run-status ${candidate.status}`}>{candidate.status}</span>
                  </strong>
                  <small>
                    score {candidate.score.toFixed(2)} · {candidate.agent_name || "无 Agent"} · run{" "}
                    {shortId(candidate.run_id)}
                  </small>
                  <small>{candidate.description}</small>
                  <small>
                    路径 {(candidate.evaluation?.tool_sequence ?? []).join(" → ") || "-"}
                  </small>
                  {candidate.review_reason && <small>审核：{candidate.review_reason}</small>}
                  {candidate.published_skill_id && (
                    <small>已发布技能 {shortId(candidate.published_skill_id)}</small>
                  )}
                  <details>
                    <summary>候选内容</summary>
                    <pre className="approval-pre">{candidate.content}</pre>
                  </details>
                </div>
                <div className="ds-actions">
                  <button
                    className="button subtle"
                    type="button"
                    onClick={() => void evaluateLearningCandidate(candidate)}
                  >
                    评测
                  </button>
                  {candidate.status === "evaluated" && (
                    <button
                      className="button primary"
                      type="button"
                      onClick={() => void decideLearningCandidate(candidate, "approved")}
                    >
                      批准发布
                    </button>
                  )}
                  {candidate.status !== "published" && (
                    <button
                      className="button subtle"
                      type="button"
                      onClick={() => void decideLearningCandidate(candidate, "rejected")}
                    >
                      拒绝
                    </button>
                  )}
                </div>
              </div>
            ))
          )}
        </div>
      </section>

      <section className="panel workflow-panel" hidden={visibleModule !== "workflows"}>
        <div className="panel-head">
          <div>
            <h3>工作流 Studio</h3>
            <p>定义、发布并运行受支持的 DAG 节点；每个已发布版本不可变。</p>
          </div>
          <button className="button subtle" type="button" onClick={() => void loadWorkflows().catch((error: unknown) => notify(error instanceof Error ? error.message : "刷新失败"))}>
            刷新
          </button>
        </div>

        <div className="workflow-layout wf-wide">
          <div>
            <form id="workflow-create-form" className="workflow-form" onSubmit={createWorkflow}>
              <label>
                工作流名称
                <input name="name" required minLength={2} maxLength={160} placeholder="例如：销售数据汇总" />
              </label>
              <label>
                描述
                <input name="description" maxLength={1000} placeholder="流程用途" />
              </label>
              <label>
                流程画布
                <WorkflowCanvas
                  value={definition}
                  onChange={setDefinition}
                  knowledgeBases={knowledgeBases}
                />
              </label>
              <details className="wf-json">
                <summary>查看当前定义 JSON</summary>
                <pre>{definition}</pre>
              </details>
              <div className="workflow-actions">
                <button className="button primary" type="submit">
                  创建并发布版本
                </button>
                <button
                  className="button subtle"
                  type="button"
                  onClick={() => {
                    try {
                      readDefinition();
                      notify("JSON 格式有效；保存时服务器还会校验 DAG 依赖与节点配置");
                    } catch (error) {
                      notify(`定义无效：${error instanceof Error ? error.message : "未知错误"}`);
                    }
                  }}
                >
                  本地校验
                </button>
              </div>
            </form>
            <p className="workflow-hint">拖动画布节点调整位置，选中节点后可改类型、依赖、条件与预算。支持 设置值、传递输入、合并列表、求和、知识问答 五类节点；新闻答节点会沿用检索与 ACL 过滤。</p>
          </div>

          <div>
            <h4>已发布工作流</h4>
            <div id="workflow-list" className="document-list">
              {workflows.length === 0 ? (
                <div className="doc-empty">尚无已创建的工作流</div>
              ) : (
                workflows.map((workflow) => (
                  <div key={workflow.id} className="workflow-row">
                    <div className="doc-info">
                      <strong>{workflow.name}</strong>
                      <small>
                        版本 {workflow.active_version} · {workflow.run_count} 次运行
                      </small>
                    </div>
                    <button
                      className="button primary"
                      type="button"
                      disabled={workflow.active_version < 1}
                      onClick={() => void runWorkflow(workflow)}
                    >
                      运行
                    </button>
                    <button className="button subtle" type="button" onClick={() => void history(workflow)}>
                      历史
                    </button>
                  </div>
                ))
              )}
            </div>

            <h4 className="runs-heading">运行详情</h4>
            <div id="workflow-run-detail" className="run-detail">
              {detail === null ? (
                "选择一个工作流以查看运行历史。"
              ) : (
                <>
                  <div className="run-summary">
                    <strong>{detail.status}</strong>
                    <small>{detail.id}</small>
                  </div>
                  {detail.error && <p className="run-error">{detail.error}</p>}
                  <div className="run-nodes">
                    {(detail.nodes ?? []).map((node) => (
                      <div key={node.node_id} className="run-node">
                        <span>{node.node_id}</span>
                        <span className={`run-status ${(node.status || "").toLowerCase()}`}>{node.status}</span>
                        <code>{JSON.stringify(node.output ?? node.error ?? "")}</code>
                      </div>
                    ))}
                    {(detail.nodes ?? []).length === 0 && <div className="doc-empty">节点尚未开始</div>}
                  </div>
                  <details>
                    <summary>输出 JSON</summary>
                    <pre>{JSON.stringify(detail.result, null, 2)}</pre>
                  </details>
                </>
              )}
            </div>
          </div>
        </div>
      </section>
    </section>
  );
}
