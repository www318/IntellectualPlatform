/**
 * 浏览器内部页面：新标签、历史、书签、下载、设置、Agent 快照。
 *
 * 这些页面由 React 渲染，与外部网页处于不同权限边界；网页本身拿不到应用 IPC。
 */

import type {
  BrowserAuditEntry,
  BrowserBookmark,
  BrowserDownload,
  BrowserHistoryEntry,
  BrowserSettings,
  BrowserSnapshot,
  BrowserTabView,
  BrowserTaskStepView,
  BrowserTaskSummary,
  BrowserTaskView,
  EgressLogEntry,
  NavIntegrity,
} from "../../../browser";
import {
  budgetPercent,
  canCancelDownload,
  canCancelTask,
  canPauseTask,
  canResumeTask,
  displayUrl,
  stepStatusLabel,
  taskStatusLabel,
} from "../../../browser";

function downloadStatusLabel(status: string, received: number): string {
  switch (status) {
    case "completed":
      return `已完成 · ${formatBytes(received)}`;
    case "downloading":
    case "starting":
      return `下载中 · ${formatBytes(received)}`;
    case "created":
      return "准备下载";
    case "cancelRequested":
      return `取消请求中 · ${formatBytes(received)}`;
    case "cancelled":
      return "已取消";
    default:
      return "下载失败";
  }
}

function formatTime(value: number): string {
  if (!value) return "";
  const date = new Date(value);
  return `${date.getMonth() + 1}/${date.getDate()} ${String(date.getHours()).padStart(2, "0")}:${String(
    date.getMinutes(),
  ).padStart(2, "0")}`;
}

function formatBytes(value: number): string {
  if (!value) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let size = value;
  let index = 0;
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024;
    index += 1;
  }
  return `${size.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
}

export function BrowserNewTab(props: {
  draft: string;
  onDraftChange(value: string): void;
  onSearch(): void;
  recent: BrowserHistoryEntry[];
  bookmarks: BrowserBookmark[];
  onOpen(url: string): void;
}) {
  return (
    <div className="ws-browser-page ws-browser-newtab">
      <div className="ws-browser-newtab-search">
        <input
          value={props.draft}
          spellCheck={false}
          placeholder="搜索或输入网址"
          onChange={(event) => props.onDraftChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              props.onSearch();
            }
          }}
        />
        <button type="button" onClick={props.onSearch} disabled={!props.draft.trim()}>
          打开
        </button>
      </div>
      <div className="ws-browser-quick">
        {props.bookmarks.slice(0, 8).map((item) => (
          <button key={item.id} type="button" title={item.url} onClick={() => props.onOpen(item.url)}>
            <span className="ws-browser-quick-dot" />
            <span className="ws-browser-quick-label">{item.title || displayUrl(item.url)}</span>
          </button>
        ))}
      </div>
      {props.recent.length ? (
        <div className="ws-browser-page-list">
          <div className="ws-browser-page-head">最近访问</div>
          {props.recent.slice(0, 6).map((entry) => (
            <button
              key={entry.id}
              className="ws-browser-row"
              type="button"
              title={entry.url}
              onClick={() => props.onOpen(entry.url)}
            >
              <span className="ws-browser-row-title">{entry.title || displayUrl(entry.url)}</span>
              <span className="ws-browser-row-meta">{displayUrl(entry.url)}</span>
            </button>
          ))}
        </div>
      ) : (
        <div className="ws-browser-page-empty">还没有浏览记录。输入地址开始浏览。</div>
      )}
    </div>
  );
}

export function BrowserHistoryPage(props: {
  entries: BrowserHistoryEntry[];
  query: string;
  loading: boolean;
  onQueryChange(value: string): void;
  onOpen(url: string): void;
  onDelete(id: string): void;
  onClear(): void;
}) {
  return (
    <div className="ws-browser-page">
      <div className="ws-browser-page-bar">
        <input
          className="ws-browser-page-search"
          value={props.query}
          spellCheck={false}
          placeholder="搜索历史记录"
          onChange={(event) => props.onQueryChange(event.target.value)}
        />
        <button
          className="ws-browser-page-action"
          type="button"
          disabled={!props.entries.length}
          onClick={props.onClear}
        >
          清空历史
        </button>
      </div>
      {props.loading ? (
        <div className="ws-browser-page-empty">正在读取历史记录…</div>
      ) : props.entries.length === 0 ? (
        <div className="ws-browser-page-empty">没有匹配的历史记录</div>
      ) : (
        <div className="ws-browser-page-list">
          {props.entries.map((entry) => (
            <div key={entry.id} className="ws-browser-row-wrap">
              <button
                className="ws-browser-row"
                type="button"
                title={entry.url}
                onClick={() => props.onOpen(entry.url)}
              >
                <span className="ws-browser-row-title">{entry.title || displayUrl(entry.url)}</span>
                <span className="ws-browser-row-meta">
                  {displayUrl(entry.url)} · {formatTime(entry.visitedAt)}
                </span>
              </button>
              <button
                className="ws-browser-row-remove"
                type="button"
                title="删除这条记录"
                onClick={() => props.onDelete(entry.id)}
              >
                ×
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function BrowserBookmarksPage(props: {
  items: BrowserBookmark[];
  onOpen(url: string): void;
  onRemove(id: string): void;
}) {
  return (
    <div className="ws-browser-page">
      {props.items.length === 0 ? (
        <div className="ws-browser-page-empty">还没有书签。点击地址栏右侧的星标收藏当前页面。</div>
      ) : (
        <div className="ws-browser-page-list">
          {props.items.map((item) => (
            <div key={item.id} className="ws-browser-row-wrap">
              <button
                className="ws-browser-row"
                type="button"
                title={item.url}
                onClick={() => props.onOpen(item.url)}
              >
                <span className="ws-browser-row-title">{item.title || displayUrl(item.url)}</span>
                <span className="ws-browser-row-meta">{displayUrl(item.url)} · {formatTime(item.createdAt)}</span>
              </button>
              <button
                className="ws-browser-row-remove"
                type="button"
                title="删除书签"
                onClick={() => props.onRemove(item.id)}
              >
                ×
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function BrowserDownloadsPage(props: {
  items: BrowserDownload[];
  onCancel(id: string): void;
  onRetry(id: string): void;
}) {
  return (
    <div className="ws-browser-page">
      {props.items.length === 0 ? (
        <div className="ws-browser-page-empty">还没有下载记录</div>
      ) : (
        <div className="ws-browser-page-list">
          {props.items.map((item) => (
            <div key={item.id} className="ws-browser-row-wrap">
              <div className="ws-browser-row">
                <span className="ws-browser-row-title">{item.fileName}</span>
                <span className="ws-browser-row-meta">
                  {downloadStatusLabel(item.status, item.receivedBytes)}
                  {" · "}
                  {displayUrl(item.url)}
                </span>
                <span className="ws-browser-row-path" title={item.filePath}>
                  {item.filePath}
                </span>
              </div>
              {canCancelDownload(item.status) ? (
                <button
                  className="ws-browser-row-remove"
                  type="button"
                  title="取消下载"
                  onClick={() => props.onCancel(item.id)}
                >
                  ×
                </button>
              ) : item.status === "failed" || item.status === "cancelled" ? (
                <button
                  className="ws-browser-row-remove"
                  type="button"
                  title="重新下载"
                  onClick={() => props.onRetry(item.id)}
                >
                  ↻
                </button>
              ) : null}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function BrowserSettingsPage(props: {
  settings: BrowserSettings | null;
  saving: boolean;
  saved: boolean;
  onChange(settings: BrowserSettings): void;
  onSave(): void;
}) {
  const settings = props.settings;
  if (!settings) {
    return <div className="ws-browser-page-empty">正在读取设置…</div>;
  }
  return (
    <div className="ws-browser-page ws-browser-settings">
      <label className="ws-browser-field">
        <span>主页</span>
        <input
          value={settings.homepage}
          spellCheck={false}
          placeholder="留空则显示新标签页"
          onChange={(event) => props.onChange({ ...settings, homepage: event.target.value })}
        />
      </label>
      <label className="ws-browser-field">
        <span>搜索引擎</span>
        <input
          value={settings.searchEngine}
          spellCheck={false}
          placeholder="https://www.google.com/search?q={query}"
          onChange={(event) => props.onChange({ ...settings, searchEngine: event.target.value })}
        />
      </label>
      <label className="ws-browser-field">
        <span>下载目录</span>
        <input
          value={settings.downloadDir}
          spellCheck={false}
          placeholder="留空使用系统下载目录"
          onChange={(event) => props.onChange({ ...settings, downloadDir: event.target.value })}
        />
      </label>
      <label className="ws-browser-field">
        <span>拦截域名</span>
        <input
          value={settings.blockedHosts.join(", ")}
          spellCheck={false}
          placeholder="example.com, intranet.local"
          onChange={(event) =>
            props.onChange({
              ...settings,
              blockedHosts: event.target.value
                .split(",")
                .map((item) => item.trim())
                .filter(Boolean),
            })
          }
        />
      </label>
      <label className="ws-browser-check">
        <input
          type="checkbox"
          checked={settings.restoreSession}
          onChange={(event) => props.onChange({ ...settings, restoreSession: event.target.checked })}
        />
        <span>启动时恢复上次的标签页</span>
      </label>
      <label className="ws-browser-check">
        <input
          type="checkbox"
          checked={settings.agentEnabled}
          onChange={(event) => props.onChange({ ...settings, agentEnabled: event.target.checked })}
        />
        <span>允许 Agent 读取与操作浏览器</span>
      </label>
      <label className="ws-browser-check">
        <input
          type="checkbox"
          checked={settings.allowLocalEgress}
          onChange={(event) =>
            props.onChange({ ...settings, allowLocalEgress: event.target.checked })
          }
        />
        <span>允许浏览器访问本地 / 内网地址（开发用，默认关闭）</span>
      </label>
      <p className="ws-browser-hint">
        顶层导航默认拦截回环、私有网段、链路本地与云元数据地址；开启上方开关只放宽本地 /
        内网导航，云元数据始终禁止。原生下载走受控出口代理。
      </p>
      <p className="ws-browser-hint">
        已知缺口：macOS 上网页内的图片、脚本、iframe、Fetch、WebSocket 等子资源不经过
        受控出口代理，该开关对子资源无效（实测结论见「网络出口」页与验收报告）。
      </p>
      <div className="ws-browser-page-bar">
        <button className="ws-browser-page-action primary" type="button" disabled={props.saving} onClick={props.onSave}>
          {props.saving ? "保存中…" : props.saved ? "已保存" : "保存设置"}
        </button>
      </div>
    </div>
  );
}

export function BrowserEgressPage(props: {
  port: number | null;
  entries: EgressLogEntry[];
  error: string | null;
  onRefresh(): void;
}) {
  const degraded = props.port == null;
  return (
    <div className="ws-browser-page ws-browser-egress">
      <div className="ws-browser-page-bar">
        <span className="ws-browser-page-title">网络出口</span>
        <button className="ws-browser-page-action" type="button" onClick={props.onRefresh}>
          刷新
        </button>
      </div>
      {props.error ? <div className="io-block danger">{props.error}</div> : null}
      <div
        className={`ws-browser-egress-status ${degraded ? "danger" : "ok"}`}
      >
        {degraded
          ? "出口代理未运行：WebView 已降级为直连，仅保留顶层导航的 URL 策略防护。"
          : `受控出口代理运行中（127.0.0.1:${props.port}）：网页子资源、下载与 WebSocket 连接均经策略校验并绑定到已验证 IP。`}
      </div>
      {props.entries.length === 0 ? (
        <div className="ws-browser-page-empty">暂无出口决策记录。</div>
      ) : (
        <div className="ws-browser-page-list">
          {props.entries.map((entry, index) => (
            <div key={`${entry.createdAt}-${index}`} className="ws-browser-egress-row">
              <span className={`ws-browser-task-chip ${entry.allowed ? "completed" : "failed"}`}>
                {entry.allowed ? "放行" : "拦截"}
              </span>
              <span className="ws-browser-egress-kind">{entry.kind}</span>
              <span className="ws-browser-egress-target" title={entry.target}>
                {entry.target || "—"}
              </span>
              <span className="ws-browser-egress-reason">{entry.reason}</span>
              <span className="ws-browser-audit-time">{formatTime(entry.createdAt)}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function BrowserNavIntegrity(props: {
  integrity: NavIntegrity | null;
  onRefresh(): void;
}) {
  const data = props.integrity;
  return (
    <div className="ws-browser-nav-integrity">
      <div className="ws-browser-page-bar">
        <span className="ws-browser-page-title">导航事件完整性</span>
        <button className="ws-browser-page-action" type="button" onClick={props.onRefresh}>
          刷新
        </button>
      </div>
      {!data ? (
        <div className="ws-browser-page-empty">没有可展示的导航状态。</div>
      ) : (
        <>
          <div className="ws-browser-task-meta">
            <span>代际 {data.generation}</span>
            <span>事件序号 {data.eventSequence}</span>
            <span className={`ws-browser-task-chip ${data.urlConfirmed ? "completed" : "waitingApproval"}`}>
              {data.urlConfirmed ? "地址已确认" : "地址待确认"}
            </span>
          </div>
          <div className="ws-browser-task-meta">
            <span>已应用 {data.stats.applied}</span>
            <span>迟到丢弃 {data.stats.staleDropped}</span>
            <span>无法归属 {data.stats.unknown}</span>
            <span>拒绝覆盖 {data.stats.unknownDropped}</span>
            <span className={data.stats.consistencyWarnings ? "ws-browser-step-error" : undefined}>
              一致性告警 {data.stats.consistencyWarnings}
            </span>
          </div>
          {data.timeline.length === 0 ? (
            <div className="ws-browser-page-empty">暂无导航事件。</div>
          ) : (
            <div className="ws-browser-page-list">
              {[...data.timeline].reverse().slice(0, 12).map((entry, index) => (
                <div key={`${entry.sequence}-${entry.kind}-${index}`} className="ws-browser-egress-row">
                  <span className={`ws-browser-task-chip ${entry.attribution === "current" ? "completed" : entry.attribution === "stale" ? "failed" : "waitingApproval"}`}>
                    {entry.attribution === "current"
                      ? "当前"
                      : entry.attribution === "stale"
                        ? "迟到"
                        : "未知"}
                  </span>
                  <span className="ws-browser-egress-kind">{entry.kind}</span>
                  <span className="ws-browser-egress-target" title={entry.url}>
                    {entry.url || "—"}
                  </span>
                  <span className="ws-browser-egress-reason">
                    {entry.applied ? "已应用" : "已丢弃"}
                  </span>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}

/** 步骤一行摘要：按动作展示最关键的目标信息。 */
export function stepSummary(step: BrowserTaskStepView): string {
  const input = step.input ?? {};
  switch (step.action) {
    case "navigate":
      return String(input.url ?? "");
    case "click":
      return `@${String(input.ref ?? "")}`;
    case "fill":
      return `@${String(input.ref ?? "")} ← ${String(input.text ?? "")}`;
    case "wait":
      return `${String(input.ms ?? 0)} ms`;
    case "verify":
      return `包含「${String(input.contains ?? "")}」`;
    case "read_page":
      return "读取页面";
    default:
      return JSON.stringify(input);
  }
}

export function BrowserTasksPage(props: {
  tasks: BrowserTaskSummary[];
  activeCount: number;
  selectedId: string | null;
  detail: BrowserTaskView | null;
  error: string | null;
  onSelect(id: string): void;
  onRefresh(): void;
  onPause(id: string): void;
  onResume(id: string, acceptUncertain: boolean): void;
  onCancel(id: string): void;
  onApprove(id: string, decision: "approve" | "deny"): void;
}) {
  const detail = props.detail;
  const acceptUncertain = detail?.uncertainStepId != null;
  const approval = detail?.pendingApproval ?? null;
  const approvalSecondsLeft = approval
    ? Math.max(0, Math.ceil((approval.expiresAt - Date.now()) / 1000))
    : 0;
  return (
    <div className="ws-browser-page ws-browser-tasks">
      <div className="ws-browser-task-list">
        <div className="ws-browser-page-bar">
          <span className="ws-browser-page-title">任务（{props.tasks.length}）</span>
          <button className="ws-browser-page-action" type="button" onClick={props.onRefresh}>
            刷新
          </button>
        </div>
        {props.tasks.length === 0 ? (
          <div className="ws-browser-page-empty">还没有浏览器任务。让 Agent 创建一个多步任务，或稍后在此查看进度。</div>
        ) : (
          props.tasks.map((task) => (
            <button
              key={task.id}
              type="button"
              className={`ws-browser-task-item${task.id === props.selectedId ? " active" : ""}`}
              onClick={() => props.onSelect(task.id)}
            >
              <span className="ws-browser-task-goal" title={task.goal}>
                {task.goal || "（无目标）"}
              </span>
              <span className="ws-browser-task-meta">
                <span className={`ws-browser-task-chip ${task.status}`}>{taskStatusLabel(task.status)}</span>
                <span>
                  {task.completedSteps}/{task.totalSteps}
                  {task.failedSteps ? ` · 失败 ${task.failedSteps}` : ""}
                </span>
              </span>
            </button>
          ))
        )}
      </div>
      <div className="ws-browser-task-detail">
        {props.error ? <div className="io-block danger">{props.error}</div> : null}
        {!detail ? (
          <div className="ws-browser-page-empty">
            {props.activeCount ? `有 ${props.activeCount} 个任务进行中，选择左侧任务查看详情。` : "选择任务查看详情。"}
          </div>
        ) : (
          <>
            <div className="ws-browser-task-head">
              <span className="ws-browser-task-goal-title">{detail.goal || "（无目标）"}</span>
              <span className={`ws-browser-task-chip ${detail.status}`}>{taskStatusLabel(detail.status)}</span>
              <span className="ws-browser-task-meta">Run {detail.rootRunId}</span>
            </div>
            {detail.error ? <div className="io-block danger">{detail.error}</div> : null}
            <div className="ws-browser-task-controls">
              {canPauseTask(detail.status) ? (
                <button
                  className="ws-browser-page-action"
                  type="button"
                  title="暂停任务"
                  onClick={() => props.onPause(detail.id)}
                >
                  暂停
                </button>
              ) : null}
              {canResumeTask(detail.status) ? (
                <button
                  className="ws-browser-page-action primary"
                  type="button"
                  title={
                    acceptUncertain
                      ? "恢复任务；带副作用的不确定步骤只确认、不重放"
                      : "恢复任务"
                  }
                  onClick={() => props.onResume(detail.id, acceptUncertain)}
                >
                  {acceptUncertain ? "确认并恢复" : "恢复"}
                </button>
              ) : null}
              {canCancelTask(detail.status) ? (
                <button
                  className="ws-browser-page-action"
                  type="button"
                  title="取消任务"
                  onClick={() => props.onCancel(detail.id)}
                >
                  取消
                </button>
              ) : null}
              <span className="ws-browser-task-meta">
                步骤 {detail.currentStep}/{detail.steps.length} · 标签 {detail.tabIds.length}/{detail.budget.maxTabs}
              </span>
            </div>
            {approval ? (
              <div className="ws-browser-approval">
                <span className="ws-browser-approval-title">
                  等待人工审批 · {approval.stepId} · 剩余 {approvalSecondsLeft}s
                </span>
                <span className="ws-browser-approval-reason">{approval.reason}</span>
                <div className="ws-browser-task-controls">
                  <button
                    className="ws-browser-page-action primary"
                    type="button"
                    title="批准该步骤执行"
                    onClick={() => props.onApprove(detail.id, "approve")}
                  >
                    批准
                  </button>
                  <button
                    className="ws-browser-page-action"
                    type="button"
                    title="拒绝该步骤，任务将失败"
                    onClick={() => props.onApprove(detail.id, "deny")}
                  >
                    拒绝
                  </button>
                </div>
              </div>
            ) : null}
            <div className="ws-browser-task-section-title">步骤时间线</div>
            <div className="ws-browser-page-list">
              {detail.steps.map((step) => (
                <div key={step.id} className="ws-browser-step" title={step.lastError ?? undefined}>
                  <span className="ws-browser-step-seq">{step.sequence}</span>
                  <span className={`ws-browser-task-chip ${step.status}`}>{stepStatusLabel(step.status)}</span>
                  <span className="ws-browser-step-action">{step.action}</span>
                  <span className="ws-browser-step-summary">{stepSummary(step)}</span>
                  {step.attempts > 1 ? <span className="ws-browser-step-seq">×{step.attempts}</span> : null}
                  {step.lastError ? <span className="ws-browser-step-error">{step.lastError}</span> : null}
                </div>
              ))}
            </div>
            <div className="ws-browser-task-section-title">预算用量</div>
            <div className="ws-browser-budget-grid">
              <BudgetBar label="动作执行" used={detail.usage.actionExecutions} limit={detail.budget.maxSteps} />
              <BudgetBar label="页面读取" used={detail.usage.pageReadBytes} limit={detail.budget.maxPageReadBytes} bytes />
              <BudgetBar label="下载量" used={detail.usage.downloadBytes} limit={detail.budget.maxDownloadBytes} bytes />
              <BudgetBar label="模型 Token" used={detail.usage.modelTokens} limit={detail.budget.maxModelTokens} />
              <BudgetBar
                label="成本（微美元）"
                used={detail.usage.costMicrousd}
                limit={detail.budget.maxCostMicrousd}
              />
              <BudgetBar
                label="运行时间"
                used={Math.round((detail.startedAt ? (detail.finishedAt ?? Date.now()) - detail.startedAt : 0) / 1000)}
                limit={detail.budget.maxRuntimeSeconds}
                seconds
              />
            </div>
            {detail.lastUrl ? (
              <div className="ws-browser-task-meta">
                最近页面：{displayUrl(detail.lastUrl)} · 快照 {detail.lastSnapshotId ?? "无"}
              </div>
            ) : null}
            {detail.result != null ? (
              <>
                <div className="ws-browser-task-section-title">最终结果</div>
                <pre className="ws-browser-task-result">
                  {JSON.stringify(detail.result, null, 2).slice(0, 8000)}
                </pre>
              </>
            ) : null}
          </>
        )}
      </div>
    </div>
  );
}

function BudgetBar(props: { label: string; used: number; limit: number; bytes?: boolean; seconds?: boolean }) {
  const percent = budgetPercent(props.used, props.limit);
  const format = (value: number) => (props.bytes ? formatBytes(value) : props.seconds ? `${value}s` : String(value));
  return (
    <div className="ws-browser-budget-item">
      <span>
        {props.label}：{format(props.used)} / {format(props.limit)}
      </span>
      <span className="ws-browser-budget-bar">
        <span className={percent >= 100 ? "over" : ""} style={{ width: `${Math.min(100, percent)}%` }} />
      </span>
    </div>
  );
}

export function BrowserAgentPage(props: {
  tab: BrowserTabView | null;
  snapshot: BrowserSnapshot | null;
  snapshotLoading: boolean;
  audit: BrowserAuditEntry[];
  error: string | null;
  onRefreshSnapshot(): void;
  onRefreshAudit(): void;
  onDevtools(): void;
}) {
  return (
    <div className="ws-browser-page ws-browser-agent">
      <div className="ws-browser-page-bar">
        <span className="ws-browser-page-title">Agent 页面快照</span>
        <button
          className="ws-browser-page-action"
          type="button"
          disabled={!props.tab?.url || props.snapshotLoading}
          onClick={props.onRefreshSnapshot}
        >
          {props.snapshotLoading ? "读取中…" : "读取当前页面"}
        </button>
        <button
          className="ws-browser-page-action"
          type="button"
          disabled={!props.tab?.url}
          onClick={props.onDevtools}
        >
          开发者工具
        </button>
      </div>
      {props.error ? <div className="io-block danger">{props.error}</div> : null}
      {props.snapshot ? (
        <div className="ws-browser-snapshot">
          <div className="ws-browser-snapshot-meta">
            {props.snapshot.title || displayUrl(props.snapshot.url)} · 元素 {props.snapshot.elements.length} · 隐藏敏感字段{" "}
            {props.snapshot.omitted}
          </div>
          <div className="ws-browser-page-list">
            {props.snapshot.elements.map((element) => (
              <div key={element.refId} className="ws-browser-snapshot-row">
                <code>@{element.refId}</code>
                <span className="ws-browser-snapshot-role">{element.role}</span>
                <span className="ws-browser-snapshot-name">{element.name || element.placeholder || "（无名称）"}</span>
                <span className="ws-browser-snapshot-state">
                  {element.editable ? "可填写" : element.enabled ? "可操作" : "不可用"}
                </span>
              </div>
            ))}
          </div>
          <pre className="ws-browser-snapshot-text">{props.snapshot.text.slice(0, 4000)}</pre>
        </div>
      ) : (
        <div className="ws-browser-page-empty">Agent 尚未读取当前页面。读取后只会看到语义元素，不包含密码、令牌等敏感字段。</div>
      )}
      <div className="ws-browser-page-bar">
        <span className="ws-browser-page-title">最近操作</span>
        <button className="ws-browser-page-action" type="button" onClick={props.onRefreshAudit}>
          刷新
        </button>
      </div>
      {props.audit.length === 0 ? (
        <div className="ws-browser-page-empty">还没有 Agent 操作记录</div>
      ) : (
        <div className="ws-browser-page-list">
          {props.audit.map((entry) => (
            <div key={entry.id} className="ws-browser-audit-row">
              <span className="ws-browser-audit-action">{entry.action}</span>
              <span className="ws-browser-audit-target">{entry.target}</span>
              <span className="ws-browser-audit-result">{entry.result}</span>
              <span className="ws-browser-audit-time">{formatTime(entry.createdAt)}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
