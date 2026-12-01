import { API_ORIGIN, session } from "./api";
import { renderMarkdown } from "./markdown";
import { renderModelPicker } from "./model-picker";
import { renderProcess } from "./process";
import type {
  AgentDirectoryEntry,
  AgentRunDetail,
  AgentRunSummary,
  AgentTool,
  ChatMessageView,
  KnowledgeBase,
  KnowledgeDocument,
  ModelProfile,
  PermissionMode,
  User,
} from "./types";
import { documentStatusChip, esc, fmtBytes, fmtTime, riskChip, statusChip } from "./ui";
import type { GitStatus, WorkspaceInfo } from "./workspace";

const PERMISSION_OPTIONS: { value: PermissionMode; label: string }[] = [
  { value: "default", label: "默认审批" },
  { value: "auto", label: "自动执行（仅关键操作审批）" },
  { value: "read_only", label: "只读（仅低风险工具）" },
];

interface InspectorInput {
  side: "left" | "center" | "right";
  sideMenuOpen: boolean;
  view: string;
  user: User | null;
  runs: AgentRunSummary[];
  agents: AgentDirectoryEntry[];
  kbs: KnowledgeBase[];
  detail: AgentRunDetail | null;
  knowledge: {
    kbName: string;
    documentCount: number;
    doc: KnowledgeDocument | null;
  };
  agentView: {
    agent: AgentDirectoryEntry | null;
    tools: AgentTool[];
    toolsLoading: boolean;
  };
  workspace: {
    info: WorkspaceInfo | null;
    activePath: string | null;
    dirty: boolean;
    git: GitStatus | null;
    inspectorTab: "chat" | "context";
    chat: {
      messages: ChatMessageView[];
      sending: boolean;
      draft: string;
      kbId: string;
      agentId: string;
      permissionMode: PermissionMode;
      attachFile: boolean;
      models: ModelProfile[];
      modelProfileId: string;
      modelAuto: boolean;
      modelMenuOpen: boolean;
    };
  };
}

const ADMIN_VIEW_NOTE: Record<string, { title: string; note: string }> = {
  harnesses: {
    title: "Harness Center",
    note: "Harness 描述执行框架与能力，Model Profile 描述模型端点；两者解耦，Agent 版本固定具体组合。",
  },
  mcp: {
    title: "MCP 市场",
    note: "登记远程 MCP 端点、探测健康、同步工具目录，并控制哪些工具可以授权给 Agent。",
  },
  skills: {
    title: "Skills",
    note: "维护技能内容、启停与版本；保存时内容变化才会升版，回滚也会生成新版本。",
  },
  workflows: {
    title: "工作流",
    note: "发布 DAG 版本、发起运行并查看节点状态；运行中的实例按启动时版本执行。",
  },
  devices: {
    title: "本地设备",
    note: "注册本机运行时并覆盖式授权工具能力；令牌只在注册和重新配对时返回一次。",
  },
  approvals: {
    title: "审批中心",
    note: "高风险工具调用先审批后执行；设备上的电脑操作允许发起人本人确认，其余不能自审。",
  },
  monitor: {
    title: "运行监控",
    note: "按时间窗聚合模型用量，并把数据源异常、工具失败与待审批合并成处理清单。",
  },
};

const CHAT_ICONS = {
  spark: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M12 3v18M4.2 7.5l15.6 9M19.8 7.5l-15.6 9"/></svg>`,
  copy: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/></svg>`,
  retry: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 11a8 8 0 1 0-2.3 6.3"/><path d="M20 5v6h-6"/></svg>`,
  run: `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M10 8.5 16 12l-6 3.5z"/></svg>`,
  file: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/></svg>`,
  close: `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg>`,
  down: `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14M6 13l6 6 6-6"/></svg>`,
} as const;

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

function chatParagraphs(text: string): string {
  return esc(text)
    .split(/\n+/)
    .filter(Boolean)
    .map((line) => `<p>${line}</p>`)
    .join("");
}

function workspaceMessage(message: ChatMessageView, index: number, canRegenerate: boolean): string {
  if (message.role === "user") {
    const clock = chatClock(message.createdAt);
    const attachments = message.attachments?.length
      ? `<div class="msg-attachments">${message.attachments
          .map(
            (item) =>
              `<span class="msg-attachment" title="${esc(item.path)}">${CHAT_ICONS.file}<span>${esc(item.path.split("/").pop() || item.path)}</span>${item.truncated ? `<em>已截断</em>` : ""}</span>`,
          )
          .join("")}</div>`
      : "";
    return `<div class="msg-user">
      <div class="msg-user-line">
        <span class="msg-prompt" aria-hidden="true">❯</span>
        <div class="msg-user-text">${chatParagraphs(message.content)}</div>
        ${clock ? `<span class="msg-time">${esc(clock)}</span>` : ""}
      </div>
      ${attachments}
    </div>`;
  }

  const cites = message.citations?.length
    ? `<div class="citation-list">
        <span class="citation-label">引用 ${message.citations.length}</span>
        ${message.citations
          .map((item, citeIndex) => {
            const body = `<span class="cite-index">${citeIndex + 1}</span>${esc(item.filename)}`;
            return item.document_id
              ? `<button class="chip cite" type="button" data-cite-doc="${esc(item.document_id)}" title="查看来源：${esc(item.filename)}">${body}</button>`
              : `<span class="chip cite" title="${esc(item.text.slice(0, 180))}">${body}</span>`;
          })
          .join("")}
      </div>`
    : "";
  const options = message.questionOptions?.length
    ? `<div class="ws-question-options">${message.questionOptions
        .map(
          (option, optionIndex) =>
            `<button class="ws-question-option" type="button" data-ws-question-option="${esc(option)}"><span class="ws-question-key">${String.fromCharCode(65 + optionIndex)}</span><span>${esc(option)}</span></button>`,
        )
        .join("")}</div>`
    : "";
  const hint =
    message.pendingAnswer && message.questionOptions?.length === 0
      ? `<div class="ws-question-hint">在输入框回复后发送，运行会继续。</div>`
      : "";
  const stateMeta = message.error
    ? { label: "失败", tone: "danger" }
    : message.pendingAnswer
      ? { label: "待确认", tone: "warn" }
      : message.cancelled
        ? { label: "已停止", tone: "muted" }
        : message.answered
          ? { label: "已确认", tone: "done" }
          : message.streaming
            ? { label: "生成中", tone: "busy" }
            : { label: "已完成", tone: "done" };
  const process = renderProcess(message.process, {
    streaming: message.streaming,
    usage: message.usage,
    agentLabel: message.agentLabel,
    modelLabel: message.modelLabel,
  });
  const elapsed = message.streaming ? `<span class="msg-elapsed" id="chat-elapsed">0s</span>` : "";
  const clock = chatClock(message.createdAt);
  const duration = chatDuration(message.durationMs);
  const stamp = [clock, duration].filter(Boolean).join(" · ");
  const answer =
    message.streaming && !message.content
      ? `<div class="answer thinking-line"><span class="thinking-glyph" aria-hidden="true">${CHAT_ICONS.spark}</span>正在思考<span class="typing-dots" aria-hidden="true"><i></i><i></i><i></i></span></div>`
      : `<div class="answer markdown-body${message.error ? " danger" : ""}">${
          message.error ? chatParagraphs(message.content) : renderMarkdown(message.content)
        }${message.streaming ? `<span class="stream-caret" aria-hidden="true"></span>` : ""}</div>`;
  const actions = message.streaming
    ? ""
    : `<div class="msg-footer">
    <button class="msg-icon" type="button" data-copy-answer="${index}" title="复制回答" aria-label="复制回答">${CHAT_ICONS.copy}</button>
    ${
      canRegenerate && !message.pendingAnswer
        ? `<button class="msg-icon" type="button" data-ws-chat-regenerate="${index}" title="重新生成" aria-label="重新生成">${CHAT_ICONS.retry}</button>`
        : ""
    }
    ${
      message.runId
        ? `<button class="msg-run-link" type="button" data-run-id="${esc(message.runId)}" title="打开运行详情">${CHAT_ICONS.run}<span>运行 ${esc(message.runId.slice(0, 8))}</span></button>`
        : ""
    }
  </div>`;
  return `<div class="msg-agent">
    <div class="msg-meta">
      <span class="msg-glyph" aria-hidden="true">${CHAT_ICONS.spark}</span>
      <strong>IPX Agent</strong>
      ${message.agentLabel && message.agentLabel !== "自动路由" ? `<span class="msg-agent-label">${esc(message.agentLabel)}</span>` : ""}
      <span class="msg-state ${stateMeta.tone}"><i aria-hidden="true"></i>${stateMeta.label}</span>
      ${elapsed}
      ${stamp ? `<span class="msg-time">${esc(stamp)}</span>` : ""}
    </div>
    ${process}
    ${answer}
    ${options}
    ${hint}
    ${cites}
    ${actions}
  </div>`;
}

function workspaceChatBody(input: InspectorInput): string {
  const chat = input.workspace.chat;
  const changed = input.workspace.git?.files.length ?? 0;
  const activeName = input.workspace.activePath?.split("/").pop() ?? "";
  const kbOptions = [
    `<option value=""${chat.kbId ? "" : " selected"}>不使用知识库</option>`,
    ...input.kbs
    .map(
      (item) =>
        `<option value="${esc(item.id)}"${item.id === chat.kbId ? " selected" : ""}>${esc(item.name)}</option>`,
    ),
  ].join("");
  const agentOptions = [
    `<option value=""${chat.agentId ? "" : " selected"}>自动路由</option>`,
    ...input.agents.map(
      (agent) =>
        `<option value="${esc(agent.id)}"${agent.id === chat.agentId ? " selected" : ""}>${esc(agent.name)}</option>`,
    ),
  ].join("");
  const permissionLabels: Record<PermissionMode, string> = {
    default: "默认审批",
    auto: "自动执行",
    read_only: "只读",
  };
  const permissionOptions = PERMISSION_OPTIONS.map(
    (option) =>
      `<option value="${option.value}"${option.value === chat.permissionMode ? " selected" : ""}>${permissionLabels[option.value]}</option>`,
  ).join("");
  const lastAssistantIndex = chat.messages.reduce(
    (last, message, index) => (message.role === "assistant" ? index : last),
    -1,
  );
  const messages = chat.messages
    .map((message, index) =>
      workspaceMessage(message, index, !chat.sending && index === lastAssistantIndex),
    )
    .join("");
  const attachChip =
    activeName && chat.attachFile
      ? `<div class="ws-attach-row">
          <span class="ws-attach-chip" title="${esc(input.workspace.activePath ?? activeName)}">
            ${CHAT_ICONS.file}
            <span class="ws-attach-name">${esc(activeName)}</span>
            <button type="button" data-ws-chat-attach title="移除当前文件附件" aria-label="移除当前文件附件">${CHAT_ICONS.close}</button>
          </span>
        </div>`
      : "";
  return `<div class="insp-body ws-chat-body">
    <div class="ws-chat-thread">
      <div class="ws-chat-log${chat.messages.length === 0 && !chat.sending ? " is-empty" : ""}" id="ws-chat-log" data-at-bottom="true">
        ${
          chat.messages.length === 0 && !chat.sending
            ? `<div class="ws-chat-empty">
                <div class="ws-chat-empty-head">
                  <span class="ws-agent-mark" aria-hidden="true">${CHAT_ICONS.spark}</span>
                  <div class="ws-chat-empty-copy">
                    <strong>今天想一起做什么？</strong>
                    <p>基于当前工作区、知识库和工具回答，并保留可追溯的执行记录。</p>
                  </div>
                </div>
              </div>`
            : `${messages}`
        }
      </div>
      <button class="ws-chat-scroll-bottom" type="button" data-ws-chat-scroll-bottom title="回到最新消息">${CHAT_ICONS.down}<span>最新</span></button>
    </div>
    ${
      changed > 0
        ? `<button class="ws-chat-diff" type="button" data-ws-review title="打开 AI 变更审阅">
            <span class="ws-chat-diff-mark" aria-hidden="true"></span>
            <span class="ws-chat-diff-text"><strong>${changed} 个文件已更改</strong></span>
            <span class="ws-chat-diff-action">审阅 →</span>
          </button>`
        : ""
    }
    <div class="ws-chat-composer">
      ${attachChip}
      <div class="ws-agent-box">
        <textarea id="ws-chat-input" rows="1" placeholder="询问当前工作区…" aria-label="向 AI 提问"
          ${chat.sending ? "disabled" : ""}>${esc(chat.draft)}</textarea>
        <div class="ws-agent-bar">
          ${
            activeName
              ? `<button class="ws-agent-btn${chat.attachFile ? " on" : ""}" type="button" data-ws-chat-attach aria-pressed="${chat.attachFile}" title="${chat.attachFile ? "已附带当前文件" : "点击附带当前文件"} ${esc(activeName)}" aria-label="${chat.attachFile ? "移除当前文件附件" : "附带当前文件"}">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="m20 11-8.5 8.5a5 5 0 0 1-7-7L13 4a3.5 3.5 0 0 1 5 5l-8.5 8.5a2 2 0 0 1-3-3L14 7"/></svg>
                </button>`
              : ""
          }
          <label class="ws-agent-select" title="权限模式">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3Z"/></svg>
            <select id="ws-chat-permission">${permissionOptions}</select>
          </label>
          ${
            input.agents.length > 0
              ? `<label class="ws-agent-select" title="Agent">
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="4" y="7" width="16" height="12" rx="3"/><path d="M12 4v3M9 12h.01M15 12h.01"/></svg>
                  <select id="ws-chat-agent">${agentOptions}</select>
                </label>`
              : ""
          }
          ${
            input.kbs.length > 0
              ? `<label class="ws-agent-select" title="知识库">
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><ellipse cx="12" cy="6" rx="7" ry="3"/><path d="M5 6v12c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12c0 1.7 3.1 3 7 3s7-1.3 7-3"/></svg>
                  <select id="ws-chat-kb">${kbOptions}</select>
                </label>`
            : `<span class="ws-agent-select ws-agent-select--note" title="可在工作台选择知识库">未选择知识库</span>`
          }
          <span class="spacer"></span>
          ${renderModelPicker({
            models: chat.models,
            selectedId: chat.modelProfileId,
            auto: chat.modelAuto,
            open: chat.modelMenuOpen,
          })}
          ${
            chat.sending
              ? `<button class="ws-chat-send is-stop" type="button" title="停止生成" aria-label="停止生成" data-ws-chat-stop>
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="7" y="7" width="10" height="10" rx="1.5"/></svg>
                </button>`
              : `<button class="ws-chat-send" type="button" title="发送 (⌘↵)" aria-label="发送消息" data-ws-chat-send>
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6"/></svg>
                </button>`
          }
        </div>
      </div>
      <div class="ws-chat-composer-foot">
        <span><kbd>⌘</kbd><kbd>↵</kbd> 发送</span>
        <span>${chat.sending ? "生成中，可随时停止" : "回答可追溯"}</span>
      </div>
    </div>
  </div>`;
}

function workspaceContextBody(input: InspectorInput, info: WorkspaceInfo): string {
  const changed = input.workspace.git?.files.length ?? 0;
  const changedFiles = input.workspace.git?.files.slice(0, 8) ?? [];
  const saveState = !input.workspace.activePath
    ? `<span class="chip">未打开文件</span>`
    : input.workspace.dirty
      ? `<span class="chip warn">未保存</span>`
      : `<span class="chip ok">已保存</span>`;
  return `<div class="insp-body">
    <div class="insp-section workspace-context-section">
      <h3>本地目录</h3>
      <dl class="kv workspace-kv">
        <dt>项目</dt><dd>${esc(info.name)}</dd>
        <dt>目录</dt><dd><code class="workspace-path" title="${esc(info.root)}">${esc(info.root)}</code></dd>
        <dt>分支</dt><dd>${esc(info.git?.branch ?? "非 Git 仓库")}</dd>
        <dt>变更</dt><dd><span class="workspace-change-count${changed > 0 ? " has-changes" : ""}">${changed}</span> 个文件</dd>
        <dt>当前文件</dt><dd><span class="workspace-path mono" title="${esc(input.workspace.activePath ?? "未打开文件")}">${esc(input.workspace.activePath ?? "未打开文件")}</span></dd>
        <dt>保存</dt><dd>${saveState}</dd>
      </dl>
    </div>
    ${
      changed > 0 && input.workspace.git
        ? `<div class="insp-section workspace-changes-section">
      <h3>变更文件<span class="count">${changed}</span></h3>
      <div class="workspace-changes-list">${changedFiles
        .map((file) => {
          const status = file.status === "untracked" ? "未跟踪"
            : file.status === "added" ? "新增"
              : file.status === "deleted" ? "删除"
                : file.status === "renamed" ? "重命名"
                  : file.status === "conflicted" ? "冲突"
                    : "修改";
          return `<button class="workspace-change-row" type="button" data-ws-git-file="${esc(file.path)}" title="打开 ${esc(file.path)} 的差异">
            <span class="workspace-change-name">${esc(file.path)}</span>
            <span class="workspace-change-status${file.status === "conflicted" ? " is-conflict" : ""}">${status}</span>
          </button>`;
        })
        .join("")}</div>
      ${changed > changedFiles.length
        ? `<button class="workspace-more-changes" type="button" data-ws-show-git>在源代码面板查看其余 ${changed - changedFiles.length} 项</button>`
        : ""}
    </div>`
        : ""
    }
    <div class="insp-section workspace-permissions-section">
      <h3>本机操作权限</h3>
      <p class="insp-note">文件写入和 Git 提交需在界面中显式触发，仅限此工作区目录，并记录到 <code>workspace-audit.jsonl</code>。Agent 设备通道保持只读。</p>
    </div>
  </div>`;
}

export function renderInspector(input: InspectorInput): string {
  const active = input.runs.filter((run) => ["queued", "running", "waiting_approval"].includes(run.status)).length;
  const recent = input.runs.slice(0, 3);

  const service = `<div class="insp-section">
      <h3>服务状态</h3>
      <div class="perm-card">
        <strong style="display:flex;align-items:center;gap:6px"><span class="dot"></span>IPX 服务已连接</strong>
        <small>${esc(API_ORIGIN)}</small>
        <div class="row">
          <span class="chip ok">已登录</span>
        </div>
      </div>
    </div>`;

  const overview = `<div class="insp-section">
      <h3>当前租户</h3>
      <dl class="kv">
        <dt>租户</dt><dd>${esc(session.tenantSlug() || "—")}</dd>
        <dt>用户</dt><dd>${esc(input.user?.display_name || "—")}</dd>
        <dt>邮箱</dt><dd>${esc(input.user?.email || "—")}</dd>
        <dt>Agent</dt><dd>${input.agents.length} 个</dd>
        <dt>知识库</dt><dd>${input.kbs.length} 个</dd>
        <dt>活跃任务</dt><dd>${active} 个</dd>
      </dl>
    </div>`;

  const recentBlock =
    recent.length > 0
      ? `<div class="insp-section">
      <h3>最近任务<span class="count">${input.runs.length} 条</span></h3>
      ${recent
        .map(
          (run) => `<div class="tool-line" data-run-id="${esc(run.id)}" style="cursor:pointer">
          <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(run.question || run.id.slice(0, 8))}</span>
          <span class="ms">${esc(fmtTime(run.created_at))}</span>
        </div>`,
        )
        .join("")}
    </div>`
      : "";

  if (input.view === "tasks") {
    const waiting = input.runs.filter((run) => run.status === "waiting_approval");
    const failed = input.runs.filter((run) => run.status === "failed");
    return `<div class="insp-head"><h2>任务概览</h2></div><div class="insp-body">
      <div class="insp-section"><h3>需要关注</h3><dl class="kv">
        <dt>等待审批</dt><dd>${waiting.length} 个</dd>
        <dt>运行中</dt><dd>${active - waiting.length} 个</dd>
        <dt>执行失败</dt><dd>${failed.length} 个</dd>
      </dl></div>
      ${waiting.length > 0 ? `<div class="insp-section"><h3>等待审批</h3>${waiting.slice(0, 3).map((run) => `<button class="insp-shortcut" type="button" data-run-id="${esc(run.id)}"><span class="name">${esc(run.question || "查看任务")}</span><span>→</span></button>`).join("")}</div>` : ""}
      ${failed.length > 0 ? `<div class="insp-section"><h3>最近失败</h3>${failed.slice(0, 3).map((run) => `<button class="insp-shortcut" type="button" data-run-id="${esc(run.id)}"><span class="name">${esc(run.question || "查看失败原因")}</span><span>→</span></button>`).join("")}</div>` : ""}
      <div class="insp-section"><h3>查看详情</h3><p class="insp-note">点击任务行可查看执行步骤、引用来源与错误信息。</p></div>
    </div>`;
  }

  if (input.view === "knowledge") {
    const doc = input.knowledge.doc;
    if (doc) {
      return `<div class="insp-head"><h2>文档详情</h2></div>
        <div class="insp-body">
          <div class="insp-section">
            <h3>${esc(doc.filename)}</h3>
            <dl class="kv">
              <dt>状态</dt><dd>${documentStatusChip(doc.status)}</dd>
              <dt>版本</dt><dd>v${doc.version}</dd>
              <dt>分块</dt><dd>${doc.chunk_count ?? "—"}</dd>
              <dt>大小</dt><dd>${esc(fmtBytes(doc.byte_size))}</dd>
              <dt>类型</dt><dd>${esc(doc.media_type || "—")}</dd>
              <dt>上传</dt><dd>${esc(fmtTime(doc.created_at))}</dd>
            </dl>
            ${
              doc.index_error
                ? `<div class="io-block danger" style="margin-top:8px">${esc(doc.index_error)}</div>`
                : ""
            }
            <button class="btn sm" type="button" style="margin-top:9px" data-reindex-doc>重新索引</button>
          </div>
        </div>`;
    }
    return `<div class="insp-head"><h2>知识库上下文</h2></div>
      <div class="insp-body">
        <div class="insp-section">
          <h3>当前知识库</h3>
          <dl class="kv">
            <dt>名称</dt><dd>${esc(input.knowledge.kbName)}</dd>
            <dt>文档</dt><dd>${input.knowledge.documentCount} 篇</dd>
          </dl>
          <p class="insp-note" style="margin-top:8px">点击左侧文档可在这里查看索引状态、分块数与失败原因。</p>
        </div>
      </div>`;
  }

  if (input.view === "agents") {
    const agent = input.agentView.agent;
    return `<div class="insp-head"><h2>Agent 上下文</h2></div>
      <div class="insp-body">
        ${
          agent
            ? `<div class="insp-section">
          <h3>${esc(agent.name)}</h3>
          <dl class="kv">
            <dt>状态</dt><dd>${agent.status === "active" ? `<span class="chip ok">启用中</span>` : esc(agent.status)}</dd>
            <dt>最大步数</dt><dd>${agent.max_steps}</dd>
            <dt>工具</dt><dd>${agent.tool_count} 个</dd>
            <dt>技能</dt><dd>${agent.skill_count} 个</dd>
            <dt>运行</dt><dd>${agent.run_count} 次</dd>
            <dt>最近</dt><dd>${esc(fmtTime(agent.last_run_at))}</dd>
          </dl>
          <button class="btn sm" type="button" style="margin-top:9px" data-agent-chat="${esc(agent.id)}">开始对话</button>
        </div>`
            : `<div class="insp-section"><p class="insp-note">从左侧目录选择一个 Agent 查看能力与工具绑定。</p></div>`
        }
        <div class="insp-section">
          <h3>工具绑定<span class="count">${input.agentView.tools.length}</span></h3>
          ${
            input.agentView.toolsLoading
              ? `<div class="muted-box">读取中……</div>`
              : input.agentView.tools.length > 0
                ? input.agentView.tools
                    .map(
                      (tool) => `<div class="tool-line">
                        <span class="name">${esc(tool.name)}</span>
                        ${riskChip(tool.risk_level)}
                      </div>`,
                    )
                    .join("")
                : `<div class="muted-box">该 Agent 还没有绑定工具</div>`
          }
        </div>
      </div>`;
  }

  if (input.view === "workspace") {
    const info = input.workspace.info;
    if (!info) {
      return `<div class="insp-head"><h2>工作区</h2></div>
        <div class="insp-body">
          <div class="insp-section">
            <p class="insp-note">打开一个本地目录后，可以在这里结合当前文件与改动和 Agent 对话。</p>
            <button class="btn sm" type="button" style="margin-top:9px" data-ws-open>打开本地目录</button>
          </div>
        </div>`;
    }
    const tab = input.workspace.inspectorTab;
    const branch = info.git?.branch ?? "非 Git 仓库";
    const kb = input.kbs.find((item) => item.id === input.workspace.chat.kbId) ?? input.kbs[0] ?? null;
    const meta = [
      branch,
      `${input.workspace.chat.messages.length} 条消息`,
      kb?.name ?? "无知识库",
    ].join(" · ");
    return `<div class="insp-head ws-insp-head">
        <div class="ws-insp-title">
          <h2>${esc(info.name)}</h2>
          <small>${esc(meta)}</small>
        </div>
        <div class="ws-insp-actions">
          <div class="ws-insp-tabs" role="tablist">
            <button type="button" role="tab" aria-selected="${tab === "chat"}" class="${tab === "chat" ? "on" : ""}" data-ws-insp-tab="chat">对话</button>
            <button type="button" role="tab" aria-selected="${tab === "context"}" class="${tab === "context" ? "on" : ""}" data-ws-insp-tab="context">上下文</button>
          </div>
          <button class="ws-insp-expand${input.sideMenuOpen ? " on" : ""}" type="button" title="对话框位置" data-insp-side-menu>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/></svg>
          </button>
          ${input.sideMenuOpen
            ? `<div class="insp-side-menu" data-insp-side-menu-pop>
                ${([["left", "左侧"], ["center", "居中"], ["right", "右侧"]] as const)
                  .map(
                    ([id, label]) =>
                      `<button class="insp-side-item${input.side === id ? " active" : ""}" type="button" data-insp-side-to="${id}"><span>${label}</span>${input.side === id ? `<span>✓</span>` : ""}</button>`,
                  )
                  .join("")}
              </div>`
            : ""}
          <button class="ws-insp-expand" type="button" title="新对话" aria-label="开始新对话" data-ws-chat-new>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>
          </button>
        </div>
      </div>
      ${tab === "chat" ? workspaceChatBody(input) : workspaceContextBody(input, info)}`;
  }

  if (input.view === "task-detail") {
    const detail = input.detail;
    const summary = detail ? input.runs.find((run) => run.id === detail.id) ?? null : null;
    return `<div class="insp-head"><h2>任务摘要</h2></div>
      <div class="insp-body">
        <div class="insp-section">
          <h3>当前运行</h3>
          ${
            detail
              ? `<dl class="kv">
            <dt>状态</dt><dd>${statusChip(detail.status)}</dd>
            <dt>运行</dt><dd>${esc(detail.id.slice(0, 8))}</dd>
            <dt>Agent</dt><dd>${esc(summary?.agent_name || "自动路由")}</dd>
            <dt>步骤</dt><dd>${detail.steps.length}</dd>
            <dt>开始</dt><dd>${esc(fmtTime(summary?.created_at))}</dd>
          </dl>`
              : `<div class="muted-box">正在加载运行详情……</div>`
          }
        </div>
        ${recentBlock}
      </div>`;
  }

  if (input.view === "more") {
    return `<div class="insp-head"><h2>扩展中心</h2></div>
      <div class="insp-body">
        <div class="insp-section">
          <h3>全部高级模块</h3>
          <p class="insp-note">工作、知识、Agent、执行、编排、集成、观测与治理页面集中在这里；侧边栏只保留日常入口，⌘K 可直达任意模块。页面只对当前租户生效，需要管理员权限。</p>
        </div>
        ${service}
        ${overview}
      </div>`;
  }

  const adminView = ADMIN_VIEW_NOTE[input.view];
  if (adminView) {
    return `<div class="insp-head"><h2>${esc(adminView.title)}</h2></div>
      <div class="insp-body">
        <div class="insp-section">
          <h3>这一屏做什么</h3>
          <p class="insp-note">${esc(adminView.note)}</p>
        </div>
        <div class="insp-section">
          <h3>权限边界</h3>
          <p class="insp-note">接口与 Web 管理端共用，所有改动按租户隔离并写入审计；非管理员访问会收到 403。</p>
        </div>
        ${service}
      </div>`;
  }

  return `<div class="insp-head"><h2>上下文</h2></div>
    <div class="insp-body">
      ${service}
      ${overview}
      ${recentBlock}
    </div>`;
}
