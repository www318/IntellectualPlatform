/**
 * 设计预览模式：在没有后端的情况下用固定数据渲染界面。
 *
 * 用途：把页面导入 Figma 或托管预览（Figma Make）时，`/api` 请求会因
 * 后端不可达而 ECONNREFUSED，界面只能停在登录页。开启本模块后，符合
 * 下列任一条的 `/api` 请求由本地数据直接应答，不再触网：
 *
 *   - 构建变量 `VITE_DEMO=1`
 *   - 地址带 `?demo=1`
 *   - localStorage 里 `ipx_demo=1`
 *
 * 未开启时本模块不做任何事，正常开发与生产构建的行为完全不变。
 */
import { API_BASE, session } from "./api";
import type {
  AgentDelegation,
  AgentDirectoryEntry,
  AgentRunSummary,
  AgentSchedule,
  AgentTeam,
  AgentWorkspace,
  Artifact,
  AuditLog,
  CollaborationRunSummary,
  ContextConvention,
  ContextEntity,
  ContextFact,
  DataSource,
  DataSourceRun,
  DailyIntelligence,
  Department,
  DeviceListResponse,
  KnowledgeBase,
  McpEndpoint,
  MemoryItem,
  ModelUsageReport,
  OAuthConnection,
  Organization,
  SkillCandidate,
  SkillDefinition,
  TeamRunSummary,
  ToolApproval,
  ToolDefinition,
  ToolExecution,
  User,
  WorkflowRun,
  WorkflowSummary,
} from "./types";

const DEMO_TOKEN = "demo-token-for-design-preview";
const DEMO_TENANT_SLUG = "demo-corp";

/**
 * 托管预览里如果既改不了构建变量、也控制不了地址栏，把这里改成 true，
 * 演示模式就会无条件开启（仅建议在设计预览分支上这么改）。
 */
const DEFAULT_ON = false;

function minutesAgo(minutes: number): string {
  return new Date(Date.now() - minutes * 60_000).toISOString();
}

const DEMO_USER: User = {
  id: "user-demo-0001",
  tenant_id: "tenant-demo",
  email: "design@ipx.example",
  display_name: "林知远",
  bio: "产品与设计，负责 IPX 工作台的整体体验。",
  avatar_url: null,
  profile_updated_at: minutesAgo(60 * 26),
  roles: ["admin", "member"],
};

const DEMO_KNOWLEDGE_BASES: KnowledgeBase[] = [
  {
    id: "kb-product",
    name: "产品与技术文档",
    description: "架构说明、接口约定与版本发布记录",
    document_count: 128,
    created_at: minutesAgo(60 * 24 * 47),
  },
  {
    id: "kb-sales",
    name: "销售与客户成功 SOP",
    description: "售前答疑话术、交付流程与续约跟进",
    document_count: 64,
    created_at: minutesAgo(60 * 24 * 32),
  },
  {
    id: "kb-compliance",
    name: "采购与合规制度",
    description: "采购审批、供应商准入与合同用印规范",
    document_count: 37,
    created_at: minutesAgo(60 * 24 * 18),
  },
  {
    id: "kb-hr",
    name: "人力资源政策",
    description: "考勤、假期、调岗与绩效评估办法",
    document_count: 52,
    created_at: minutesAgo(60 * 24 * 9),
  },
];

const DEMO_AGENTS: AgentDirectoryEntry[] = [
  {
    id: "agent-policy",
    name: "制度问答助手",
    description: "检索企业内部制度与流程，回答附原文出处",
    status: "active",
    is_builtin: false,
    max_steps: 8,
    created_at: minutesAgo(60 * 24 * 45),
    tool_count: 4,
    skill_count: 2,
    schedule_count: 0,
    run_count: 216,
    last_run_status: "completed",
    last_run_at: minutesAgo(12),
    tools: ["hybrid_search", "fetch_document", "cite_source"],
  },
  {
    id: "agent-contract",
    name: "合同审阅专员",
    description: "比对合同条款与用印规范，标记风险段落",
    status: "active",
    is_builtin: false,
    max_steps: 12,
    created_at: minutesAgo(60 * 24 * 40),
    tool_count: 6,
    skill_count: 3,
    schedule_count: 1,
    run_count: 89,
    last_run_status: "waiting_approval",
    last_run_at: minutesAgo(38),
    tools: ["parse_pdf", "diff_clause", "risk_scan"],
  },
  {
    id: "agent-analyst",
    name: "数据分析师",
    description: "把业务数据整理成指标口径清晰的分析报告",
    status: "active",
    is_builtin: false,
    max_steps: 10,
    created_at: minutesAgo(60 * 24 * 33),
    tool_count: 5,
    skill_count: 2,
    schedule_count: 2,
    run_count: 143,
    last_run_status: "running",
    last_run_at: minutesAgo(4),
    tools: ["sql_query", "chart_render", "export_xlsx"],
  },
  {
    id: "agent-code",
    name: "代码审查员",
    description: "按团队规范检查改动，指出边界条件与测试缺口",
    status: "active",
    is_builtin: false,
    max_steps: 9,
    created_at: minutesAgo(60 * 24 * 21),
    tool_count: 7,
    skill_count: 4,
    schedule_count: 0,
    run_count: 305,
    last_run_status: "completed",
    last_run_at: minutesAgo(96),
    tools: ["read_repo", "run_tests", "static_analysis"],
  },
  {
    id: "agent-support",
    name: "客户支持助理",
    description: "汇总工单、定位已知问题并给出回复草稿",
    status: "active",
    is_builtin: false,
    max_steps: 7,
    created_at: minutesAgo(60 * 24 * 14),
    tool_count: 3,
    skill_count: 1,
    schedule_count: 1,
    run_count: 172,
    last_run_status: "failed",
    last_run_at: minutesAgo(180),
    tools: ["search_tickets", "draft_reply"],
  },
  {
    id: "agent-report",
    name: "报告撰写员",
    description: "把检索结果与数据拼成可交付的季度报告",
    status: "paused",
    is_builtin: false,
    max_steps: 8,
    created_at: minutesAgo(60 * 24 * 7),
    tool_count: 4,
    skill_count: 2,
    schedule_count: 0,
    run_count: 26,
    last_run_status: "cancelled",
    last_run_at: minutesAgo(60 * 30),
    tools: ["outline", "compose_doc", "export_pdf"],
  },
];

const DEMO_RUNS: AgentRunSummary[] = [
  {
    id: "run-1001",
    question: "公司最新的采购审批流程是什么？超过 10 万元需要谁批准？",
    status: "running",
    created_at: minutesAgo(3),
    updated_at: minutesAgo(1),
    conversation_id: "conv-88",
    agent_id: "agent-policy",
    agent_name: "制度问答助手",
    knowledge_base_id: "kb-compliance",
    knowledge_base_name: "采购与合规制度",
    step_count: 4,
  },
  {
    id: "run-1002",
    question: "把这批客户工单按故障类型归类，输出本周 Top 5 问题",
    status: "waiting_approval",
    created_at: minutesAgo(21),
    updated_at: minutesAgo(14),
    conversation_id: "conv-87",
    agent_id: "agent-support",
    agent_name: "客户支持助理",
    knowledge_base_id: "kb-sales",
    knowledge_base_name: "客户成功 SOP",
    step_count: 6,
  },
  {
    id: "run-1003",
    question: "对比 3 月与 4 月的交付周期，指出延长最多的两个环节",
    status: "completed",
    created_at: minutesAgo(52),
    updated_at: minutesAgo(44),
    conversation_id: "conv-86",
    agent_id: "agent-analyst",
    agent_name: "数据分析师",
    knowledge_base_id: "kb-product",
    knowledge_base_name: "产品与技术文档",
    step_count: 8,
  },
  {
    id: "run-1004",
    question: "审阅这份采购合同，标出与用印规范不一致的条款",
    status: "completed",
    created_at: minutesAgo(96),
    updated_at: minutesAgo(88),
    conversation_id: "conv-85",
    agent_id: "agent-contract",
    agent_name: "合同审阅专员",
    knowledge_base_id: "kb-compliance",
    knowledge_base_name: "采购与合规制度",
    step_count: 11,
  },
  {
    id: "run-1005",
    question: "检查 services/api 目录下新增的接口是否缺少租户隔离",
    status: "completed",
    created_at: minutesAgo(140),
    updated_at: minutesAgo(131),
    conversation_id: "conv-84",
    agent_id: "agent-code",
    agent_name: "代码审查员",
    knowledge_base_id: "kb-product",
    knowledge_base_name: "产品与技术文档",
    step_count: 9,
  },
  {
    id: "run-1006",
    question: "基于知识库内容生成一份季度经营分析报告",
    status: "failed",
    created_at: minutesAgo(180),
    updated_at: minutesAgo(176),
    conversation_id: null,
    agent_id: "agent-report",
    agent_name: "报告撰写员",
    knowledge_base_id: "kb-sales",
    knowledge_base_name: "客户成功 SOP",
    step_count: 3,
  },
  {
    id: "run-1007",
    question: "新员工入职第一个月需要完成哪些合规培训？",
    status: "completed",
    created_at: minutesAgo(240),
    updated_at: minutesAgo(233),
    conversation_id: "conv-83",
    agent_id: "agent-policy",
    agent_name: "制度问答助手",
    knowledge_base_id: "kb-hr",
    knowledge_base_name: "人力资源政策",
    step_count: 5,
  },
  {
    id: "run-1008",
    question: "梳理最近三个月的续约风险客户，并给出跟进建议",
    status: "completed",
    created_at: minutesAgo(320),
    updated_at: minutesAgo(306),
    conversation_id: "conv-82",
    agent_id: "agent-support",
    agent_name: "客户支持助理",
    knowledge_base_id: "kb-sales",
    knowledge_base_name: "客户成功 SOP",
    step_count: 7,
  },
  {
    id: "run-1009",
    question: "分析这个项目的模块划分与关键调用链",
    status: "completed",
    created_at: minutesAgo(410),
    updated_at: minutesAgo(398),
    conversation_id: "conv-81",
    agent_id: "agent-code",
    agent_name: "代码审查员",
    knowledge_base_id: "kb-product",
    knowledge_base_name: "产品与技术文档",
    step_count: 10,
  },
  {
    id: "run-1010",
    question: "把假期政策整理成一页纸的入职手册摘要",
    status: "cancelled",
    created_at: minutesAgo(520),
    updated_at: minutesAgo(515),
    conversation_id: null,
    agent_id: "agent-report",
    agent_name: "报告撰写员",
    knowledge_base_id: "kb-hr",
    knowledge_base_name: "人力资源政策",
    step_count: 2,
  },
  {
    id: "run-1011",
    question: "供应商准入需要提交哪些材料？有没有模板可以直接用？",
    status: "queued",
    created_at: minutesAgo(6),
    updated_at: minutesAgo(6),
    conversation_id: "conv-80",
    agent_id: "agent-policy",
    agent_name: "制度问答助手",
    knowledge_base_id: "kb-compliance",
    knowledge_base_name: "采购与合规制度",
    step_count: 0,
  },
  {
    id: "run-1012",
    question: "统计上季度各产品线的毛利变化，按区域拆分",
    status: "completed",
    created_at: minutesAgo(600),
    updated_at: minutesAgo(588),
    conversation_id: "conv-79",
    agent_id: "agent-analyst",
    agent_name: "数据分析师",
    knowledge_base_id: "kb-product",
    knowledge_base_name: "产品与技术文档",
    step_count: 12,
  },
];

const DEMO_APPROVALS: ToolApproval[] = [
  {
    id: "approval-01",
    execution_id: "exec-9001",
    requested_by: "user-demo-0002",
    status: "pending",
    reason: "对外发送邮件前需要人工确认收件人范围",
    expires_at: minutesAgo(-45),
    created_at: minutesAgo(18),
    tool_name: "send_email",
    arguments: { to: "客户成功团队", subject: "Q3 续约跟进" },
    risk_level: "high",
    requested_email: "ops@ipx.example",
    feishu_origin: false,
  },
  {
    id: "approval-02",
    execution_id: "exec-9002",
    requested_by: "user-demo-0003",
    status: "pending",
    reason: "批量导出包含客户联系方式的数据",
    expires_at: minutesAgo(-90),
    created_at: minutesAgo(34),
    tool_name: "export_customer_data",
    arguments: { rows: 1204, scope: "华东区" },
    risk_level: "high",
    requested_email: "sales@ipx.example",
    feishu_origin: true,
  },
  {
    id: "approval-03",
    execution_id: "exec-9003",
    requested_by: "user-demo-0004",
    status: "pending",
    reason: "删除知识库中的历史版本文件",
    expires_at: minutesAgo(-120),
    created_at: minutesAgo(52),
    tool_name: "delete_documents",
    arguments: { count: 6, knowledge_base: "产品与技术文档" },
    risk_level: "medium",
    requested_email: "pm@ipx.example",
    feishu_origin: false,
  },
  {
    id: "approval-04",
    execution_id: "exec-9004",
    requested_by: "user-demo-0002",
    status: "approved",
    resolved_by: "user-demo-0001",
    expires_at: minutesAgo(200),
    created_at: minutesAgo(260),
    resolved_at: minutesAgo(244),
    tool_name: "publish_artifact",
    arguments: { artifact: "季度经营分析报告.pdf" },
    risk_level: "low",
    requested_email: "ops@ipx.example",
    resolved_email: "design@ipx.example",
    feishu_origin: false,
  },
];

/* ------------------------------------------------------------------
   管理分区的示例数据：让 18 张内容区在设计评审时都有真实形状可看。
   ------------------------------------------------------------------ */

const DEMO_DATA_SOURCES: DataSource[] = [
  {
    id: "ds-sales",
    name: "销售政策目录",
    kind: "filesystem",
    config: { root: "/data/sales-policy" },
    knowledge_base_id: "kb-sales",
    sync_mode: "incremental",
    schedule: "每 30 分钟",
    status: "active",
    last_sync_at: minutesAgo(24),
    last_error: null,
    resource_count: 286,
    created_at: minutesAgo(60 * 24 * 60),
    updated_at: minutesAgo(24),
  },
  {
    id: "ds-crm",
    name: "CRM 客户资料",
    kind: "postgres",
    config: { table: "customer_profile" },
    knowledge_base_id: "kb-sales",
    sync_mode: "incremental",
    schedule: "每 10 分钟",
    status: "active",
    last_sync_at: minutesAgo(6),
    last_error: null,
    resource_count: 1204,
    created_at: minutesAgo(60 * 24 * 45),
    updated_at: minutesAgo(6),
  },
  {
    id: "ds-wiki",
    name: "研发 Wiki",
    kind: "feishu_wiki",
    config: { space: "RD" },
    knowledge_base_id: "kb-product",
    sync_mode: "full",
    schedule: "每天 03:00",
    status: "syncing",
    last_sync_at: minutesAgo(140),
    last_error: null,
    resource_count: 732,
    created_at: minutesAgo(60 * 24 * 30),
    updated_at: minutesAgo(140),
  },
  {
    id: "ds-bucket",
    name: "产品手册存储桶",
    kind: "s3",
    config: { bucket: "ipx-manuals" },
    knowledge_base_id: "kb-product",
    sync_mode: "incremental",
    schedule: "每 2 小时",
    status: "error",
    last_sync_at: minutesAgo(60 * 26),
    last_error: "对象存储返回 503，连接被重置",
    resource_count: 94,
    created_at: minutesAgo(60 * 24 * 20),
    updated_at: minutesAgo(60 * 26),
  },
];

const DEMO_MCP_ENDPOINTS: McpEndpoint[] = [
  {
    id: "mcp-builtin",
    name: "IPX 内置",
    endpoint_url: "builtin://tools",
    credential_configured: true,
    protocol_version: "2025-06-18",
    status: "active",
    endpoint_health_status: "healthy",
    endpoint_last_checked_at: minutesAgo(9),
    endpoint_last_error: "",
    endpoint_consecutive_failures: 0,
    endpoint_circuit_open_until: null,
    circuit_open: false,
    discovered_tools: [],
    tool_count: 12,
  },
  {
    id: "mcp-crm",
    name: "CRM Server",
    endpoint_url: "https://crm.internal.example/mcp",
    auth_env: "CRM_TOKEN",
    credential_configured: true,
    protocol_version: "2025-06-18",
    status: "active",
    endpoint_health_status: "healthy",
    endpoint_last_checked_at: minutesAgo(11),
    endpoint_last_error: "",
    endpoint_consecutive_failures: 0,
    endpoint_circuit_open_until: null,
    circuit_open: false,
    discovered_tools: [],
    tool_count: 12,
  },
  {
    id: "mcp-legal",
    name: "法务 MCP",
    endpoint_url: "https://legal.internal.example/mcp",
    auth_env: "LEGAL_TOKEN",
    credential_configured: true,
    protocol_version: "2025-03-26",
    status: "active",
    endpoint_health_status: "healthy",
    endpoint_last_checked_at: minutesAgo(18),
    endpoint_last_error: "",
    endpoint_consecutive_failures: 0,
    endpoint_circuit_open_until: null,
    circuit_open: false,
    discovered_tools: [],
    tool_count: 6,
  },
  {
    id: "mcp-erp",
    name: "ERP Server",
    endpoint_url: "https://erp.internal.example/mcp",
    auth_env: "ERP_TOKEN",
    credential_configured: true,
    protocol_version: "2025-03-26",
    status: "active",
    endpoint_health_status: "degraded",
    endpoint_last_checked_at: minutesAgo(2),
    endpoint_last_error: "工具调用延迟升高到 1.9 秒",
    endpoint_consecutive_failures: 3,
    endpoint_circuit_open_until: null,
    circuit_open: false,
    discovered_tools: [],
    tool_count: 8,
  },
];

const DEMO_TOOLS: ToolDefinition[] = [
  { tool_id: "knowledge_search", name: "knowledge_search", version: "1.4.0", description: "IPX 内置 · 企业知识检索", risk_level: "low", transport: "builtin", remote_name: null, endpoint_url: null, enabled: true, binding_count: 8 },
  { tool_id: "crm_customer_lookup", name: "crm_customer_lookup", version: "2.1.0", description: "CRM Server · 客户查询 · 高风险", risk_level: "high", transport: "mcp", remote_name: "customer.lookup", endpoint_url: "https://crm.internal.example/mcp", enabled: true, binding_count: 3 },
  { tool_id: "send_contract", name: "send_contract", version: "1.0.3", description: "法务 MCP · 合同发送 · 高风险", risk_level: "high", transport: "mcp", remote_name: "contract.send", endpoint_url: "https://legal.internal.example/mcp", enabled: true, binding_count: 2 },
  { tool_id: "erp_order_query", name: "erp_order_query", version: "0.9.7", description: "ERP Server · 订单查询", risk_level: "medium", transport: "mcp", remote_name: "order.query", endpoint_url: "https://erp.internal.example/mcp", enabled: false, binding_count: 1 },
];

const DEMO_SKILLS: SkillDefinition[] = [
  { id: "skill-policy", name: "政策问答规范", description: "企业级 · 引用核验 · v3", enabled: true, version: 3, scope: "enterprise", status: "published", source: "管理员配置", owner_user_id: "user-demo-0001", agent_id: null, department_id: null, owner_email: "design@ipx.example", agent_name: null, department_name: null, reviewed_at: minutesAgo(60 * 24 * 6), created_at: minutesAgo(60 * 24 * 120), updated_at: minutesAgo(60 * 24 * 6) },
  { id: "skill-contract", name: "合同风险检查", description: "法务部 · 审批策略 · v2", enabled: true, version: 2, scope: "department", status: "published", source: "制度文件", owner_user_id: "user-demo-0001", agent_id: null, department_id: "dept-legal", owner_email: "design@ipx.example", agent_name: null, department_name: "法务部", reviewed_at: minutesAgo(60 * 24 * 12), created_at: minutesAgo(60 * 24 * 90), updated_at: minutesAgo(60 * 24 * 12) },
  { id: "skill-sales", name: "销售数据分析", description: "销售 Agent · 报表工具 · v5", enabled: true, version: 5, scope: "agent", status: "published", source: "运行沉淀", owner_user_id: "user-demo-0001", agent_id: "agent-analyst", department_id: null, owner_email: "design@ipx.example", agent_name: "数据分析师", department_name: null, reviewed_at: minutesAgo(60 * 24 * 3), created_at: minutesAgo(60 * 24 * 200), updated_at: minutesAgo(60 * 24 * 3) },
  { id: "skill-summary", name: "客户摘要模板", description: "客户团队 · 待审候选", enabled: false, version: 1, scope: "department", status: "draft", source: "学习候选", owner_user_id: "user-demo-0001", agent_id: null, department_id: "dept-sales", owner_email: "design@ipx.example", agent_name: null, department_name: "销售部", reviewed_at: null, created_at: minutesAgo(60 * 30), updated_at: minutesAgo(60 * 30) },
];

const DEMO_CONTEXT_FACTS: ContextFact[] = [
  {
    id: "fact-1",
    predicate: "回答政策问题必须标注原文出处",
    valid_from: minutesAgo(60 * 24 * 30),
    valid_to: null,
    status: "active",
    confidence: 1,
    subject_entity_id: "ent-company",
    object_entity_id: null,
    subject: "全企业",
    object: "标注引用",
    evidence: [
      { document_id: "doc-1", filename: "企业规范手册.pdf", page_start: 3, page_end: 3, quote: "所有对外回答必须附带可核验的原文出处。" },
    ],
  },
  {
    id: "fact-2",
    predicate: "销售报表按季度汇总",
    valid_from: minutesAgo(60 * 24 * 20),
    valid_to: null,
    status: "active",
    confidence: 0.9,
    subject_entity_id: "ent-sales",
    object_entity_id: null,
    subject: "销售部门",
    object: "按季度汇总",
    evidence: [],
  },
  {
    id: "fact-3",
    predicate: "合同金额超过阈值需审批",
    valid_from: minutesAgo(60 * 24 * 10),
    valid_to: null,
    status: "active",
    confidence: 1,
    subject_entity_id: "ent-legal",
    object_entity_id: null,
    subject: "法务部门",
    object: "需审批",
    evidence: [],
  },
];

const DEMO_CONVENTIONS: ContextConvention[] = [
  { id: "conv-1", kind: "convention", scope: "tenant", department_id: null, agent_id: null, title: "回答政策问题必须标注原文出处", content: "引用企业制度时必须给出文件名与页码。", priority: 100, status: "active", created_by: "user-demo-0001", created_at: minutesAgo(60 * 24 * 30), updated_at: minutesAgo(60 * 24 * 30) },
  { id: "conv-2", kind: "experience", scope: "department", department_id: "dept-sales", agent_id: null, title: "销售报表按季度汇总", content: "默认输出季度口径的同比与环比。", priority: 60, status: "active", created_by: "user-demo-0001", created_at: minutesAgo(60 * 24 * 20), updated_at: minutesAgo(60 * 24 * 20) },
  { id: "conv-3", kind: "experience", scope: "agent", department_id: null, agent_id: "agent-contract", title: "合同金额超限需审批", content: "触发 send_contract 前先校验金额阈值。", priority: 80, status: "active", created_by: "user-demo-0001", created_at: minutesAgo(60 * 24 * 12), updated_at: minutesAgo(60 * 24 * 12) },
];

const DEMO_MODEL_USAGE: ModelUsageReport = {
  days: 7,
  total_calls: 1284,
  total_prompt_tokens: 1842000,
  total_completion_tokens: 486000,
  items: [
    { purpose: "知识问答", model: "minimax-M2", calls: 642, prompt_tokens: 720000, completion_tokens: 210000, latency_ms: 2400, ok_calls: 638 },
    { purpose: "文档总结", model: "minimax-M2", calls: 318, prompt_tokens: 610000, completion_tokens: 160000, latency_ms: 3100, ok_calls: 315 },
    { purpose: "代码审查", model: "minimax-M2", calls: 214, prompt_tokens: 412000, completion_tokens: 96000, latency_ms: 2800, ok_calls: 209 },
    { purpose: "工具编排", model: "minimax-M2", calls: 110, prompt_tokens: 100000, completion_tokens: 20000, latency_ms: 1500, ok_calls: 108 },
  ],
};

const DEMO_TEAMS: AgentTeam[] = [
  { id: "team-market", name: "市场研究团队", description: "竞品与市场资料调研", supervisor_agent_id: "agent-policy", max_parallel: 4, max_tasks: 8, created_at: minutesAgo(60 * 24 * 70), run_count: 28, members: [{ agent_id: "agent-policy", name: "制度问答助手", description: "检索与引用核验" }, { agent_id: "agent-report", name: "报告撰写员", description: "报告拼装" }] },
  { id: "team-ops", name: "运营分析团队", description: "经营数据与指标口径", supervisor_agent_id: "agent-analyst", max_parallel: 5, max_tasks: 10, created_at: minutesAgo(60 * 24 * 55), run_count: 41, members: [{ agent_id: "agent-analyst", name: "数据分析师", description: "指标与报表" }] },
  { id: "team-compliance", name: "合规审查团队", description: "合同与制度风险审查", supervisor_agent_id: "agent-contract", max_parallel: 3, max_tasks: 6, created_at: minutesAgo(60 * 24 * 40), run_count: 19, members: [{ agent_id: "agent-contract", name: "合同审阅专员", description: "条款比对" }] },
  { id: "team-customer", name: "客户响应团队", description: "工单归类与回复草稿", supervisor_agent_id: "agent-support", max_parallel: 3, max_tasks: 8, created_at: minutesAgo(60 * 24 * 26), run_count: 33, members: [{ agent_id: "agent-support", name: "客户支持助理", description: "工单处理" }] },
];

const DEMO_TEAM_RUNS: TeamRunSummary[] = [
  { id: "tr-1", team_id: "team-market", team_name: "市场研究团队", objective: "2026 市场竞品调研", status: "running", created_at: minutesAgo(12), completed_at: null, task_count: 6 },
  { id: "tr-2", team_id: "team-customer", team_name: "客户响应团队", objective: "客户方案材料整理", status: "waiting_approval", created_at: minutesAgo(58), completed_at: null, task_count: 4 },
  { id: "tr-3", team_id: "team-ops", team_name: "运营分析团队", objective: "Q4 经营分析", status: "completed", created_at: minutesAgo(60 * 5), completed_at: minutesAgo(60 * 4), task_count: 5 },
];

const DEMO_DEVICES: DeviceListResponse = {
  gateway: "ok",
  devices: [
    { id: "dev-1", name: "林知远的 MacBook", platform: "macOS 15.3", status: "active", workspace: "/Users/lin/workspace", capabilities: ["read_file", "list_directory"], online: true, last_seen_at: minutesAgo(3), created_at: minutesAgo(60 * 24 * 20) },
    { id: "dev-2", name: "财务分析工作站", platform: "Windows 11", status: "active", workspace: "D:\\ipx-workspace", capabilities: ["read_file"], online: true, last_seen_at: minutesAgo(8), created_at: minutesAgo(60 * 24 * 15) },
    { id: "dev-3", name: "研发测试机", platform: "Ubuntu 24.04", status: "active", workspace: "/home/dev/ipx", capabilities: ["list_directory"], online: false, last_seen_at: minutesAgo(60 * 6), created_at: minutesAgo(60 * 24 * 10) },
    { id: "dev-4", name: "历史笔记本", platform: "macOS 13.6", status: "revoked", workspace: "/Users/old/workspace", capabilities: [], online: false, last_seen_at: minutesAgo(60 * 24 * 3), created_at: minutesAgo(60 * 24 * 60) },
  ],
};

const DEMO_ORGANIZATIONS: Organization[] = [
  { id: "org-1", name: "IPX 总部", department_count: 4 },
  { id: "org-2", name: "华东大区", department_count: 2 },
];

const DEMO_DEPARTMENTS: Department[] = [
  { id: "dept-sales", name: "销售部", organization_id: "org-1" },
  { id: "dept-legal", name: "法务部", organization_id: "org-1" },
  { id: "dept-rd", name: "研发部", organization_id: "org-1" },
  { id: "dept-finance", name: "财务部", organization_id: "org-1" },
];

const DEMO_AUDIT_LOGS: AuditLog[] = [
  { action: "tool.approved", resource_type: "tool_approval", resource_id: "approval-04", created_at: minutesAgo(16), user_id: "user-demo-0001" },
  { action: "agent.created", resource_type: "agent", resource_id: "agent-analyst", created_at: minutesAgo(120), user_id: "user-demo-0001" },
  { action: "skill.published", resource_type: "skill", resource_id: "skill-sales", created_at: minutesAgo(60 * 24 * 3), user_id: "user-demo-0001" },
  { action: "datasource.synced", resource_type: "data_source", resource_id: "ds-crm", created_at: minutesAgo(60 * 24 * 4), user_id: "user-demo-0001" },
  { action: "device.revoked", resource_type: "device", resource_id: "dev-4", created_at: minutesAgo(60 * 24 * 3), user_id: "user-demo-0001" },
];

const DEMO_OAUTH: OAuthConnection[] = [
  { id: "oauth-feishu", provider: "feishu", name: "飞书企业应用", client_id_env: "FEISHU_APP_ID", client_secret_env: "FEISHU_APP_SECRET", scopes: "im:message,contact:user", status: "active", expires_at: null, last_error: "", created_at: minutesAgo(60 * 24 * 90), updated_at: minutesAgo(60 * 24 * 2) },
  { id: "oauth-crm", provider: "crm", name: "CRM 系统", client_id_env: "CRM_CLIENT_ID", client_secret_env: "CRM_CLIENT_SECRET", scopes: "read", status: "active", expires_at: minutesAgo(60 * 24 * 40), last_error: "", created_at: minutesAgo(60 * 24 * 60), updated_at: minutesAgo(60 * 24 * 6) },
  { id: "oauth-erp", provider: "erp", name: "ERP 系统", client_id_env: "ERP_CLIENT_ID", client_secret_env: "ERP_CLIENT_SECRET", scopes: "read,write", status: "error", expires_at: minutesAgo(60 * 24 * 12), last_error: "刷新令牌失败：invalid_grant", created_at: minutesAgo(60 * 24 * 50), updated_at: minutesAgo(60 * 24 * 12) },
];

const DEMO_ARTIFACTS: Artifact[] = [
  { id: "art-1", artifact_key: "q4-sales-report", name: "Q4 销售分析报告", filename: "q4-sales-report.pdf", media_type: "application/pdf", size_bytes: 1_842_112, sha256: "9f2c1d4b6a8e0f21", version: 2, parent_id: "art-0", status: "published", workspace_id: null, agent_id: "agent-analyst", run_id: "run-1003", created_by: "user-demo-0001", created_at: minutesAgo(42), metadata: { source_task: "经营数据汇总" } },
  { id: "art-2", artifact_key: "customer-deck", name: "客户方案介绍", filename: "customer-deck.pptx", media_type: "application/vnd.openxmlformats-officedocument.presentationml.presentation", size_bytes: 5_240_880, sha256: "3a71c9e0d5b2f486", version: 1, parent_id: null, status: "published", workspace_id: null, agent_id: "agent-report", run_id: "run-1006", created_by: "user-demo-0001", created_at: minutesAgo(60 * 3), metadata: { source_task: "产品介绍生成" } },
  { id: "art-3", artifact_key: "contract-risk", name: "合同风险清单", filename: "contract-risk.xlsx", media_type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", size_bytes: 96_512, sha256: "77b0e14c8a2f9d30", version: 1, parent_id: null, status: "shared", workspace_id: null, agent_id: "agent-contract", run_id: "run-1004", created_by: "user-demo-0001", created_at: minutesAgo(60 * 20), metadata: { source_task: "合同审阅" } },
  { id: "art-4", artifact_key: "product-doc", name: "产品文档摘要", filename: "product-doc.docx", media_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document", size_bytes: 42_118, sha256: "1de4a73b5c8f2069", version: 1, parent_id: null, status: "draft", workspace_id: null, agent_id: "agent-policy", run_id: "run-1005", created_by: "user-demo-0001", created_at: minutesAgo(60 * 26), metadata: { source_task: "知识整理" } },
];

const DEMO_COLLABORATIONS: { runs: CollaborationRunSummary[] } = {
  runs: [
    { id: "collab-1", objective: "2026 市场竞品调研", status: "RUNNING", revision: 1, max_revisions: 3, version: 2, created_at: minutesAgo(18), updated_at: minutesAgo(2) },
    { id: "collab-2", objective: "客户方案材料整理", status: "REVIEWING", revision: 1, max_revisions: 3, version: 1, created_at: minutesAgo(96), updated_at: minutesAgo(40) },
    { id: "collab-3", objective: "Q4 经营分析", status: "SUCCEEDED", revision: 1, max_revisions: 3, version: 3, created_at: minutesAgo(60 * 6), updated_at: minutesAgo(60 * 5) },
  ],
};

const DEMO_COLLABORATION_DETAIL = {
  run_id: "collab-1",
  tenant_id: "tenant-demo",
  objective: "2026 市场竞品调研",
  status: "RUNNING",
  revision: 1,
  max_revisions: 3,
  tasks: {
    "task-market": {
      spec: { task_id: "task-market", title: "收集三家竞品的公开资料", requires: ["hybrid_search"], depends_on: [], budget_tokens: 8000 },
      status: "SUCCEEDED",
      assignee: "agent-policy",
      attempts: 1,
      result: { summary: "已整理 12 份公开资料" },
      error: null,
    },
    "task-review": {
      spec: { task_id: "task-review", title: "核对引用与结论", requires: ["fetch_document"], depends_on: ["task-market"], budget_tokens: 6000 },
      status: "RUNNING",
      assignee: "agent-contract",
      attempts: 1,
      result: null,
      error: null,
    },
  },
  messages: [
    { type: "task_completed", task_id: "task-market", agent_id: "agent-policy" },
  ],
  shared: { brief: "聚焦价格、交付周期与渠道策略" },
  version: 2,
  ready_tasks: [],
  terminal: false,
  assignments: { "task-review": "agent-contract" },
};

const DEMO_DAILY: DailyIntelligence = {
  date: new Date().toISOString().slice(0, 10),
  agents: { total: 18, by_status: { completed: 15, failed: 2, running: 1 } },
  workflows: { total: 6, by_status: { SUCCEEDED: 5, FAILED: 1 } },
  tokens: { prompt: 128400, completion: 32600, cost_usd: 4.82 },
  knowledge: { new_documents: 7 },
  top_agents: [
    { name: "制度问答助手", runs: 8 },
    { name: "数据分析师", runs: 5 },
    { name: "合同审阅专员", runs: 3 },
  ],
  decisions: [
    { action: "tool.approved", resource_type: "tool_approval", resource_id: "approval-04", created_at: minutesAgo(16) },
    { action: "agent.created", resource_type: "agent", resource_id: "agent-analyst", created_at: minutesAgo(120) },
  ],
};

const DEMO_WORKFLOWS: WorkflowSummary[] = [
  { id: "wf-1", name: "合同审核与归档", active_version: 4, run_count: 62, description: "触发 → 文档检索 → 人工审批 → 生成产物" },
  { id: "wf-2", name: "销售周报生成", active_version: 2, run_count: 41, description: "定时触发 → 数据汇总 → 生成报表" },
  { id: "wf-3", name: "新员工入职", active_version: 3, run_count: 18, description: "表单触发 → 资料收集 → 通知" },
  { id: "wf-4", name: "客户方案审批", active_version: 5, run_count: 27, description: "提交 → 审核 → 发布" },
];

const DEMO_MEMORIES: MemoryItem[] = [
  { id: "mem-1", content: "回答政策问题必须标注来源", kind: "preference", source: "管理员配置", confidence: 1, status: "active", expires_at: null, created_at: minutesAgo(60 * 24 * 30), agent_id: null },
  { id: "mem-2", content: "销售报表默认按季度汇总", kind: "preference", source: "运行沉淀", confidence: 0.9, status: "active", expires_at: null, created_at: minutesAgo(60 * 24 * 20), agent_id: "agent-analyst" },
  { id: "mem-3", content: "合同金额超过阈值需审批", kind: "constraint", source: "制度文件", confidence: 1, status: "active", expires_at: null, created_at: minutesAgo(60 * 24 * 10), agent_id: "agent-contract" },
  { id: "mem-4", content: "客户名称使用统一简称", kind: "preference", source: "管理员配置", confidence: 1, status: "active", expires_at: minutesAgo(60 * 24 * 4), created_at: minutesAgo(60 * 24 * 40), agent_id: null },
];

const DEMO_EXECUTIONS: ToolExecution[] = [
  { id: "exec-1", agent_id: "agent-policy", run_id: "run-1001", requested_by: "user-demo-0001", tool_name: "hybrid_search", tool_version: "1.4.0", endpoint_url: null, transport: "builtin", risk_level: "low", status: "completed", arguments: { query: "采购审批流程" }, result: { hits: 4 }, error: null, duration_ms: 820, created_at: minutesAgo(3), completed_at: minutesAgo(3) },
  { id: "exec-2", agent_id: "agent-contract", run_id: "run-1004", requested_by: "user-demo-0001", tool_name: "send_contract", tool_version: "1.0.3", endpoint_url: "https://legal.internal.example/mcp", transport: "mcp", risk_level: "high", status: "waiting_approval", arguments: { file: "客户合同.pdf" }, result: null, error: null, duration_ms: null, created_at: minutesAgo(14), completed_at: null },
  { id: "exec-3", agent_id: "agent-analyst", run_id: "run-1003", requested_by: "user-demo-0001", tool_name: "sql_query", tool_version: "1.1.0", endpoint_url: null, transport: "builtin", risk_level: "medium", status: "completed", arguments: { table: "orders" }, result: { rows: 128 }, error: null, duration_ms: 1560, created_at: minutesAgo(52), completed_at: minutesAgo(52) },
  { id: "exec-4", agent_id: "agent-support", run_id: "run-1002", requested_by: "user-demo-0001", tool_name: "export_customer_data", tool_version: "0.9.0", endpoint_url: null, transport: "builtin", risk_level: "high", status: "rejected", arguments: { rows: 1204 }, result: null, error: "审批被拒绝", duration_ms: null, created_at: minutesAgo(34), completed_at: minutesAgo(30) },
  { id: "exec-5", agent_id: "agent-code", run_id: "run-1005", requested_by: "user-demo-0001", tool_name: "run_tests", tool_version: "2.0.1", endpoint_url: null, transport: "builtin", risk_level: "medium", status: "failed", arguments: { suite: "unit" }, result: null, error: "3 个用例超时", duration_ms: 4200, created_at: minutesAgo(96), completed_at: minutesAgo(96) },
];

const DEMO_CANDIDATES: SkillCandidate[] = [
  { id: "cand-1", agent_id: "agent-support", agent_name: "客户支持助理", run_id: "run-1002", conversation_id: "conv-87", name: "客户摘要模板", description: "把工单归类后输出统一格式的摘要", content: "# 客户摘要模板\n…", scope: "department", status: "pending", score: 0.82, evaluation: { checks: { has_steps: true, has_tools: true }, tool_sequence: ["search_tickets", "draft_reply"], step_count: 4, passed: true, run_status: "completed", evaluated_at: minutesAgo(60) }, review_reason: "从 12 次成功任务中提炼", published_skill_id: null, reviewed_by: null, created_by: "user-demo-0001", created_at: minutesAgo(120), updated_at: minutesAgo(120) },
  { id: "cand-2", agent_id: "agent-report", agent_name: "报告撰写员", run_id: "run-1006", conversation_id: "conv-84", name: "报表规范", description: "季度经营报告的固定章节顺序", content: "# 报表规范\n…", scope: "enterprise", status: "evaluated", score: 0.71, evaluation: { checks: { has_steps: true, has_tools: false }, step_count: 6, passed: false, run_status: "completed", evaluated_at: minutesAgo(60 * 20) }, review_reason: "缺少工具调用样例", published_skill_id: null, reviewed_by: null, created_by: "user-demo-0001", created_at: minutesAgo(60 * 26), updated_at: minutesAgo(60 * 20) },
];

const DEMO_SCHEDULES: AgentSchedule[] = [
  { id: "sch-1", name: "每日经营快照", agent_id: "agent-analyst", agent_name: "数据分析师", knowledge_base_id: "kb-sales", knowledge_base_name: "销售与客户成功 SOP", question: "汇总昨天的销售数据并标注异常", interval_seconds: 86400, enabled: true, allowed_tools: ["sql_query", "chart_render"], max_risk_level: "LOW", next_run_at: minutesAgo(-600), last_run_at: minutesAgo(834), last_run_id: "run-1003", last_error: "", user_email: "design@ipx.example", created_at: minutesAgo(60 * 24 * 20), updated_at: minutesAgo(60 * 24) },
  { id: "sch-2", name: "合同到期提醒", agent_id: "agent-contract", agent_name: "合同审阅专员", knowledge_base_id: "kb-compliance", knowledge_base_name: "采购与合规制度", question: "找出 30 天内到期的合同并列出风险条款", interval_seconds: 43200, enabled: false, allowed_tools: ["parse_pdf", "risk_scan"], max_risk_level: "MEDIUM", next_run_at: minutesAgo(-720), last_run_at: minutesAgo(60 * 9), last_run_id: "run-1004", last_error: "上次运行超时", user_email: "design@ipx.example", created_at: minutesAgo(60 * 24 * 12), updated_at: minutesAgo(60 * 24 * 3) },
];

const DEMO_DELEGATIONS: AgentDelegation[] = [
  { id: "dlg-1", parent_run_id: "run-1001", child_run_id: "run-1011", parent_agent_id: "agent-policy", target_agent_id: "agent-policy", knowledge_base_id: "kb-compliance", question: "供应商准入材料清单", status: "completed", answer: "需要营业执照、资质证书与样品报告。", error: "", duration_ms: 3200, created_by: "user-demo-0001", created_at: minutesAgo(6), updated_at: minutesAgo(6) },
  { id: "dlg-2", parent_run_id: "run-1002", child_run_id: "run-1009", parent_agent_id: "agent-support", target_agent_id: "agent-analyst", knowledge_base_id: "kb-sales", question: "按故障类型归类本周工单", status: "running", answer: "", error: "", duration_ms: null, created_by: "user-demo-0001", created_at: minutesAgo(3), updated_at: minutesAgo(3) },
];

const DEMO_WORKSPACES: AgentWorkspace[] = [
  { id: "ws-1", tenant_id: "tenant-demo", agent_id: "agent-analyst", owner_user_id: "user-demo-0001", name: "销售分析工作区", status: "active", file_count: 128, byte_count: 12_582_912, quota_files: 500, quota_bytes: 134_217_728, run_id: "run-1003", expires_at: minutesAgo(60 * 24 * 3), last_activity_at: minutesAgo(28), created_at: minutesAgo(60 * 24 * 12) },
  { id: "ws-2", tenant_id: "tenant-demo", agent_id: "agent-code", owner_user_id: "user-demo-0001", name: "研发代码工作区", status: "active", file_count: 342, byte_count: 41_943_040, quota_files: 1000, quota_bytes: 268_435_456, run_id: "run-1005", expires_at: minutesAgo(60 * 24 * 2), last_activity_at: minutesAgo(96), created_at: minutesAgo(60 * 24 * 10) },
  { id: "ws-3", tenant_id: "tenant-demo", agent_id: "agent-contract", owner_user_id: "user-demo-0001", name: "合同审阅工作区", status: "expired", file_count: 12, byte_count: 786_432, quota_files: 200, quota_bytes: 67_108_864, run_id: null, expires_at: minutesAgo(60 * 5), last_activity_at: minutesAgo(60 * 6), created_at: minutesAgo(60 * 24 * 8) },
];

const DEMO_DATA_SOURCE_RUNS: DataSourceRun[] = [
  {
    id: "dsrun-1",
    status: "success",
    discovered: 286,
    added: 12,
    modified: 4,
    deleted: 0,
    skipped: 270,
    failed: 0,
    duration_ms: 18_400,
    error: "",
    started_at: minutesAgo(24),
    finished_at: minutesAgo(23),
  },
  {
    id: "dsrun-2",
    status: "failed",
    discovered: 18,
    added: 0,
    modified: 0,
    deleted: 0,
    skipped: 0,
    failed: 18,
    duration_ms: 4_200,
    error: "解析 PDF 时超时：policy-2025.pdf",
    started_at: minutesAgo(60 * 5),
    finished_at: minutesAgo(60 * 5 - 1),
  },
];

const DEMO_CONTEXT_ENTITIES: ContextEntity[] = [
  { id: "entity-ipx", name: "IPX 项目", type: "project", aliases: ["智能平台", "IPX"] },
  { id: "entity-lin", name: "林知远", type: "person", aliases: ["Lin"] },
  { id: "entity-sales", name: "季度销售报表", type: "report", aliases: ["销售季报"] },
];

const DEMO_WORKFLOW_RUN: WorkflowRun = {
  id: "wf-run-1",
  status: "SUCCEEDED",
  error: null,
  result: { summary: "季度数据已汇总，审批记录已归档。" },
  started_at: minutesAgo(12),
  created_at: minutesAgo(12),
  nodes: [
    { node_id: "crm", status: "SUCCEEDED", output: { value: 10 } },
    { node_id: "erp", status: "SUCCEEDED", output: { value: 7 } },
    { node_id: "sum", status: "SUCCEEDED", output: { value: 17 } },
    { node_id: "approved", status: "SUCCEEDED", output: { value: "条件满足" } },
  ],
};

/** 路径以 `/` 开头（`API_BASE` 之后的部分），命中则返回固定数据。 */
const DEMO_ROUTES: [RegExp, unknown][] = [
  [/^\/auth\/(login|register)$/, { access_token: DEMO_TOKEN, refresh_token: DEMO_TOKEN, token_type: "bearer", tenant_slug: DEMO_TENANT_SLUG }],
  [/^\/auth\/refresh$/, { access_token: DEMO_TOKEN, refresh_token: DEMO_TOKEN, token_type: "bearer" }],
  [/^\/auth\/me$/, DEMO_USER],
  [/^\/knowledge-bases$/, DEMO_KNOWLEDGE_BASES],
  [/^\/agents$/, DEMO_AGENTS],
  [/^\/agents\/directory$/, DEMO_AGENTS],
  [/^\/agent\/runs$/, DEMO_RUNS],
  [/^\/tool-approvals$/, DEMO_APPROVALS],
  [/^\/tool-executions$/, DEMO_EXECUTIONS],
  [/^\/memories\/me$/, DEMO_MEMORIES],
  [/^\/data-sources$/, DEMO_DATA_SOURCES],
  [/^\/data-sources\/[^/]+\/runs$/, DEMO_DATA_SOURCE_RUNS],
  [/^\/mcp\/endpoints$/, DEMO_MCP_ENDPOINTS],
  [/^\/tools$/, DEMO_TOOLS],
  [/^\/skills$/, { scope: "enterprise", master_enabled: true, skills: DEMO_SKILLS }],
  [/^\/context\/facts$/, DEMO_CONTEXT_FACTS],
  [/^\/context\/conventions$/, DEMO_CONVENTIONS],
  [/^\/context\/entities$/, DEMO_CONTEXT_ENTITIES],
  [/^\/model-usage$/, DEMO_MODEL_USAGE],
  [/^\/teams$/, DEMO_TEAMS],
  [/^\/team-runs$/, DEMO_TEAM_RUNS],
  [/^\/devices$/, DEMO_DEVICES],
  [/^\/organizations$/, DEMO_ORGANIZATIONS],
  [/^\/departments$/, DEMO_DEPARTMENTS],
  [/^\/audit-logs$/, DEMO_AUDIT_LOGS],
  [/^\/oauth\/connections$/, DEMO_OAUTH],
  [/^\/artifacts$/, DEMO_ARTIFACTS],
  [/^\/collaborations$/, DEMO_COLLABORATIONS],
  [/^\/collaborations\/[^/]+$/, DEMO_COLLABORATION_DETAIL],
  [/^\/intelligence\/daily/, DEMO_DAILY],
  [/^\/v1\/workflows$/, DEMO_WORKFLOWS],
  [/^\/v1\/workflows\/[^/]+\/runs$/, [{ id: "wf-run-1", status: "SUCCEEDED", created_at: minutesAgo(12) }]],
  [/^\/v1\/workflows\/runs\/[^/]+$/, DEMO_WORKFLOW_RUN],
  [/^\/workspaces$/, DEMO_WORKSPACES],
  [/^\/learning\/candidates$/, DEMO_CANDIDATES],
  [/^\/autonomy\/schedules$/, DEMO_SCHEDULES],
  [/^\/agent\/delegations$/, DEMO_DELEGATIONS],
  [/^\/knowledge-bases\/[^/]+\/documents$/, []],
  [/^\/agent\/conversations$/, []],
];

function basePath(): string {
  try {
    return new URL(API_BASE, window.location.origin).pathname.replace(/\/+$/, "");
  } catch {
    return "/api";
  }
}

function demoEnabled(): boolean {
  if (DEFAULT_ON) return true;
  if (import.meta.env.VITE_DEMO === "1") return true;
  if (new URLSearchParams(window.location.search).get("demo") === "1") return true;
  try {
    return window.localStorage.getItem("ipx_demo") === "1";
  } catch {
    return false;
  }
}

let installed = false;

/**
 * 浏览器端安装 `/api` 拦截。必须在首次渲染之前调用，这样 `App` 初始化时
 * 就能读到演示用令牌，直接进入已登录状态。
 */
export function installDemoApi(): void {
  if (installed || typeof window === "undefined") return;
  if (!demoEnabled()) return;
  installed = true;

  session.set(DEMO_TOKEN, DEMO_TENANT_SLUG, DEMO_TOKEN);

  const base = basePath();
  const original = window.fetch.bind(window);

  window.fetch = async (input: RequestInfo | URL, _init?: RequestInit): Promise<Response> => {
    const raw =
      typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    let parsed: URL;
    try {
      parsed = new URL(raw, window.location.origin);
    } catch {
      return original(input);
    }

    const isApi = base ? parsed.pathname === base || parsed.pathname.startsWith(`${base}/`) : false;
    if (!isApi) return original(input);

    const path = parsed.pathname.slice(base.length) || "/";
    const matched = DEMO_ROUTES.find(([pattern]) => pattern.test(path));
    const payload = matched ? matched[1] : [];
    if (!matched) {
      console.info(`[demo] 未准备数据的接口，返回空结果：${path}`);
    }
    return new Response(JSON.stringify(payload), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };

  console.info(
    `[demo] 演示模式已启用：/api 请求由本地数据应答（${DEMO_ROUTES.length} 条路由）。` +
      "关闭方式：地址去掉 ?demo=1，或清掉 localStorage 的 ipx_demo。",
  );
}
