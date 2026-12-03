import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { api, streamAgent } from "../api";
import { formatDateTime, pageLabel } from "../lib/format";
import type {
  AgentRunSummary,
  AgentSummary,
  Citation,
  ConversationSummary,
  ExecutedStep,
  KnowledgeBase,
  MemoryItem,
} from "../types";
import {
  ContentPanel,
  DataRow,
  EmptyHint,
  PageHeader,
  PrimaryButton,
  StatePill,
} from "./content";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";
import "../pages/chat.css";

interface Props {
  knowledgeBases: KnowledgeBase[];
  notify: Notify;
  initialAgentId?: string;
  /** 从工作台首页带进来的问题，预填在输入框里等用户确认。 */
  initialQuestion?: string;
  initialAutoSubmit?: boolean;
  /** 每次自增就开一段新对话，桌面端的 ⌘N 走这条路。 */
  newSessionToken?: number;
}

interface ThreadMessage {
  key: string;
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  steps?: ExecutedStep[];
  status?: string;
}

/** 一段打开着的对话：标签页、工作区与运行中的步骤都挂在这里。 */
interface ChatSession {
  key: string;
  conversationId: string | null;
  title: string;
  kbId: string;
  agentId: string;
  messages: ThreadMessage[];
  live: ExecutedStep[];
  running: boolean;
  status: string;
}

const SUGGESTIONS = [
  "公司的采购审批流程是什么？超过 10 万元需要谁批准？",
  "总结这些文档里与本季度目标相关的内容",
  "这份合同有哪些付款和违约条款风险？",
  "对比两份制度文件的差异",
];

const STEP_LABEL: Record<string, string> = {
  planned: "待执行",
  running: "执行中",
  completed: "完成",
  failed: "失败",
  skipped: "已跳过",
  waiting_approval: "等待审批",
};

/** 助手回答顶部的状态徽标文案。 */
const ANSWER_STATUS: Record<string, string> = {
  completed: "已完成",
  running: "执行中",
  waiting_approval: "等待审批",
  failed: "失败",
  cancelled: "已取消",
};

/** The key of the message the streamed answer is written into. */
const LIVE_ANSWER_KEY = "a-live";

/** How often the collected answer text is pushed into the thread. */
const DELTA_FLUSH_MS = 40;

function citationStatusLabel(citation: Citation): string {
  if (citation.source_type !== "web") return "";
  switch (citation.citation_status) {
    case "cited": return "回答已引用";
    case "retrieved": return "已抓取，回答未显式标注";
    case "fetched": return "网页已抓取";
    default: return "网页来源";
  }
}

function stepDetail(step: ExecutedStep): string {
  if (step.error) return step.error;
  if (step.result == null) return "";
  const text = typeof step.result === "string" ? step.result : JSON.stringify(step.result);
  return text.length > 220 ? `${text.slice(0, 220)}…` : text;
}

function blankSession(key: string): ChatSession {
  return {
    key,
    conversationId: null,
    title: "新对话",
    kbId: "",
    agentId: "",
    messages: [],
    live: [],
    running: false,
    status: "",
  };
}

export function Workbench({
  knowledgeBases,
  notify,
  initialAgentId = "",
  initialQuestion = "",
  initialAutoSubmit = false,
  newSessionToken = 0,
}: Props) {
  const firstKey = useRef(`s-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
  const [sessions, setSessions] = useState<ChatSession[]>(() => [blankSession(firstKey.current)]);
  const [activeKey, setActiveKey] = useState(firstKey.current);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [question, setQuestion] = useState("");
  const [runs, setRuns] = useState<AgentRunSummary[]>([]);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [memoryDraft, setMemoryDraft] = useState("");
  /** 右栏「任务过程 / 来源与证据」当前查看的回答；为空时跟随最后一条。 */
  const [focusMessageKey, setFocusMessageKey] = useState<string | null>(null);
  const autoStarted = useRef(false);
  // The answer arrives token by token. Rendering every token separately would
  // mean one re-render per token, so the text is collected and flushed on a
  // short timer: still visibly typed, but not a render storm.
  const deltaBuffer = useRef<{ key: string; text: string } | null>(null);
  const deltaTimer = useRef<number | null>(null);

  const active = useMemo(
    () => sessions.find((session) => session.key === activeKey) ?? sessions[0],
    [sessions, activeKey],
  );

  const patchSession = useCallback((key: string, patch: (session: ChatSession) => ChatSession) => {
    setSessions((previous) => previous.map((session) => (session.key === key ? patch(session) : session)));
  }, []);

  /** Append text to the live answer of one session. */
  const appendDelta = useCallback(
    (key: string, text: string) => {
      patchSession(key, (current) => {
        const messages = current.messages.slice();
        const last = messages[messages.length - 1];
        if (last && last.role === "assistant" && last.key === LIVE_ANSWER_KEY) {
          messages[messages.length - 1] = { ...last, content: last.content + text };
        } else {
          messages.push({ key: LIVE_ANSWER_KEY, role: "assistant", content: text });
        }
        return { ...current, messages };
      });
    },
    [patchSession],
  );

  const flushDelta = useCallback(() => {
    if (deltaTimer.current !== null) {
      window.clearTimeout(deltaTimer.current);
      deltaTimer.current = null;
    }
    const buffered = deltaBuffer.current;
    deltaBuffer.current = null;
    if (buffered?.text) appendDelta(buffered.key, buffered.text);
  }, [appendDelta]);

  const pushDelta = useCallback(
    (key: string, text: string) => {
      if (!text) return;
      if (!deltaBuffer.current || deltaBuffer.current.key !== key) {
        flushDelta();
        deltaBuffer.current = { key, text: "" };
      }
      deltaBuffer.current.text += text;
      if (deltaTimer.current === null) {
        deltaTimer.current = window.setTimeout(flushDelta, DELTA_FLUSH_MS);
      }
    },
    [flushDelta],
  );

  useEffect(
    () => () => {
      if (deltaTimer.current !== null) window.clearTimeout(deltaTimer.current);
    },
    [],
  );

  // 知识库与执行者是每段对话各自的：换标签页不应该把上一段的知识范围带过去。
  useEffect(() => {
    if (knowledgeBases.length === 0) return;
    setSessions((previous) =>
      previous.map((session) => (session.kbId ? session : { ...session, kbId: knowledgeBases[0].id })),
    );
  }, [knowledgeBases]);

  // 从「数字员工」页派任务进来：切换执行者并开一段新对话。
  useEffect(() => {
    if (!initialAgentId) return;
    setAgentIdForActive(initialAgentId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialAgentId]);

  // 从工作台首页带进来的问题只预填，由用户确认后再发送。
  useEffect(() => {
    if (initialQuestion) setQuestion(initialQuestion);
  }, [initialQuestion]);

  const loadRuns = useCallback(async () => {
    try {
      setRuns(await api.agentRuns(8));
    } catch {
      setRuns([]);
    }
  }, []);

  const loadConversations = useCallback(async () => {
    try {
      setConversations(await api.conversations(30));
    } catch {
      setConversations([]);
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
    void loadConversations();
    void loadMemories();
  }, [loadRuns, loadConversations, loadMemories]);

  function setAgentIdForActive(value: string) {
    if (!active) return;
    patchSession(active.key, (session) => ({ ...session, agentId: value }));
  }

  function newSession() {
    const session = blankSession(`s-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
    setSessions((previous) => [...previous, session]);
    setActiveKey(session.key);
    setQuestion("");
  }

  // 桌面端的 ⌘N：外壳发一个事件，工作区在这里开一段新对话。
  useEffect(() => {
    if (!newSessionToken) return;
    newSession();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [newSessionToken]);

  function closeSession(key: string) {
    setSessions((previous) => {
      const remaining = previous.filter((session) => session.key !== key);
      if (remaining.length === 0) {
        const replacement = blankSession(`s-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
        setActiveKey(replacement.key);
        return [replacement];
      }
      if (key === activeKey) setActiveKey(remaining[remaining.length - 1].key);
      return remaining;
    });
  }

  async function openConversation(item: ConversationSummary) {
    const existing = sessions.find((session) => session.conversationId === item.id);
    if (existing) {
      setActiveKey(existing.key);
      return;
    }
    try {
      const detail = await api.conversation(item.id);
      const session: ChatSession = {
        ...blankSession(`s-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`),
        conversationId: item.id,
        title: item.title || "对话",
        kbId: item.knowledge_base_id,
        messages: detail.messages.map((message, index) => ({
          key: `${item.id}-${index}`,
          role: message.role,
          content: message.content,
          citations: message.citations,
        })),
      };
      setSessions((previous) => [...previous, session]);
      setActiveKey(session.key);
    } catch (error) {
      notify(error instanceof Error ? error.message : "无法打开这段对话");
    }
  }

  async function execute(text: string) {
    const session = active;
    if (!text || !session || !session.kbId || session.running) return;
    const key = session.key;
    setQuestion("");
    patchSession(key, (current) => ({
      ...current,
      title: current.messages.length === 0 ? text.slice(0, 40) : current.title,
      messages: [...current.messages, { key: `u-${Date.now()}`, role: "user", content: text }],
      live: [],
      running: true,
      status: "running",
    }));

    try {
      await streamAgent(
        session.kbId,
        {
          question: text,
          conversation_id: session.conversationId,
          agent_id: session.agentId || null,
        },
        (event) => {
          switch (event.type) {
            case "run":
              patchSession(key, (current) => ({
                ...current,
                conversationId: event.conversation_id ?? current.conversationId,
              }));
              break;
            case "plan":
              patchSession(key, (current) => ({
                ...current,
                live: (event.steps ?? []).map((step) => ({
                  step_id: step.step_id,
                  tool: step.tool,
                  status: "planned",
                })),
              }));
              break;
            case "step_started":
              patchSession(key, (current) => {
                const known = current.live.some((step) => step.step_id === event.step_id);
                const started: ExecutedStep = {
                  step_id: event.step_id,
                  tool: event.tool,
                  status: "running",
                };
                return {
                  ...current,
                  live: known
                    ? current.live.map((step) =>
                        step.step_id === event.step_id ? { ...step, status: "running" } : step,
                      )
                    : [...current.live, started],
                };
              });
              break;
            case "step_finished":
              patchSession(key, (current) => ({
                ...current,
                live: current.live.map((step) =>
                  step.step_id === event.step_id
                    ? { ...step, status: event.status, duration_ms: event.duration_ms, error: event.error }
                    : step,
                ),
              }));
              break;
            case "delta":
              pushDelta(key, event.text ?? "");
              break;
            case "answer": {
              // The final answer replaces the streamed text: it is the
              // authoritative version, trimmed and with its citations.
              flushDelta();
              patchSession(key, (current) => {
                const messages = current.messages.slice();
                const final: ThreadMessage = {
                  key: LIVE_ANSWER_KEY,
                  role: "assistant",
                  content: event.answer || "这次运行没有生成可读答案。",
                  citations: event.citations ?? [],
                };
                const last = messages[messages.length - 1];
                if (last && last.role === "assistant" && last.key === LIVE_ANSWER_KEY) {
                  messages[messages.length - 1] = final;
                } else {
                  messages.push(final);
                }
                return { ...current, messages };
              });
              break;
            }
            case "done":
              patchSession(key, (current) => ({
                ...current,
                running: false,
                status: event.status ?? "completed",
              }));
              if (event.status === "waiting_approval") notify("该任务需要审批，已提交给审批人");
              break;
            case "error":
              patchSession(key, (current) => ({
                ...current,
                running: false,
                status: "failed",
                messages: [
                  ...current.messages,
                  {
                    key: `e-${Date.now()}`,
                    role: "assistant",
                    content: event.detail ?? "任务执行失败",
                    status: "failed",
                  },
                ],
              }));
              break;
            default:
              break;
          }
        },
      );
      await loadRuns();
      await loadConversations();
    } catch (error) {
      const message = error instanceof Error ? error.message : "任务执行失败";
      patchSession(key, (current) => ({
        ...current,
        running: false,
        status: "failed",
        messages: [
          ...current.messages,
          { key: `e-${Date.now()}`, role: "assistant", content: message, status: "failed" },
        ],
      }));
      notify(message);
    }
  }

  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await execute(question.trim());
  }

  useEffect(() => {
    if (!initialAutoSubmit || autoStarted.current || !initialQuestion.trim() || !active?.kbId) return;
    autoStarted.current = true;
    void execute(initialQuestion.trim());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialAutoSubmit, initialQuestion, active?.kbId]);

  async function openRun(run: AgentRunSummary) {
    try {
      const detail = await api.run(run.id);
      const session: ChatSession = {
        ...blankSession(`s-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`),
        conversationId: detail.conversation_id ?? null,
        title: detail.question.slice(0, 40),
        kbId: run.knowledge_base_id,
        messages: [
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
        ],
      };
      setSessions((previous) => [...previous, session]);
      setActiveKey(session.key);
    } catch (error) {
      notify(error instanceof Error ? error.message : "无法打开运行记录");
    }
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

  const activeKb = useMemo(
    () => knowledgeBases.find((kb) => kb.id === active?.kbId),
    [active?.kbId, knowledgeBases],
  );
  const agentName = agents.find((agent) => agent.id === active?.agentId)?.name;

  /** 右栏默认跟随最后一条助手消息；点某条回答可以锁定查看它的步骤与引用。 */
  const assistantMessages = useMemo(
    () => (active?.messages ?? []).filter((message) => message.role === "assistant"),
    [active?.messages],
  );
  const focusMessage = useMemo(() => {
    if (focusMessageKey) {
      const matched = assistantMessages.find((message) => message.key === focusMessageKey);
      if (matched) return matched;
    }
    return assistantMessages[assistantMessages.length - 1] ?? null;
  }, [assistantMessages, focusMessageKey]);

  const focusSteps = focusMessage?.steps ?? [];
  const focusCitations = focusMessage?.citations ?? [];

  /** 引用跳转：按需解析 source_url，不在列表渲染时逐条请求。 */
  async function openCitation(citation: Citation) {
    const externalUrl = citation.source_url ?? citation.url;
    if (citation.source_type === "web" && externalUrl) {
      try {
        const parsed = new URL(externalUrl);
        if (parsed.protocol === "https:" || parsed.protocol === "http:") {
          window.open(parsed.href, "_blank", "noopener,noreferrer");
          return;
        }
      } catch {
        // Invalid external citation URL falls through to the standard message.
      }
      notify("网页来源地址无效");
      return;
    }
    if (!citation.document_id) {
      notify("这条引用没有可跳转的原文地址");
      return;
    }
    try {
      const link = await api.sourceLink(
        citation.document_id,
        citation.version ?? 1,
        citation.chunk_index ?? 0,
      );
      if (link.source_url) window.open(link.source_url, "_blank", "noopener");
      else notify("原文暂时无法打开");
    } catch (error) {
      notify(error instanceof Error ? error.message : "无法打开原文");
    }
  }

  const topic = active?.title && active.title !== "新对话" ? active.title : "新建任务";

  return (
    <section id="workbench" className="cx-chat">
      <PageHeader
        title="AI 对话"
        subtitle="提出问题、观察执行并核对来源。"
        actions={
          <button className="cx-secondary-button" type="button" onClick={newSession}>
            <Icon name="plus" size={15} />
            新对话
          </button>
        }
      />

      <div className="cx-layout cx-chat-layout">
        <ContentPanel
          className="cx-chat-main"
          title={topic}
          detail={`知识范围：${activeKb?.name ?? "尚未选择"}    执行者：${agentName ?? "自动选择"}    引用已启用`}
          actions={
            <div className="cx-chat-scope">
              <label>
                知识库
                <select
                  value={active?.kbId ?? ""}
                  onChange={(event) =>
                    active && patchSession(active.key, (session) => ({ ...session, kbId: event.target.value }))
                  }
                >
                  {knowledgeBases.length === 0 && <option value="">尚未创建知识库</option>}
                  {knowledgeBases.map((kb) => (
                    <option key={kb.id} value={kb.id}>{kb.name}</option>
                  ))}
                </select>
              </label>
              <label>
                执行者
                <select
                  value={active?.agentId ?? ""}
                  onChange={(event) =>
                    active && patchSession(active.key, (session) => ({ ...session, agentId: event.target.value }))
                  }
                >
                  <option value="">自动选择 Agent</option>
                  {agents.map((agent) => (
                    <option key={agent.id} value={agent.id}>{agent.name}</option>
                  ))}
                </select>
              </label>
            </div>
          }
          bodyClassName="cx-chat-body"
        >
          {sessions.length > 1 && (
            <div className="session-tabs" role="tablist" aria-label="打开的对话">
              {sessions.map((session) => (
                <div
                  key={session.key}
                  className={`session-tab${session.key === activeKey ? " active" : ""}`}
                  role="tab"
                  aria-selected={session.key === activeKey}
                >
                  <button type="button" onClick={() => setActiveKey(session.key)} title={session.title}>
                    <span>{session.title}</span>
                    {session.running && <span className="session-tab-spinner" aria-label="执行中" />}
                  </button>
                  {sessions.length > 1 && (
                    <button
                      type="button"
                      className="session-tab-close"
                      aria-label="关闭这段对话"
                      onClick={() => closeSession(session.key)}
                    >
                      <Icon name="close" size={11} />
                    </button>
                  )}
                </div>
              ))}
              <button type="button" className="session-tab-add" onClick={newSession} title="新对话">
                <Icon name="plus" size={13} />
              </button>
            </div>
          )}

          <div className="cx-chat-thread conversation">
            {(active?.messages ?? []).map((message) => (
              <div
                key={message.key}
                className={`conversation-message ${message.role}`}
                onClick={message.role === "assistant" ? () => setFocusMessageKey(message.key) : undefined}
              >
                {message.role === "assistant" && (
                  <div className="cx-chat-answer-head">
                    <strong>{agentName ?? "IPX Agent"}</strong>
                    <StatePill
                      label={ANSWER_STATUS[message.status ?? ""] ?? "已完成"}
                      tone={message.status === "failed" ? "bad" : message.status === "waiting_approval" ? "warn" : "ok"}
                    />
                  </div>
                )}
                <p>{message.content}</p>
                {message.status === "waiting_approval" && <small className="run-status waiting_approval">等待审批</small>}
                {message.role === "assistant" &&
                  (message.citations ?? []).length > 0 && (
                    <div className="cx-chat-citations">
                      {(message.citations ?? []).map((citation, index) => (
                        <div key={`${message.key}-c-${index}`} className="cx-chat-citation">
                          <span className="cx-chat-citation-index">[{index + 1}]</span>
                          <span className="cx-chat-citation-name">
                            {citation.filename}
                            {pageLabel(citation.page_start, citation.page_end)}
                          </span>
                          {citation.source_type === "web" && (
                            <small className="cx-chat-citation-status">{citationStatusLabel(citation)}</small>
                          )}
                          <button type="button" className="cx-link" onClick={() => void openCitation(citation)}>
                            {citation.source_type === "web" ? "打开网页 ↗" : "打开原文 ↗"}
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
              </div>
            ))}

            {active?.running && (
              <div className="conversation-message assistant cx-chat-live">
                <div className="cx-chat-answer-head">
                  <strong>{agentName ?? "IPX Agent"}</strong>
                  <StatePill label="执行中" tone="warn" />
                </div>
                {active.live.length === 0 ? (
                  <p className="muted">正在规划步骤并检索资料…</p>
                ) : (
                  <ul className="live-step-list">
                    {active.live.map((step, index) => (
                      <li key={step.step_id ?? index} className={`live-step ${step.status ?? ""}`}>
                        <span className="live-step-tool">{step.tool ?? "工具"}</span>
                        <span className="live-step-status">{STEP_LABEL[step.status ?? ""] ?? step.status}</span>
                        {step.duration_ms !== undefined && (
                          <span className="live-step-duration">{step.duration_ms}ms</span>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>

          <form className="cx-chat-composer" onSubmit={ask}>
            <textarea
              aria-label="描述任务"
              rows={3}
              placeholder="继续提问；Ctrl / ⌘ + Enter 发送"
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) event.currentTarget.form?.requestSubmit();
              }}
            />
            <div className="cx-chat-composer-foot">
              <small>本次对话使用当前身份与知识权限</small>
              <PrimaryButton type="submit" disabled={!active?.kbId || active?.running || question.trim().length < 2}>
                {active?.running ? "执行中…" : "发送"}
              </PrimaryButton>
            </div>
          </form>

          {(active?.messages.length ?? 0) === 0 && (
            <div className="cx-chat-examples">
              <strong>常用任务示例</strong>
              <div className="prompt-grid">
                {SUGGESTIONS.map((text) => (
                  <button key={text} type="button" className="prompt-card" onClick={() => setQuestion(text)}>
                    <span>{text}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </ContentPanel>

        <div className="cx-stack cx-chat-rail">
          <ContentPanel title="任务过程" detail="每一步可追踪，并保留失败原因。">
            {focusSteps.length > 0 ? (
              <div className="cx-stack-sm">
                {focusSteps.map((step, index) => (
                  <DataRow
                    key={`${focusMessage?.key ?? "step"}-${index}`}
                    name={step.tool ?? "工具"}
                    detail={stepDetail(step) || "可查看详情与耗时"}
                    state={STEP_LABEL[step.status ?? ""] ?? step.status ?? "未知"}
                    tone={step.status === "completed" ? "ok" : step.status === "failed" ? "bad" : "warn"}
                    action="详情"
                  />
                ))}
              </div>
            ) : active?.running && active.live.length > 0 ? (
              <div className="cx-stack-sm">
                {active.live.map((step, index) => (
                  <DataRow
                    key={step.step_id ?? index}
                    name={step.tool ?? "工具"}
                    detail={step.duration_ms !== undefined ? `耗时 ${step.duration_ms}ms` : "正在执行"}
                    state={STEP_LABEL[step.status ?? ""] ?? step.status ?? "执行中"}
                    tone={step.status === "completed" ? "ok" : "warn"}
                    action="详情"
                  />
                ))}
              </div>
            ) : (
              <EmptyHint>这次回答还没有可追踪的步骤。</EmptyHint>
            )}
          </ContentPanel>

          <ContentPanel title="来源与证据" detail="显示本轮回答使用的文档与网页来源。">
            {focusCitations.length > 0 ? (
              <div className="cx-stack-sm">
                {focusCitations.map((citation, index) => (
                  <DataRow
                    key={`${focusMessage?.key ?? "cite"}-${index}`}
                    name={citation.filename}
                    detail={citation.source_type === "web"
                      ? `${citationStatusLabel(citation)}${citation.fetched_at ? ` · 抓取于 ${formatDateTime(citation.fetched_at)}` : ""}`
                      : `${pageLabel(citation.page_start, citation.page_end) || "片段"} · 片段 ${(citation.chunk_index ?? 0) + 1}`}
                    action={citation.source_type === "web" ? "网页" : "原文"}
                    onAction={() => void openCitation(citation)}
                  />
                ))}
              </div>
            ) : (
              <EmptyHint>这次回答还没有引用来源。</EmptyHint>
            )}
          </ContentPanel>

          <ContentPanel
            title="会话"
            detail="点开一段对话继续追问"
            actions={
              <button className="cx-link" type="button" onClick={newSession}>新建</button>
            }
          >
            <div className="cx-stack-sm cx-chat-scroll">
              {conversations.map((item) => (
                <button key={item.id} type="button" className="cx-chat-run" onClick={() => void openConversation(item)}>
                  <span className="cx-chat-run-title">{item.title || "未命名对话"}</span>
                  <span className="cx-chat-run-meta">
                    {item.message_count} 条 · {item.knowledge_base_name ?? "知识库"} · {formatDateTime(item.updated_at)}
                  </span>
                </button>
              ))}
              {conversations.length === 0 && <EmptyHint>还没有会话记录，先派发一个任务。</EmptyHint>}
            </div>
          </ContentPanel>

          <ContentPanel
            title="最近任务"
            detail="你发起的最近运行"
            actions={
              <button className="cx-link" type="button" onClick={() => void loadRuns()}>刷新</button>
            }
          >
            <div className="cx-stack-sm cx-chat-scroll">
              {runs.map((run) => (
                <button key={run.id} type="button" className="cx-chat-run" onClick={() => void openRun(run)}>
                  <span className="cx-chat-run-title">{run.question}</span>
                  <span className="cx-chat-run-meta">
                    {run.agent_name ?? "Agent"} · {run.step_count} 步 · {formatDateTime(run.created_at)}
                  </span>
                </button>
              ))}
              {runs.length === 0 && <EmptyHint>还没有运行记录，先派发一个任务。</EmptyHint>}
            </div>
          </ContentPanel>

          <ContentPanel title="我的记忆" detail="只对你生效，可随时删除">
            <form className="memory-form" onSubmit={saveMemory}>
              <input
                aria-label="新增记忆"
                placeholder="例如：报表默认按季度汇总"
                value={memoryDraft}
                onChange={(event) => setMemoryDraft(event.target.value)}
              />
              <button className="cx-primary-button" type="submit" disabled={memoryDraft.trim().length < 2}>记住</button>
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
          </ContentPanel>
        </div>
      </div>
    </section>
  );
}
