import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type DragEvent,
  type KeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";

import { client } from "../../api";
import { fetchCapabilities, type CapabilityItem, type SkillMode } from "../../capabilities-api";
import { useConfirm } from "../../confirm";
import { useNavigate } from "../../router";
import type {
  AgentRunDetail,
  AgentSummary,
  ConversationMessage,
  ConversationSummary,
  KnowledgeBase,
  ModelProfile,
  PermissionMode,
  RunEventItem,
  RunEventPage,
  ToolApproval,
} from "../../../types";
import { toast } from "../../../ui";
import { workspaceApi } from "../../../workspace";
import {
  applyEvent,
  type ChatFileContext,
  type ChatStreamEvent,
  type ChatTurn,
} from "./chat-stream";
import {
  contextBillFromRunEvents,
  contextSnapshotsFromRunEvents,
  processFromRunEvents,
  processUsage,
} from "./process";
import {
  estimateTokens,
  type ContextPreview,
  type ContextSnapshotSummary,
  type FrozenChatContext,
} from "@ipx/ui-contract";
import { useChatContext } from "../../hooks/useChatContext";
import {
  MESSAGE_COLLAPSE_LINES,
  formatBytes,
  splitUserMessage,
  userMessageLineCount,
} from "./chat-format";
import { ComposerSelect } from "./chat/ComposerSelect";
import { ModelPicker } from "./chat/ModelPicker";
import { ProcessTimeline } from "./chat/ProcessTimeline";
import { ContextPanel } from "./context/ContextPanel";
import { MarkdownBody } from "./MarkdownBody";

const NO_KB = "";
/** 只把可读文本作为附件；二进制文件即使读出来也会变成乱码。 */
const TEXT_FILE_RE = /\.(?:txt|md|markdown|mdx|json|jsonl|csv|tsv|log|ya?ml|toml|ini|conf|cfg|xml|html?|css|scss|sass|less|js|jsx|mjs|cjs|ts|tsx|py|rb|go|rs|java|kt|kts|swift|c|h|cc|cpp|hpp|cs|php|sh|bash|zsh|fish|sql|graphql|gql|vue|svelte|patch|diff|env)$/i;
const TEXT_FILE_NAMES = /^(?:dockerfile|makefile|readme|license|\.env)/i;

const MODEL_KEY = "ipx.desktop.chat.model";
const MODEL_AUTO_KEY = "ipx.desktop.chat.model.auto";
const INSPECTOR_TAB_KEY = "ipx.desktop.workspace.inspector";
/** 打开历史会话时最多补齐多少个 Run 的执行过程与账单。 */
const HISTORY_RUN_LIMIT = 8;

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
  /** 同步读取编辑器当前选区；没有选区返回 null。 */
  readEditorSelection?: () => { text: string; start: number; end: number } | null;
  /** 同步读取终端当前选区；没有选中返回空串。 */
  readTerminalSelection?: () => string;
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

/**
 * 把一条历史用户消息还原成冻结快照。
 *
 * 优先用结构化附件；只有旧消息才退回 `contexts`。绝不拿当前编辑器内容冒充历史正文。
 */
function frozenFromTurn(turn: ChatTurn | undefined): FrozenChatContext {
  if (!turn) {
    return { revision: 0, attachments: [], receipts: [], omitted: [], estimatedTokens: 0 };
  }
  if (turn.contextAttachments?.length) {
    return {
      revision: 0,
      attachments: turn.contextAttachments,
      receipts: turn.contextAttachments.map((item) => ({
        id: item.id,
        kind: item.kind,
        label: item.label,
        status: item.truncated ? "partial" : "included",
        estimatedTokens: estimateTokens(item.content),
      })),
      omitted: turn.contextOmitted ?? [],
      estimatedTokens: turn.contextAttachments.reduce((sum, item) => sum + estimateTokens(item.content), 0),
    };
  }
  const attachments = (turn.contexts ?? []).map((context, index) => ({
    id: `replay_${index}`,
    kind: "file" as const,
    label: basename(context.path),
    relative_path: context.path,
    content: context.content,
    content_hash: "",
    origin: "disk" as const,
    truncated: context.truncated,
  }));
  return {
    revision: 0,
    attachments,
    receipts: attachments.map((item) => ({
      id: item.id,
      kind: "file" as const,
      label: item.label,
      status: item.truncated ? ("partial" as const) : ("included" as const),
      estimatedTokens: estimateTokens(item.content),
    })),
    omitted: [],
    estimatedTokens: attachments.reduce((sum, item) => sum + estimateTokens(item.content), 0),
  };
}

function basename(path: string): string {
  return path.split("/").pop() || path;
}

function isTextFile(name: string): boolean {
  return TEXT_FILE_RE.test(name) || TEXT_FILE_NAMES.test(name);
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
  if (turn.waitingApproval) return { label: "等待审批", tone: "warn" };
  if (turn.pendingAnswer) return { label: "待确认", tone: "warn" };
  if (turn.cancelled) return { label: "已停止", tone: "muted" };
  if (turn.answered) return { label: "已确认", tone: "done" };
  if (turn.syncing) return { label: "同步中", tone: "busy" };
  if (turn.streaming) return { label: "生成中", tone: "busy" };
  return { label: "已完成", tone: "done" };
}

function inlineApprovalPreview(approval: ToolApproval): { title: string; body: string; note: string } {
  const args = approval.arguments ?? {};
  const command = [args.command, args.cmd, args.shell_command].find((value) => typeof value === "string");
  const path = typeof args.path === "string" ? args.path : "";
  const content = [args.content, args.patch, args.text].find((value) => typeof value === "string");
  const title = approval.tool_name === "local_run_command"
    ? "允许 Agent 执行此命令？"
    : "允许 Agent 执行此操作？";
  let body: string;
  if (typeof command === "string") {
    body = `$ ${command}`;
  } else if (typeof content === "string") {
    body = `${path ? `${path}\n` : ""}${content}`;
  } else {
    const safe = Object.fromEntries(Object.entries(args).map(([key, value]) =>
      /token|secret|password|credential|api[_-]?key/i.test(key) ? [key, "[已隐藏]"] : [key, value],
    ));
    body = JSON.stringify(safe, null, 2);
  }
  return {
    title,
    body: body.length > 4000 ? `${body.slice(0, 4000)}\n…（内容已截断）` : body,
    note: approval.tool_name === "local_run_command"
      ? "允许后只执行这一次命令，不会改变后续调用的审批策略。"
      : "允许后只执行这一次工具调用，不会改变后续调用的审批策略。",
  };
}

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
  readEditorSelection,
  readTerminalSelection,
}: ChatPanelProps) {
  const navigate = useNavigate();
  const confirm = useConfirm();
  /** 产物详情页暂无路由参数，先定位到产物库；不要伪造深链。 */
  const openArtifacts = useCallback(() => navigate("artifacts"), [navigate]);
  const [approvalBusyId, setApprovalBusyId] = useState<string | null>(null);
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
  /** 未发送的上下文草稿：附件、体积与发送前的冻结快照。 */
  const chatContext = useChatContext();
  /** 「附带当前文件」用附件身份记住自己，取消时只移除这一项。 */
  const [currentFileAttachmentId, setCurrentFileAttachmentId] = useState<string | null>(null);
  /** 发送前预览结果：只描述用户材料，不代表实际调用。 */
  const [preview, setPreview] = useState<ContextPreview | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [skillMode, setSkillMode] = useState<SkillMode>("auto");
  const [skillIds, setSkillIds] = useState<string[]>([]);
  const [skillOptions, setSkillOptions] = useState<CapabilityItem[]>([]);
  const [skillEnabled, setSkillEnabled] = useState(true);
  const [skillMenuOpen, setSkillMenuOpen] = useState(false);
  const [dropActive, setDropActive] = useState(false);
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
  const [historyDeletingId, setHistoryDeletingId] = useState<string | null>(null);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  const [editingTurnId, setEditingTurnId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  /** 展开过的长消息：默认收起，展开状态跟着这条消息走，不写偏好。 */
  const [expandedTurns, setExpandedTurns] = useState<ReadonlySet<string>>(() => new Set());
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
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const editRef = useRef<HTMLTextAreaElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const conversationRef = useRef<string | null>(null);
  /** 历史会话读取的请求序号：快速切换会话时只接受最后一次结果。 */
  const conversationRequestRef = useRef(0);
  const turnTokenRef = useRef(0);
  const busyRef = useRef(false);
  const autoScrollRef = useRef(true);
  // SSE token 事件可能每秒到达上百次；按动画帧合并后只提交一次 turns 状态。
  const pendingEventsRef = useRef(new Map<string, ChatStreamEvent[]>());
  const flushHandleRef = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (flushHandleRef.current !== null) cancelAnimationFrame(flushHandleRef.current);
      pendingEventsRef.current.clear();
    },
    [],
  );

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

  // 技能目录随 Agent 变化：只展示当前可见技能；不可用的显式选择要自动移除。
  useEffect(() => {
    let alive = true;
    fetchCapabilities(agentId || null)
      .then((result) => {
        if (!alive) return;
        setSkillOptions(result.skills.items);
        setSkillEnabled(result.skills.enabled);
        if (!result.skills.enabled) {
          setSkillIds([]);
          setSkillMode("auto");
          return;
        }
        setSkillIds((current) =>
          current.filter((id) =>
            result.skills.items.some((item) => item.id === id && item.status === "available"),
          ),
        );
      })
      .catch(() => {
        // 技能目录不可用不阻塞对话；选择器保持上一次状态。
      });
    return () => {
      alive = false;
    };
  }, [agentId]);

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
    if (!autoScrollRef.current) return;
    // Reading scrollHeight during commit forces a synchronous layout; defer it
    // to the next frame so token bursts cannot stall painting.
    const handle = requestAnimationFrame(() => {
      const log = logRef.current;
      if (!log || !autoScrollRef.current) return;
      log.scrollTop = log.scrollHeight;
      setAtBottom(true);
    });
    return () => cancelAnimationFrame(handle);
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

  /** 附带当前编辑器内容（未保存版本），返回提示文案而不是静默切换。 */
  async function toggleCurrentFileAttachment(): Promise<void> {
    if (currentFileAttachmentId) {
      chatContext.removeAttachment(currentFileAttachmentId);
      setCurrentFileAttachmentId(null);
      return;
    }
    if (!canAttach || !activePath || activeContent === null) return;
    const result = await chatContext.addAttachment({
      kind: "file",
      label: `${basename(activePath)}（编辑器版本）`,
      relativePath: activePath,
      content: activeContent,
      origin: "editor_buffer",
    });
    if (!result.ok) {
      toast(result.error ?? "无法附带当前文件", "warn");
      return;
    }
    setCurrentFileAttachmentId(result.id ?? null);
  }

  /**
   * 附带编辑器选区：只带用户真正选中的行范围。
   *
   * 选区过大时不上交整份文件，而是提示缩小范围——这比静默只保留文件开头诚实。
   */
  async function attachEditorSelection(): Promise<void> {
    if (busyRef.current) return;
    const selection = readEditorSelection?.() ?? null;
    if (!activePath) {
      toast("选区需要关联一个已打开的文件", "warn");
      return;
    }
    if (!selection) {
      toast("先在编辑器里选中一段代码", "warn");
      return;
    }
    const result = await chatContext.addAttachment({
      kind: "selection",
      label: `${basename(activePath)} 第 ${selection.start}–${selection.end} 行`,
      relativePath: activePath,
      content: selection.text,
      origin: "editor_buffer",
      lineRange: { start: selection.start, end: selection.end },
    });
    if (!result.ok) toast(result.error ?? "无法添加选区", "warn");
  }

  /** 附带终端选区：只带用户选中的可见输出，不采集按键或整段 shell 历史。 */
  async function attachTerminalSelection(): Promise<void> {
    if (busyRef.current) return;
    const text = readTerminalSelection?.() ?? "";
    if (!text.trim()) {
      toast("先在终端里选中要附带的输出", "warn");
      return;
    }
    const lines = text.split("\n").length;
    const result = await chatContext.addAttachment({
      kind: "terminal",
      label: `终端输出（${lines} 行）`,
      content: text,
      origin: "terminal",
    });
    if (!result.ok) toast(result.error ?? "无法添加终端输出", "warn");
  }

  // 当前文件被关闭或变成二进制时，取消附件态并移除对应附件。
  useEffect(() => {
    if (canAttach) return;
    if (currentFileAttachmentId) chatContext.removeAttachment(currentFileAttachmentId);
    setCurrentFileAttachmentId(null);
  }, [canAttach, currentFileAttachmentId, chatContext]);

  // 编辑器内容变了：把依赖它的附件标记为过期，但不改写已发送的快照。
  useEffect(() => {
    if (!activePath) return;
    chatContext.markStale(
      (attachment) => attachment.origin === "editor_buffer" && attachment.relativePath === activePath,
    );
  }, [activePath, activeContent, chatContext]);

  // 材料或模型变了，旧预览就失效：不能把过期估算当成当前结论展示。
  useEffect(() => {
    setPreview(null);
  }, [chatContext.attachments, modelProfileId]);

  const patchTurn = useCallback((id: string, patch: Partial<ChatTurn>) => {
    setTurns((current) => current.map((turn) => (turn.id === id ? { ...turn, ...patch } : turn)));
  }, []);

  const loadApprovalForRun = useCallback(async (runId: string, assistantId: string) => {
    try {
      const items = await client.request<ToolApproval[]>("/tool-approvals");
      const approval = items.find((item) => item.run_id === runId && item.status === "pending");
      if (approval) {
        patchTurn(assistantId, { waitingApproval: true, approvalId: approval.id, approval, approvalError: undefined });
      } else {
        patchTurn(assistantId, {
          waitingApproval: true,
          approvalError: "任务正在等待审批，但没有读到对应的审批请求。可刷新重试，或打开审批中心查看。",
        });
      }
    } catch (cause) {
      patchTurn(assistantId, {
        waitingApproval: true,
        approvalError: cause instanceof Error ? cause.message : String(cause),
      });
    }
  }, [patchTurn]);

  /** 收尾时补上耗时，避免每个调用点各自记时间。 */
  const finishTurn = useCallback((id: string, patch: Partial<ChatTurn>) => {
    setTurns((current) =>
      current.map((turn) => {
        if (turn.id !== id) return turn;
        const next = { ...turn, ...patch };
        if (!next.streaming) next.syncing = false;
        if (turn.streaming && !next.streaming && next.durationMs === undefined) {
          next.durationMs = Math.max(0, Date.now() - (turn.createdAt ?? Date.now()));
        }
        return next;
      }),
    );
  }, []);

  /** 按 id 批量折叠事件：一帧内同一轮只触发一次 setTurns。 */
  const flushTurnEvents = useCallback(() => {
    if (flushHandleRef.current !== null) {
      cancelAnimationFrame(flushHandleRef.current);
      flushHandleRef.current = null;
    }
    const pending = pendingEventsRef.current;
    if (!pending.size) return;
    pendingEventsRef.current = new Map();
    setTurns((current) => {
      let next = current;
      for (const [id, events] of pending) {
        next = next.map((turn) => {
          if (turn.id !== id) return turn;
          let updated = turn;
          for (const event of events) {
            updated = applyEvent(updated, event);
            if (event.type === "run" && event.agent_id) {
              const name = agents.find((agent) => agent.id === event.agent_id)?.name;
              if (name) updated = { ...updated, agentLabel: name };
            }
          }
          if (turn.streaming && !updated.streaming) {
            updated = {
              ...updated,
              syncing: false,
              ...(updated.durationMs === undefined
                ? { durationMs: Math.max(0, Date.now() - (updated.createdAt ?? Date.now())) }
                : {}),
            };
          }
          return updated;
        });
      }
      return next;
    });
  }, [agents]);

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
      const pending = pendingEventsRef.current;
      const queued = pending.get(id) ?? [];
      queued.push(event);
      pending.set(id, queued);
      if (flushHandleRef.current === null) {
        flushHandleRef.current = requestAnimationFrame(flushTurnEvents);
      }
    },
    [flushTurnEvents],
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
          finish({
            waitingApproval: true,
            approvalId: undefined,
            approval: undefined,
            approvalError: undefined,
            text: "",
          });
          void loadApprovalForRun(runId, assistantId);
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
        syncing: false,
        text: "运行仍在继续，稍后可在「任务」里查看结果。",
        durationMs: undefined,
      });
      setPendingQuestion(null);
    },
    [finishTurn, loadApprovalForRun, patchTurn],
  );

  const approvalPollKey = turns
    .filter((turn) => turn.role === "assistant" && turn.waitingApproval && turn.runId)
    .map((turn) => `${turn.runId}:${turn.approvalId ?? ""}`)
    .join("|");

  useEffect(() => {
    const waiting = turns.filter(
      (turn) => turn.role === "assistant" && turn.waitingApproval && turn.runId,
    );
    if (!waiting.length) return;
    let alive = true;
    let polling = false;
    const refresh = async () => {
      if (polling) return;
      polling = true;
      try {
        await Promise.all(waiting.map(async (turn) => {
          if (!turn.runId) return;
          const [runResult, approvalResult, eventsResult] = await Promise.allSettled([
            client.request<AgentRunDetail>(`/agent/runs/${encodeURIComponent(turn.runId)}`),
            turn.approvalId
              ? client.request<ToolApproval>(`/tool-approvals/${encodeURIComponent(turn.approvalId)}`)
              : Promise.resolve(null),
            client.request<RunEventPage>(
              `/runs/${encodeURIComponent(turn.runId)}/events?format=json&after=0&limit=200`,
            ),
          ]);
          if (!alive) return;
          if (eventsResult.status === "fulfilled" && eventsResult.value.events?.length) {
            const events = eventsResult.value.events;
            const usage = processUsage(events);
            patchTurn(turn.id, {
              process: processFromRunEvents(events),
              ...(usage ? { usage } : {}),
            });
          }
          if (approvalResult.status === "fulfilled" && approvalResult.value) {
            patchTurn(turn.id, { approval: approvalResult.value, approvalError: undefined });
          }
          if (runResult.status !== "fulfilled") return;
          const detail = runResult.value;
          if (detail.status === "completed") {
            finishTurn(turn.id, { waitingApproval: false, text: detail.answer || "（没有返回答案）", error: undefined });
          } else if (detail.status === "failed") {
            finishTurn(turn.id, { waitingApproval: false, text: detail.answer || "", error: detail.error || "运行失败" });
          } else if (detail.status === "cancelled") {
            finishTurn(turn.id, { waitingApproval: false, cancelled: true });
          }
        }));
      } finally {
        polling = false;
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 2500);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  // The key intentionally tracks only the set of paused runs and their approval IDs.
  // Approval status updates do not restart the poll loop.
  }, [approvalPollKey, finishTurn, patchTurn]);

  /**
   * 把一条失败或中断的回答与运行记录对齐，不重发问题。
   *
   * 网络断开时服务端可能仍在继续执行，直接让用户重发会浪费一次完整运行。
   */
  async function syncRunResult(turn: ChatTurn): Promise<void> {
    const runId = turn.runId;
    if (!runId || busyRef.current) return;
    const token = ++turnTokenRef.current;
    busyRef.current = true;
    setBusy(true);
    setStartedAt(Date.now());
    setElapsedSec(0);
    patchTurn(turn.id, { streaming: true, syncing: true, error: undefined, cancelled: false });
    try {
      await pollRunCompletion(runId, turn.id, token);
    } finally {
      if (token === turnTokenRef.current) {
        busyRef.current = false;
        setBusy(false);
        setStartedAt(null);
      }
    }
  }

  async function decideInlineApproval(turn: ChatTurn, decision: "approved" | "rejected") {    if (!turn.approvalId || approvalBusyId) return;
    setApprovalBusyId(turn.approvalId);
    patchTurn(turn.id, { approvalError: undefined });
    try {
      await client.request(`/tool-approvals/${encodeURIComponent(turn.approvalId)}/decision`, {
        method: "POST",
        body: {
          decision,
          reason: decision === "approved" ? "从 AI 对话审批卡片批准本次调用" : "从 AI 对话审批卡片拒绝本次调用",
        },
      });
    } catch (cause) {
      patchTurn(turn.id, { approvalError: cause instanceof Error ? cause.message : String(cause) });
    } finally {
      setApprovalBusyId(null);
    }
  }

  async function submitChatQuestion(question: string, frozen: FrozenChatContext): Promise<void> {
    if (busyRef.current) return;
    const labels = assistantLabels();
    const assistantId = turnId();
    const now = Date.now();
    // 兼容旧路径：编辑/重发仍以「文件上下文」记录附件内容，便于原样重放。
    const contexts: ChatFileContext[] = frozen.attachments.map((item) => ({
      path: item.relative_path ?? item.label,
      content: item.content,
      truncated: item.truncated,
    }));
    setTurns((current) => [
      ...current,
      {
        id: turnId(),
        role: "user",
        text: question,
        prompt: question,
        ...(contexts.length ? { contexts } : {}),
        ...(frozen.attachments.length
          ? { attachments: frozen.attachments.map((item) => basename(item.relative_path ?? item.label)) }
          : {}),
        ...(frozen.attachments.length ? { contextAttachments: frozen.attachments } : {}),
        ...(frozen.omitted.length ? { contextOmitted: frozen.omitted } : {}),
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
        permission: permissionMode,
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
    // 没收到 done/error 就结束的流不是"完成"：必须按运行记录核对真实结果。
    let sawTerminal = false;
    let streamRunId: string | undefined;
    try {
      for await (const frame of client.stream(path, {
        method: "POST",
        signal: controller.signal,
        body: {
          // 问题与附件分开传输：附件不再拼进 question，也不受 2000 字符限制牵连。
          question,
          limit: 5,
          permission_mode: permissionMode,
          agent_id: agentId || null,
          // Auto 交给 Agent 绑定与 Harness 默认；否则用对话框里选定的模型。
          model_profile_id: modelAuto ? null : modelProfileId || null,
          skill_selection: {
            mode: skillIds.length ? "explicit" : skillMode,
            skill_ids: skillIds,
            skill_versions: {},
            limit: 2,
          },
          capability_context: { selected_skill_ids: skillIds },
          ...(conversationRef.current ? { conversation_id: conversationRef.current } : {}),
          ...(frozen.attachments.length
            ? {
                context: {
                  version: 1,
                  draft_revision: frozen.revision,
                  attachments: frozen.attachments,
                },
              }
            : {}),
        },
      })) {
        if (token !== turnTokenRef.current) break;
        let event: ChatStreamEvent;
        try {
          event = JSON.parse(frame.data) as ChatStreamEvent;
        } catch {
          continue; // 心跳与注释帧不是 JSON，跳过即可。
        }
        if (event.run_id) streamRunId = event.run_id;
        if (event.type === "done" || event.type === "error") sawTerminal = true;
        if (event.type === "question" || (event.type === "done" && event.status === "waiting_input")) {
          awaitingAnswer = true;
        }
        foldEvent(assistantId, event);
      }
      if (token !== turnTokenRef.current) return;
      // 先落盘这一帧尚未刷新的事件，再执行收尾，避免顺序倒置。
      flushTurnEvents();
      if (!sawTerminal) {
        if (streamRunId) {
          // 服务端可能仍在后台跑：不要谎称完成，改为按运行记录同步。
          patchTurn(assistantId, { streaming: true, syncing: true });
          await pollRunCompletion(streamRunId, assistantId, token);
          return;
        }
        setTurns((current) =>
          current.map((turn) =>
            turn.id === assistantId && turn.streaming
              ? {
                  ...turn,
                  streaming: false,
                  error: "连接已中断，且没有收到运行标识，无法确认后台是否继续。可重新生成这一轮。",
                  durationMs: Math.max(0, Date.now() - (turn.createdAt ?? Date.now())),
                }
              : turn,
          ),
        );
        setPendingQuestion(null);
        return;
      }
      // 流已关闭但老服务端可能没有 done：只对仍在生成的轮次按完成收尾。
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
        permission: permissionMode,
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

  /**
   * 读取本地文本文件作为附件。
   *
   * 去重按附件身份与内容摘要，不再按文件名：两个目录下的同名文件是两份材料。
   * 超限时保留截断标记与提示，不静默丢弃。
   */
  async function addFiles(files: File[]): Promise<void> {
    if (busyRef.current || files.length === 0) return;
    setUploading(true);
    try {
      for (const file of files) {
        if (!isTextFile(file.name)) {
          toast(`「${file.name}」不是可读取的文本文件`, "warn");
          continue;
        }
        const duplicate = chatContext.attachments.some(
          (item) => item.kind === "file" && item.label === file.name && !item.stale,
        );
        if (duplicate) {
          toast(`「${file.name}」已在附件里，可先移除再重新添加`, "warn");
          continue;
        }
        const result = await chatContext.addFile(file);
        if (!result.ok) {
          toast(`「${file.name}」${result.error ?? "无法添加"}`, "warn");
        }
      }
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  /** 把未暂存变更的 Diff 片段作为一项附件；二进制/无变更时给出可读原因。 */
  async function addGitDiffAttachment(): Promise<void> {
    if (busyRef.current) return;
    const targets = (changedFiles ?? []).slice(0, 5);
    if (targets.length === 0) {
      toast("当前没有变更可以附带", "warn");
      return;
    }
    const parts: string[] = [];
    let omitted = 0;
    const limit = 6000;
    for (const file of targets) {
      try {
        const diff = await workspaceApi.gitDiff(file.path, "worktree");
        if (diff.binary) {
          omitted += 1;
          continue;
        }
        if (!diff.original.trim() && !diff.modified.trim()) continue;
        // 只带这一对文件内容，保留路径与来源；二进制变更只有元信息，不伪装成文本。
        parts.push(
          [
            `### ${file.path}（${file.status}）`,
            `--- 原始`,
            diff.original.slice(0, limit),
            `+++ 修改后`,
            diff.modified.slice(0, limit),
          ].join("\n"),
        );
      } catch {
        omitted += 1;
      }
    }
    if (parts.length === 0) {
      toast("这些变更没有可读取的文本 Diff（可能是二进制或读取失败）", "warn");
      return;
    }
    const result = await chatContext.addAttachment({
      kind: "git_diff",
      label: `Git Diff（${targets.length} 个文件${omitted ? `，${omitted} 个跳过` : ""}）`,
      relativePath: targets.map((file) => file.path).join(", "),
      content: parts.join("\n\n"),
      origin: "git",
    });
    if (!result.ok) toast(result.error ?? "无法添加 Diff", "warn");
  }

  /**
   * 发送前预览：只统计用户材料与问题，不创建任务、不调用模型。
   * 预览失败不阻止发送，发送时服务端仍会重新校验。
   */
  async function previewContext(): Promise<void> {
    if (previewing) return;
    const question = draft.trim();
    if (!question) {
      toast("先输入问题再预览", "warn");
      return;
    }
    setPreviewing(true);
    try {
      const frozen = await chatContext.freezeForSubmit();
      const body = {
        question,
        ...(modelProfileId ? { model_profile_id: modelProfileId } : {}),
        context: {
          version: 1 as const,
          draft_revision: frozen.revision,
          attachments: frozen.attachments,
        },
      };
      const result = await client.request<ContextPreview>("/chat/context/preview", {
        method: "POST",
        body,
      });
      setPreview(result);
      if (result.blockers.length > 0) {
        toast(result.blockers[0].message, "warn");
      }
    } catch (cause) {
      setPreview(null);
      toast(cause instanceof Error ? cause.message : "预览失败，发送时服务端仍会校验", "warn");
    } finally {
      setPreviewing(false);
    }
  }

  function onComposerDragOver(event: DragEvent<HTMLDivElement>): void {
    if (!Array.from(event.dataTransfer.types).includes("Files")) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    if (!dropActive) setDropActive(true);
  }

  function onComposerDragLeave(event: DragEvent<HTMLDivElement>): void {
    if (event.currentTarget.contains(event.relatedTarget as Node | null)) return;
    setDropActive(false);
  }

  function onComposerDrop(event: DragEvent<HTMLDivElement>): void {
    event.preventDefault();
    setDropActive(false);
    if (event.dataTransfer.files.length) void addFiles(Array.from(event.dataTransfer.files));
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
    // 问题自身仍有长度约束；超限时明确阻止，而不是静默截断或塞进附件字段。
    if (question.length > 2000) {
      toast(`问题 ${question.length} 字符，超过单条 2000 字符上限，请拆分或精简`, "warn");
      return;
    }
    // 有追问等待回答时，这次输入就是回答它，而不是开新一轮对话。
    if (pendingQuestion) {
      setDraft("");
      void answerPendingQuestion(question);
      return;
    }
    void (async () => {
      const frozen = await chatContext.freezeForSubmit();
      if (frozen.omitted.length) {
        const names = frozen.omitted.map((item) => item.label).filter(Boolean).slice(0, 3);
        toast(
          `有 ${frozen.omitted.length} 项材料超出本轮预算${names.length ? `（${names.join("、")}）` : ""}，请移除后再发送`,
          "warn",
        );
        return;
      }
      const staleCount = chatContext.attachments.filter((item) => item.stale).length;
      if (staleCount > 0) {
        toast(`有 ${staleCount} 项附件内容已变化，本次按捕获时的版本发送`, "info");
      }
      setDraft("");
      chatContext.clear();
      setCurrentFileAttachmentId(null);
      void submitChatQuestion(question, frozen);
    })();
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
              syncing: false,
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
    void submitChatQuestion(prompt, frozenFromTurn(user));
  }

  /** 编辑 / 重发共用的截断+重发流程：从这条用户消息起重新开始。 */
  function resendFrom(turnId: string, text: string, frozen: FrozenChatContext): void {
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
    void submitChatQuestion(text, frozen);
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

  /** 长消息的展开/收起只影响这一条，不写偏好也不影响下次打开会话。 */
  function toggleTurnExpanded(turnId: string): void {
    setExpandedTurns((prev) => {
      const next = new Set(prev);
      if (next.has(turnId)) next.delete(turnId);
      else next.add(turnId);
      return next;
    });
  }

  function resend(turnId: string): void {
    const turn = turns.find((item) => item.id === turnId);
    if (!turn) return;
    const text = (turn.prompt ?? turn.text).trim();
    if (!text) {
      toast("消息内容为空，无法重新发送", "warn");
      return;
    }
    resendFrom(turnId, text, frozenFromTurn(turn));
  }

  function submitEdit(turnId: string): void {
    const text = editDraft.trim();
    if (!text) {
      toast("内容不能为空", "warn");
      return;
    }
    const turn = turns.find((item) => item.id === turnId);
    resendFrom(turnId, text, frozenFromTurn(turn));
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
    // 使仍在读的历史会话失效，避免旧响应在新对话里恢复出消息。
    conversationRequestRef.current += 1;
    setHistoryLoading(false);
    setHistoryError(null);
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
    chatContext.clear();
    setCurrentFileAttachmentId(null);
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

  /** 删除一条历史对话；正在生成中的当前会话必须先停止，避免流还在写入。 */
  async function deleteHistoryItem(item: ConversationSummary): Promise<void> {
    if (historyDeletingId) return;
    if (busyRef.current && activeConversationId === item.id) {
      toast("先停止当前生成，再删除这条对话", "warn");
      return;
    }
    const title = stripContext(item.title || item.last_message || "") || "未命名对话";
    const ok = await confirm({
      title: "删除这条历史对话？",
      body: `将删除「${title}」及其全部消息，无法恢复。`,
      confirmLabel: "删除",
      tone: "danger",
    });
    if (!ok) return;

    setHistoryDeletingId(item.id);
    try {
      await client.request(`/agent/conversations/${encodeURIComponent(item.id)}`, { method: "DELETE" });
      setHistory((current) => current.filter((entry) => entry.id !== item.id));
      if (activeConversationId === item.id) {
        conversationRef.current = null;
        setActiveConversationId(null);
        setTurns([]);
        setPendingQuestion(null);
        setActiveTurnId(null);
        setDraft("");
        chatContext.clear();
        setCurrentFileAttachmentId(null);
      }
      toast("历史对话已删除", "ok");
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    } finally {
      setHistoryDeletingId(null);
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
    const request = ++conversationRequestRef.current;
    try {
      const detail = await client.request<{
        id: string;
        title: string;
        knowledge_base_id: string | null;
        messages: ConversationMessage[];
      }>(`/agent/conversations/${encodeURIComponent(id)}`);
      if (request !== conversationRequestRef.current) return;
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
      // 历史回答的执行过程同样来自持久化运行事件：重新打开会话时不能只剩正文。
      // 只补最近 8 个 Run，避免长会话一次打开几十个事件请求。
      const runTurns = restored
        .filter((turn) => turn.role === "assistant" && turn.runId)
        .slice(-HISTORY_RUN_LIMIT);
      if (runTurns.length) {
        const pages = await Promise.allSettled(
          runTurns.map(async (turn) => {
            const page = await client.request<RunEventPage>(
              `/runs/${encodeURIComponent(turn.runId ?? "")}/events?format=json&after=0&limit=500`,
            );
            return { turnId: turn.id, runId: turn.runId ?? "", events: page.events ?? [] };
          }),
        );
        const enriched = new Map<string, { runId: string; patch: Partial<ChatTurn> }>();
        for (const result of pages) {
          if (result.status !== "fulfilled" || !result.value.events.length) continue;
          const { turnId, runId, events } = result.value;
          const process = processFromRunEvents(events);
          const usage = processUsage(events);
          const bill = contextBillFromRunEvents(events);
          const snapshots = contextSnapshotsFromRunEvents(events);
          const patch: Partial<ChatTurn> = {
            ...(process.length ? { process } : {}),
            ...(usage ? { usage } : {}),
            ...(bill
              ? {
                  contextBill: bill,
                  ...(bill.attachments?.length ? { contextReceipts: bill.attachments } : {}),
                }
              : {}),
            ...(snapshots.length ? { contextSnapshots: snapshots } : {}),
          };
          if (Object.keys(patch).length) enriched.set(turnId, { runId, patch });
        }
        if (enriched.size && request === conversationRequestRef.current) {
          setTurns((current) =>
            current.map((turn) => {
              const item = enriched.get(turn.id);
              // 期间可能已经重新生成：run_id 变了就不能把旧回执贴到新轮次上。
              if (!item || turn.runId !== item.runId) return turn;
              return { ...turn, ...item.patch };
            }),
          );
        }
      }
    } catch (cause) {
      if (request !== conversationRequestRef.current) return;
      setHistoryError(cause instanceof Error ? cause.message : String(cause));
      setHistoryOpen(true);
    } finally {
      if (request === conversationRequestRef.current) setHistoryLoading(false);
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

  async function copyUserTurn(turn: ChatTurn) {
    try {
      await navigator.clipboard.writeText(turn.prompt ?? turn.text);
      toast("已复制", "ok");
    } catch {
      toast("复制失败，请手动选择文本", "warn");
    }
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
  // 「实际使用」只展示最近一次运行的账单与回执；草稿清单不能冒充已发送内容。
  const lastAssistant = [...turns].reverse().find((turn) => turn.role === "assistant");
  const lastRunBill = lastAssistant?.contextBill ?? null;
  const lastRunReceipts = lastAssistant?.contextReceipts ?? [];
  const lastSnapshots: ContextSnapshotSummary[] = lastAssistant?.contextSnapshots ?? [];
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

  const agentOptions = [
    { value: "", label: "自动路由", title: "由 Agent 绑定自动选择" },
    ...agents.map((agent) => ({ value: agent.id, label: agent.name, title: agent.description })),
  ];
  const kbOptions = [
    { value: NO_KB, label: "不使用知识库", title: "不启用知识库检索" },
    ...bases.map((base) => ({ value: base.id, label: base.name, title: base.description ?? base.name })),
  ];
  const contextLabels = assistantLabels();
  const activeFileName = activePath ? activePath.split("/").filter(Boolean).pop() ?? activePath : null;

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
            aria-label="历史对话"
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
              aria-label="本会话消息"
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
            aria-label="对话框位置"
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
          <button className="ws-main-icon" type="button" title="新对话" aria-label="新建对话" onClick={newSession}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round">
              <path d="M12 5v14M5 12h14" />
            </svg>
          </button>
          <button className="ws-main-icon" type="button" title="关闭对话" aria-label="关闭对话" onClick={onClose}>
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
                {history.map((item) => {
                  const title = stripContext(item.title || item.last_message || "") || "未命名对话";
                  const deleting = historyDeletingId === item.id;
                  return (
                    <div
                      className={`ws-chat-history-row${item.id === activeConversationId ? " is-current" : ""}`}
                      key={item.id}
                    >
                      <button
                        className={`ws-chat-history-item${item.id === activeConversationId ? " is-current" : ""}`}
                        type="button"
                        title={item.title || item.last_message || "未命名对话"}
                        onClick={() => void loadConversation(item.id)}
                      >
                        <span className="ws-chat-history-title">{title}</span>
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
                      <button
                        className="ws-chat-history-delete"
                        type="button"
                        disabled={deleting}
                        title={deleting ? "删除中…" : "删除这条历史对话"}
                        aria-label={`删除历史对话「${title}」`}
                        onClick={() => void deleteHistoryItem(item)}
                      >
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                          <path d="M4 7h16M9 7V5h6v2M7 7l1 13h8l1-13" />
                        </svg>
                      </button>
                    </div>
                  );
                })}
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

      <div className="chat-contextbar" aria-label="对话上下文">
        <span className="chat-ctx" title={workspaceRoot ? `项目根目录 ${workspaceRoot}` : "还没有打开项目"}>
          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
            <path d="M3 7h7l2 2h9v10H3z" />
          </svg>
          {workspaceName ?? "未打开项目"}
        </span>
        {gitBranch ? (
          <span className="chat-ctx" title={`当前分支 ${gitBranch}`}>
            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
              <circle cx="6" cy="6" r="2" />
              <circle cx="6" cy="18" r="2" />
              <circle cx="18" cy="12" r="2" />
              <path d="M6 8v8M8 6h4a6 6 0 0 1 6 6" />
            </svg>
            {gitBranch}
          </span>
        ) : null}
        {activeFileName ? (
          <span className="chat-ctx" title={activePath ?? undefined}>
            {activeFileName}
            {dirty ? <span className="chat-ctx-dirty" title="有未保存的修改" /> : null}
          </span>
        ) : null}
        <span className="chat-ctx-spacer" />
        <span
          className="chat-ctx chat-ctx-model"
          title={`Agent：${contextLabels.agentLabel}；模型：${contextLabels.modelLabel || "自动选择"}`}
        >
          {contextLabels.agentLabel}
          {contextLabels.modelLabel ? ` · ${contextLabels.modelLabel}` : null}
        </span>
      </div>

      {tab === "context" ? (
        <ContextPanel
          workspaceName={workspaceName}
          workspaceRoot={workspaceRoot}
          gitBranch={gitBranch}
          activePath={activePath}
          dirty={dirty}
          changedFiles={changed}
          draft={chatContext.draft}
          estimatedTokens={chatContext.estimatedTokens}
          autoSources={[
            { label: "对话历史", value: conversationRef.current ? "自动管理（服务端裁剪）" : "本轮新建" },
            { label: "项目规范", value: "服务端按租户解析" },
            { label: "知识库", value: kbId ? bases.find((base) => base.id === kbId)?.name ?? "已选择" : "未选择" },
            { label: "技能", value: skillIds.length ? `已选 ${skillIds.length} 个` : skillMode === "off" ? "本轮关闭" : "自动匹配" },
          ]}
          canAddCurrentFile={canAttach}
          canAddGitDiff={changed.length > 0}
          onAddCurrentFile={() => void toggleCurrentFileAttachment()}
          onAddFiles={() => fileInputRef.current?.click()}
          onAddGitDiff={() => void addGitDiffAttachment()}
          canAddSelection={Boolean(activePath && readEditorSelection)}
          canAddTerminal={Boolean(readTerminalSelection)}
          onAddSelection={() => void attachEditorSelection()}
          onAddTerminal={() => void attachTerminalSelection()}
          onRemoveAttachment={(id) => {
            if (id === currentFileAttachmentId) setCurrentFileAttachmentId(null);
            chatContext.removeAttachment(id);
          }}
          onRefreshAttachment={(attachment) => {
            if (attachment.origin === "editor_buffer" && attachment.relativePath === activePath && activeContent !== null) {
              void chatContext.refreshAttachment(attachment.id, activeContent);
            }
          }}
          onOpenChangedFile={onOpenChangedFile}
          onShowGit={onShowGit}
          bill={lastRunBill}
          receipts={lastRunReceipts}
          usage={lastAssistant?.usage}
          snapshots={lastSnapshots}
          preview={preview}
          previewing={previewing}
          onPreview={() => void previewContext()}
          busy={busy}
        />
      ) : (
        <>
          <div className={`ws-chat-thread${turns.length > 0 ? " has-history" : ""}`}>
            <div
              className={`ws-chat-log chat-scroll${turns.length === 0 ? " is-empty" : ""}`}
              ref={logRef}
              role="log"
              aria-label="对话消息"
              aria-busy={busy}
              data-at-bottom={atBottom}
              onScroll={handleScroll}
            >
              {turns.length === 0 ? (
                <div className="chat-intro">
                  <span className="chat-intro-mark" aria-hidden="true">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} strokeLinecap="round">
                      <path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.8 5.8l2.8 2.8M15.4 15.4l2.8 2.8M18.2 5.8l-2.8 2.8M8.6 15.4l-2.8 2.8" />
                      <circle cx="12" cy="12" r="2.4" />
                    </svg>
                  </span>
                  <strong>今天想一起做什么？</strong>
                  <p>
                    基于当前工作区、知识库和工具回答，并保留可追溯的执行记录。不选知识库时只调用本地与设备工具。
                  </p>
                  <div className="chat-intro-context">
                    {workspaceName ? <span>工作区 · {workspaceName}</span> : null}
                    {gitBranch ? <span>分支 · {gitBranch}</span> : null}
                    <span>
                      知识库 · {kbId ? bases.find((base) => base.id === kbId)?.name ?? "已选择" : "未选择"}
                    </span>
                  </div>
                </div>
              ) : null}
              {turns.map((turn, index) => {
                if (turn.role === "user") {
                  const editing = editingTurnId === turn.id;
                  const blocks = splitUserMessage(turn.text);
                  const lineCount = userMessageLineCount(turn.text);
                  const collapsible = lineCount > MESSAGE_COLLAPSE_LINES;
                  const expanded = expandedTurns.has(turn.id);
                  return (
                    <div className="msg-user" key={turn.id} data-turn-id={turn.id}>
                      <div className="msg-user-line">
                        <div className={`msg-user-text${collapsible && !expanded ? " is-clamped" : ""}`}>
                          {blocks.map((block, blockIndex) =>
                            block.kind === "code" ? (
                              <pre className="msg-user-code" key={blockIndex}>
                                <code>{block.text}</code>
                              </pre>
                            ) : (
                              <p key={blockIndex}>{block.text}</p>
                            ),
                          )}
                        </div>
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
                      {collapsible ? (
                        <button
                          className="msg-user-more"
                          type="button"
                          aria-expanded={expanded}
                          onClick={() => toggleTurnExpanded(turn.id)}
                        >
                          {expanded ? "收起" : `展开全文 · 共 ${lineCount} 行`}
                        </button>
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
                        <div className="msg-user-foot">
                          {chatClock(turn.createdAt) ? (
                            <span className="msg-time">{chatClock(turn.createdAt)}</span>
                          ) : null}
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
                              title="复制"
                              onClick={() => void copyUserTurn(turn)}
                            >
                              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                <rect x="9" y="9" width="11" height="11" rx="2" />
                                <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                              </svg>
                              复制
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
                        {turn.skills?.length ? (
                          <span className="msg-agent-label" title="本轮实际加载的技能">
                            {turn.skills.map((skill) => `${skill.name} v${skill.version}`).join(" · ")}
                          </span>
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
                        {turn.streaming && turn.runId ? (
                          <button
                            className="msg-run-chip"
                            type="button"
                            title="在任务详情中查看这次运行"
                            onClick={() => navigate("task-detail", turn.runId ?? null)}
                          >
                            运行 {turn.runId.slice(0, 8)}
                          </button>
                        ) : null}
                        {!turn.streaming && stamp ? <span className="msg-time">{stamp}</span> : null}
                      </div>

                      <ProcessTimeline
                        steps={turn.process}
                        streaming={turn.streaming}
                        waitingApproval={turn.waitingApproval}
                        usage={turn.usage}
                        agentLabel={turn.agentLabel}
                        modelLabel={turn.modelLabel}
                        permissionLabel={
                          turn.permission
                            ? PERMISSION_OPTIONS.find((option) => option.value === turn.permission)?.label
                            : undefined
                        }
                        onOpenArtifacts={openArtifacts}
                      />

                      {turn.waitingApproval ? (() => {
                        const preview = turn.approval ? inlineApprovalPreview(turn.approval) : null;
                        const status = turn.approval?.status ?? "pending";
                        const canDecide = Boolean(turn.approvalId) && status === "pending";
                        return (
                          <section className="ws-chat-approval-card" aria-label="工具调用审批">
                            <div className="ws-chat-approval-head">
                              <span className="ws-chat-approval-icon" aria-hidden="true">
                                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                                  <rect x="4" y="5" width="16" height="14" rx="2" />
                                  <path d="M8 9h2M8 13l2 2 5-5" />
                                </svg>
                              </span>
                              <strong>{preview?.title ?? "允许 Agent 执行此操作？"}</strong>
                              <span className={`ws-chat-approval-status${status === "approved" ? " is-approved" : status !== "pending" ? " is-closed" : ""}`}>
                                {status === "pending" ? "等待审批" : status === "approved" ? "已批准 · 执行中" : status === "rejected" ? "已拒绝" : status}
                              </span>
                            </div>
                            {preview ? (
                              <pre className="ws-chat-approval-code"><code>{preview.body}</code></pre>
                            ) : turn.approvalError ? (
                              <div className="ws-chat-approval-error">
                                <span>{turn.approvalError}</span>
                                <button type="button" onClick={() => turn.runId && void loadApprovalForRun(turn.runId, turn.id)}>重试读取</button>
                              </div>
                            ) : (
                              <p className="ws-chat-approval-note">正在读取待审批操作…</p>
                            )}
                            {preview ? <p className="ws-chat-approval-note">{preview.note}</p> : null}
                            {turn.approvalError && turn.approvalId ? (
                              <p className="ws-chat-approval-error-text">审批未提交：{turn.approvalError}</p>
                            ) : null}
                            <div className="ws-chat-approval-actions">
                              {canDecide ? (
                                <>
                                  <button
                                    className="ws-chat-approval-allow"
                                    type="button"
                                    disabled={approvalBusyId !== null}
                                    onClick={() => void decideInlineApproval(turn, "approved")}
                                  >
                                    {approvalBusyId === turn.approvalId ? "提交中…" : "允许一次"}
                                  </button>
                                  <button
                                    className="ws-chat-approval-reject"
                                    type="button"
                                    disabled={approvalBusyId !== null}
                                    onClick={() => void decideInlineApproval(turn, "rejected")}
                                  >
                                    拒绝
                                  </button>
                                </>
                              ) : null}
                            </div>
                          </section>
                        );
                      })() : null}

                      {turn.streaming && !turn.text ? (
                        <div className="answer thinking-line">
                          <span className="thinking-glyph" aria-hidden="true">
                            ✦
                          </span>
                          {turn.syncing ? "连接中断，正在同步运行结果" : "正在思考"}
                          <span className="typing-dots" aria-hidden="true">
                            <i />
                            <i />
                            <i />
                          </span>
                        </div>
                      ) : null}
                      {turn.text ? (
                        <MarkdownBody text={turn.text} tone={turn.error ? "danger" : undefined} />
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
                          {turn.error && turn.runId ? (
                            <button
                              className="msg-action"
                              type="button"
                              title="从运行记录同步结果，不重发问题"
                              disabled={busy}
                              onClick={() => void syncRunResult(turn)}
                            >
                              同步结果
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

          <div
            className={`ws-chat-composer${dropActive ? " is-drop-target" : ""}`}
            onDragOver={onComposerDragOver}
            onDragLeave={onComposerDragLeave}
            onDrop={onComposerDrop}
          >
            {chatContext.attachments.length > 0 || skillIds.length > 0 ? (
              <div className="ws-attach-row">
                {chatContext.attachments.map((attachment) => (
                  <span
                    className={`ws-attach-chip ws-attach-chip--file${attachment.stale ? " warn" : ""}`}
                    key={attachment.id}
                    title={`${attachment.relativePath ?? attachment.label} · ${formatBytes(attachment.bytes)}${attachment.stale ? " · 内容已变化" : ""}${attachment.truncated ? " · 已截断" : ""}`}
                  >
                    <span className="ws-attach-icon" aria-hidden="true">
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round">
                        <path d="M6 3h7l5 5v13H6z" />
                        <path d="M13 3v5h5M9 13h6M9 17h4" />
                      </svg>
                    </span>
                    <span className="ws-attach-name">{basename(attachment.relativePath ?? attachment.label)}</span>
                    <em className={`ws-attach-flag${attachment.truncated || attachment.stale ? " warn" : ""}`}>
                      {attachment.stale ? "已变化" : attachment.truncated ? "截断" : formatBytes(attachment.bytes)}
                    </em>
                    <button
                      type="button"
                      title="移除附件"
                      aria-label={`移除附件 ${attachment.label}`}
                      onClick={() => {
                        if (attachment.id === currentFileAttachmentId) setCurrentFileAttachmentId(null);
                        chatContext.removeAttachment(attachment.id);
                      }}
                    >
                      ×
                    </button>
                  </span>
                ))}
                {skillIds.map((id) => {
                  const skill = skillOptions.find((item) => item.id === id);
                  return (
                    <span className="ws-attach-chip" key={`skill-${id}`} title={skill?.description || id}>
                      <span className="ws-attach-name">技能 · {skill?.name ?? id}</span>
                      <button
                        type="button"
                        title="取消选择该技能"
                        aria-label={`取消选择技能 ${skill?.name ?? id}`}
                        onClick={() => {
                          const next = skillIds.filter((value) => value !== id);
                          setSkillIds(next);
                          if (next.length === 0) setSkillMode("auto");
                        }}
                      >
                        ×
                      </button>
                    </span>
                  );
                })}
              </div>
            ) : null}
            <div className="ws-agent-box">
              <textarea
                ref={textareaRef}
                value={draft}
                disabled={busy}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={onKeyDown}
                placeholder="询问当前工作区，或拖入文件…"
                aria-label="向 AI 提问"
                rows={2}
              />
              <div className="ws-agent-bar">
                <div className="ws-agent-tools">
                  <button
                    className={`ws-agent-btn${uploading ? " is-busy" : ""}`}
                    type="button"
                    disabled={busy || uploading}
                    title="上传文件作为上下文（也可以直接拖进来）"
                    aria-label="上传文件"
                    onClick={() => fileInputRef.current?.click()}
                  >
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
                      <path d="M12 5v14M5 12h14" />
                    </svg>
                  </button>
                  <input
                    ref={fileInputRef}
                    type="file"
                    multiple
                    hidden
                    onChange={(event) => void addFiles(Array.from(event.target.files ?? []))}
                  />
                  {canAttach ? (
                    <button
                      className={`ws-agent-btn${currentFileAttachmentId ? " on" : ""}`}
                      type="button"
                      aria-pressed={Boolean(currentFileAttachmentId)}
                      title={
                        currentFileAttachmentId
                          ? "已附带当前文件（未保存版本）"
                          : `附带当前文件 ${basename(activePath ?? "")}`
                      }
                      onClick={() => void toggleCurrentFileAttachment()}
                    >
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
                        <path d="m20 11-8.5 8.5a5 5 0 0 1-7-7L13 4a3.5 3.5 0 0 1 5 5l-8.5 8.5a2 2 0 0 1-3-3L14 7" />
                      </svg>
                    </button>
                  ) : null}
                  <button
                    className={`ws-agent-btn${skillIds.length > 0 || skillMode === "off" ? " on" : ""}`}
                    type="button"
                    disabled={!skillEnabled}
                    aria-expanded={skillMenuOpen}
                    aria-haspopup="dialog"
                    title={
                      skillEnabled
                        ? `技能：${skillIds.length ? `已选 ${skillIds.length} 个` : skillMode === "off" ? "本轮关闭" : skillMode === "explicit" ? "显式选择（未选）" : "自动匹配"}`
                        : "服务端技能总开关未开启"
                    }
                    onClick={() => setSkillMenuOpen((open) => !open)}
                  >
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" aria-hidden="true">
                      <path d="M12 3l2.1 4.7 5.1.6-3.8 3.5 1 5-4.4-2.4-4.4 2.4 1-5-3.8-3.5 5.1-.6z" />
                    </svg>
                  </button>
                  <ComposerSelect
                    icon={(
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                        <path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3Z" />
                      </svg>
                    )}
                    label="权限模式"
                    title="权限模式"
                    className="ws-agent-select--permission"
                    value={permissionMode}
                    options={PERMISSION_OPTIONS}
                    onChange={(value) => setPermissionMode(value as PermissionMode)}
                  />
                  {agents.length > 0 ? (
                    <ComposerSelect
                      icon={(
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                          <rect x="4" y="7" width="16" height="12" rx="3" />
                          <path d="M12 4v3M9 12h.01M15 12h.01" />
                        </svg>
                      )}
                      label="Agent"
                      title="Agent"
                      className={`ws-agent-select--agent${agentId ? "" : " is-auto"}`}
                      value={agentId}
                      options={agentOptions}
                      onChange={setAgentId}
                    />
                  ) : null}
                  {bases.length > 0 ? (
                    <ComposerSelect
                      icon={(
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                          <ellipse cx="12" cy="6" rx="7" ry="3" />
                          <path d="M5 6v12c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12c0 1.7 3.1 3 7 3s7-1.3 7-3" />
                        </svg>
                      )}
                      label="知识库"
                      title="知识库"
                      className="ws-agent-select--kb"
                      value={kbId}
                      options={kbOptions}
                      onChange={(value) => {
                        setKbId(value);
                        // 服务端要求 conversation 与知识库一致；手动换库后
                        // 旧会话不能再续，改为从当前问题开一条新会话。
                        if (conversationRef.current) {
                          conversationRef.current = null;
                          setActiveConversationId(null);
                        }
                      }}
                    />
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
            {skillMenuOpen ? (
              <div className="ws-skill-pop" role="dialog" aria-label="选择技能">
                <div className="ws-skill-pop-head">
                  <strong>技能</strong>
                  <button type="button" onClick={() => setSkillMenuOpen(false)}>
                    关闭
                  </button>
                </div>
                <div className="ws-skill-modes">
                  <button
                    type="button"
                    aria-pressed={skillMode === "auto" && skillIds.length === 0}
                    onClick={() => {
                      setSkillMode("auto");
                      setSkillIds([]);
                    }}
                  >
                    自动匹配
                  </button>
                  <button
                    type="button"
                    aria-pressed={skillMode === "off"}
                    onClick={() => {
                      setSkillMode("off");
                      setSkillIds([]);
                    }}
                  >
                    本轮关闭
                  </button>
                </div>
                {skillEnabled ? (
                  <div className="ws-skill-list">
                    {skillOptions.length === 0 ? <p className="ws-skill-note">当前没有可见技能。</p> : null}
                    {skillOptions.map((item) => (
                      <label
                        className={`ws-skill-item${item.status === "unavailable" ? " is-disabled" : ""}`}
                        key={item.id}
                      >
                        <input
                          type="checkbox"
                          disabled={item.status === "unavailable"}
                          checked={skillIds.includes(item.id)}
                          onChange={(event) => {
                            setSkillMode("explicit");
                            setSkillIds((current) =>
                              event.target.checked
                                ? [...current, item.id]
                                : current.filter((id) => id !== item.id),
                            );
                          }}
                        />
                        <span>
                          <strong>{item.name}</strong>
                          <em>
                            {item.description ||
                              item.reasons.map((reason) => reason.message).join("；") ||
                              "未填写说明"}
                          </em>
                        </span>
                      </label>
                    ))}
                  </div>
                ) : (
                  <p className="ws-skill-note">服务端技能总开关未开启，本轮无法加载技能。</p>
                )}
                {skillIds.length > 0 ? (
                  <button className="ws-skill-clear" type="button" onClick={() => { setSkillIds([]); setSkillMode("auto"); }}>
                    清空选择
                  </button>
                ) : null}
              </div>
            ) : null}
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
