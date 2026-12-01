import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { api } from "../api";
import { formatDateTime } from "../lib/format";
import type { AgentDirectoryEntry, AgentRunSummary, KnowledgeBase, ToolApproval } from "../types";
import {
  ContentPanel,
  DataRow,
  EmptyHint,
  PrimaryButton,
  SearchField,
} from "./content";
import type { Tone } from "./content";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";
import { PageHeader, StatStrip } from "./ui";
import "../pages/home.css";

interface Props {
  knowledgeBases: KnowledgeBase[];
  isAdmin: boolean;
  notify: Notify;
  /** 带着问题（和可选的执行者）进入 AI 对话。 */
  onStart: (question: string, agentId?: string, autoSubmit?: boolean) => void;
  onNavigate: (view: "chat" | "workspace" | "employees" | "workflows" | "datasources" | "approvals" | "runs" | "activity") => void;
}

/** 示例问题：点击后填进输入框，用户可再改。 */
const QUICK_ACTIONS = [
  { key: "knowledge", icon: "book", title: "查询企业知识", prompt: "公司最新的采购审批流程是什么？超过 10 万元需要谁批准？" },
  { key: "report", icon: "file", title: "生成分析报告", prompt: "基于知识库内容生成一份季度经营分析报告" },
  { key: "code", icon: "code", title: "分析代码项目", prompt: "分析这个项目的模块划分与关键调用链" },
  { key: "flow", icon: "flow", title: "了解审批流程", prompt: "公司的采购审批流程有哪些步骤？请注明依据。" },
] as const;

const STATUS_TEXT: Record<string, string> = {
  queued: "排队中",
  running: "运行中",
  waiting_approval: "待审批",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

const STATUS_TONE: Record<string, Tone> = {
  queued: "neutral",
  running: "warn",
  waiting_approval: "warn",
  completed: "ok",
  failed: "bad",
  cancelled: "neutral",
};

const RUNNING_STATUSES = ["queued", "running", "waiting_approval"];

export function HomePanel({ knowledgeBases, isAdmin, notify, onStart, onNavigate }: Props) {
  const [question, setQuestion] = useState("");
  const [agentId, setAgentId] = useState("");
  const [kbId, setKbId] = useState("");
  const [agents, setAgents] = useState<AgentDirectoryEntry[]>([]);
  const [runs, setRuns] = useState<AgentRunSummary[]>([]);
  const [approvals, setApprovals] = useState<ToolApproval[]>([]);
  const [dataSources, setDataSources] = useState<{ id: string; name: string; status: string; last_error: string | null }[]>([]);
  const [runQuery, setRunQuery] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const composerRef = useRef<HTMLTextAreaElement>(null);

  const load = useCallback(async () => {
    setRefreshing(true);
    try {
      const [directory, recent] = await Promise.all([api.agentDirectory(), api.agentRuns(20)]);
      setAgents(directory);
      setRuns(recent);

      if (isAdmin) {
        // 审批与数据源状态只在管理员视图里有意义，失败时不阻断首页。
        const [pending, sources] = await Promise.allSettled([
          api.toolApprovals(),
          api.dataSources(),
        ]);
        setApprovals(pending.status === "fulfilled" ? pending.value : []);
        setDataSources(
          sources.status === "fulfilled"
            ? sources.value.map((source) => ({
                id: source.id,
                name: source.name,
                status: source.status,
                last_error: source.last_error,
              }))
            : [],
        );
      }
    } catch (error) {
      notify(error instanceof Error ? error.message : "首页数据加载失败");
    } finally {
      setRefreshing(false);
    }
  }, [isAdmin, notify]);

  useEffect(() => {
    void load();
  }, [load]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = question.trim();
    if (text.length < 2) return;
    if (knowledgeBases.length === 0) {
      notify("还没有知识库，请先在「知识库」里创建一个");
      return;
    }
    onStart(text, agentId || undefined, true);
    setQuestion("");
  }

  const activeRuns = runs.filter((run) => RUNNING_STATUSES.includes(run.status)).length;
  const pendingApprovals = approvals.filter((approval) => approval.status === "pending");
  const failedSources = dataSources.filter((source) => source.status === "error" || source.status === "failed");
  const documents = knowledgeBases.reduce((total, kb) => total + (kb.document_count ?? 0), 0);
  const availableAgents = agents.filter((agent) => agent.status === "active").length;

  const filteredRuns = runs.filter((run) =>
    `${run.question} ${run.agent_name ?? ""} ${STATUS_TEXT[run.status] ?? run.status}`
      .toLocaleLowerCase().includes(runQuery.trim().toLocaleLowerCase()),
  );
  /** 进行中的任务排在前面，其余按返回顺序；只在这里出现一次，避免与「运行与 Trace」重复。 */
  const taskRows = [
    ...filteredRuns.filter((run) => RUNNING_STATUSES.includes(run.status)),
    ...filteredRuns.filter((run) => !RUNNING_STATUSES.includes(run.status)),
  ];
  const runningCount = taskRows.filter((run) => RUNNING_STATUSES.includes(run.status)).length;

  function focusComposer() {
    composerRef.current?.focus();
  }

  return (
    <section className="cx-home">
      <PageHeader
        title="工作台"
        subtitle="查看企业知识、任务进展和需要处理的审批。"
        actions={
          <>
            <button className="cx-secondary-button" type="button" onClick={() => void load()} disabled={refreshing}>
              <Icon name="clock" size={15} />
              {refreshing ? "刷新中" : "刷新数据"}
            </button>
            <PrimaryButton onClick={focusComposer}>
              <Icon name="plus" size={15} />
              新建任务
            </PrimaryButton>
          </>
        }
      />

      <StatStrip
        items={[
          { label: "运行中任务", value: activeRuns, hint: `${runs.length} 个最近任务`, onSelect: () => onNavigate("chat") },
          {
            label: "待审批",
            value: pendingApprovals.length,
            hint: "高风险操作",
            tone: pendingApprovals.length > 0 ? "warn" : "default",
            onSelect: () => onNavigate("approvals"),
          },
          { label: "知识文档", value: documents, hint: `${knowledgeBases.length} 个知识库`, onSelect: () => onNavigate("workspace") },
          {
            label: "数据源异常",
            value: failedSources.length,
            hint: failedSources.length > 0 ? "需要修复" : "索引健康",
            tone: failedSources.length > 0 ? "bad" : "ok",
            onSelect: () => onNavigate("datasources"),
          },
        ]}
      />

      <div className="cx-home-canvas">
        <aside className="cx-home-col cx-home-col-queue" aria-label="我的任务">
          <ContentPanel
            title="我的任务"
            detail={runningCount > 0 ? `${runningCount} 个进行中，其余为最近完成` : "最近发起的任务"}
            actions={
              <button type="button" className="cx-link" onClick={() => onNavigate("runs")}>
                全部运行 →
              </button>
            }
          >
            <SearchField
              className="cx-home-search"
              value={runQuery}
              onChange={setRunQuery}
              placeholder="搜索任务或执行者"
            />
            <div className="cx-stack-sm cx-home-runs">
              {taskRows.map((run) => (
                <DataRow
                  key={run.id}
                  name={run.question}
                  detail={`${run.agent_name ?? "Agent"} · ${run.step_count} 步 · ${formatDateTime(run.created_at)}`}
                  state={STATUS_TEXT[run.status] ?? run.status}
                  tone={STATUS_TONE[run.status] ?? "neutral"}
                  action={RUNNING_STATUSES.includes(run.status) ? "追踪" : "查看"}
                  onAction={() => onStart(run.question, run.agent_id ?? undefined)}
                />
              ))}
              {taskRows.length === 0 && (
                <EmptyHint>{runQuery ? "没有匹配的任务" : "还没有任务记录，先派发一个任务。"}</EmptyHint>
              )}
            </div>
          </ContentPanel>
        </aside>

        <div className="cx-home-col cx-home-col-main">
          <ContentPanel
            title="发起 AI 任务"
            detail="明确任务目标，系统自动匹配 Agent；提交后可追踪工具调用与引用。"
          >
            <form className="cx-home-composer" onSubmit={submit}>
              <textarea
                ref={composerRef}
                aria-label="描述任务"
                rows={3}
                placeholder="输入业务目标，例如：汇总本周销售变化并生成可引用的报告…"
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
                    event.currentTarget.form?.requestSubmit();
                  }
                }}
              />
              <div className="cx-home-scope">
                <label className="cx-home-field">
                  <span>知识范围</span>
                  <select value={kbId} onChange={(event) => setKbId(event.target.value)}>
                    <option value="">企业知识库</option>
                    {knowledgeBases.map((kb) => (
                      <option key={kb.id} value={kb.id}>{kb.name}</option>
                    ))}
                  </select>
                </label>
                <label className="cx-home-field">
                  <span>执行者</span>
                  <select value={agentId} onChange={(event) => setAgentId(event.target.value)}>
                    <option value="">自动选择</option>
                    {agents.map((agent) => (
                      <option key={agent.id} value={agent.id}>{agent.name}</option>
                    ))}
                  </select>
                </label>
                <PrimaryButton type="submit" disabled={question.trim().length < 2}>
                  开始执行
                </PrimaryButton>
              </div>
            </form>

            <div className="cx-home-examples" aria-label="示例任务">
              {QUICK_ACTIONS.map((action) => (
                <button
                  key={action.key}
                  type="button"
                  className="cx-home-example"
                  onClick={() => setQuestion(action.prompt)}
                >
                  <span className="cx-home-example-icon"><Icon name={action.icon} size={14} /></span>
                  <span>{action.title}</span>
                </button>
              ))}
            </div>
          </ContentPanel>
        </div>

        <aside className="cx-home-col cx-home-col-context" aria-label="待办与资源">
          <ContentPanel title="待办" detail="需要你决定的审批与异常">
            <div className="cx-stack-sm">
              <DataRow
                name="全部待办"
                detail="收件箱里等待确认与近期失败"
                action="前往"
                onAction={() => onNavigate("activity")}
              />
              {isAdmin ? (
                <>
                  <DataRow
                    name={`${pendingApprovals.length} 项待审批`}
                    detail="高风险操作需要人工确认"
                    state={pendingApprovals.length > 0 ? "待处理" : "正常"}
                    tone={pendingApprovals.length > 0 ? "warn" : "ok"}
                    action="前往"
                    onAction={() => onNavigate("approvals")}
                  />
                  <DataRow
                    name={`${failedSources.length} 个数据源异常`}
                    detail={failedSources.length > 0 ? "同步失败，需要修复" : "索引健康"}
                    state={failedSources.length > 0 ? "异常" : "正常"}
                    tone={failedSources.length > 0 ? "bad" : "ok"}
                    action="前往"
                    onAction={() => onNavigate("datasources")}
                  />
                </>
              ) : null}
            </div>
          </ContentPanel>

          <ContentPanel title="知识与能力" detail="进入常用资源">
            <div className="cx-stack-sm">
              <DataRow
                name={`${knowledgeBases.length} 个知识库`}
                detail={`${documents} 份文档可检索`}
                action="进入"
                onAction={() => onNavigate("workspace")}
              />
              <DataRow
                name={`${agents.length} 位数字员工`}
                detail={`${availableAgents} 位可派任务`}
                action="进入"
                onAction={() => onNavigate("employees")}
              />
              <DataRow
                name={`${runs.length} 个最近任务`}
                detail={`${activeRuns} 个正在执行`}
                action="进入"
                onAction={() => onNavigate("runs")}
              />
            </div>
          </ContentPanel>
        </aside>
      </div>
    </section>
  );
}
