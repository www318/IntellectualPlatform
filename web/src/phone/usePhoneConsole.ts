import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { ApiError, api, session } from "../api";
import type {
  AgentQuestion,
  AgentRunDetail,
  AgentRunSummary,
  KnowledgeBase,
  PhoneDevice,
  ToolApproval,
  User,
} from "../types";
import {
  ACTIVE_RUN_STATUSES,
  errorMessage,
  formatResult,
  isWaiting,
  matchesApproval,
  matchesRun,
  readPhoneTheme,
  type AuthMode,
  type Filter,
  type PhoneTheme,
  type Screen,
} from "./phone-utils";

/** 手机远程控制台的数据加载、轮询、表单与审批逻辑。原 PhoneConsole 函数体机械迁出。 */

export function usePhoneConsole() {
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
  return {
    booting,
    setBooting,
    user,
    setUser,
    authError,
    setAuthError,
    authBusy,
    setAuthBusy,
    authMode,
    setAuthMode,
    theme,
    setTheme,
    screen,
    setScreen,
    filter,
    setFilter,
    search,
    setSearch,
    forbidden,
    setForbidden,
    homeLoading,
    setHomeLoading,
    homeError,
    setHomeError,
    devices,
    setDevices,
    gateway,
    setGateway,
    runs,
    setRuns,
    approvals,
    setApprovals,
    knowledgeBases,
    setKnowledgeBases,
    selectedKbId,
    setSelectedKbId,
    composer,
    setComposer,
    sending,
    setSending,
    composerError,
    setComposerError,
    activeRunId,
    setActiveRunId,
    runDetail,
    setRunDetail,
    runQuestion,
    setRunQuestion,
    questionAnswer,
    setQuestionAnswer,
    answering,
    setAnswering,
    questionError,
    setQuestionError,
    runLoading,
    setRunLoading,
    runError,
    setRunError,
    stepsOpen,
    setStepsOpen,
    followUp,
    setFollowUp,
    queued,
    setQueued,
    cancelBusy,
    setCancelBusy,
    approval,
    setApproval,
    deciding,
    setDeciding,
    inlineBusyId,
    setInlineBusyId,
    approvalError,
    setApprovalError,
    deviceOpen,
    setDeviceOpen,
    settingsOpen,
    setSettingsOpen,
    toolDeviceId,
    setToolDeviceId,
    toolName,
    setToolName,
    toolPath,
    setToolPath,
    toolBusy,
    setToolBusy,
    toolError,
    setToolError,
    toolResult,
    setToolResult,
    pendingApprovals,
    waitingRuns,
    activeRuns,
    primaryDevice,
    pendingByRun,
    decisionItems,
    waitingOnly,
    recentAll,
    recentRuns,
    visibleDecisionItems,
    visibleWaitingOnly,
    visibleActiveRuns,
    visibleRecentRuns,
    directTools,
    selectedKb,
    onlineCount,
    searchTerm,
    waitingIds,
    waitingCount,
    activeCount,
    toolDevice,
    runApproval,
    noItems,
    loadHome,
    submitLogin,
    logout,
    startRun,
    createDefaultKnowledgeBase,
    submitComposer,
    openRun,
    backHome,
    cancelRun,
    submitFollowUp,
    answerQuestion,
    decideApproval,
    decideApprovalInline,
    openApproval,
    invokeDeviceTool,
  };
}

export type PhoneConsoleModel = ReturnType<typeof usePhoneConsole>;
