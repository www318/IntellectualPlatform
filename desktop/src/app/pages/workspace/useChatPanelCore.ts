import { useCallback, useEffect, useRef, useState } from "react";
import { client } from "../../api";
import { fetchCapabilities, type CapabilityItem, type SkillMode } from "../../capabilities-api";
import { useConfirm } from "../../confirm";
import { useNavigate } from "../../router";
import { type AgentSummary, type ConversationSummary, type KnowledgeBase, type ModelProfile, type PermissionMode } from "../../../types";
import { toast } from "../../../ui";
import { type ChatStreamEvent, type ChatTurn } from "./chat-stream";
import { type ContextPreview } from "@ipx/ui-contract";
import { useChatContext } from "../../hooks/useChatContext";
import { NO_KB, MODEL_KEY, MODEL_AUTO_KEY, INSPECTOR_TAB_KEY, MEMORY_EXTRACTION_KEY, CALL_LIMIT_KEY, DEFAULT_CALL_LIMIT, CALL_LIMIT_OPTIONS, type ChatTab, type ChatPanelProps, readPref, writePref, basename } from "./chat-panel-utils";


export type ChatPanelCore = ReturnType<typeof useChatPanelCore>;

/**
 * 对话面板的本地状态、持久化偏好、附件与上下文草稿。原 ChatPanel 上半段函数体迁出。
 */
export function useChatPanelCore(props: ChatPanelProps) {
  const {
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
  } = props;
  const navigate = useNavigate();
  const confirm = useConfirm();
  /** 产物详情页暂无路由参数，先定位到产物库；不要伪造深链。 */
  const openArtifacts = useCallback(() => navigate("artifacts"), [navigate]);
  const [approvalBusyId, setApprovalBusyId] = useState<string | null>(null);
  const [bases, setBases] = useState<KnowledgeBase[]>([]);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [models, setModels] = useState<ModelProfile[]>([]);
  const [modelsLoaded, setModelsLoaded] = useState(false);
  // 默认：默认审批、默认 Agent（自动路由）、不使用知识库（RAG）。
  // 这三项不再记忆上次选择，新建/重开对话都从默认值开始；打开历史会话时会恢复该会话的知识库。
  const [kbId, setKbId] = useState<string>(NO_KB);
  const [agentId, setAgentId] = useState("");
  const [permissionMode, setPermissionMode] = useState<PermissionMode>("default");
  const [modelAuto, setModelAuto] = useState(() => readPref(MODEL_AUTO_KEY, "1") !== "0");
  const [modelProfileId, setModelProfileId] = useState(() => readPref(MODEL_KEY, ""));
  // 记忆提取默认开（与后端一致）；关掉后后端不会为这一轮再发起抽取调用。
  const [memoryExtraction, setMemoryExtraction] = useState(() => readPref(MEMORY_EXTRACTION_KEY, "1") !== "0");
  const [callLimit, setCallLimit] = useState<number>(() => {
    const saved = Number(readPref(CALL_LIMIT_KEY, String(DEFAULT_CALL_LIMIT)));
    return (CALL_LIMIT_OPTIONS as readonly number[]).includes(saved) ? saved : DEFAULT_CALL_LIMIT;
  });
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

  // 模型目录会在运行前后各刷新一次：管理员可能在本轮进行时停用/删除所选模型。
  // 刷新失败保留现有列表并结束加载态，避免界面无限显示“加载中”。
  const refreshModels = useCallback(async () => {
    try {
      setModels(await client.request<ModelProfile[]>("/model-profiles"));
    } catch {
      // 保留上一次已知的目录；真正的发送校验仍在服务端。
    } finally {
      setModelsLoaded(true);
    }
  }, []);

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
        if (alive) {
          setModels(list);
          setModelsLoaded(true);
        }
      })
      .catch(() => {
        // 请求失败也结束加载态：界面应提示已选模型失效，而不是永远等下去。
        if (alive) setModelsLoaded(true);
      });
    return () => {
      alive = false;
    };
  }, []);

  // 仅模型与标签页记忆选择；权限/Agent/知识库固定按默认值启动。
  useEffect(() => writePref(MODEL_KEY, modelProfileId), [modelProfileId]);
  useEffect(() => writePref(MODEL_AUTO_KEY, modelAuto ? "1" : "0"), [modelAuto]);
  useEffect(() => writePref(INSPECTOR_TAB_KEY, tab), [tab]);
  useEffect(() => writePref(MEMORY_EXTRACTION_KEY, memoryExtraction ? "1" : "0"), [memoryExtraction]);
  useEffect(() => writePref(CALL_LIMIT_KEY, String(callLimit)), [callLimit]);

  // 不再静默改选模型：显式指定的模型失效时保留选择并在发送前阻断，由用户明确
  // 改选或切回 Auto，避免未经同意转而调用另一个收费模型。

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
  return {
    approvalBusyId,
    setApprovalBusyId,
    bases,
    setBases,
    agents,
    setAgents,
    models,
    setModels,
    modelsLoaded,
    refreshModels,
    kbId,
    setKbId,
    agentId,
    setAgentId,
    permissionMode,
    setPermissionMode,
    modelAuto,
    setModelAuto,
    modelProfileId,
    setModelProfileId,
    memoryExtraction,
    setMemoryExtraction,
    callLimit,
    setCallLimit,
    modelMenuOpen,
    setModelMenuOpen,
    sideMenuOpen,
    setSideMenuOpen,
    tab,
    setTab,
    currentFileAttachmentId,
    setCurrentFileAttachmentId,
    preview,
    setPreview,
    previewing,
    setPreviewing,
    uploading,
    setUploading,
    skillMode,
    setSkillMode,
    skillIds,
    setSkillIds,
    skillOptions,
    setSkillOptions,
    skillEnabled,
    setSkillEnabled,
    skillMenuOpen,
    setSkillMenuOpen,
    dropActive,
    setDropActive,
    draft,
    setDraft,
    turns,
    setTurns,
    busy,
    setBusy,
    pendingQuestion,
    setPendingQuestion,
    startedAt,
    setStartedAt,
    elapsedSec,
    setElapsedSec,
    atBottom,
    setAtBottom,
    activeConversationId,
    setActiveConversationId,
    historyOpen,
    setHistoryOpen,
    outlineOpen,
    setOutlineOpen,
    history,
    setHistory,
    historyLoading,
    setHistoryLoading,
    historyError,
    setHistoryError,
    historyDeletingId,
    setHistoryDeletingId,
    activeTurnId,
    setActiveTurnId,
    editingTurnId,
    setEditingTurnId,
    editDraft,
    setEditDraft,
    expandedTurns,
    setExpandedTurns,
    tip,
    setTip,
    logRef,
    fileInputRef,
    textareaRef,
    editRef,
    abortRef,
    conversationRef,
    conversationRequestRef,
    turnTokenRef,
    busyRef,
    autoScrollRef,
    pendingEventsRef,
    flushHandleRef,
    openArtifacts,
    navigate,
    confirm,
    chatContext,
    canAttach,
    toggleCurrentFileAttachment,
    attachEditorSelection,
    attachTerminalSelection,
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
  };
}
