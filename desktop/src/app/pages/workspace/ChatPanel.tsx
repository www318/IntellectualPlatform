import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import DOMPurify from "dompurify";
import { marked } from "marked";

import { client } from "../../api";
import { useConfirm } from "../../confirm";
import { useNavigate } from "../../router";
import type {
  AgentRunDetail,
  AgentSummary,
  ChatProcessStep,
  ChatUsage,
  ConversationMessage,
  ConversationSummary,
  KnowledgeBase,
  ModelProfile,
  PermissionMode,
  RunEventItem,
  RunEventPage,
} from "../../../types";
import { toast } from "../../../ui";
import {
  applyEvent,
  type ChatFileContext,
  type ChatStreamEvent,
  type ChatTurn,
} from "./chat-stream";
import {
  PROCESS_BADGES,
  formatDuration,
  processFromRunEvents,
  processGlyph,
  processStateText,
  processUsage,
} from "./process";

const NO_KB = "";
const MAX_CONTEXT_CHARS = 10_000;
const QUESTION_RESERVE = 1_800;

const MODEL_KEY = "ipx.desktop.chat.model";
const MODEL_AUTO_KEY = "ipx.desktop.chat.model.auto";
const INSPECTOR_TAB_KEY = "ipx.desktop.workspace.inspector";

const PERMISSION_OPTIONS: { value: PermissionMode; label: string; title: string }[] = [
  { value: "default", label: "默认审批", title: "默认审批：高风险工具先审批" },
  { value: "auto", label: "自动执行", title: "自动执行：仅关键操作审批" },
  { value: "read_only", label: "只读", title: "只读：仅低风险工具" },
];

type ChatSide = "left" | "center" | "right";
type ChatTab = "chat" | "context";

export interface ChangedFileSummary {
  path: string;
  status: string;
}

interface ChatPanelProps {
  onClose: () => void;
  side: ChatSide;
  onSideChange: (side: ChatSide) => void;
  activePath: string | null;
  activeContent: string | null;
  activeBinary: boolean;
  onResizeStart: (edge: "left" | "right", startX: number) => void;
  workspaceName?: string | null;
  workspaceRoot?: string | null;
  gitBranch?: string | null;
  changedFiles?: ChangedFileSummary[];
  dirty?: boolean;
  onOpenChangedFile?: (path: string) => void;
  onShowGit?: () => void;
}

function readPref(key: string, fallback: string): string {
  try {
    return localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

function writePref(key: string, value: string): void {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
  } catch {
    // 存储不可用只影响下次启动的默认值。
  }
}

function turnId(): string {
  return `t${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
}

function basename(path: string): string {
  return path.split("/").pop() || path;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function chatClock(value?: number): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
}

function chatDuration(value?: number): string {
  if (!value || value < 0) return "";
  if (value < 1000) return `${Math.round(value)}ms`;
  if (value < 60_000) return `${(value / 1000).toFixed(1)}s`;
  return `${Math.floor(value / 60_000)}m${String(Math.round((value % 60_000) / 1000)).padStart(2, "0")}s`;
}

function changeStatusLabel(status: string): string {
  switch (status) {
    case "untracked":
      return "未跟踪";
    case "added":
      return "新增";
    case "deleted":
      return "删除";
    case "renamed":
      return "重命名";
    case "conflicted":
      return "冲突";
    default:
      return "修改";
  }
}

/** 历史消息里保存的是拼接后的完整问题，展示与重放时去掉附件块。 */
const CONTEXT_MARKER = "\n\n以下是用户从工作区引用的文件，请结合它们回答：";
function stripContext(text: string): string {
  const index = text.indexOf(CONTEXT_MARKER);
  return (index >= 0 ? text.slice(0, index) : text).trim();
}

function historyTime(value?: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const today = new Date();
  return date.toLocaleString("zh-CN",
    date.toDateString() === today.toDateString()
      ? { hour: "2-digit", minute: "2-digit", hour12: false }
      : { month: "2-digit", day: "2-digit" },
  );
}

/** 一轮回答的展示状态；消息徽标、锚点颜色与会话大纲共用。 */
function turnViewState(turn: ChatTurn): { label: string; tone: string } {
  if (turn.error) return { label: "失败", tone: "danger" };
  if (turn.pendingAnswer) return { label: "待确认", tone: "warn" };
  if (turn.cancelled) return { label: "已停止", tone: "muted" };
  if (turn.answered) return { label: "已确认", tone: "done" };
  if (turn.streaming) return { label: "生成中", tone: "busy" };
  return { label: "已完成", tone: "done" };
}

/** 回答正文来自模型，必须先清洗再当 HTML 渲染。 */
function renderMarkdown(text: string): string {
  const html = marked.parse(text, { async: false, gfm: true, breaks: true });
  return DOMPurify.sanitize(typeof html === "string" ? html : String(html));
}

/** 把当前文件作为上下文拼进问题，格式与迁移前一致。 */
function composeQuestion(question: string, contexts: ChatFileContext[]): string {
  if (contexts.length === 0) return question;
  const files = contexts
    .map(
      (context) =>
        `<file path="${context.path}">\n${context.content}${context.truncated ? "\n…（内容已截断）" : ""}\n</file>`,
    )
    .join("\n\n");
  return `${question}\n\n以下是用户从工作区引用的文件，请结合它们回答：\n${files}`;
}

function initials(name: string): string {
  const trimmed = name.trim();
  if (!trimmed) return "?";
  const parts = trimmed.split(/[\s._\-/]+/).filter(Boolean);
  if (parts.length >= 2) return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  return trimmed.slice(0, 2).toUpperCase();
}

function ModelPicker({
  models,
  selectedId,
  auto,
  open,
  onToggle,
  onSelect,
  onAuto,
  onManage,
}: {
  models: ModelProfile[];
  selectedId: string;
  auto: boolean;
  open: boolean;
  onToggle: () => void;
  onSelect: (id: string) => void;
  onAuto: () => void;
  onManage: () => void;
}) {
  const boxRef = useRef<HTMLDivElement | null>(null);
  const selected = models.find((profile) => profile.id === selectedId) ?? null;
  const label = auto || !selected ? "Auto" : selected.model;

  useEffect(() => {
    if (!open) return;
    const close = (event: PointerEvent) => {
      if (!boxRef.current?.contains(event.target as Node)) onToggle();
    };
    window.addEventListener("pointerdown", close);
    return () => window.removeEventListener("pointerdown", close);
  }, [open, onToggle]);

  return (
    <div className={`ws-model-picker${open ? " is-open" : ""}`} ref={boxRef}>
      <button
        className="ws-model-trigger"
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        title={selected ? `${selected.name} · ${selected.model} · ${selected.provider_name}` : "选择模型"}
        onClick={onToggle}
      >
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
          <path d="M12 3.5 20 8v8l-8 4.5L4 16V8z" />
          <path d="M12 12v8.5M12 12l8-4M12 12 4 8" />
        </svg>
        <span className="ws-model-trigger-name">{label}</span>
        <svg className="ws-model-chev" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>
      <div className="ws-model-menu" role="listbox" aria-label="模型列表">
        <div className="ws-model-menu-head">
          <span className="ws-model-menu-title">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
              <rect x="4" y="7" width="16" height="12" rx="3" />
              <path d="M12 4v3M9 12h.01M15 12h.01" />
            </svg>
            Auto
          </span>
          <button
            className={`ws-switch${auto ? " on" : ""}`}
            type="button"
            role="switch"
            aria-checked={auto}
            title="由 Agent 绑定与 Harness 默认决定模型"
            onClick={onAuto}
          >
            <span className="ws-switch-knob" />
          </button>
        </div>
        <div className="ws-model-menu-list">
          {models.length === 0 ? (
            <div className="ws-model-empty">还没有登记模型，先在模型服务里添加。</div>
          ) : (
            models.map((profile) => (
              <button
                className={`ws-model-row${!auto && profile.id === selectedId ? " active" : ""}${profile.enabled ? "" : " is-disabled"}`}
                type="button"
                role="option"
                aria-selected={!auto && profile.id === selectedId}
                key={profile.id}
                disabled={!profile.enabled}
                title={`${profile.name} · ${profile.model} · ${profile.provider_name}`}
                onClick={() => onSelect(profile.id)}
              >
                <span className="ws-model-badge" aria-hidden="true">
                  {initials(profile.provider_name || profile.name)}
                </span>
                <span className="ws-model-row-name">{profile.name}</span>
                <span className="ws-model-row-meta" title={profile.model}>
                  {profile.model}
                </span>
              </button>
            ))
          )}
        </div>
        <div className="ws-model-menu-foot">
          <button className="ws-model-manage" type="button" onClick={onManage}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
              <circle cx="12" cy="12" r="3.2" />
              <path d="M12 3.5v2M12 18.5v2M20.5 12h-2M5.5 12h-2M18 6l-1.4 1.4M7.4 16.6 6 18M18 18l-1.4-1.4M7.4 7.4 6 6" />
            </svg>
            <span>添加模型</span>
          </button>
        </div>
      </div>
    </div>
  );
}

function ProcessTimeline({
  steps,
  streaming,
  usage,
  agentLabel,
  modelLabel,
}: {
  steps: ChatProcessStep[] | undefined;
  streaming?: boolean;
  usage?: ChatUsage;
  agentLabel?: string;
  modelLabel?: string;
}) {
  const items = steps ?? [];
  if (items.length === 0 && !streaming) return null;

  const counts = { retrieval: 0, mcp: 0, agent: 0, web: 0, workspace: 0, tool: 0, plan: 0 };
  for (const step of items) counts[step.kind] += 1;
  const failed = items.filter((step) => step.status === "failed").length;
  // 再规划决策单独成行，但不是工具步骤，不参与“N 步”统计。
  const actionable = items.filter((step) => step.kind !== "plan").length;

  const summary: string[] = [streaming ? "执行中" : failed > 0 ? "已结束" : "已完成"];
  summary.push(actionable ? `${actionable} 步` : "正在规划步骤");
  if (counts.retrieval) summary.push(`检索 ${counts.retrieval}`);
  if (counts.mcp) summary.push(`MCP ${counts.mcp}`);
  if (counts.agent) summary.push(`Agent ${counts.agent}`);
  if (counts.web) summary.push(`网页 ${counts.web}`);
  if (counts.workspace) summary.push(`文件 ${counts.workspace}`);
  if (failed > 0) summary.push(`${failed} 步失败`);

  const model = usage?.model || modelLabel;
  const tokens = (usage?.promptTokens ?? 0) + (usage?.completionTokens ?? 0);

  return (
    <details className={`proc${streaming ? " proc--live" : ""}`} open={streaming || undefined}>
      <summary title="执行记录来自运行事件，不包含模型内部隐藏推理">
        <span className="proc-status">
          {streaming ? (
            <span className="proc-spinner" aria-hidden="true" />
          ) : failed > 0 ? (
            <span className="proc-check failed" aria-hidden="true">!</span>
          ) : (
            <span className="proc-check" aria-hidden="true">✓</span>
          )}
        </span>
        <span className="proc-heading">
          <span className="proc-title">执行过程</span>
          <span className="proc-sub">
            {summary.map((part, index) => (
              <span key={part}>
                {index > 0 ? " · " : ""}
                {part.includes("失败") ? <span className="proc-sub-error">{part}</span> : part}
              </span>
            ))}
          </span>
        </span>
        <span className="proc-caret" aria-hidden="true">›</span>
      </summary>
      <ol className="proc-list">
        {items.length === 0 ? (
          <li className="proc-step proc-step--ghost">
            <span className="proc-index" aria-hidden="true">…</span>
            <div className="proc-body">
              <div className="proc-line">
                <span className="proc-label">正在理解问题并规划步骤</span>
                <span className="typing-dots" aria-hidden="true">
                  <i />
                  <i />
                  <i />
                </span>
              </div>
            </div>
          </li>
        ) : (
          items.map((step, index) => (
            <li className={`proc-step ${step.status}`} key={`${step.id}-${index}`}>
              <span className="proc-index" aria-hidden="true">
                {processGlyph(step)}
              </span>
              <div className="proc-body">
                <div className="proc-line">
                  <span className="proc-label">{step.label}</span>
                  <span className={`proc-badge ${step.kind}`}>{PROCESS_BADGES[step.kind]}</span>
                  {step.durationMs ? (
                    <span className="proc-duration">{formatDuration(step.durationMs)}</span>
                  ) : null}
                </div>
                <div className="proc-meta">
                  {step.tool ? (
                    <code className="proc-tool" title={step.tool}>
                      {step.tool}
                    </code>
                  ) : null}
                  {step.tool ? <span className="proc-sep">·</span> : null}
                  <span className={`proc-state ${step.status}`}>{processStateText(step)}</span>
                </div>
                {step.detail ? <div className="proc-detail">{step.detail}</div> : null}
              </div>
            </li>
          ))
        )}
      </ol>
      {usage || model || agentLabel ? (
        <div className="proc-foot">
          {model ? <span className="proc-foot-item">{model}</span> : null}
          {agentLabel ? <span className="proc-foot-item">{agentLabel}</span> : null}
          {tokens > 0 ? (
            <span className="proc-foot-item">
              {usage?.promptTokens ?? 0} + {usage?.completionTokens ?? 0} tokens
            </span>
          ) : null}
        </div>
      ) : null}
    </details>
  );
}

/**
 * 工作区对话面板。
 *
 * 两条通路共用一套事件解析：
 * * 选了知识库 → `/knowledge-bases/{id}/agent/stream`，答案带引用；
 * * 没选知识库 → `/agent/chat/stream`，只用本地与设备工具（无检索）。
 * 事件格式两者一致（run / plan / step_* / delta / answer / question / usage / done / error）。
 */
export function ChatPanel({
  onClose,
  side,
  onSideChange,
  activePath,
  activeContent,
  activeBinary,
  onResizeStart,
  workspaceName,
  workspaceRoot,
  gitBranch,
  changedFiles,
  dirty,
  onOpenChangedFile,
  onShowGit,
}: ChatPanelProps) {
  const navigate = useNavigate();
  const confirm = useConfirm();
  const [bases, setBases] = useState<KnowledgeBase[]>([]);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [models, setModels] = useState<ModelProfile[]>([]);
  // 默认：默认审批、默认 Agent（自动路由）、不使用知识库（RAG）。
  // 这三项不再记忆上次选择，新建/重开对话都从默认值开始；打开历史会话时会恢复该会话的知识库。
  const [kbId, setKbId] = useState<string>(NO_KB);
  const [agentId, setAgentId] = useState("");
  const [permissionMode, setPermissionMode] = useState<PermissionMode>("default");
  const [modelAuto, setModelAuto] = useState(() => readPref(MODEL_AUTO_KEY, "1") !== "0");
  const [modelProfileId, setModelProfileId] = useState(() => readPref(MODEL_KEY, ""));
  const [modelMenuOpen, setModelMenuOpen] = useState(false);
  const [sideMenuOpen, setSideMenuOpen] = useState(false);
  const [tab, setTab] = useState<ChatTab>(() =>
    readPref(INSPECTOR_TAB_KEY, "chat") === "context" ? "context" : "chat",
  );
  const [attachFile, setAttachFile] = useState(false);
  const [draft, setDraft] = useState("");
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [busy, setBusy] = useState(false);
  const [pendingQuestion, setPendingQuestion] = useState<{ id: string; runId?: string } | null>(null);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [atBottom, setAtBottom] = useState(true);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [outlineOpen, setOutlineOpen] = useState(false);
  const [history, setHistory] = useState<ConversationSummary[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  const [editingTurnId, setEditingTurnId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [tip, setTip] = useState<{
    id: string;
    label: string;
    time: string;
    text: string;
    foot: string;
    x: number;
    y: number;
  } | null>(null);

  const logRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const editRef = useRef<HTMLTextAreaElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const conversationRef = useRef<string | null>(null);
  const turnTokenRef = useRef(0);
  const busyRef = useRef(false);
  const autoScrollRef = useRef(true);

  const canAttach = Boolean(activePath && activeContent && !activeBinary);

  // 进入行内编辑时聚焦到末尾，并按内容撑开输入框。
  useEffect(() => {
    const input = editRef.current;
    if (!editingTurnId || !input) return;
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 160)}px`;
  }, [editingTurnId]);

  useEffect(() => {
    let alive = true;
    client
      .request<KnowledgeBase[]>("/knowledge-bases")
      .then((list) => {
        if (alive) setBases(list);
      })
      // 知识库只是可选项：拿不到列表时仍然能用无检索对话。
      .catch(() => undefined);
    client
      .request<AgentSummary[]>("/agents")
      .then((list) => {
        if (alive) setAgents(list);
      })
      .catch(() => undefined);
    client
      .request<ModelProfile[]>("/model-profiles")
      .then((list) => {
        if (alive) setModels(list);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  // 仅模型与标签页记忆选择；权限/Agent/知识库固定按默认值启动。
  useEffect(() => writePref(MODEL_KEY, modelProfileId), [modelProfileId]);
  useEffect(() => writePref(MODEL_AUTO_KEY, modelAuto ? "1" : "0"), [modelAuto]);
  useEffect(() => writePref(INSPECTOR_TAB_KEY, tab), [tab]);

  // 历史/大纲弹层：点菜单外或切换到上下文标签时关闭。
  useEffect(() => {
    if (!historyOpen && !outlineOpen) return;
    const close = (event: PointerEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.closest(".ws-chat-history-menu") || target?.closest("[data-chat-menu-trigger]")) {
        return;
      }
      setHistoryOpen(false);
      setOutlineOpen(false);
    };
    window.addEventListener("pointerdown", close);
    return () => window.removeEventListener("pointerdown", close);
  }, [historyOpen, outlineOpen]);

  useEffect(() => {
    if (tab !== "chat") {
      setHistoryOpen(false);
      setOutlineOpen(false);
      setTip(null);
    }
  }, [tab]);

  // 本地缓存的知识库可能已删除或不可见：清掉，避免发到无效路径。
  useEffect(() => {
    if (bases.length === 0) return;
    setKbId((current) => (current && !bases.some((base) => base.id === current) ? NO_KB : current));
  }, [bases]);

  // 发送中每 500ms 刷新秒表。
  useEffect(() => {
    if (!busy) return;
    const timer = window.setInterval(() => {
      setElapsedSec(startedAt ? Math.floor((Date.now() - startedAt) / 1000) : 0);
    }, 500);
    return () => window.clearInterval(timer);
  }, [busy, startedAt]);

  // 只有用户停在底部时才跟随新内容，避免打断向上翻阅。
  useEffect(() => {
    const log = logRef.current;
    if (!log) return;
    if (autoScrollRef.current) {
      log.scrollTop = log.scrollHeight;
      setAtBottom(true);
    }
  }, [turns]);

  // 输入框随内容增高，最多 120px。
  useEffect(() => {
    const element = textareaRef.current;
    if (!element) return;
    element.style.height = "auto";
    const height = Math.min(Math.max(element.scrollHeight, 46), 120);
    element.style.height = `${height}px`;
    element.style.overflowY = element.scrollHeight > 120 ? "auto" : "hidden";
  }, [draft]);

  // 面板卸载时中断流，避免请求泄漏到下一次进入。
  useEffect(
    () => () => {
      abortRef.current?.abort();
    },
    [],
  );

  // 当前文件被关闭或变成二进制时，取消附件态。
  useEffect(() => {
    if (!canAttach) setAttachFile(false);
  }, [canAttach]);

  const patchTurn = useCallback((id: string, patch: Partial<ChatTurn>) => {
    setTurns((current) => current.map((turn) => (turn.id === id ? { ...turn, ...patch } : turn)));
  }, []);

  /** 收尾时补上耗时，避免每个调用点各自记时间。 */
  const finishTurn = useCallback((id: string, patch: Partial<ChatTurn>) => {
    setTurns((current) =>
      current.map((turn) => {
        if (turn.id !== id) return turn;
        const next = { ...turn, ...patch };
        if (turn.streaming && !next.streaming && next.durationMs === undefined) {
          next.durationMs = Math.max(0, Date.now() - (turn.createdAt ?? Date.now()));
        }
        return next;
      }),
    );
  }, []);

  /** 事件折叠交给纯函数，组件只负责按 id 替换那一轮。 */
  const foldEvent = useCallback(
    (id: string, event: ChatStreamEvent) => {
      if (event.type === "run" && event.conversation_id) {
        conversationRef.current = event.conversation_id;
        setActiveConversationId(event.conversation_id);
      }
      if (event.type === "question" && event.question_id) {
        setPendingQuestion({ id: event.question_id, runId: event.run_id });
        // 运行已停在等回答：立刻放开输入框，不能等 SSE 关闭。
        busyRef.current = false;
        setBusy(false);
        setStartedAt(null);
      }
      if (event.type === "done" && event.status === "waiting_input") {
        busyRef.current = false;
        setBusy(false);
        setStartedAt(null);
      }
      if (event.type === "done" && event.status !== "waiting_input") {
        setPendingQuestion(null);
      }
      if (event.type === "error") {
        setPendingQuestion(null);
      }
      setTurns((current) =>
        current.map((turn) => {
          if (turn.id !== id) return turn;
          let next = applyEvent(turn, event);
          if (event.type === "run" && event.agent_id) {
            const name = agents.find((agent) => agent.id === event.agent_id)?.name;
            if (name) next = { ...next, agentLabel: name };
          }
          if (turn.streaming && !next.streaming && next.durationMs === undefined) {
            next = {
              ...next,
              durationMs: Math.max(0, Date.now() - (next.createdAt ?? Date.now())),
            };
          }
          return next;
        }),
      );
    },
    [agents],
  );

  function assistantLabels(): { agentLabel: string; modelLabel: string } {
    return {
      agentLabel: agents.find((agent) => agent.id === agentId)?.name ?? "自动路由",
      modelLabel: modelAuto
        ? "自动选择模型"
        : models.find((profile) => profile.id === modelProfileId)?.model ?? "",
    };
  }

  const pollRunCompletion = useCallback(
    async (runId: string, assistantId: string, token: number) => {
      let after = 0;
      let collected: RunEventItem[] = [];
      for (let attempt = 0; attempt < 60; attempt++) {
        if (token !== turnTokenRef.current) return;
        await sleep(1500);
        if (token !== turnTokenRef.current) return;

        try {
          const page = await client.request<RunEventPage>(
            `/runs/${encodeURIComponent(runId)}/events?format=json&after=${after}&limit=200`,
          );
          if (token !== turnTokenRef.current) return;
          if (page.events?.length) {
            collected = [...collected, ...page.events];
            after =
              page.next_after ??
              page.events[page.events.length - 1]?.aggregate_version ??
              after;
            const usage = processUsage(collected);
            patchTurn(assistantId, {
              process: processFromRunEvents(collected),
              runId,
              ...(usage ? { usage } : {}),
            });
          }
        } catch {
          // 事件只是过程信息，轮询状态仍然继续。
        }

        let detail: AgentRunDetail;
        try {
          detail = await client.request<AgentRunDetail>(`/agent/runs/${encodeURIComponent(runId)}`);
        } catch {
          continue;
        }
        if (token !== turnTokenRef.current) return;
        const status = detail.status;
        const finish = (patch: Partial<ChatTurn>) => {
          finishTurn(assistantId, { streaming: false, runId, ...patch });
        };
        if (status === "completed") {
          finish({ text: detail.answer || "（没有返回答案）" });
          setPendingQuestion(null);
          return;
        }
        if (status === "failed") {
          finish({ text: detail.answer || "", error: detail.error || "运行失败" });
          setPendingQuestion(null);
          return;
        }
        if (status === "cancelled") {
          finish({ cancelled: true });
          setPendingQuestion(null);
          return;
        }
        if (status === "waiting_approval") {
          finish({ text: "该操作需要审批，通过后运行会自动继续。" });
          setPendingQuestion(null);
          return;
        }
        if (status === "waiting_input") {
          try {
            const result = await client.request<{
              question: { id: string; question: string; options: string[] } | null;
            }>(`/agent/runs/${encodeURIComponent(runId)}/question`);
            if (token !== turnTokenRef.current) return;
            if (result.question) {
              finish({
                pendingAnswer: true,
                questionId: result.question.id,
                questionOptions: result.question.options,
                text: result.question.question,
              });
              setPendingQuestion({ id: result.question.id, runId });
            } else {
              finish({});
            }
          } catch {
            finish({});
          }
          return;
        }
        // running / queued：继续等。
      }
      if (token !== turnTokenRef.current) return;
      patchTurn(assistantId, {
        streaming: false,
        text: "运行仍在继续，稍后可在「任务」里查看结果。",
        durationMs: undefined,
      });
      setPendingQuestion(null);
    },
    [finishTurn, patchTurn],
  );

  async function submitChatQuestion(question: string, contexts: ChatFileContext[]): Promise<void> {
    if (busyRef.current) return;
    const labels = assistantLabels();
    const assistantId = turnId();
    const now = Date.now();
    setTurns((current) => [
      ...current,
      {
        id: turnId(),
        role: "user",
        text: question,
        prompt: question,
        contexts,
        ...(contexts.length ? { attachments: contexts.map((context) => basename(context.path)) } : {}),
        createdAt: now,
      },
      {
        id: assistantId,
        role: "assistant",
        text: "",
        streaming: true,
        process: [],
        agentLabel: labels.agentLabel,
        modelLabel: labels.modelLabel,
        createdAt: now,
      },
    ]);
    setDraft("");
    busyRef.current = true;
    setBusy(true);
    setStartedAt(now);
    setElapsedSec(0);
    autoScrollRef.current = true;
    const token = ++turnTokenRef.current;
    const controller = new AbortController();
    abortRef.current = controller;
    const path = kbId ? `/knowledge-bases/${kbId}/agent/stream` : "/agent/chat/stream";
    let awaitingAnswer = false;
    try {
      for await (const frame of client.stream(path, {
        method: "POST",
        signal: controller.signal,
        body: {
          question: composeQuestion(question, contexts),
          limit: 5,
          permission_mode: permissionMode,
          agent_id: agentId || null,
          // Auto 交给 Agent 绑定与 Harness 默认；否则用对话框里选定的模型。
          model_profile_id: modelAuto ? null : modelProfileId || null,
          ...(conversationRef.current ? { conversation_id: conversationRef.current } : {}),
        },
      })) {
        if (token !== turnTokenRef.current) break;
        let event: ChatStreamEvent;
        try {
          event = JSON.parse(frame.data) as ChatStreamEvent;
        } catch {
          continue; // 心跳与注释帧不是 JSON，跳过即可。
        }
        if (event.type === "question" || (event.type === "done" && event.status === "waiting_input")) {
          awaitingAnswer = true;
        }
        foldEvent(assistantId, event);
      }
      if (token !== turnTokenRef.current) return;
      // 流已关闭但没收到 done：按完成收尾，并补上“没有返回答案”。
      setTurns((current) =>
        current.map((turn) => {
          if (turn.id !== assistantId || !turn.streaming) return turn;
          const next = applyEvent(turn, { type: "done", status: "completed" });
          return {
            ...next,
            durationMs: Math.max(0, Date.now() - (next.createdAt ?? Date.now())),
          };
        }),
      );
      // 追问还要等用户回答，不能在这里清掉。
      if (!awaitingAnswer) setPendingQuestion(null);
    } catch (cause) {
      if (token !== turnTokenRef.current) return;
      const aborted = cause instanceof Error && cause.name === "AbortError";
      setTurns((current) =>
        current.map((turn) => {
          if (turn.id !== assistantId) return turn;
          if (aborted) {
            return {
              ...turn,
              streaming: false,
              cancelled: true,
              text: turn.text || "已停止生成。",
              durationMs: Math.max(0, Date.now() - (turn.createdAt ?? Date.now())),
            };
          }
          return {
            ...turn,
            streaming: false,
            error: cause instanceof Error ? cause.message : String(cause),
            durationMs: Math.max(0, Date.now() - (turn.createdAt ?? Date.now())),
          };
        }),
      );
      setPendingQuestion(null);
    } finally {
      if (token === turnTokenRef.current) {
        abortRef.current = null;
        busyRef.current = false;
        setBusy(false);
        setStartedAt(null);
      }
    }
  }

  async function answerPendingQuestion(answer: string): Promise<void> {
    const pending = pendingQuestion;
    if (!pending || busyRef.current) return;
    const trimmed = answer.trim();
    if (!trimmed) {
      toast("先输入你的回答", "warn");
      return;
    }
    setPendingQuestion(null);
    // 原追问标记为已确认，后续滚动历史仍能看出它被回答过。
    setTurns((current) =>
      current.map((turn) =>
        turn.pendingAnswer
          ? {
              ...turn,
              pendingAnswer: false,
              questionId: undefined,
              questionOptions: undefined,
              answered: true,
            }
          : turn,
      ),
    );
    const labels = assistantLabels();
    const assistantId = turnId();
    const now = Date.now();
    setTurns((current) => [
      ...current,
      { id: turnId(), role: "user", text: trimmed, prompt: trimmed, createdAt: now },
      {
        id: assistantId,
        role: "assistant",
        text: "",
        streaming: true,
        process: [],
        runId: pending.runId,
        agentLabel: labels.agentLabel,
        modelLabel: labels.modelLabel,
        createdAt: now,
      },
    ]);
    setDraft("");
    busyRef.current = true;
    setBusy(true);
    setStartedAt(now);
    setElapsedSec(0);
    autoScrollRef.current = true;
    const token = ++turnTokenRef.current;
    // 追问事件后原 SSE 可能仍然挂着，先断开再走回答接口。
    abortRef.current?.abort();
    abortRef.current = null;
    try {
      await client.request(`/agent/questions/${encodeURIComponent(pending.id)}/answer`, {
        method: "POST",
        body: { answer: trimmed },
      });
      if (token !== turnTokenRef.current) return;
      if (pending.runId) {
        // 续跑在后台执行：轮询事件与运行状态，直到结束或再次追问。
        await pollRunCompletion(pending.runId, assistantId, token);
      } else {
        finishTurn(assistantId, {
          streaming: false,
          text: "已提交回答，稍后可在「任务」里查看结果。",
        });
      }
    } catch (cause) {
      if (token !== turnTokenRef.current) return;
      finishTurn(assistantId, {
        streaming: false,
        error: cause instanceof Error ? cause.message : String(cause),
      });
    } finally {
      if (token === turnTokenRef.current) {
        busyRef.current = false;
        setBusy(false);
        setStartedAt(null);
      }
    }
  }

  function send(): void {
    const question = draft.trim();
    if (!question) {
      toast("先输入问题", "warn");
      return;
    }
    if (busyRef.current) {
      toast("先停止本轮生成，再发送新问题", "warn");
      return;
    }
    // 有追问等待回答时，这次输入就是回答它，而不是开新一轮对话。
    if (pendingQuestion) {
      setDraft("");
      void answerPendingQuestion(question);
      return;
    }
    if (attachFile && !canAttach) setAttachFile(false);
    const contexts: ChatFileContext[] = [];
    if (attachFile && activePath && activeContent) {
      const budget = Math.max(0, QUESTION_RESERVE - question.length);
      const slice = activeContent.slice(0, Math.min(MAX_CONTEXT_CHARS, budget));
      if (slice) {
        contexts.push({
          path: activePath,
          content: slice,
          truncated: slice.length < activeContent.length,
        });
      }
    }
    setDraft("");
    void submitChatQuestion(question, contexts);
  }

  function latestRunId(): string | null {
    if (pendingQuestion?.runId) return pendingQuestion.runId;
    for (let index = turns.length - 1; index >= 0; index--) {
      const turn = turns[index];
      if (turn.role === "assistant" && (turn.streaming || turn.pendingAnswer) && turn.runId) {
        return turn.runId;
      }
    }
    return null;
  }

  function stop(): void {
    if (!busyRef.current) return;
    const runId = latestRunId();
    turnTokenRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    setPendingQuestion(null);
    setTurns((current) =>
      current.map((turn) =>
        turn.role === "assistant" && (turn.streaming || turn.pendingAnswer)
          ? {
              ...turn,
              streaming: false,
              pendingAnswer: false,
              questionId: undefined,
              questionOptions: undefined,
              cancelled: true,
              text: turn.text || "已停止生成。",
              durationMs:
                turn.durationMs ??
                Math.max(0, Date.now() - (turn.createdAt ?? Date.now())),
            }
          : turn,
      ),
    );
    busyRef.current = false;
    setBusy(false);
    setStartedAt(null);
    if (runId) {
      void client
        .request(`/agent/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" })
        .catch(() => undefined);
    }
  }

  function regenerate(assistantId: string): void {
    if (busyRef.current) {
      toast("当前回答还在生成，先停止或等待完成", "warn");
      return;
    }
    if (pendingQuestion) {
      toast("先回答或结束当前追问，再重新生成", "warn");
      return;
    }
    const index = turns.findIndex((turn) => turn.id === assistantId);
    if (index < 0) return;
    let userIndex = -1;
    for (let cursor = index - 1; cursor >= 0; cursor--) {
      if (turns[cursor].role === "user") {
        userIndex = cursor;
        break;
      }
    }
    if (userIndex < 0) {
      toast("找不到这条回答对应的原始问题", "warn");
      return;
    }
    const user = turns[userIndex];
    const prompt = (user.prompt ?? user.text).trim();
    if (!prompt) {
      toast("原始问题为空，无法重新生成", "warn");
      return;
    }
    if (userIndex === 0) {
      conversationRef.current = null;
      setActiveConversationId(null);
    }
    setTurns(turns.slice(0, userIndex));
    void submitChatQuestion(prompt, user.contexts ?? []);
  }

  /** 编辑 / 重发共用的截断+重发流程：从这条用户消息起重新开始。 */
  function resendFrom(turnId: string, text: string, contexts: ChatFileContext[]): void {
    if (busyRef.current) {
      toast("当前回答还在生成，先停止或等待完成", "warn");
      return;
    }
    if (pendingQuestion) {
      toast("先回答或结束当前追问，再重新发送", "warn");
      return;
    }
    const index = turns.findIndex((turn) => turn.id === turnId);
    if (index < 0) return;
    // 首条消息重发时脱离旧会话，避免把新内容追加到原有上下文之后。
    if (index === 0) {
      conversationRef.current = null;
      setActiveConversationId(null);
    }
    setEditingTurnId(null);
    setEditDraft("");
    setTurns(turns.slice(0, index));
    void submitChatQuestion(text, contexts);
  }

  function beginEdit(turn: ChatTurn): void {
    if (busyRef.current) {
      toast("先停止当前生成，再编辑消息", "warn");
      return;
    }
    setEditingTurnId(turn.id);
    setEditDraft((turn.prompt ?? turn.text).trim());
  }

  function cancelEdit(): void {
    setEditingTurnId(null);
    setEditDraft("");
  }

  function resend(turnId: string): void {
    const turn = turns.find((item) => item.id === turnId);
    if (!turn) return;
    const text = (turn.prompt ?? turn.text).trim();
    if (!text) {
      toast("消息内容为空，无法重新发送", "warn");
      return;
    }
    resendFrom(turnId, text, turn.contexts ?? []);
  }

  function submitEdit(turnId: string): void {
    const text = editDraft.trim();
    if (!text) {
      toast("内容不能为空", "warn");
      return;
    }
    const turn = turns.find((item) => item.id === turnId);
    resendFrom(turnId, text, turn?.contexts ?? []);
  }

  async function deleteUserTurn(turnId: string): Promise<void> {
    if (busyRef.current) {
      toast("先停止当前生成，再删除消息", "warn");
      return;
    }
    const index = turns.findIndex((turn) => turn.id === turnId);
    if (index < 0) return;
    const text = turns[index].text.trim();
    const preview = text.length > 60 ? `${text.slice(0, 60)}…` : text;
    const ok = await confirm({
      title: "删除这条消息？",
      body: preview
        ? `将删除这条消息及其回答：\n\n「${preview}」\n\n此操作无法撤销。`
        : "将删除这条消息及其回答，此操作无法撤销。",
      confirmLabel: "删除",
      tone: "danger",
    });
    if (!ok) return;
    const next = turns.slice();
    // 删除用户消息时连同紧随其后的回答一起移除。
    next.splice(index, next[index + 1]?.role === "assistant" ? 2 : 1);
    if (index === 0) {
      conversationRef.current = null;
      setActiveConversationId(null);
    }
    setTurns(next);
    if (editingTurnId === turnId) cancelEdit();
    toast("已删除该消息", "ok");
  }

  function newSession(): void {
    if (busyRef.current) {
      toast("先停止当前生成，再开始新对话", "warn");
      return;
    }
    const runId = latestRunId();
    turnTokenRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    conversationRef.current = null;
    setActiveConversationId(null);
    setTurns([]);
    setPendingQuestion(null);
    // 新对话回到默认组合：默认审批、默认 Agent、不使用知识库。
    setKbId(NO_KB);
    setAgentId("");
    setPermissionMode("default");
    setDraft("");
    setAttachFile(false);
    setStartedAt(null);
    setElapsedSec(0);
    setModelMenuOpen(false);
    setSideMenuOpen(false);
    autoScrollRef.current = true;
    setAtBottom(true);
    if (runId) {
      void client
        .request(`/agent/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" })
        .catch(() => undefined);
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter 发送、Shift+Enter 换行；输入法组合期间不拦截，否则中文候选词会误发。
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    send();
  }

  function handleScroll(event: React.UIEvent<HTMLDivElement>) {
    const log = event.currentTarget;
    const near = log.scrollHeight - log.scrollTop - log.clientHeight < 48;
    autoScrollRef.current = near;
    setAtBottom((current) => (current === near ? current : near));
    // 用标题线判当前消息：最后一条进入滚动位置上方 72px 的消息作为锚点。
    let current: string | null = null;
    for (const element of log.querySelectorAll<HTMLElement>("[data-turn-id]")) {
      if (element.offsetTop - log.scrollTop <= 72) {
        current = element.dataset.turnId ?? current;
      }
    }
    setActiveTurnId((previous) => (previous === current ? previous : current));
  }

  function scrollToBottom(): void {
    const log = logRef.current;
    if (log) log.scrollTo({ top: log.scrollHeight, behavior: "smooth" });
    autoScrollRef.current = true;
    setAtBottom(true);
  }

  /** 读取历史对话列表；每次展开都刷新，保证刚结束的会话能出现。 */
  async function fetchHistory(): Promise<void> {
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      const list = await client.request<ConversationSummary[]>("/agent/conversations?limit=20");
      setHistory(list);
    } catch (cause) {
      setHistoryError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setHistoryLoading(false);
    }
  }

  function toggleHistory(): void {
    setOutlineOpen(false);
    setHistoryOpen((open) => {
      const next = !open;
      if (next) void fetchHistory();
      return next;
    });
  }

  function toggleOutline(): void {
    setHistoryOpen(false);
    setOutlineOpen((open) => !open);
  }

  /** 把服务端会话恢复成消息流；只读，不重跑历史回答。 */
  async function loadConversation(id: string): Promise<void> {
    if (busyRef.current) {
      toast("先停止当前生成，再切换历史对话", "warn");
      return;
    }
    setHistoryOpen(false);
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      const detail = await client.request<{
        id: string;
        title: string;
        knowledge_base_id: string | null;
        messages: ConversationMessage[];
      }>(`/agent/conversations/${encodeURIComponent(id)}`);
      const restored: ChatTurn[] = (detail.messages ?? []).map((message, index) => {
        const createdAt = message.created_at ? Date.parse(message.created_at) : undefined;
        const text = message.role === "user" ? stripContext(message.content) : message.content;
        if (message.role === "user") {
          return { id: `h${index}`, role: "user", text, prompt: text, createdAt };
        }
        return {
          id: `h${index}`,
          role: "assistant",
          text,
          citations: message.citations ?? [],
          runId: message.run_id ?? undefined,
          createdAt,
        };
      });
      conversationRef.current = detail.id;
      setActiveConversationId(detail.id);
      // 必须对齐会话原本的知识库：服务端会校验 conversation 与 kb_id 一致，
      // 无知识库的旧会话若沿用当前选择会 404（Conversation not found）。
      setKbId(detail.knowledge_base_id ?? NO_KB);
      setTurns(restored);
      setPendingQuestion(null);
      setActiveTurnId(null);
      setDraft("");
      setTip(null);
      autoScrollRef.current = true;
      setAtBottom(true);
    } catch (cause) {
      setHistoryError(cause instanceof Error ? cause.message : String(cause));
      setHistoryOpen(true);
    } finally {
      setHistoryLoading(false);
    }
  }

  /** 定位到某条消息：滚动到视野中央并短暂高亮。 */
  function locateTurn(id: string): void {
    const log = logRef.current;
    setHistoryOpen(false);
    setOutlineOpen(false);
    setTip(null);
    setActiveTurnId(id);
    if (!log) return;
    const target = log.querySelector<HTMLElement>(`[data-turn-id="${CSS.escape(id)}"]`);
    if (!target) return;
    // 用户主动定位后不再自动跟随新内容，避免刚跳过去就被拉回底部。
    autoScrollRef.current = false;
    setAtBottom(false);
    target.scrollIntoView({ block: "center", behavior: "smooth" });
    target.classList.add("is-located");
    window.setTimeout(() => target.classList.remove("is-located"), 1600);
  }

  function showTip(turn: ChatTurn, element: HTMLElement): void {
    const rect = element.getBoundingClientRect();
    const state = turn.role === "assistant" ? turnViewState(turn) : null;
    const text = stripContext(turn.text).replace(/[`*#>]/g, "").slice(0, 220);
    setTip({
      id: turn.id,
      label: turn.role === "user" ? "你" : "IPX Agent",
      time: chatClock(turn.createdAt),
      text: text || "（空消息）",
      foot: state
        ? [state.label, chatDuration(turn.durationMs)].filter(Boolean).join(" · ")
        : chatClock(turn.createdAt),
      x: rect.right + 8,
      y: Math.max(8, Math.min(rect.top, window.innerHeight - 180)),
    });
  }

  async function copyAnswer(text: string, button: HTMLButtonElement) {
    try {
      await navigator.clipboard.writeText(text);
      const original = button.textContent;
      button.textContent = "已复制";
      button.classList.add("copied");
      window.setTimeout(() => {
        button.textContent = original;
        button.classList.remove("copied");
      }, 1500);
    } catch {
      toast("复制失败，请手动选择文本", "warn");
    }
  }

  const changed = changedFiles ?? [];
  const changedPreview = changed.slice(0, 8);
  const outlineItems = turns.reduce<{ user: ChatTurn; assistant?: ChatTurn }[]>(
    (items, turn, index) => {
      if (turn.role === "user") {
        const next = turns[index + 1];
        items.push({ user: turn, assistant: next?.role === "assistant" ? next : undefined });
      }
      return items;
    },
    [],
  );
  const lastAssistantIndex = turns.reduce(
    (last, turn, index) => (turn.role === "assistant" ? index : last),
    -1,
  );

  return (
    <section className="ws-chat chat-main ws-chat-body" data-panel="workspace-chat">
      <button
        className={`ws-chat-resize edge-${side === "left" ? "right" : "left"}`}
        type="button"
        aria-label="调整对话宽度"
        onPointerDown={(event: ReactPointerEvent<HTMLButtonElement>) => {
          event.preventDefault();
          onResizeStart(side === "left" ? "right" : "left", event.clientX);
        }}
      />

      <div className="chat-top">
        <span className="ws-chat-title">AI 对话</span>
        <div className="ws-insp-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={tab === "chat"}
            className={tab === "chat" ? "on" : ""}
            onClick={() => setTab("chat")}
          >
            对话
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "context"}
            className={tab === "context" ? "on" : ""}
            onClick={() => setTab("context")}
          >
            上下文
          </button>
        </div>
        <span className="spacer" />
        <div className="ws-insp-actions">
          <button
            className="ws-main-icon"
            type="button"
            title="历史对话"
            aria-haspopup="menu"
            aria-expanded={historyOpen}
            data-chat-menu-trigger
            onClick={toggleHistory}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
              <circle cx="12" cy="12" r="8.5" />
              <path d="M12 7.5V12l3 1.8" />
            </svg>
          </button>
          {turns.length > 0 ? (
            <button
              className="ws-main-icon"
              type="button"
              title="本会话消息"
              aria-haspopup="menu"
              aria-expanded={outlineOpen}
              data-chat-menu-trigger
              onClick={toggleOutline}
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
                <path d="M9 6h11M9 12h11M9 18h11" />
                <path d="M4.5 6h.01M4.5 12h.01M4.5 18h.01" />
              </svg>
            </button>
          ) : null}
          <button
            className="ws-main-icon"
            type="button"
            title="对话框位置"
            aria-haspopup="menu"
            aria-expanded={sideMenuOpen}
            onClick={() => setSideMenuOpen((open) => !open)}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
              <rect x="3" y="4" width="18" height="16" rx="2" />
              <path d="M9 4v16" />
            </svg>
          </button>
          {sideMenuOpen ? (
            <div className="insp-side-menu">
              {(
                [
                  ["left", "左侧"],
                  ["center", "居中"],
                  ["right", "右侧"],
                ] as const
              ).map(([id, label]) => (
                <button
                  className={`insp-side-item${side === id ? " active" : ""}`}
                  type="button"
                  key={id}
                  onClick={() => {
                    onSideChange(id);
                    setSideMenuOpen(false);
                  }}
                >
                  <span>{label}</span>
                  {side === id ? <span>✓</span> : null}
                </button>
              ))}
            </div>
          ) : null}
          <button className="ws-main-icon" type="button" title="新对话" onClick={newSession}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round">
              <path d="M12 5v14M5 12h14" />
            </svg>
          </button>
          <button className="ws-main-icon" type="button" title="关闭对话" onClick={onClose}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>

        {historyOpen ? (
          <div className="ws-chat-history-menu" role="menu" aria-label="历史对话">
            <div className="ws-chat-history-menu-head">
              <strong>历史对话</strong>
              <span>{history.length} 条</span>
            </div>
            {historyLoading ? (
              <div className="ws-chat-history-state">读取中……</div>
            ) : historyError ? (
              <>
                <div className="ws-chat-history-state danger">{historyError}</div>
                <button className="ws-chat-history-retry" type="button" onClick={() => void fetchHistory()}>
                  重试
                </button>
              </>
            ) : history.length === 0 ? (
              <div className="ws-chat-history-state">还没有历史对话。发送第一条消息后会自动记录。</div>
            ) : (
              <div className="ws-chat-history-list">
                {history.map((item) => (
                  <button
                    className={`ws-chat-history-item${item.id === activeConversationId ? " is-current" : ""}`}
                    type="button"
                    key={item.id}
                    title={item.title || item.last_message || "未命名对话"}
                    onClick={() => void loadConversation(item.id)}
                  >
                    <span className="ws-chat-history-title">
                      {stripContext(item.title || item.last_message || "") || "未命名对话"}
                    </span>
                    <span className="ws-chat-history-meta">
                      {[
                        historyTime(item.updated_at),
                        `${item.message_count} 条`,
                        item.knowledge_base_name,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>
        ) : null}

        {outlineOpen ? (
          <div className="ws-chat-history-menu" role="menu" aria-label="本会话消息">
            <div className="ws-chat-history-menu-head">
              <strong>本会话消息</strong>
              <span>{outlineItems.length} 条提问</span>
            </div>
            {outlineItems.length === 0 ? (
              <div className="ws-chat-history-state">还没有消息。</div>
            ) : (
              <div className="ws-chat-history-list">
                {outlineItems.map((item, index) => {
                  const state = item.assistant ? turnViewState(item.assistant) : null;
                  const tone =
                    state?.tone === "danger"
                      ? " is-danger"
                      : state?.tone === "warn" || state?.tone === "busy"
                        ? " is-warn"
                        : "";
                  return (
                    <button
                      className={`ws-chat-history-item ws-chat-outline-item${item.user.id === activeTurnId ? " is-active" : ""}${tone}`}
                      type="button"
                      key={item.user.id}
                      onClick={() => locateTurn(item.user.id)}
                    >
                      <span className="ws-chat-outline-no">{index + 1}</span>
                      <span className="ws-chat-outline-body">
                        <span className="ws-chat-history-title">
                          {stripContext(item.user.text).slice(0, 80) || "（空消息）"}
                        </span>
                        <span className="ws-chat-history-meta">
                          {state
                            ? [state.label, chatDuration(item.assistant?.durationMs)]
                                .filter(Boolean)
                                .join(" · ")
                            : "提问"}
                        </span>
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        ) : null}
      </div>

      {tab === "context" ? (
        <div className="insp-body ws-chat-context">
          <div className="insp-section workspace-context-section">
            <h3>本地目录</h3>
            <dl className="kv workspace-kv">
              <dt>项目</dt>
              <dd>{workspaceName || "—"}</dd>
              <dt>目录</dt>
              <dd>
                <code className="workspace-path" title={workspaceRoot ?? ""}>
                  {workspaceRoot || "未打开目录"}
                </code>
              </dd>
              <dt>分支</dt>
              <dd>{gitBranch || "非 Git 仓库"}</dd>
              <dt>变更</dt>
              <dd>
                <span className={`workspace-change-count${changed.length > 0 ? " has-changes" : ""}`}>
                  {changed.length}
                </span>{" "}
                个文件
              </dd>
              <dt>当前文件</dt>
              <dd>
                <span className="workspace-path mono" title={activePath ?? "未打开文件"}>
                  {activePath || "未打开文件"}
                </span>
              </dd>
              <dt>保存</dt>
              <dd>
                {!activePath ? (
                  <span className="chip">未打开文件</span>
                ) : dirty ? (
                  <span className="chip warn">未保存</span>
                ) : (
                  <span className="chip ok">已保存</span>
                )}
              </dd>
            </dl>
          </div>
          {changed.length > 0 ? (
            <div className="insp-section workspace-changes-section">
              <h3>
                变更文件<span className="count">{changed.length}</span>
              </h3>
              <div className="workspace-changes-list">
                {changedPreview.map((file) => (
                  <button
                    className="workspace-change-row"
                    type="button"
                    key={file.path}
                    title={`打开 ${file.path} 的差异`}
                    onClick={() => onOpenChangedFile?.(file.path)}
                  >
                    <span className="workspace-change-name">{file.path}</span>
                    <span
                      className={`workspace-change-status${file.status === "conflicted" ? " is-conflict" : ""}`}
                    >
                      {changeStatusLabel(file.status)}
                    </span>
                  </button>
                ))}
              </div>
              {changed.length > changedPreview.length && onShowGit ? (
                <button className="workspace-more-changes" type="button" onClick={onShowGit}>
                  在源代码面板查看其余 {changed.length - changedPreview.length} 项
                </button>
              ) : null}
            </div>
          ) : null}
          <div className="insp-section workspace-permissions-section">
            <h3>本机操作权限</h3>
            <p className="insp-note">
              文件写入和 Git 提交需在界面中显式触发，仅限此工作区目录，并记录到{" "}
              <code>workspace-audit.jsonl</code>。Agent 设备通道保持只读。
            </p>
          </div>
        </div>
      ) : (
        <>
          <div className={`ws-chat-thread${turns.length > 0 ? " has-history" : ""}`}>
            <div
              className={`ws-chat-log chat-scroll${turns.length === 0 ? " is-empty" : ""}`}
              ref={logRef}
              data-at-bottom={atBottom}
              onScroll={handleScroll}
            >
              {turns.length === 0 ? (
                <div className="chat-intro">
                  <strong>今天想一起做什么？</strong>
                  <p>
                    基于当前工作区、知识库和工具回答，并保留可追溯的执行记录。不选知识库时只调用本地与设备工具。
                  </p>
                </div>
              ) : null}
              {turns.map((turn, index) => {
                if (turn.role === "user") {
                  const editing = editingTurnId === turn.id;
                  return (
                    <div className="msg-user" key={turn.id} data-turn-id={turn.id}>
                      <div className="msg-user-line">
                        <div className="msg-user-text">
                          {turn.text.split(/\n+/).filter(Boolean).map((line, lineIndex) => (
                            <p key={lineIndex}>{line}</p>
                          ))}
                        </div>
                        {chatClock(turn.createdAt) ? (
                          <span className="msg-time">{chatClock(turn.createdAt)}</span>
                        ) : null}
                      </div>
                      {turn.attachments?.length ? (
                        <div className="msg-attachments">
                          {turn.attachments.map((name) => (
                            <span className="msg-attachment" title={name} key={name}>
                              <span>{name}</span>
                            </span>
                          ))}
                        </div>
                      ) : null}
                      {editing ? (
                        <div className="msg-user-edit">
                          <textarea
                            className="msg-user-edit-input"
                            ref={editRef}
                            value={editDraft}
                            placeholder="编辑后按 ⌘Enter 重新发送"
                            onChange={(event) => setEditDraft(event.target.value)}
                            onInput={(event) => {
                              // 随内容自动增高，超过 160px 后改为内部滚动。
                              const el = event.currentTarget;
                              el.style.height = "auto";
                              el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
                            }}
                            onKeyDown={(event) => {
                              if (event.key === "Escape") {
                                event.preventDefault();
                                cancelEdit();
                              } else if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
                                event.preventDefault();
                                submitEdit(turn.id);
                              }
                            }}
                          />
                          <div className="msg-user-edit-actions">
                            <button className="btn sm" type="button" onClick={cancelEdit}>
                              取消
                            </button>
                            <button
                              className="btn sm primary"
                              type="button"
                              disabled={busy || !editDraft.trim()}
                              onClick={() => submitEdit(turn.id)}
                            >
                              保存并发送
                            </button>
                          </div>
                        </div>
                      ) : (
                        <div className="msg-user-actions">
                          <button
                            className="msg-user-act"
                            type="button"
                            title="编辑"
                            disabled={busy}
                            onClick={() => beginEdit(turn)}
                          >
                            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                              <path d="M12 20h9" />
                              <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" />
                            </svg>
                            编辑
                          </button>
                          <button
                            className="msg-user-act"
                            type="button"
                            title="重新发送"
                            disabled={busy}
                            onClick={() => resend(turn.id)}
                          >
                            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                              <path d="M21 12a9 9 0 1 1-2.6-6.4" />
                              <path d="M21 3v6h-6" />
                            </svg>
                            重发
                          </button>
                          <button
                            className="msg-user-act danger"
                            type="button"
                            title="删除"
                            disabled={busy}
                            onClick={() => void deleteUserTurn(turn.id)}
                          >
                            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                              <path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14" />
                            </svg>
                            删除
                          </button>
                        </div>
                      )}
                    </div>
                  );
                }
                const state = turnViewState(turn);
                const stamp = [chatClock(turn.createdAt), chatDuration(turn.durationMs)]
                  .filter(Boolean)
                  .join(" · ");
                const canRegenerate =
                  !turn.streaming &&
                  !turn.pendingAnswer &&
                  index === lastAssistantIndex;
                return (
                  <div className="msg-agent" key={turn.id} data-turn-id={turn.id}>
                    <span className="ava" aria-hidden="true">
                      AI
                    </span>
                    <div className="msg-body">
                      <div className="msg-meta">
                        <strong>IPX Agent</strong>
                        {turn.agentLabel && turn.agentLabel !== "自动路由" ? (
                          <span className="msg-agent-label">{turn.agentLabel}</span>
                        ) : null}
                        <span className={`msg-state ${state.tone}`}>
                          <i aria-hidden="true" />
                          {state.label}
                        </span>
                        {turn.streaming ? (
                          <span className="typing-dots" aria-label="正在生成">
                            <i />
                            <i />
                            <i />
                          </span>
                        ) : null}
                        {turn.streaming ? <span className="msg-elapsed">{elapsedSec}s</span> : null}
                        {!turn.streaming && stamp ? <span className="msg-time">{stamp}</span> : null}
                      </div>

                      <ProcessTimeline
                        steps={turn.process}
                        streaming={turn.streaming}
                        usage={turn.usage}
                        agentLabel={turn.agentLabel}
                        modelLabel={turn.modelLabel}
                      />

                      {turn.streaming && !turn.text ? (
                        <div className="answer thinking-line">
                          <span className="thinking-glyph" aria-hidden="true">
                            ✦
                          </span>
                          正在思考
                          <span className="typing-dots" aria-hidden="true">
                            <i />
                            <i />
                            <i />
                          </span>
                        </div>
                      ) : null}
                      {turn.text ? (
                        <div
                          className={`answer markdown-body${turn.error ? " danger" : ""}`}
                          dangerouslySetInnerHTML={{ __html: renderMarkdown(turn.text) }}
                        />
                      ) : null}
                      {turn.error ? <p className="answer danger">{turn.error}</p> : null}
                      {turn.questionOptions?.length ? (
                        <div className="ws-question-options">
                          {turn.questionOptions.map((option, optionIndex) => (
                            <button
                              className="ws-question-option"
                              type="button"
                              key={`${turn.id}-q${optionIndex}`}
                              disabled={busy}
                              onClick={() => void answerPendingQuestion(option)}
                            >
                              <span className="ws-question-key">
                                {String.fromCharCode(65 + optionIndex)}
                              </span>
                              <span>{option}</span>
                            </button>
                          ))}
                        </div>
                      ) : turn.pendingAnswer ? (
                        <div className="ws-question-hint">在输入框回复后发送，运行会继续。</div>
                      ) : null}
                      {turn.citations?.length ? (
                        <div className="citation-list">
                          <span className="citation-label">来源 · {turn.citations.length}</span>
                          {turn.citations.slice(0, 5).map((citation, citationIndex) =>
                            citation.document_id ? (
                              <button
                                className="chip"
                                type="button"
                                key={`${turn.id}-c${citationIndex}`}
                                title={citation.text}
                                onClick={() => navigate("knowledge", citation.document_id ?? null)}
                              >
                                <span className="cite-index">{citationIndex + 1}</span>
                                <span className="citation-name">{citation.filename}</span>
                              </button>
                            ) : (
                              <span
                                className="chip"
                                key={`${turn.id}-c${citationIndex}`}
                                title={citation.text}
                              >
                                <span className="cite-index">{citationIndex + 1}</span>
                                <span className="citation-name">{citation.filename}</span>
                              </span>
                            ),
                          )}
                        </div>
                      ) : null}
                      {!turn.streaming ? (
                        <div className="msg-footer">
                          {turn.text ? (
                            <button
                              className="msg-action"
                              type="button"
                              title="复制回答"
                              onClick={(event) => void copyAnswer(turn.text, event.currentTarget)}
                            >
                              复制
                            </button>
                          ) : null}
                          {canRegenerate ? (
                            <button
                              className="msg-action"
                              type="button"
                              title="重新生成"
                              onClick={() => regenerate(turn.id)}
                            >
                              重新生成
                            </button>
                          ) : null}
                          {turn.runId ? (
                            <button
                              className="msg-link"
                              type="button"
                              onClick={() => navigate("task-detail", turn.runId ?? null)}
                            >
                              运行 {turn.runId.slice(0, 8)}
                            </button>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                  </div>
                );
              })}
            </div>
            {turns.length > 0 ? (
              <div className="ws-chat-history" aria-label="消息定位">
                {turns.map((turn, turnIndex) => {
                  const state = turn.role === "assistant" ? turnViewState(turn) : null;
                  const tone =
                    state?.tone === "danger"
                      ? " danger"
                      : state?.tone === "warn" || state?.tone === "busy"
                        ? " warn"
                        : "";
                  return (
                    <button
                      className={`ws-chat-hist${turn.role === "user" ? " is-user" : ""}${tone}${turn.id === activeTurnId ? " is-active" : ""}`}
                      type="button"
                      key={`rail-${turn.id}`}
                      title={stripContext(turn.text).slice(0, 60) || "消息"}
                      aria-label={`定位到第 ${turnIndex + 1} 条消息`}
                      onPointerEnter={(event) => showTip(turn, event.currentTarget)}
                      onPointerLeave={() => setTip(null)}
                      onFocus={(event) => showTip(turn, event.currentTarget)}
                      onBlur={() => setTip(null)}
                      onClick={() => locateTurn(turn.id)}
                    />
                  );
                })}
              </div>
            ) : null}
            {tip ? (
              <div className="ws-chat-hist-tip open" style={{ left: tip.x, top: tip.y }}>
                <div className="ws-chat-hist-tip-head">
                  <strong>{tip.label}</strong>
                  <span>{tip.time}</span>
                </div>
                <p>{tip.text}</p>
                <span className="ws-chat-hist-tip-foot">{tip.foot}</span>
              </div>
            ) : null}
            <button
              className="ws-chat-scroll-bottom"
              type="button"
              title="回到最新消息"
              onClick={scrollToBottom}
            >
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M12 5v14M6 13l6 6 6-6" />
              </svg>
              <span>最新</span>
            </button>
          </div>

          <div className="ws-chat-composer">
            {attachFile && activePath ? (
              <div className="ws-attach-row">
                <span className="ws-attach-chip" title={activePath}>
                  <span className="ws-attach-name">{basename(activePath)}</span>
                  <button
                    type="button"
                    title="移除当前文件附件"
                    aria-label="移除当前文件附件"
                    onClick={() => setAttachFile(false)}
                  >
                    ×
                  </button>
                </span>
              </div>
            ) : null}
            <div className="ws-agent-box">
              <textarea
                ref={textareaRef}
                value={draft}
                disabled={busy}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={onKeyDown}
                placeholder="询问当前工作区…"
                aria-label="向 AI 提问"
                rows={2}
              />
              <div className="ws-agent-bar">
                <div className="ws-agent-tools">
                  {canAttach ? (
                    <button
                      className={`ws-agent-btn${attachFile ? " on" : ""}`}
                      type="button"
                      aria-pressed={attachFile}
                      title={attachFile ? "已附带当前文件" : `附带当前文件 ${basename(activePath ?? "")}`}
                      onClick={() => setAttachFile((on) => !on)}
                    >
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
                        <path d="m20 11-8.5 8.5a5 5 0 0 1-7-7L13 4a3.5 3.5 0 0 1 5 5l-8.5 8.5a2 2 0 0 1-3-3L14 7" />
                      </svg>
                    </button>
                  ) : null}
                  <label className="ws-agent-select" title="权限模式">
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
                      <path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3Z" />
                    </svg>
                    <select
                      value={permissionMode}
                      onChange={(event) => setPermissionMode(event.target.value as PermissionMode)}
                    >
                      {PERMISSION_OPTIONS.map((option) => (
                        <option value={option.value} title={option.title} key={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  {agents.length > 0 ? (
                    <label className="ws-agent-select" title="Agent">
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
                        <rect x="4" y="7" width="16" height="12" rx="3" />
                        <path d="M12 4v3M9 12h.01M15 12h.01" />
                      </svg>
                      <select value={agentId} onChange={(event) => setAgentId(event.target.value)}>
                        <option value="">自动路由</option>
                        {agents.map((agent) => (
                          <option value={agent.id} key={agent.id}>
                            {agent.name}
                          </option>
                        ))}
                      </select>
                    </label>
                  ) : null}
                  {bases.length > 0 ? (
                    <label className="ws-agent-select ws-agent-select--kb" title="知识库">
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
                        <ellipse cx="12" cy="6" rx="7" ry="3" />
                        <path d="M5 6v12c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12c0 1.7 3.1 3 7 3s7-1.3 7-3" />
                      </svg>
                      <select
                        value={kbId}
                        onChange={(event) => {
                          setKbId(event.target.value);
                          // 服务端要求 conversation 与知识库一致；手动换库后
                          // 旧会话不能再续，改为从当前问题开一条新会话。
                          if (conversationRef.current) {
                            conversationRef.current = null;
                            setActiveConversationId(null);
                          }
                        }}
                      >
                        <option value={NO_KB}>不使用知识库</option>
                        {bases.map((base) => (
                          <option value={base.id} key={base.id}>
                            {base.name}
                          </option>
                        ))}
                      </select>
                    </label>
                  ) : (
                    <span className="ws-agent-select ws-agent-select--note" title="可在工作台选择知识库">
                      未选择知识库
                    </span>
                  )}
                </div>
                <div className="ws-agent-actions">
                  <ModelPicker
                    models={models}
                    selectedId={modelProfileId}
                    auto={modelAuto}
                    open={modelMenuOpen}
                    onToggle={() => setModelMenuOpen((open) => !open)}
                    onSelect={(id) => {
                      setModelProfileId(id);
                      setModelAuto(false);
                      setModelMenuOpen(false);
                    }}
                    onAuto={() => setModelAuto((auto) => !auto)}
                    onManage={() => {
                      setModelMenuOpen(false);
                      navigate("models");
                    }}
                  />
                  {busy ? (
                    <button className="ws-chat-send is-stop" type="button" title="停止生成" aria-label="停止生成" onClick={stop}>
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                        <rect x="7" y="7" width="10" height="10" rx="1.5" />
                      </svg>
                    </button>
                  ) : (
                    <button
                      className="ws-chat-send"
                      type="button"
                      title="发送 (⌘↵)"
                      aria-label="发送消息"
                      disabled={!draft.trim()}
                      onClick={send}
                    >
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
                        <path d="M12 19V5M6 11l6-6 6 6" />
                      </svg>
                    </button>
                  )}
                </div>
              </div>
            </div>
            <div className="ws-chat-composer-foot">
              <span>
                <kbd>⌘</kbd>
                <kbd>↵</kbd> 发送
              </span>
              <span>{busy ? "生成中，可随时停止" : "回答可追溯"}</span>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
