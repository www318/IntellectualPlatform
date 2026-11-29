import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";

import { api } from "../api";
import { formatDateTime, pageLabel } from "../lib/format";
import type {
  AgentRunSummary,
  AgentSummary,
  Citation,
  ExecutedStep,
  KnowledgeBase,
  MemoryItem,
} from "../types";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";

interface Props {
  knowledgeBases: KnowledgeBase[];
  notify: Notify;
  initialAgentId?: string;
}

interface ThreadMessage {
  key: string;
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  steps?: ExecutedStep[];
  status?: string;
}

const SUGGESTIONS = [
  "公司的采购审批流程是什么？超过 10 万元需要谁批准？",
  "总结这些文档里与本季度目标相关的内容",
  "这份合同有哪些付款和违约条款风险？",
  "对比两份制度文件的差异",
];

function stepDetail(step: ExecutedStep): string {
  if (step.error) return step.error;
  if (step.result == null) return "";
  const text = typeof step.result === "string" ? step.result : JSON.stringify(step.result);
  return text.length > 220 ? `${text.slice(0, 220)}…` : text;
}

export function Workbench({ knowledgeBases, notify, initialAgentId = "" }: Props) {
  const [kbId, setKbId] = useState(knowledgeBases[0]?.id ?? "");
  const [agentId, setAgentId] = useState(initialAgentId);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<ThreadMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [runs, setRuns] = useState<AgentRunSummary[]>([]);
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [memoryDraft, setMemoryDraft] = useState("");

  useEffect(() => {
    if (!kbId && knowledgeBases.length > 0) setKbId(knowledgeBases[0].id);
  }, [kbId, knowledgeBases]);

  // 从「数字员工」页派任务进来：切换执行者并开一段新对话。
  useEffect(() => {
    if (!initialAgentId) return;
    setAgentId(initialAgentId);
    setMessages([]);
    setConversationId(null);
  }, [initialAgentId]);

  const loadRuns = useCallback(async () => {
    try {
      setRuns(await api.agentRuns(8));
    } catch {
      setRuns([]);
    }
  }, []);

  const loadMemories = useCallback(async () => {
    try {
      setMemories(await api.memories());
    } catch {
      setMemories([]);
    }
  }, []);

  useEffect(() => {
    void api.agents().then(setAgents).catch(() => setAgents([]));
    void loadRuns();
    void loadMemories();
  }, [loadRuns, loadMemories]);

  const activeKb = useMemo(() => knowledgeBases.find((kb) => kb.id === kbId), [kbId, knowledgeBases]);

  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = question.trim();
    if (!text || !kbId || pending) return;
    setQuestion("");
    setMessages((previous) => [...previous, { key: `u-${Date.now()}`, role: "user", content: text }]);
    setPending(true);
    try {
      const result = await api.askAgent(kbId, {
        question: text,
        conversation_id: conversationId,
        agent_id: agentId || null,
      });
      setConversationId(result.conversation_id);
      setMessages((previous) => [
        ...previous,
        {
          key: result.run_id,
          role: "assistant",
          content: result.answer || result.summary || "这次运行没有生成可读答案。",
          citations: result.citations,
          steps: result.steps,
          status: result.status,
        },
      ]);
      if (result.status === "waiting_approval") notify("该任务需要审批，已提交给审批人");
      await loadRuns();
    } catch (error) {
      const message = error instanceof Error ? error.message : "任务执行失败";
      setMessages((previous) => [...previous, { key: `e-${Date.now()}`, role: "assistant", content: message, status: "failed" }]);
      notify(message);
    } finally {
      setPending(false);
    }
  }

  async function openRun(run: AgentRunSummary) {
    try {
      const detail = await api.run(run.id);
      setConversationId(detail.conversation_id ?? null);
      setKbId(run.knowledge_base_id);
      setMessages([
        { key: `${run.id}-question`, role: "user", content: detail.question },
        {
          key: run.id,
          role: "assistant",
          content: detail.answer || detail.error || "这次运行没有生成答案。",
          status: detail.status,
          steps: (detail.steps ?? []).map((step) => ({
            tool: step.tool_name,
            status: step.status,
            result: step.result,
            error: step.error ?? undefined,
          })),
        },
      ]);
    } catch (error) {
      notify(error instanceof Error ? error.message : "无法打开运行记录");
    }
  }

  function reset() {
    setMessages([]);
    setConversationId(null);
    setQuestion("");
  }

  async function saveMemory(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const content = memoryDraft.trim();
    if (content.length < 2) return;
    try {
      await api.createMemory(content);
      setMemoryDraft("");
      await loadMemories();
      notify("已记住这条信息");
    } catch (error) {
      notify(error instanceof Error ? error.message : "保存记忆失败");
    }
  }

  async function removeMemory(memory: MemoryItem) {
    if (!window.confirm("删除这条记忆？之后的任务不会再引用它。")) return;
    try {
      await api.deleteMemory(memory.id);
      await loadMemories();
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除失败");
    }
  }

  return (
    <section id="workbench" className="workbench">
      <div className="workbench-main">
        <div className="workbench-hero">
          <span className="hero-kicker">企业智能工作台</span>
          <h2>今天需要 IPX 完成什么？</h2>
          <p>用一句话描述任务。IPX 选择 Agent 和工具、只检索你有权查看的资料，答案附带原文引用。</p>
          <div className="workbench-scope">
            <label>
              知识库
              <select value={kbId} onChange={(event) => setKbId(event.target.value)}>
                {knowledgeBases.length === 0 && <option value="">尚未创建知识库</option>}
                {knowledgeBases.map((kb) => (
                  <option key={kb.id} value={kb.id}>{kb.name}</option>
                ))}
              </select>
            </label>
            <label>
              执行者
              <select value={agentId} onChange={(event) => setAgentId(event.target.value)}>
                <option value="">自动选择 Agent</option>
                {agents.map((agent) => (
                  <option key={agent.id} value={agent.id}>{agent.name}</option>
                ))}
              </select>
            </label>
            <button className="button subtle" type="button" onClick={reset}>新对话</button>
          </div>
        </div>

        {messages.length === 0 && (
          <div className="prompt-grid">
            {SUGGESTIONS.map((text) => (
              <button key={text} type="button" className="prompt-card" onClick={() => setQuestion(text)}>
                <Icon name="spark" size={15} />
                <span>{text}</span>
              </button>
            ))}
          </div>
        )}

        <div className="conversation workbench-thread">
          {messages.map((message) => (
            <div key={message.key} className={`conversation-message ${message.role}`}>
              <strong>{message.role === "user" ? "你" : agents.find((agent) => agent.id === agentId)?.name ?? "IPX Agent"}</strong>
              <p>{message.content}</p>
              {message.status === "waiting_approval" && <small className="run-status waiting_approval">等待审批</small>}
              {message.steps && message.steps.length > 0 && (
                <details className="trace">
                  <summary>执行轨迹 · {message.steps.length} 步</summary>
                  <ul className="trace-list">
                    {message.steps.map((step, index) => (
                      <li key={`${message.key}-${index}`}>
                        <span className="trace-tool">{step.tool ?? "工具"}</span>
                        <span className={`run-status ${step.status ?? ""}`}>{step.status ?? "-"}</span>
                        {stepDetail(step) && <small>{stepDetail(step)}</small>}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
              {message.role === "assistant" &&
                (message.citations ?? []).map((citation, index) => (
                  <div key={`${message.key}-c-${index}`} className="citation">
                    <span className="citation-source">
                      {citation.filename}{pageLabel(citation.page_start, citation.page_end)} · 片段 {(citation.chunk_index ?? 0) + 1}
                    </span>
                    {citation.text}
                  </div>
                ))}
            </div>
          ))}
          {pending && (
            <div className="conversation-message assistant">
              <strong>IPX Agent</strong>
              <p className="muted">正在规划步骤并检索资料…</p>
            </div>
          )}
        </div>

        <form className="workbench-composer" onSubmit={ask}>
          <textarea
            aria-label="描述任务"
            rows={2}
            placeholder={activeKb ? `在「${activeKb.name}」范围内提问，或描述要完成的任务` : "请先在管理端创建知识库"}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) event.currentTarget.form?.requestSubmit();
            }}
          />
          <div className="composer-actions">
            <small>{conversationId ? "继续当前对话，引用仍可回溯原文" : "⌘/Ctrl + Enter 发送"}</small>
            <button className="button primary" type="submit" disabled={!kbId || pending || question.trim().length < 2}>
              <Icon name="spark" size={15} />
              {pending ? "执行中…" : "派发任务"}
            </button>
          </div>
        </form>
      </div>

      <aside className="workbench-rail">
        <section className="panel">
          <div className="panel-head">
            <div>
              <h3>最近任务</h3>
              <p>你发起的最近运行</p>
            </div>
            <button className="button subtle" type="button" onClick={() => void loadRuns()}>刷新</button>
          </div>
          <div className="run-list">
            {runs.map((run) => (
              <button key={run.id} type="button" className="run-row" onClick={() => void openRun(run)}>
                <span className="run-question">{run.question}</span>
                <span className="run-meta">
                  <span className={`run-status ${run.status}`}>{run.status}</span>
                  <small>{run.agent_name ?? "Agent"} · {run.step_count} 步 · {formatDateTime(run.created_at)}</small>
                </span>
              </button>
            ))}
            {runs.length === 0 && <p className="muted">还没有运行记录，先派发一个任务。</p>}
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <div>
              <h3>我的记忆</h3>
              <p>只对你生效，可随时删除</p>
            </div>
          </div>
          <form className="memory-form" onSubmit={saveMemory}>
            <input
              aria-label="新增记忆"
              placeholder="例如：报表默认按季度汇总"
              value={memoryDraft}
              onChange={(event) => setMemoryDraft(event.target.value)}
            />
            <button className="button primary" type="submit" disabled={memoryDraft.trim().length < 2}>记住</button>
          </form>
          <ul className="memory-list">
            {memories.map((memory) => (
              <li key={memory.id}>
                <span>{memory.content}</span>
                <button className="icon-button" type="button" aria-label="删除记忆" onClick={() => void removeMemory(memory)}>
                  <Icon name="close" size={13} />
                </button>
              </li>
            ))}
            {memories.length === 0 && <li className="muted">还没有记录任何长期记忆。</li>}
          </ul>
        </section>
      </aside>
    </section>
  );
}
