/**
 * 浏览器工作区：标签、地址栏、内部页面与原生子 WebView 的协调层。
 *
 * 所有网页渲染与导航事件都在 Rust 侧；这里只做三件事：
 * 1. 维护 React 侧的标签/内部页视图；
 * 2. 把宿主元素矩形同步给原生 WebView；
 * 3. 在内部页与网页之间切换时显隐原生视图。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  browserApi,
  browserBounds,
  checkBrowserUrl,
  isDownloadActive,
  observeBrowserHost,
  onBrowserAudit,
  onBrowserBlocked,
  onBrowserDownloads,
  onBrowserState,
  onBrowserTask,
  onBrowserTaskBudget,
  isTaskActive,
  resolveBrowserInput,
  taskToSummary,
  type BrowserAuditEntry,
  type BrowserBookmark,
  type BrowserDownload,
  type BrowserHistoryEntry,
  type BrowserSettings,
  type BrowserSnapshot,
  type BrowserTabView,
  type BrowserTaskSummary,
  type BrowserTaskView,
  type BrowserView,
  type EgressLogEntry,
  type NavIntegrity,
} from "../../../browser";
import { BrowserPanel } from "./panels";

interface BrowserWorkspaceProps {
  hidden: boolean;
  onClose(): void;
}

function fallbackRect() {
  return { x: 0, y: 0, width: 960, height: 640 };
}

export function BrowserWorkspace({ hidden, onClose }: BrowserWorkspaceProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const [tabs, setTabs] = useState<BrowserTabView[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [closedCount, setClosedCount] = useState(0);
  const [view, setView] = useState<BrowserView>("newtab");
  const [draft, setDraft] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [blocked, setBlocked] = useState<string | null>(null);

  const [historyEntries, setHistoryEntries] = useState<BrowserHistoryEntry[]>([]);
  const [historyQuery, setHistoryQuery] = useState("");
  const [historyLoading, setHistoryLoading] = useState(false);
  const [bookmarks, setBookmarks] = useState<BrowserBookmark[]>([]);
  const [downloads, setDownloads] = useState<BrowserDownload[]>([]);
  const [settings, setSettings] = useState<BrowserSettings | null>(null);
  const [settingsDraft, setSettingsDraft] = useState<BrowserSettings | null>(null);
  const [settingsSaving, setSettingsSaving] = useState(false);
  const [settingsSaved, setSettingsSaved] = useState(false);
  const [snapshot, setSnapshot] = useState<BrowserSnapshot | null>(null);
  const [snapshotLoading, setSnapshotLoading] = useState(false);
  const [audit, setAudit] = useState<BrowserAuditEntry[]>([]);
  const [tasks, setTasks] = useState<BrowserTaskSummary[]>([]);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [taskDetail, setTaskDetail] = useState<BrowserTaskView | null>(null);
  const [taskError, setTaskError] = useState<string | null>(null);
  const [egressPort, setEgressPort] = useState<number | null>(null);
  const [egressEntries, setEgressEntries] = useState<EgressLogEntry[]>([]);
  const [egressError, setEgressError] = useState<string | null>(null);
  const [navIntegrity, setNavIntegrity] = useState<NavIntegrity | null>(null);

  const lastUrlRef = useRef("");
  const syncingRef = useRef(false);
  const activeTab = useMemo(
    () => tabs.find((tab) => tab.id === activeId) ?? null,
    [tabs, activeId],
  );

  const refreshHistory = useCallback(async (query: string) => {
    setHistoryLoading(true);
    try {
      const entries = await browserApi.history(query);
      setHistoryEntries(entries);
    } catch (reason) {
      setError(String(reason));
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  const refreshBookmarks = useCallback(async () => {
    try {
      setBookmarks(await browserApi.bookmarks());
    } catch (reason) {
      setError(String(reason));
    }
  }, []);

  const refreshDownloads = useCallback(async () => {
    try {
      setDownloads(await browserApi.downloads());
    } catch (reason) {
      setError(String(reason));
    }
  }, []);

  const refreshSettings = useCallback(async () => {
    try {
      const loaded = await browserApi.settings();
      setSettings(loaded);
      setSettingsDraft(loaded);
    } catch (reason) {
      setError(String(reason));
    }
  }, []);

  const refreshAudit = useCallback(async () => {
    try {
      setAudit(await browserApi.audit());
    } catch (reason) {
      setError(String(reason));
    }
  }, []);

  const refreshTasks = useCallback(async () => {
    try {
      const payload = await browserApi.tasks(null);
      setTasks(payload.tasks);
    } catch (reason) {
      setTaskError(String(reason));
    }
  }, []);

  const refreshTaskDetail = useCallback(async (taskId: string) => {
    try {
      const payload = await browserApi.taskDetail(taskId);
      setTaskDetail(payload.task);
    } catch (reason) {
      setTaskError(String(reason));
    }
  }, []);

  const refreshEgress = useCallback(async () => {
    try {
      const payload = await browserApi.egressLog();
      setEgressPort(payload.port);
      setEgressEntries(payload.entries);
      setEgressError(null);
    } catch (reason) {
      setEgressError(String(reason));
    }
  }, []);

  const refreshNavIntegrity = useCallback(async (tabId: string | null) => {
    try {
      const payload = await browserApi.navigationIntegrity(tabId);
      setNavIntegrity(payload.tabs[0] ?? null);
    } catch {
      setNavIntegrity(null);
    }
  }, []);

  // 订阅 Rust 侧的标签、下载、拦截与审计事件。
  useEffect(() => {
    let alive = true;
    const disposers: (() => void)[] = [];
    const track = (promise: Promise<() => void>) => {
      void promise
        .then((dispose) => {
          if (alive) disposers.push(dispose);
          else dispose();
        })
        .catch(() => undefined);
    };
    track(
      onBrowserState((payload) => {
        setTabs(payload.tabs);
        setActiveId(payload.activeId);
        setClosedCount(payload.closedCount ?? 0);
      }),
    );
    track(onBrowserDownloads((payload) => setDownloads(payload)));
    track(onBrowserBlocked((payload) => setBlocked(`${payload.reason}（${payload.url}）`)));
    track(
      onBrowserTaskBudget((snapshot) => {
        // 网关权威用量：只在 sequence 严格递增时覆盖，避免旧事件回退显示。
        setTaskDetail((current) => {
          if (!current || current.id !== snapshot.taskId) return current;
          if (snapshot.sequence <= current.budgetSequence) return current;
          return {
            ...current,
            budgetSequence: snapshot.sequence,
            usage: {
              ...current.usage,
              modelTokens: snapshot.usage.tokens,
              costMicrousd: snapshot.usage.costMicrousd,
            },
          };
        });
      }),
    );
    track(onBrowserAudit((payload) => setAudit(payload)));
    track(
      onBrowserTask(({ task }) => {
        // 事件携带完整任务：同步列表行与选中详情，无需重新拉取。
        setTasks((current) => {
          const summary = taskToSummary(task);
          const index = current.findIndex((item) => item.id === task.id);
          if (index >= 0) return current.map((item, i) => (i === index ? summary : item));
          return [summary, ...current];
        });
        setTaskDetail((current) => (current && current.id === task.id ? task : current));
      }),
    );
    return () => {
      alive = false;
      disposers.forEach((dispose) => dispose());
    };
  }, []);

  // 首次打开：恢复已有标签；没有标签时创建一个空白新标签。
  // 工作区被切走时保持已加载的标签状态，只隐藏原生视图。
  useEffect(() => {
    let alive = true;
    if (hidden) {
      void browserApi.hide().catch(() => undefined);
      return () => {
        alive = false;
      };
    }
    void browserApi.show().catch(() => undefined);
    void (async () => {
      const payload = await browserApi.state();
      if (!alive) return;
      setTabs(payload.tabs);
      setActiveId(payload.activeId);
      setClosedCount(payload.closedCount ?? 0);
      if (payload.tabs.length === 0) {
        const tab = await browserApi.ensureTab(browserBoundsOrFallback(hostRef.current));
        if (!alive) return;
        setTabs([tab]);
        setActiveId(tab.id);
        setView("newtab");
      } else {
        const target =
          payload.tabs.find((tab) => tab.id === payload.activeId) ?? payload.tabs[0];
        setActiveId(target.id);
        setView(target.url ? "page" : "newtab");
      }
    })().catch((reason) => setError(String(reason)));
    void refreshBookmarks();
    void refreshSettings();
    return () => {
      alive = false;
      void browserApi.hide().catch(() => undefined);
    };
  }, [hidden, refreshBookmarks, refreshSettings]);

  // 活动标签或地址变化时同步地址栏。
  useEffect(() => {
    const url = activeTab?.url ?? "";
    setDraft((current) => {
      if (!url) return current;
      if (current === "" || current === lastUrlRef.current) return url;
      return current;
    });
    if (url) lastUrlRef.current = url;
    setLoading(Boolean(activeTab?.loading));
  }, [activeTab?.id, activeTab?.url, activeTab?.loading]);

  useEffect(() => {
    setDraft(activeTab?.url ?? "");
    lastUrlRef.current = activeTab?.url ?? "";
  }, [activeId]);

  // Agent 或外部事件让当前标签拿到地址后，自动从新标签页切到网页视图。
  useEffect(() => {
    if (view === "newtab" && activeTab?.url) setView("page");
  }, [view, activeTab?.url]);

  // 网页视图：显示并定位当前标签的原生 WebView；内部页面则整体隐藏。
  useEffect(() => {
    if (hidden || view !== "page" || !activeTab?.url) {
      void browserApi.hide().catch(() => undefined);
      return;
    }
    const rect = browserBoundsOrFallback(hostRef.current);
    void browserApi
      .show()
      .then(() => browserApi.activateTab(activeTab.id, rect))
      .catch((reason) => setError(String(reason)));
  }, [hidden, view, activeTab?.id, activeTab?.url]);

  // 跟随宿主元素尺寸/滚动更新原生视图位置。
  useEffect(() => {
    const host = hostRef.current;
    if (!host || hidden || view !== "page" || !activeTab?.url) return;
    const tabId = activeTab.id;
    return observeBrowserHost(host, (rect) => {
      void browserApi.setBounds(tabId, rect).catch(() => undefined);
    });
  }, [hidden, view, activeTab?.id, activeTab?.url]);

  // SPA 的 pushState 不触发页面加载事件，低频轮询地址保持地址栏同步。
  useEffect(() => {
    if (hidden || view !== "page" || !activeId || !activeTab?.url) return;
    const timer = window.setInterval(() => {
      if (syncingRef.current) return;
      syncingRef.current = true;
      void browserApi
        .syncUrl(activeId)
        .catch(() => undefined)
        .finally(() => {
          syncingRef.current = false;
        });
    }, 2000);
    return () => window.clearInterval(timer);
  }, [hidden, view, activeId, activeTab?.url]);

  // 下载中的文件按秒刷新体积；原生下载事件不提供进度回调。
  useEffect(() => {
    if (hidden || view !== "downloads") return;
    if (!downloads.some((item) => isDownloadActive(item.status))) return;
    const timer = window.setInterval(() => void refreshDownloads(), 1000);
    return () => window.clearInterval(timer);
  }, [hidden, view, downloads, refreshDownloads]);

  // 内部页面需要的数据按需加载。
  useEffect(() => {
    if (hidden) return;
    if (view === "history") {
      const timer = window.setTimeout(() => void refreshHistory(historyQuery), 180);
      return () => window.clearTimeout(timer);
    }
    if (view === "bookmarks" || view === "newtab") void refreshBookmarks();
    if (view === "newtab") void refreshHistory("");
    if (view === "downloads") void refreshDownloads();
    if (view === "settings") void refreshSettings();
    if (view === "agent") {
      void refreshAudit();
      setSnapshot(null);
      void refreshNavIntegrity(activeId ?? null);
    }
    if (view === "tasks") void refreshTasks();
    if (view === "egress") void refreshEgress();
    return undefined;
  }, [hidden, view, activeId, historyQuery, refreshHistory, refreshBookmarks, refreshDownloads, refreshSettings, refreshAudit, refreshTasks, refreshEgress, refreshNavIntegrity]);

  useEffect(() => {
    if (!selectedTaskId) {
      setTaskDetail(null);
      return;
    }
    void refreshTaskDetail(selectedTaskId);
  }, [selectedTaskId, refreshTaskDetail]);

  useEffect(() => {
    if (!settingsSaved) return;
    const timer = window.setTimeout(() => setSettingsSaved(false), 1600);
    return () => window.clearTimeout(timer);
  }, [settingsSaved]);

  function tabsAfter(payloadTabs: BrowserTabView[]) {
    setTabs(payloadTabs);
  }

  async function createTab(url?: string | null) {
    setError(null);
    setBlocked(null);
    try {
      const tab = await browserApi.createTab(url ?? null, browserBoundsOrFallback(hostRef.current));
      tabsAfter([...tabs.map((item) => ({ ...item, isActive: false })), tab]);
      setActiveId(tab.id);
      setView(url ? "page" : "newtab");
      if (url) setDraft(url);
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function openInput(raw: string) {
    const url = resolveBrowserInput(raw, settings?.searchEngine);
    if (!url) {
      setError("无法识别该地址：只支持 http/https，例如 https://example.com");
      return;
    }
    await openUrl(url);
  }

  async function openUrl(url: string) {
    setError(null);
    setBlocked(null);
    setView("page");
    if (!activeId) {
      await createTab(url);
      return;
    }
    setLoading(true);
    // 本地服务可能端口未启动，先探测能给出明确错误；公网站点直接交给 WebView，
    // 避免防盗链/机器人校验导致的误判。
    const local = /^(localhost|127\.|\[::1\]|0\.0\.0\.0)/i.test(safeHostname(url));
    if (local) {
      const checked = await checkBrowserUrl(url);
      if (!checked.ok) {
        setLoading(false);
        setError(checked.error);
        return;
      }
    }
    try {
      setDraft(url);
      await browserApi.navigate(activeId, url);
    } catch (reason) {
      setLoading(false);
      setError(String(reason));
    }
  }

  async function selectTab(tabId: string) {
    const tab = tabs.find((item) => item.id === tabId);
    if (!tab) return;
    setActiveId(tabId);
    setError(null);
    setBlocked(null);
    try {
      if (tab.url) {
        setView("page");
      } else {
        setView("newtab");
      }
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function closeTab(tabId: string) {
    try {
      await browserApi.closeTab(tabId);
    } catch (reason) {
      setError(String(reason));
      return;
    }
    const remaining = tabs.filter((item) => item.id !== tabId);
    setTabs(remaining);
    if (activeId === tabId) {
      const next = remaining[remaining.length - 1] ?? null;
      setActiveId(next?.id ?? null);
      setView(next?.url ? "page" : "newtab");
    }
  }

  async function reopenTab() {
    setError(null);
    try {
      const tab = await browserApi.reopenTab();
      tabsAfter([...tabs, tab]);
      setActiveId(tab.id);
      setView(tab.url ? "page" : "newtab");
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function openHome() {
    const home = settings?.homepage?.trim();
    if (!home) {
      showView("newtab");
      return;
    }
    const url = resolveBrowserInput(home, settings?.searchEngine);
    if (url) await openUrl(url);
  }

  async function step(direction: -1 | 1) {    if (!activeId) return;
    setError(null);
    try {
      setView("page");
      if (direction === -1) await browserApi.back(activeId);
      else await browserApi.forward(activeId);
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function reload() {
    if (!activeId) return;
    setError(null);
    try {
      await browserApi.reload(activeId);
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function stop() {
    if (!activeId) return;
    try {
      await browserApi.stop(activeId);
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function togglePin(tabId: string) {
    try {
      await browserApi.togglePin(tabId);
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function moveTab(from: number, to: number) {
    if (from === to) return;
    const next = [...tabs];
    const [item] = next.splice(from, 1);
    if (!item) return;
    next.splice(to, 0, item);
    setTabs(next);
    try {
      await browserApi.reorderTab(from, to);
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function toggleBookmark() {
    const url = activeTab?.url;
    if (!url) return;
    const existing = bookmarks.find((item) => item.url === url);
    try {
      if (existing) {
        await browserApi.removeBookmark(existing.id);
      } else {
        await browserApi.addBookmark(url, activeTab?.title || url);
      }
      await refreshBookmarks();
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function saveSettings() {
    if (!settingsDraft) return;
    setSettingsSaving(true);
    try {
      const saved = await browserApi.saveSettings(settingsDraft);
      setSettings(saved);
      setSettingsDraft(saved);
      setSettingsSaved(true);
      setError(null);
    } catch (reason) {
      setError(String(reason));
    } finally {
      setSettingsSaving(false);
    }
  }

  async function captureSnapshot() {
    if (!activeId) return;
    setSnapshotLoading(true);
    setError(null);
    try {
      setSnapshot(await browserApi.snapshot(activeId));
    } catch (reason) {
      setError(String(reason));
    } finally {
      setSnapshotLoading(false);
    }
  }

  async function openDevtools() {
    if (!activeId) return;
    try {
      await browserApi.devtools(activeId);
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function deleteHistory(id: string) {
    try {
      await browserApi.deleteHistory(id);
      setHistoryEntries((current) => current.filter((entry) => entry.id !== id));
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function clearHistory() {
    try {
      await browserApi.clearHistory();
      setHistoryEntries([]);
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function removeBookmark(id: string) {
    try {
      await browserApi.removeBookmark(id);
      setBookmarks((current) => current.filter((item) => item.id !== id));
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function cancelDownload(id: string) {
    try {
      await browserApi.cancelDownload(id);
      await refreshDownloads();
    } catch (reason) {
      setError(String(reason));
    }
  }

  async function retryDownload(id: string) {
    try {
      await browserApi.retryDownload(id);
      await refreshDownloads();
    } catch (reason) {
      setError(String(reason));
    }
  }

  function selectTask(id: string) {
    setTaskError(null);
    setSelectedTaskId(id);
  }

  async function pauseTask(id: string) {
    setTaskError(null);
    try {
      const payload = await browserApi.taskPause(id);
      setTasks((current) =>
        current.map((item) => (item.id === id ? { ...item, ...payload.task } : item)),
      );
      await refreshTaskDetail(id);
    } catch (reason) {
      setTaskError(String(reason));
    }
  }

  async function resumeTask(id: string, acceptUncertain: boolean) {
    setTaskError(null);
    try {
      const payload = await browserApi.taskResume(id, acceptUncertain);
      setTasks((current) =>
        current.map((item) => (item.id === id ? { ...item, ...payload.task } : item)),
      );
      await refreshTaskDetail(id);
    } catch (reason) {
      setTaskError(String(reason));
    }
  }

  async function cancelTask(id: string) {
    setTaskError(null);
    try {
      const payload = await browserApi.taskCancel(id);
      setTasks((current) =>
        current.map((item) => (item.id === id ? { ...item, ...payload.task } : item)),
      );
      await refreshTaskDetail(id);
    } catch (reason) {
      setTaskError(String(reason));
    }
  }

  async function approveTask(id: string, decision: "approve" | "deny") {
    setTaskError(null);
    try {
      await browserApi.taskApprove(id, decision);
      await refreshTaskDetail(id);
      void refreshTasks();
    } catch (reason) {
      setTaskError(String(reason));
    }
  }

  function showView(next: BrowserView) {
    setView(next);
    setError(null);
    if (next !== "page") {
      void browserApi.hide().catch(() => undefined);
    }
  }

  const bookmarked = Boolean(activeTab?.url && bookmarks.some((item) => item.url === activeTab.url));

  return (
    <BrowserPanel
      tabs={tabs}
      activeTab={activeTab}
      closedCount={closedCount}
      view={view}
      draft={draft}
      loading={loading || Boolean(activeTab?.loading)}
      error={error}
      blocked={blocked}
      bookmarked={bookmarked}
      hostRef={hostRef}
      historyEntries={historyEntries}
      historyQuery={historyQuery}
      historyLoading={historyLoading}
      bookmarks={bookmarks}
      downloads={downloads}
      settings={settingsDraft}
      settingsSaving={settingsSaving}
      settingsSaved={settingsSaved}
      snapshot={snapshot}
      snapshotLoading={snapshotLoading}
      audit={audit}
      tasks={tasks}
      activeTaskCount={tasks.filter((task) => isTaskActive(task.status)).length}
      selectedTaskId={selectedTaskId}
      taskDetail={taskDetail}
      taskError={taskError}
      onDraftChange={setDraft}
      onOpen={() => void openInput(draft)}
      onBack={() => void step(-1)}
      onForward={() => void step(1)}
      onHome={() => void openHome()}
      onReload={() => void reload()}
      onStop={() => void stop()}
      onNewTab={() => void createTab()}
      onCloseTab={(id) => void closeTab(id)}
      onReopenTab={() => void reopenTab()}
      onSelectTab={(id) => void selectTab(id)}
      onTogglePin={(id) => void togglePin(id)}
      onMoveTab={(from, to) => void moveTab(from, to)}
      onShowView={showView}
      onClose={onClose}
      onBookmarkToggle={() => void toggleBookmark()}
      onHistoryQueryChange={setHistoryQuery}
      onOpenHistory={(url) => void openUrl(url)}
      onDeleteHistory={(id) => void deleteHistory(id)}
      onClearHistory={() => void clearHistory()}
      onRemoveBookmark={(id) => void removeBookmark(id)}
      onCancelDownload={(id) => void cancelDownload(id)}
      onRetryDownload={(id) => void retryDownload(id)}
      onSettingsChange={setSettingsDraft}
      onSaveSettings={() => void saveSettings()}
      onRefreshSnapshot={() => void captureSnapshot()}
      onRefreshAudit={() => void refreshAudit()}
      onSelectTask={selectTask}
      onRefreshTasks={() => void refreshTasks()}
      onPauseTask={(id) => void pauseTask(id)}
      onResumeTask={(id, acceptUncertain) => void resumeTask(id, acceptUncertain)}
      onCancelTask={(id) => void cancelTask(id)}
      onApproveTask={(id, decision) => void approveTask(id, decision)}
      egressPort={egressPort}
      egressEntries={egressEntries}
      egressError={egressError}
      onRefreshEgress={() => void refreshEgress()}
      navIntegrity={navIntegrity}
      onRefreshNavIntegrity={() => void refreshNavIntegrity(activeId ?? null)}
      onDevtools={() => void openDevtools()}
      onDismissError={() => setError(null)}
      onDismissBlocked={() => setBlocked(null)}
    />
  );
}

function browserBoundsOrFallback(host: HTMLElement | null) {
  return (host ? browserBounds(host) : null) ?? fallbackRect();
}

function safeHostname(url: string): string {
  try {
    return new URL(url).hostname;
  } catch {
    return "";
  }
}
