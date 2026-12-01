import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { ApiError, api, session } from "../api";
import type {
  AgentQuestion,
  AgentRunDetail,
  AgentRunSummary,
  ApprovalDiff,
  KnowledgeBase,
  PhoneDevice,
  ToolApproval,
  User,
} from "../types";

/**
 * 手机远程控制台：设备状态、最近任务、运行时间线、工具审批与结果回复。
 * 所有数据来自真实接口；没有知识库或设备时给出可执行的空态，不伪造任务。
 */

type AuthMode = "code" | "password";
type Screen = "home" | "run";
type Filter = "all" | "waiting" | "running";
type PhoneTheme = "light" | "dark";

function readPhoneTheme(): PhoneTheme {
  try {
    const saved = window.localStorage.getItem("ipx-phone-theme");
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    // localStorage can be unavailable in private contexts; fall back to system.
  }
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

const ACTIVE_RUN_STATUSES = new Set(["queued", "running", "waiting_approval", "waiting_input"]);

const TOOL_LABELS: Record<string, string> = {
  local_list_dir: "列出目录",
  local_read_file: "读取文件",
  local_run_command: "运行命令",
  shell: "运行命令",
  bash: "运行命令",
  write_file: "写入文件",
  workspace_write: "写入文件",
};

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

function relativeTime(value?: string | null): string {
  if (!value) return "";
  const time = new Date(value).getTime();
  if (Number.isNaN(time)) return "";
  const seconds = Math.max(0, Math.round((Date.now() - time) / 1000));
  if (seconds < 45) return "刚刚";
  if (seconds < 3600) return `${Math.round(seconds / 60)} 分钟`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} 小时`;
  return `${Math.round(seconds / 86400)} 天`;
}

function elapsedLabel(start?: string, end?: string): string {
  if (!start) return "";
  const begin = new Date(start).getTime();
  const finish = end ? new Date(end).getTime() : Date.now();
  if (Number.isNaN(begin) || Number.isNaN(finish)) return "";
  const seconds = Math.max(0, Math.round((finish - begin) / 1000));
  if (seconds < 60) return `用时 ${seconds} 秒`;
  return `用时 ${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
}

function statusMeta(status: string): { label: string; tone: string } {
  switch (status) {
    case "completed":
      return { label: "已完成", tone: "ok" };
    case "waiting_approval":
      return { label: "等你批准", tone: "warn" };
    case "waiting_input":
      return { label: "等你回复", tone: "warn" };
    case "running":
      return { label: "运行中", tone: "run" };
    case "queued":
      return { label: "排队中", tone: "run" };
    case "failed":
      return { label: "失败", tone: "danger" };
    case "cancelled":
      return { label: "已取消", tone: "muted" };
    case "dispatch_failed":
      return { label: "下发失败", tone: "danger" };
    default:
      return { label: status || "未知", tone: "muted" };
  }
}

function isWaiting(status: string): boolean {
  return status === "waiting_approval" || status === "waiting_input";
}

function stepSummary(step: AgentRunDetail["steps"][number]): string {
  const args = step.arguments || {};
  if (typeof args.command === "string") return args.command;
  if (typeof args.path === "string") return args.path;
  if (typeof args.query === "string") return args.query;
  const text = JSON.stringify(args);
  return text && text !== "{}" ? text.slice(0, 160) : "";
}

function approvalCommand(approval: ToolApproval): string {
  const args = approval.arguments || {};
  if (typeof args.command === "string") return args.command;
  try {
    return JSON.stringify(args, null, 2);
  } catch {
    return String(args);
  }
}

function approvalAction(approval: ToolApproval): string {
  switch (approval.tool_name) {
    case "local_run_command":
      return "想运行命令";
    case "local_read_file":
      return "想读取文件";
    case "local_list_dir":
      return "想查看目录";
    case "write_file":
      return "想写入文件";
    default:
      return `想使用 ${TOOL_LABELS[approval.tool_name] ?? approval.tool_name}`;
  }
}

/** 首页审批卡的一行预览：命令带提示符，路径只显示路径，其余压缩成单行。 */
function approvalPreview(approval: ToolApproval): string {
  const args = approval.arguments || {};
  if (approval.tool_name === "local_run_command" && typeof args.command === "string") {
    return `$ ${args.command}`;
  }
  if (typeof args.path === "string") return args.path;
  return approvalCommand(approval).replace(/\s+/g, " ").slice(0, 140);
}

function matchesRun(run: AgentRunSummary, term: string): boolean {
  if (!term) return true;
  return [run.question, run.agent_name, run.status, statusMeta(run.status).label]
    .filter(Boolean)
    .join(" ")
    .toLowerCase()
    .includes(term);
}

function matchesApproval(approval: ToolApproval, run: AgentRunSummary | undefined, term: string): boolean {
  if (!term) return true;
  return [
    run?.question,
    run?.agent_name,
    approval.tool_name,
    TOOL_LABELS[approval.tool_name],
    approvalAction(approval),
    approvalPreview(approval),
    approval.reason,
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase()
    .includes(term);
}

function formatResult(value: unknown): string {
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2) ?? String(value);
  } catch {
    return String(value);
  }
}

function ChevronIcon() {
  return (
    <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8">
      <path d="m9 5 7 7-7 7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function RefreshIcon() {
  return (
    <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8">
      <path d="M20 11a8 8 0 1 0-2.3 5.7" strokeLinecap="round" />
      <path d="M20 5v6h-6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function GearIcon() {
  return (
    <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.7">
      <circle cx="12" cy="12" r="3.2" />
      <path d="M19 12a7 7 0 0 0-.1-1.2l2-1.5-2-3.4-2.3.9a7 7 0 0 0-2.1-1.2L14 3h-4l-.5 2.6a7 7 0 0 0-2.1 1.2l-2.3-.9-2 3.4 2 1.5A7 7 0 0 0 5 12c0 .4 0 .8.1 1.2l-2 1.5 2 3.4 2.3-.9a7 7 0 0 0 2.1 1.2L10 21h4l.5-2.6a7 7 0 0 0 2.1-1.2l2.3.9 2-3.4-2-1.5c.1-.4.1-.8.1-1.2Z" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function BackIcon() {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2">
      <path d="m14 6-6 6 6 6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function LaptopIcon() {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.6">
      <rect x="4" y="5" width="16" height="11" rx="1.8" />
      <path d="M2.5 19h19" strokeLinecap="round" />
      <path d="M9.5 16h5" strokeLinecap="round" />
    </svg>
  );
}

function SendIcon() {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2">
      <path d="M12 19V5" strokeLinecap="round" />
      <path d="m5.5 11.5 6.5-6.5 6.5 6.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function CheckIcon() {
  return (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2.4">
      <path d="m5 12 4.5 4.5L19 7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function NoteIcon() {
  return (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2.2">
      <path d="M12 7v6" strokeLinecap="round" />
      <circle cx="12" cy="16.5" r="1" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function PhoneConsole() {
  const [booting, setBooting] = useState(true);
  const [user, setUser] = useState<User | null>(null);
  const [authError, setAuthError] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const [authMode, setAuthMode] = useState<AuthMode>(() =>
    new URLSearchParams(window.location.search).has("code") ? "code" : "password",
  );
  const [theme, setTheme] = useState<PhoneTheme>(readPhoneTheme);

  useEffect(() => {
    document.documentElement.dataset.phoneTheme = theme;
    document.body.dataset.phoneTheme = theme;
    try {
      window.localStorage.setItem("ipx-phone-theme", theme);
    } catch {
      // Persisting the theme is best-effort.
    }
    return () => {
      delete document.documentElement.dataset.phoneTheme;
      delete document.body.dataset.phoneTheme;
    };
  }, [theme]);

  const [screen, setScreen] = useState<Screen>("home");
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");
  const [forbidden, setForbidden] = useState(false);
  const [homeLoading, setHomeLoading] = useState(false);
  const [homeError, setHomeError] = useState("");

  const [devices, setDevices] = useState<PhoneDevice[]>([]);
  const [gateway, setGateway] = useState<"ok" | "unreachable" | "">("");
  const [runs, setRuns] = useState<AgentRunSummary[]>([]);
  const [approvals, setApprovals] = useState<ToolApproval[]>([]);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const [selectedKbId, setSelectedKbId] = useState("");

  const [composer, setComposer] = useState("");
  const [sending, setSending] = useState(false);
  const [composerError, setComposerError] = useState("");

  const [activeRunId, setActiveRunId] = useState("");
  const [runDetail, setRunDetail] = useState<AgentRunDetail | null>(null);
  const [runQuestion, setRunQuestion] = useState<AgentQuestion | null>(null);
  const [questionAnswer, setQuestionAnswer] = useState("");
  const [answering, setAnswering] = useState(false);
  const [questionError, setQuestionError] = useState("");
  const [runLoading, setRunLoading] = useState(false);
  const [runError, setRunError] = useState("");
  const [stepsOpen, setStepsOpen] = useState(false);
  const [followUp, setFollowUp] = useState("");
  const [queued, setQueued] = useState<{ runId: string; text: string } | null>(null);
  const queuedSendingRef = useRef(false);
  const [cancelBusy, setCancelBusy] = useState(false);
  const liveRef = useRef(true);

  const [approval, setApproval] = useState<ToolApproval | null>(null);
  const [deciding, setDeciding] = useState(false);
  const [inlineBusyId, setInlineBusyId] = useState("");
  const [approvalError, setApprovalError] = useState("");

  const [deviceOpen, setDeviceOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [toolDeviceId, setToolDeviceId] = useState("");
  const [toolName, setToolName] = useState("");
  const [toolPath, setToolPath] = useState("");
  const [toolBusy, setToolBusy] = useState(false);
  const [toolError, setToolError] = useState("");
  const [toolResult, setToolResult] = useState("");

  useEffect(() => {
    document.title = "IPX · 远程";
  }, []);

  const loadHome = useCallback(async (silent = false) => {
    if (!silent) {
      setHomeLoading(true);
      setHomeError("");
    }
    try {
      const [payload, recent, pending, bases] = await Promise.all([
        api.phoneDevices(),
        api.agentRuns(30),
        api.toolApprovals(),
        api.knowledgeBases(),
      ]);
      setDevices(payload.devices);
      setGateway(payload.gateway);
      setRuns(recent);
      setApprovals(pending);
      setKnowledgeBases(bases);
    } catch (error) {
      if (error instanceof ApiError && error.status === 403) {
        setForbidden(true);
      } else if (!silent) {
        setHomeError(errorMessage(error, "任务列表加载失败"));
      }
    } finally {
      if (!silent) setHomeLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!user || screen !== "home") return;
    const refresh = () => {
      if (document.visibilityState === "visible") void loadHome(true);
    };
    const timer = window.setInterval(refresh, 6000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [loadHome, screen, user]);

  useEffect(() => {
    let cancelled = false;
    const code = new URLSearchParams(window.location.search).get("code");
    (async () => {
      try {
        if (code && !session.token()) {
          const auth = await api.redeemPairingCode(code);
          if (!auth.access_token) throw new Error("配对码已失效，请在电脑上刷新后重试");
          session.set(auth.access_token, undefined, auth.refresh_token);
        }
        if (session.token()) {
          const current = await api.me();
          if (!cancelled) setUser(current);
        }
      } catch (error) {
        session.clear();
        if (!cancelled) setAuthError(errorMessage(error, "登录状态已失效"));
      } finally {
        if (window.location.search) window.history.replaceState(null, "", "/phone");
        if (!cancelled) setBooting(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (user) void loadHome();
  }, [user, loadHome]);

  useEffect(() => {
    if (screen !== "run" || !activeRunId) return;
    let cancelled = false;
    const load = async (spinner: boolean) => {
      if (spinner) setRunLoading(true);
      try {
        const [detail, questionPayload] = await Promise.all([
          api.run(activeRunId),
          api.runQuestion(activeRunId).catch(() => ({ question: null })),
        ]);
        if (cancelled) return;
        setRunDetail(detail);
        setRunQuestion(questionPayload.question);
        liveRef.current = ACTIVE_RUN_STATUSES.has(detail.status);
      } catch (error) {
        if (!cancelled) setRunError(errorMessage(error, "任务详情加载失败"));
      } finally {
        if (!cancelled) setRunLoading(false);
      }
    };
    liveRef.current = true;
    void load(true);
    const timer = window.setInterval(() => {
      if (liveRef.current) void load(false);
    }, 2500);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [screen, activeRunId]);

  // 排队消息等到当前运行离开活动状态后再下发，避免同一会话并行跑两个任务。
  useEffect(() => {
    if (!queued || !runDetail || queued.runId !== runDetail.id) return;
    if (ACTIVE_RUN_STATUSES.has(runDetail.status)) return;
    if (queuedSendingRef.current) return;
    queuedSendingRef.current = true;
    const text = queued.text;
    void (async () => {
      const sent = await startRun(text, runDetail.conversation_id ?? undefined);
      if (sent) {
        setQueued(null);
      } else {
        setQueued(null);
        setFollowUp(text);
        setRunError("排队消息发送失败，已放回输入框");
      }
      queuedSendingRef.current = false;
    })();
  }, [queued, runDetail]);

  const pendingApprovals = useMemo(
    () => approvals.filter((item) => item.status === "pending"),
    [approvals],
  );
  const waitingRuns = useMemo(() => runs.filter((run) => isWaiting(run.status)), [runs]);
  const activeRuns = useMemo(
    () => runs.filter((run) => ACTIVE_RUN_STATUSES.has(run.status) && !isWaiting(run.status)),
    [runs],
  );
  const primaryDevice = useMemo(
    () => devices.find((device) => device.online) ?? devices[0] ?? null,
    [devices],
  );
  const selectedKb = knowledgeBases.find((base) => base.id === selectedKbId) ?? knowledgeBases[0] ?? null;
  const onlineCount = devices.filter((device) => device.online).length;
  const searchTerm = search.trim().toLowerCase();

  const pendingByRun = useMemo(() => {
    const map = new Map<string, ToolApproval>();
    for (const item of pendingApprovals) {
      if (item.run_id) map.set(item.run_id, item);
    }
    return map;
  }, [pendingApprovals]);

  // 首页按“等你决定 / 进行中 / 最近”分组，和桌面远程页保持同一套优先级。
  const decisionItems = useMemo(
    () => pendingApprovals.map((item) => ({
      approval: item,
      run: runs.find((run) => run.id === item.run_id),
    })),
    [pendingApprovals, runs],
  );
  const waitingOnly = useMemo(
    () => waitingRuns.filter((run) => !pendingByRun.has(run.id)),
    [pendingByRun, waitingRuns],
  );
  const recentAll = useMemo(
    () => runs.filter((run) => !ACTIVE_RUN_STATUSES.has(run.status) && !isWaiting(run.status)),
    [runs],
  );
  const recentRuns = useMemo(
    () => recentAll.slice(0, searchTerm ? 30 : 5),
    [recentAll, searchTerm],
  );
  const visibleDecisionItems = useMemo(
    () => decisionItems.filter((item) => matchesApproval(item.approval, item.run, searchTerm)),
    [decisionItems, searchTerm],
  );
  const visibleWaitingOnly = useMemo(
    () => waitingOnly.filter((run) => matchesRun(run, searchTerm)),
    [searchTerm, waitingOnly],
  );
  const visibleActiveRuns = useMemo(
    () => activeRuns.filter((run) => matchesRun(run, searchTerm)),
    [activeRuns, searchTerm],
  );
  const visibleRecentRuns = useMemo(
    () => recentRuns.filter((run) => matchesRun(run, searchTerm)),
    [recentRuns, searchTerm],
  );
  const waitingIds = new Set(waitingRuns.map((run) => run.id));
  for (const item of pendingApprovals) {
    if (item.run_id) waitingIds.add(item.run_id);
  }
  const waitingCount = waitingIds.size;
  const activeCount = activeRuns.length;
  const runApproval = runDetail
    ? pendingApprovals.find((item) => item.run_id === runDetail.id)
    : undefined;
  const noItems =
    filter === "waiting"
      ? visibleDecisionItems.length === 0 && visibleWaitingOnly.length === 0
      : filter === "running"
        ? visibleActiveRuns.length === 0
        : visibleDecisionItems.length === 0 && visibleWaitingOnly.length === 0 && visibleActiveRuns.length === 0 && visibleRecentRuns.length === 0;

  useEffect(() => {
    if (filter === "waiting" && waitingCount === 0) setFilter("all");
    if (filter === "running" && activeCount === 0) setFilter("all");
  }, [activeCount, filter, waitingCount]);

  const toolDevice = devices.find((device) => device.id === toolDeviceId) ?? primaryDevice;
  const directTools = useMemo(
    () => (toolDevice?.capabilities ?? []).filter((name) => name !== "local_run_command"),
    [toolDevice],
  );

  useEffect(() => {
    if (!deviceOpen || !toolDevice) return;
    if (toolDeviceId === toolDevice.id) return;
    setToolDeviceId(toolDevice.id);
    setToolName(toolDevice.capabilities.find((name) => name !== "local_run_command") ?? "");
    setToolPath("");
    setToolResult("");
    setToolError("");
  }, [deviceOpen, toolDevice, toolDeviceId]);

  async function submitLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAuthError("");
    setAuthBusy(true);
    const form = new FormData(event.currentTarget);
    try {
      if (authMode === "password") {
        const tenantSlug = String(form.get("tenant_slug") ?? "").trim();
        const email = String(form.get("email") ?? "").trim();
        const password = String(form.get("password") ?? "");
        const auth = await api.login({ email, password, tenant_slug: tenantSlug });
        session.set(auth.access_token, tenantSlug, auth.refresh_token);
      } else {
        const code = String(form.get("code") ?? "").trim();
        const auth = await api.redeemPairingCode(code);
        if (!auth.access_token) throw new Error("配对码已失效，请在电脑上刷新后重试");
        session.set(auth.access_token, undefined, auth.refresh_token);
      }
      setUser(await api.me());
    } catch (error) {
      setAuthError(errorMessage(error, "登录失败"));
    } finally {
      setAuthBusy(false);
    }
  }

  function logout() {
    session.clear();
    setUser(null);
    setDevices([]);
    setRuns([]);
    setApprovals([]);
    setKnowledgeBases([]);
    setForbidden(false);
    setScreen("home");
    setActiveRunId("");
    setRunDetail(null);
    setSettingsOpen(false);
  }

  async function startRun(question: string, conversationId?: string): Promise<boolean> {
    const text = question.trim();
    if (!text) return false;
    if (homeLoading) {
      setComposerError("正在加载任务数据，请稍候再发送");
      return false;
    }
    if (!selectedKb) {
      setComposerError("当前租户还没有知识库，先创建一个再下发任务");
      return false;
    }
    setSending(true);
    setComposerError("");
    try {
      const result = await api.createAgentRun({
        knowledge_base_id: selectedKb.id,
        question: text,
        conversation_id: conversationId ?? null,
      });
      setComposer("");
      setFollowUp("");
      await loadHome();
      if (result.run_id) {
        setActiveRunId(result.run_id);
        setRunDetail(null);
        setStepsOpen(false);
        setScreen("run");
      }
      return true;
    } catch (error) {
      setComposerError(errorMessage(error, "任务下发失败"));
      return false;
    } finally {
      setSending(false);
    }
  }

  async function createDefaultKnowledgeBase() {
    setSending(true);
    setComposerError("");
    try {
      const base = await api.createKnowledgeBase({ name: "手机远程" });
      setKnowledgeBases((current) => [...current, base]);
    } catch (error) {
      setComposerError(errorMessage(error, "创建知识库失败"));
    } finally {
      setSending(false);
    }
  }

  function submitComposer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void startRun(composer);
  }

  function openRun(runId: string) {
    setActiveRunId(runId);
    setRunDetail(null);
    setRunQuestion(null);
    setQuestionAnswer("");
    setQuestionError("");
    setRunError("");
    setStepsOpen(false);
    setScreen("run");
  }

  function backHome() {
    setScreen("home");
    setActiveRunId("");
    setRunDetail(null);
    setRunQuestion(null);
    setQuestionAnswer("");
    setQuestionError("");
    setRunError("");
    setApproval(null);
    void loadHome();
  }

  async function cancelRun() {
    if (!activeRunId) return;
    setCancelBusy(true);
    setRunError("");
    try {
      await api.cancelAgentRun(activeRunId);
      const detail = await api.run(activeRunId);
      setRunDetail(detail);
      liveRef.current = ACTIVE_RUN_STATUSES.has(detail.status);
      await loadHome();
    } catch (error) {
      setRunError(errorMessage(error, "停止任务失败"));
    } finally {
      setCancelBusy(false);
    }
  }

  function submitFollowUp(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = followUp.trim();
    if (!text || !runDetail) return;
    if (ACTIVE_RUN_STATUSES.has(runDetail.status)) {
      setQueued({ runId: runDetail.id, text });
      setFollowUp("");
      return;
    }
    void startRun(text, runDetail.conversation_id ?? undefined);
  }

  async function answerQuestion() {
    if (!runQuestion || !activeRunId) return;
    const answer = questionAnswer.trim();
    if (!answer) {
      setQuestionError("请输入回答后再继续");
      return;
    }
    setAnswering(true);
    setQuestionError("");
    try {
      await api.answerAgentQuestion(runQuestion.id, answer);
      setQuestionAnswer("");
      setRunQuestion(null);
      const detail = await api.run(activeRunId);
      setRunDetail(detail);
      liveRef.current = ACTIVE_RUN_STATUSES.has(detail.status);
      await loadHome();
    } catch (error) {
      setQuestionError(errorMessage(error, "回答失败"));
    } finally {
      setAnswering(false);
    }
  }

  async function decideApproval(decision: "approved" | "rejected", reason = "") {
    if (!approval) return;
    setDeciding(true);
    setApprovalError("");
    try {
      await api.decideToolApproval(approval.id, { decision, reason });
      setApproval(null);
      await loadHome();
      if (activeRunId) {
        const detail = await api.run(activeRunId);
        setRunDetail(detail);
        liveRef.current = ACTIVE_RUN_STATUSES.has(detail.status);
      }
    } catch (error) {
      setApprovalError(errorMessage(error, "审批失败"));
    } finally {
      setDeciding(false);
    }
  }

  async function decideApprovalInline(item: ToolApproval, decision: "approved" | "rejected") {
    setInlineBusyId(item.id);
    setHomeError("");
    try {
      await api.decideToolApproval(item.id, { decision });
      setApprovals((current) => current.filter((entry) => entry.id !== item.id));
      await loadHome();
      if (activeRunId && item.run_id === activeRunId) {
        const detail = await api.run(activeRunId);
        setRunDetail(detail);
        liveRef.current = ACTIVE_RUN_STATUSES.has(detail.status);
      }
    } catch (error) {
      setHomeError(errorMessage(error, "审批失败"));
    } finally {
      setInlineBusyId("");
    }
  }

  function openApproval(item: ToolApproval) {
    setApproval(item);
    setApprovalError("");
  }

  async function invokeDeviceTool(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!toolDevice || !toolName) return;
    const path = toolPath.trim();
    const args: Record<string, unknown> = {};
    if (toolName === "local_read_file") {
      if (!path) {
        setToolError("读取文件需要填写路径");
        return;
      }
      args.path = path;
    } else if (path) {
      args.path = path;
    }
    setToolBusy(true);
    setToolError("");
    setToolResult("");
    try {
      const payload = await api.phoneInvoke(toolDevice.id, { tool: toolName, arguments: args });
      setToolResult(formatResult(payload.result));
    } catch (error) {
      setToolError(errorMessage(error, "本地工具调用失败"));
    } finally {
      setToolBusy(false);
    }
  }

  if (booting) {
    return (
      <main className="phone-shell">
        <div className="ph-boot">正在验证登录状态…</div>
      </main>
    );
  }

  if (!user) {
    return (
      <main className="phone-shell">
        <header className="ph-head">
          <div className="ph-brand">
            <span className="ph-logo">IPX</span>
            <h1>远程</h1>
          </div>
        </header>
        <section className="ph-login-card">
          <div className="ph-login-title">
            <h2>连接到你的电脑</h2>
            <p>用管理员账号或一次性配对码登录，在手机上看任务、批准操作、读结果。</p>
          </div>
          <div className="ph-tabs login" role="tablist">
            <button
              type="button"
              className={authMode === "password" ? "on" : ""}
              onClick={() => setAuthMode("password")}
            >
              账号登录
            </button>
            <button
              type="button"
              className={authMode === "code" ? "on" : ""}
              onClick={() => setAuthMode("code")}
            >
              配对码
            </button>
          </div>
          <form className="ph-form" onSubmit={submitLogin}>
            {authMode === "password" ? (
              <>
                <label>
                  企业标识
                  <input name="tenant_slug" autoComplete="organization" spellCheck={false} placeholder="例如 ipx-demo-1a2b3c" required />
                </label>
                <label>
                  工作邮箱
                  <input name="email" type="email" inputMode="email" autoComplete="email" spellCheck={false} placeholder="you@company.com" required />
                </label>
                <label>
                  密码
                  <input name="password" type="password" autoComplete="current-password" placeholder="至少 10 位" required minLength={10} />
                </label>
              </>
            ) : (
              <label>
                配对码
                <input name="code" autoComplete="one-time-code" spellCheck={false} placeholder="粘贴电脑端显示的配对码" required />
              </label>
            )}
            <button className="ph-btn dark wide" type="submit" disabled={authBusy}>
              {authBusy ? "请稍候…" : authMode === "password" ? "登录" : "使用配对码登录"}
            </button>
            {authError && <p className="ph-note danger" role="alert">{authError}</p>}
            <p className="ph-hint">配对码短期有效且只能使用一次，不会留在浏览器地址栏里。</p>
          </form>
        </section>
      </main>
    );
  }

  if (forbidden) {
    return (
      <main className="phone-shell">
        <header className="ph-head">
          <div className="ph-brand">
            <span className="ph-logo">IPX</span>
            <h1>远程</h1>
          </div>
          <button className="ph-icon-btn" type="button" onClick={logout}>退出</button>
        </header>
        <section className="ph-login-card">
          <h2>仅管理员可用</h2>
          <p>手机远程控制台与“本地设备”管理权限一致，需要租户管理员角色。</p>
        </section>
      </main>
    );
  }

  if (screen === "run") {
    const meta = runDetail ? statusMeta(runDetail.status) : { label: "加载中", tone: "muted" };
    const active = runDetail ? ACTIVE_RUN_STATUSES.has(runDetail.status) : true;
    const completed = runDetail?.status === "completed";
    return (
      <main className={`phone-shell ph-run-shell${active ? " with-actions" : ""}`}>
        <header className="ph-run-head">
          <button className="ph-round-btn" type="button" onClick={backHome} aria-label="返回">
            <BackIcon />
          </button>
          <div className="ph-run-heading">
            <strong>{runDetail?.question ?? "加载任务…"}</strong>
            <span>{runDetail?.agent_id ? "Agent 任务" : "远程任务"} · {runDetail?.knowledge_base_id ? "知识库" : "—"}</span>
          </div>
          <span className={`ph-status ${meta.tone}`}>{meta.label}</span>
        </header>

        {runError && <p className="ph-note danger">{runError}</p>}

        {runLoading && !runDetail ? (
          <div className="ph-skeleton" />
        ) : runDetail ? (
          completed ? (
            <section className="ph-chat">
              <div className="ph-bubble user">{runDetail.question}</div>
              <div className="ph-chat-meta">
                {elapsedLabel(runDetail.created_at, runDetail.updated_at)}
                <span>{runDetail.agent_id ? "Agent" : "远程任务"}</span>
              </div>
              <div className="ph-answer">{runDetail.answer || "任务已完成，但没有返回文本结果。"}</div>
              <button className="ph-steps-toggle" type="button" onClick={() => setStepsOpen((open) => !open)}>
                执行步骤 {runDetail.steps.length} <span>{stepsOpen ? "收起" : "展开"}</span>
              </button>
              {stepsOpen && <RunTimeline detail={runDetail} />}
            </section>
          ) : (
            <section className="ph-chat">
              <div className="ph-bubble user">{runDetail.question}</div>
              <div className="ph-chat-meta">
                {elapsedLabel(runDetail.created_at)}
                <span>{meta.label}</span>
              </div>
              {runApproval && (
                <RunApprovalCard
                  approval={runApproval}
                  busy={inlineBusyId === runApproval.id}
                  onOpen={() => openApproval(runApproval)}
                  onAllow={() => void decideApprovalInline(runApproval, "approved")}
                />
              )}
              {runDetail.status === "waiting_input" && runQuestion && (
                <RunQuestionCard
                  question={runQuestion}
                  value={questionAnswer}
                  busy={answering}
                  error={questionError}
                  onChange={setQuestionAnswer}
                  onSubmit={() => void answerQuestion()}
                />
              )}
              <RunTimeline detail={runDetail} />
              {runDetail.error && <p className="ph-note danger">{runDetail.error}</p>}
            </section>
          )
        ) : null}

        {pendingApprovals.some((item) => item.run_id !== runDetail?.id) && (
          <button className="ph-approval-banner" type="button" onClick={backHome}>
            <span className="ph-status-icon warn"><NoteIcon /></span>
            <span>
              <strong>其他任务还有 {pendingApprovals.filter((item) => item.run_id !== runDetail?.id).length} 个待审批</strong>
              <span>回到首页处理，不会影响当前任务</span>
            </span>
            <ChevronIcon />
          </button>
        )}

        <div className="ph-run-footer">
          {active && (
            <button className="ph-stop" type="button" onClick={() => void cancelRun()} disabled={cancelBusy}>
              {cancelBusy ? "正在停止…" : "停止整个任务"}
            </button>
          )}
          {queued && queued.runId === runDetail?.id ? (
            <div className="ph-queue-hint">
              <span>已排队：{queued.text}</span>
              <button type="button" onClick={() => setQueued(null)}>
                取消
              </button>
            </div>
          ) : active ? (
            <div className="ph-queue-hint">
              <span>任务还在运行，发送会排在当前任务之后</span>
            </div>
          ) : null}
          <form className="ph-composer run" onSubmit={submitFollowUp}>
            <input
              value={followUp}
              onChange={(event) => setFollowUp(event.target.value)}
              placeholder={active ? "先排队，任务结束后自动发送…" : "接着说…"}
              disabled={sending}
            />
            <button className="ph-send" type="submit" disabled={sending || !followUp.trim()} aria-label={active ? "排队发送" : "发送"}>
              <SendIcon />
            </button>
          </form>
        </div>

        {approval && (
          <ApprovalSheet
            approval={approval}
            busy={deciding}
            error={approvalError}
            onClose={() => setApproval(null)}
            onDecide={(decision, reason) => void decideApproval(decision, reason)}
          />
        )}
      </main>
    );
  }

  return (
    <main className="phone-shell">
      <header className="ph-head">
        <div className="ph-brand">
          <span className="ph-logo">IPX</span>
          <h1>远程</h1>
        </div>
        <div className="ph-head-actions">
          <button className="ph-icon-btn" type="button" onClick={() => void loadHome()} aria-label="刷新" disabled={homeLoading}>
            <RefreshIcon />
          </button>
          <button
            className="ph-icon-btn"
            type="button"
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
            aria-label={theme === "dark" ? "切换到浅色模式" : "切换到深色模式"}
            title={theme === "dark" ? "切换到浅色模式" : "切换到深色模式"}
          >
            {theme === "dark" ? <SunIcon /> : <MoonIcon />}
          </button>
          <button className="ph-icon-btn" type="button" onClick={() => setSettingsOpen(true)} aria-label="设置">
            <GearIcon />
          </button>
        </div>
      </header>

      <div className="ph-search">
        <SearchIcon />
        <input
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="搜索任务、Agent 或命令"
          aria-label="搜索任务"
        />
        {search && (
          <button type="button" onClick={() => setSearch("")} aria-label="清空搜索">
            ×
          </button>
        )}
      </div>

      <button className="ph-device-card" type="button" onClick={() => setDeviceOpen(true)}>
        <span className={`ph-device-icon${primaryDevice?.online ? " online" : ""}`}>
          <LaptopIcon />
        </span>
        <span className="ph-device-main">
          <span className="ph-device-name">{primaryDevice?.name ?? "还没有设备"}</span>
          <span className="ph-device-meta">
            <span className={`ph-dot${primaryDevice?.online ? " ok" : ""}`} />
            {gateway === "unreachable"
              ? "网关不可达"
              : primaryDevice?.online
                ? `在线${onlineCount > 1 ? ` · 共 ${onlineCount} 台` : ""}`
                : "离线"}
            {primaryDevice?.online ? ` · ${primaryDevice.capabilities.length} 项能力` : " · 在桌面端点连接"}
          </span>
        </span>
        <span className="ph-chevron"><ChevronIcon /></span>
      </button>

      <div className="ph-tabs" role="tablist">
        <button type="button" className={filter === "all" ? "on" : ""} onClick={() => setFilter("all")}>
          全部
        </button>
        {waitingCount > 0 && (
          <button type="button" className={filter === "waiting" ? "on" : ""} onClick={() => setFilter("waiting")}>
            等你决定
            <span className="ph-count">{waitingCount}</span>
          </button>
        )}
        {activeCount > 0 && (
          <button type="button" className={filter === "running" ? "on" : ""} onClick={() => setFilter("running")}>
            进行中
            <span className="ph-count run">{activeCount}</span>
          </button>
        )}
      </div>

      {homeError && <p className="ph-note danger">{homeError}</p>}

      {filter !== "running" && (visibleDecisionItems.length > 0 || visibleWaitingOnly.length > 0) && (
        <>
          <div className="ph-section-label">等你决定</div>
          <div className="ph-list">
            {visibleDecisionItems.map((item) => (
              <HomeDecisionCard
                key={item.approval.id}
                approval={item.approval}
                run={item.run}
                busy={inlineBusyId === item.approval.id}
                onOpen={() => openApproval(item.approval)}
                onAllow={() => void decideApprovalInline(item.approval, "approved")}
              />
            ))}
            {visibleWaitingOnly.map((run) => (
              <HomeRunRow key={run.id} run={run} onOpen={() => openRun(run.id)} />
            ))}
          </div>
        </>
      )}

      {filter !== "waiting" && visibleActiveRuns.length > 0 && (
        <>
          <div className="ph-section-label">进行中</div>
          <div className="ph-list">
            {visibleActiveRuns.map((run) => (
              <HomeRunRow key={run.id} run={run} onOpen={() => openRun(run.id)} />
            ))}
          </div>
        </>
      )}

      {filter === "all" && visibleRecentRuns.length > 0 && (
        <>
          <div className="ph-section-label">最近</div>
          <div className="ph-list">
            {visibleRecentRuns.map((run) => (
              <HomeRunRow key={run.id} run={run} onOpen={() => openRun(run.id)} />
            ))}
          </div>
        </>
      )}

      {noItems && !homeLoading && (
        <div className="ph-empty">
          <strong>
            {searchTerm
              ? "没有匹配的任务"
              : filter === "waiting"
                ? "没有等待你决定的项"
                : filter === "running"
                  ? "没有正在运行的任务"
                  : "还没有任务"}
          </strong>
          <span>
            {searchTerm
              ? "试试任务标题、Agent 或命令关键词。"
              : filter === "waiting"
                ? "Agent 都处理完了。"
                : filter === "running"
                  ? "新任务下发后会出现在这里。"
                  : "在下方输入一句话，让 Agent 开始工作。"}
          </span>
        </div>
      )}
      {homeLoading && noItems && <div className="ph-skeleton" />}

      {knowledgeBases.length > 0 && (
        <>
          <div className="ph-section-label">知识库</div>
          <div className="ph-kbs">
            {knowledgeBases.slice(0, 4).map((base) => (
              <button
                className={`ph-kb${selectedKb?.id === base.id ? " selected" : ""}`}
                type="button"
                key={base.id}
                onClick={() => setSelectedKbId(base.id)}
                aria-pressed={selectedKb?.id === base.id}
              >
                <span className="ph-kb-icon">{base.name.slice(0, 1)}</span>
                <span>
                  <strong>{base.name}</strong>
                  <span>{base.document_count} 个文档</span>
                </span>
              </button>
            ))}
          </div>
        </>
      )}

      <div className="ph-bottom-space" />

      <div className="ph-composer-wrap">
        {composerError && <p className="ph-note danger">{composerError}</p>}
        {!homeLoading && knowledgeBases.length === 0 && (
          <div className="ph-kb-empty">
            <span>还没有知识库，任务需要它来读取上下文。</span>
            <button type="button" onClick={() => void createDefaultKnowledgeBase()} disabled={sending}>
              创建「手机远程」
            </button>
          </div>
        )}
        <form className="ph-composer" onSubmit={submitComposer}>
          <button className="ph-plus" type="button" onClick={() => setDeviceOpen(true)} aria-label="设备与本地工具">
            +
          </button>
          <input
            value={composer}
            onChange={(event) => setComposer(event.target.value)}
            placeholder="想让 Agent 做什么…"
            disabled={sending}
          />
          <button className="ph-send" type="submit" disabled={sending || homeLoading || !composer.trim() || !selectedKb} aria-label="发送">
            <SendIcon />
          </button>
        </form>
        <div className="ph-composer-meta">
          <span className={`ph-dot${primaryDevice?.online ? " ok" : ""}`} />
          {primaryDevice ? (primaryDevice.online ? "设备在线" : "设备离线") : "未连接设备"}
          <span>·</span>
          {selectedKb?.name ?? "无知识库"}
        </div>
      </div>

      {deviceOpen && (
        <div className="ph-overlay" onClick={() => setDeviceOpen(false)}>
          <div className="ph-sheet" onClick={(event) => event.stopPropagation()}>
            <div className="ph-grab" />
            <div className="ph-sheet-head">
              <div>
                <h3>设备与本地工具</h3>
                <p>设备在线后，Agent 和手机才能调用它。</p>
              </div>
              <button className="ph-round-btn small" type="button" onClick={() => setDeviceOpen(false)}>×</button>
            </div>
            {devices.length === 0 ? (
              <div className="ph-empty tight">
                <strong>还没有注册设备</strong>
                <span>在桌面端「本地设备」页注册，并点击连接本机。</span>
              </div>
            ) : (
              <>
                <div className="ph-device-list">
                  {devices.map((device) => (
                    <button
                      className={`ph-device-row${toolDevice?.id === device.id ? " selected" : ""}`}
                      type="button"
                      key={device.id}
                      onClick={() => {
                        setToolDeviceId(device.id);
                        setToolName(device.capabilities.find((name) => name !== "local_run_command") ?? "");
                        setToolPath("");
                        setToolResult("");
                        setToolError("");
                      }}
                    >
                      <span className={`ph-dot${device.online ? " ok" : ""}`} />
                      <span>
                        <strong>{device.name}</strong>
                        <span>{device.platform} · {device.online ? "在线" : "离线"}</span>
                      </span>
                    </button>
                  ))}
                </div>
                {toolDevice && (
                  <div className="ph-tool-panel">
                    <p className="ph-tool-workspace">{toolDevice.workspace || "未填写工作区"}</p>
                    {toolDevice.capabilities.includes("local_run_command") && (
                      <p className="ph-note warn">
                        命令执行已授权：只能通过 Agent 任务逐次审批，不会从这个快捷入口直接执行。
                      </p>
                    )}
                    {directTools.length === 0 ? (
                      <p className="ph-note warn">这台设备没有授权可直接调用的只读工具。</p>
                    ) : (
                      <form className="ph-form" onSubmit={invokeDeviceTool}>
                        <label>
                          本地工具
                          <select value={toolName} onChange={(event) => setToolName(event.target.value)}>
                            {directTools.map((capability) => (
                              <option key={capability} value={capability}>
                                {TOOL_LABELS[capability] ?? capability}
                              </option>
                            ))}
                          </select>
                        </label>
                        <label>
                          路径
                          <input
                            value={toolPath}
                            onChange={(event) => setToolPath(event.target.value)}
                            placeholder={toolName === "local_read_file" ? "文件路径，例如 package.json" : "留空表示工作区根目录"}
                            spellCheck={false}
                          />
                        </label>
                        <button className="ph-btn dark" type="submit" disabled={toolBusy || !toolDevice.online}>
                          {toolBusy ? "执行中…" : "执行"}
                        </button>
                        {toolError && <p className="ph-note danger">{toolError}</p>}
                        {toolResult && <pre className="ph-result">{toolResult}</pre>}
                      </form>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      )}

      {settingsOpen && (
        <div className="ph-overlay" onClick={() => setSettingsOpen(false)}>
          <div className="ph-sheet" onClick={(event) => event.stopPropagation()}>
            <div className="ph-grab" />
            <div className="ph-sheet-head">
              <div>
                <h3>设置</h3>
                <p>{user.email}</p>
              </div>
              <button className="ph-round-btn small" type="button" onClick={() => setSettingsOpen(false)}>×</button>
            </div>
            <div className="ph-settings">
              <button type="button" onClick={() => { setSettingsOpen(false); void loadHome(); }}>刷新任务与设备</button>
              <button type="button" onClick={() => { setSettingsOpen(false); setDeviceOpen(true); }}>设备与本地工具</button>
              <button type="button" className="danger" onClick={logout}>退出登录</button>
            </div>
            <p className="ph-hint">手机只读调用受桌面端工作区限制；写操作需要在电脑前确认。</p>
          </div>
        </div>
      )}

      {approval && (
        <ApprovalSheet
          approval={approval}
          busy={deciding}
          error={approvalError}
          onClose={() => setApproval(null)}
          onDecide={(decision, reason) => void decideApproval(decision, reason)}
        />
      )}
    </main>
  );
}

function HomeDecisionCard({
  approval,
  run,
  busy,
  onOpen,
  onAllow,
}: {
  approval: ToolApproval;
  run?: AgentRunSummary;
  busy: boolean;
  onOpen: () => void;
  onAllow: () => void;
}) {
  const isCommand = approval.tool_name === "local_run_command";
  return (
    <article className="ph-decision">
      <button className="ph-decision-main" type="button" onClick={onOpen}>
        <span className="ph-status-icon warn"><NoteIcon /></span>
        <span className="ph-decision-copy">
          <span className="ph-decision-title">
            {run?.question ?? `审批：${TOOL_LABELS[approval.tool_name] ?? approval.tool_name}`}
          </span>
          <span className="ph-decision-sub">
            {run?.agent_name ? `${run.agent_name} · ` : ""}
            <em>{approvalAction(approval)}</em>
          </span>
          <code className="ph-decision-command">{approvalPreview(approval)}</code>
          {isCommand && (
            <span className="ph-decision-warning">以你的系统用户权限执行，批准前请确认命令可信。</span>
          )}
        </span>
        <span className="ph-row-time">{relativeTime(approval.created_at)}</span>
      </button>
      <div className="ph-decision-actions">
        <button className="ph-mini-btn ghost" type="button" onClick={onOpen} disabled={busy}>
          拒绝…
        </button>
        {isCommand ? (
          <button className="ph-mini-btn dark" type="button" onClick={onOpen} disabled={busy}>
            查看并批准
          </button>
        ) : (
          <button className="ph-mini-btn dark" type="button" onClick={onAllow} disabled={busy}>
            {busy ? "处理中…" : "允许"}
          </button>
        )}
      </div>
    </article>
  );
}

function HomeRunRow({ run, onOpen }: { run: AgentRunSummary; onOpen: () => void }) {
  return (
    <button className="ph-row" type="button" onClick={onOpen}>
      <RunStatusIcon status={run.status} />
      <span className="ph-row-main">
        <span className="ph-row-title">{run.question}</span>
        <span className="ph-row-sub">
          {run.agent_name || "Agent"} · {statusMeta(run.status).label}
        </span>
      </span>
      <span className="ph-row-time">{relativeTime(run.updated_at || run.created_at)}</span>
    </button>
  );
}

function RunApprovalCard({
  approval,
  busy,
  onOpen,
  onAllow,
}: {
  approval: ToolApproval;
  busy: boolean;
  onOpen: () => void;
  onAllow: () => void;
}) {
  const isCommand = approval.tool_name === "local_run_command";
  return (
    <div className="ph-run-approval">
      <div className="ph-run-approval-head">
        <span className="ph-status-icon warn"><NoteIcon /></span>
        <div>
          <strong>{approvalAction(approval)}</strong>
          <span>工具审批 · 风险 {approval.risk_level || "未知"}</span>
        </div>
      </div>
      <pre className="ph-command">{isCommand ? `$ ${approvalCommand(approval)}` : approvalPreview(approval)}</pre>
      {isCommand && (
        <p className="ph-note warn">
          命令会以你的系统用户权限在这台电脑上执行，请先确认命令内容可信。
        </p>
      )}
      <div className="ph-sheet-actions">
        <button className="ph-btn ghost" type="button" onClick={onOpen} disabled={busy}>
          拒绝…
        </button>
        <button className="ph-btn dark" type="button" onClick={onAllow} disabled={busy}>
          {busy ? "处理中…" : isCommand ? "允许执行" : "允许"}
        </button>
      </div>
    </div>
  );
}

function RunQuestionCard({
  question,
  value,
  busy,
  error,
  onChange,
  onSubmit,
}: {
  question: AgentQuestion;
  value: string;
  busy: boolean;
  error: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
}) {
  return (
    <div className="ph-question">
      <div className="ph-question-head">
        <span className="ph-question-mark">?</span>
        <div>
          <strong>Agent 想确认一件事</strong>
          <span>回答后任务会继续</span>
        </div>
      </div>
      <p>{question.question}</p>
      {question.options.length > 0 && (
        <div className="ph-question-options">
          {question.options.map((option) => (
            <button
              className={`ph-question-option${value === option ? " selected" : ""}`}
              type="button"
              key={option}
              onClick={() => onChange(option)}
              disabled={busy}
            >
              {option}
            </button>
          ))}
        </div>
      )}
      <input
        className="ph-question-input"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && value.trim() && !busy) {
            event.preventDefault();
            onSubmit();
          }
        }}
        placeholder="输入你的回答"
        maxLength={4000}
        disabled={busy}
      />
      {error && <p className="ph-note danger">{error}</p>}
      <div className="ph-sheet-actions">
        <button className="ph-btn dark" type="button" onClick={onSubmit} disabled={busy || !value.trim()}>
          {busy ? "提交中…" : "回答并继续"}
        </button>
      </div>
    </div>
  );
}

function SearchIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
      <circle cx="11" cy="11" r="7" />
      <path d="m20 20-4-4" />
    </svg>
  );
}

function SunIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" aria-hidden="true">
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.93 4.93l1.42 1.42M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.42-1.42M17.66 6.34l1.41-1.41" />
    </svg>
  );
}

function MoonIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M20.5 14.2A8.5 8.5 0 0 1 9.8 3.5 8.5 8.5 0 1 0 20.5 14.2Z" />
    </svg>
  );
}

function RunStatusIcon({ status }: { status: string }) {
  const meta = statusMeta(status);
  if (meta.tone === "ok") {
    return <span className="ph-status-icon ok"><CheckIcon /></span>;
  }
  if (meta.tone === "warn") {
    return <span className="ph-status-icon warn"><NoteIcon /></span>;
  }
  if (meta.tone === "danger") {
    return <span className="ph-status-icon danger">×</span>;
  }
  if (meta.tone === "run") {
    return <span className="ph-status-icon run"><span /></span>;
  }
  return <span className="ph-status-icon muted">·</span>;
}

function RunTimeline({ detail }: { detail: AgentRunDetail }) {
  return (
    <div className="ph-timeline">
      {detail.steps.map((step) => {
        const summary = stepSummary(step);
        const meta = statusMeta(step.status);
        return (
          <div className="ph-step" key={`${step.step_index}-${step.tool_name}`}>
            <span className={`ph-step-dot ${meta.tone}`} />
            <div className="ph-step-main">
              <div className="ph-step-head">
                <strong>{TOOL_LABELS[step.tool_name] ?? step.tool_name}</strong>
                <span>{meta.label}</span>
              </div>
              {summary && <code className="ph-step-code">{summary}</code>}
              {step.error && <p className="ph-note danger">{step.error}</p>}
            </div>
            <span className="ph-step-time">{relativeTime(step.created_at)}</span>
          </div>
        );
      })}
      {detail.steps.length === 0 && <p className="ph-hint">等待 Agent 开始执行…</p>}
    </div>
  );
}

function WorkspaceDiff({
  diff,
  loading,
  error,
}: {
  diff: ApprovalDiff | null;
  loading: boolean;
  error: string;
}) {
  if (loading) return <p className="ph-hint">正在读取工作区旧版本…</p>;
  if (error) return <p className="ph-note danger">{error}</p>;
  if (!diff) return null;
  if (diff.binary) return <p className="ph-note warn">二进制文件，无法显示文本 diff。</p>;
  return (
    <div className="ph-diff">
      <div className="ph-diff-head">
        <code>{diff.path}</code>
        <span>
          <b className="add">+{diff.added}</b> <b className="del">-{diff.removed}</b>
        </span>
      </div>
      {diff.diff ? (
        <pre className="ph-diff-body">
          {diff.diff.split("\n").map((line, index) => (
            <span key={index} className={diffLineClass(line)}>
              {line || " "}
            </span>
          ))}
        </pre>
      ) : (
        <p className="ph-hint">内容没有变化。</p>
      )}
      {diff.created && <p className="ph-hint">这是新文件，旧版本为空。</p>}
      {diff.truncated && <p className="ph-hint">diff 过长，已截断预览。</p>}
    </div>
  );
}

function diffLineClass(line: string): string {
  if (line.startsWith("+++") || line.startsWith("---")) return "meta";
  if (line.startsWith("+")) return "add";
  if (line.startsWith("-")) return "del";
  if (line.startsWith("@@")) return "hunk";
  return "context";
}

function ApprovalSheet({
  approval,
  busy,
  error,
  onClose,
  onDecide,
}: {
  approval: ToolApproval;
  busy: boolean;
  error: string;
  onClose: () => void;
  onDecide: (decision: "approved" | "rejected", reason?: string) => void;
}) {
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const isCommand = approval.tool_name === "local_run_command";
  const isWorkspaceWrite = approval.tool_name === "workspace_write";
  const [diff, setDiff] = useState<ApprovalDiff | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffError, setDiffError] = useState("");

  useEffect(() => {
    setDiff(null);
    setDiffError("");
    if (!isWorkspaceWrite) return;
    let cancelled = false;
    setDiffLoading(true);
    api
      .approvalDiff(approval.id)
      .then((payload) => {
        if (!cancelled) setDiff(payload);
      })
      .catch((error) => {
        if (!cancelled) setDiffError(errorMessage(error, "无法读取变更预览"));
      })
      .finally(() => {
        if (!cancelled) setDiffLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [approval.id, isWorkspaceWrite]);

  return (
    <div className="ph-overlay" onClick={onClose}>
      <div className="ph-sheet" onClick={(event) => event.stopPropagation()}>
        <div className="ph-grab" />
        <div className="ph-approval-title">
          <span className="ph-status-icon warn"><NoteIcon /></span>
          <div>
            <h3>{isCommand ? "想运行命令" : `想执行 ${TOOL_LABELS[approval.tool_name] ?? approval.tool_name}`}</h3>
            <p>{approval.reason || `工具审批 · 风险 ${approval.risk_level || "未知"}`}</p>
          </div>
        </div>
        {isWorkspaceWrite ? (
          <WorkspaceDiff diff={diff} loading={diffLoading} error={diffError} />
        ) : (
          <pre className="ph-command">{approvalCommand(approval)}</pre>
        )}
        {isWorkspaceWrite && (
          <details className="ph-raw">
            <summary>查看原始参数</summary>
            <pre className="ph-command">
              {approvalCommand(approval).slice(0, 4000)}
              {approvalCommand(approval).length > 4000 ? "\n…" : ""}
            </pre>
          </details>
        )}
        {isCommand && (
          <p className="ph-note warn">
            命令会以你的系统用户权限在这台电脑上执行，请先确认命令内容可信。
          </p>
        )}
        <p className="ph-hint">批准后这次工具调用才会在 Agent 侧继续执行。</p>
        {rejecting && (
          <label className="ph-reject">
            拒绝原因（可选）
            <input
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder="告诉 Agent 为什么拒绝"
              maxLength={500}
              autoFocus
            />
          </label>
        )}
        {error && <p className="ph-note danger">{error}</p>}
        {rejecting ? (
          <div className="ph-sheet-actions">
            <button className="ph-btn ghost" type="button" onClick={() => setRejecting(false)} disabled={busy}>
              返回
            </button>
            <button className="ph-btn danger" type="button" onClick={() => onDecide("rejected", reason.trim())} disabled={busy}>
              {busy ? "处理中…" : "确认拒绝"}
            </button>
          </div>
        ) : (
          <div className="ph-sheet-actions">
            <button className="ph-btn ghost" type="button" onClick={() => setRejecting(true)} disabled={busy}>
              拒绝…
            </button>
            <button className="ph-btn dark" type="button" onClick={() => onDecide("approved")} disabled={busy}>
              {busy ? "处理中…" : isCommand ? "允许执行" : "允许"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
