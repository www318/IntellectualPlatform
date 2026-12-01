import type { AgentDirectoryEntry, KnowledgeBase } from "../types";
import { esc } from "../ui";
import type { ImConfig, ImStatus } from "../im";
import { epHead, epPanel, epTabs } from "./enterprise";

export interface ImView {
  available: boolean;
  loading: boolean;
  error: string | null;
  busy: string | null;
  tab: string;
  config: ImConfig | null;
  statuses: ImStatus[];
  kbs: KnowledgeBase[];
  agents: AgentDirectoryEntry[];
}

interface PlatformMeta {
  id: string;
  label: string;
  mode: string;
  note: string;
}

const PLATFORMS: PlatformMeta[] = [
  { id: "telegram", label: "Telegram", mode: "长轮询", note: "私聊配对、文本命令、按钮审批。" },
  {
    id: "feishu",
    label: "飞书",
    mode: "长连接",
    note: "后续批次接入：飞书长连接需要实现事件协议与卡片回调，当前版本未启用。",
  },
  {
    id: "wechat",
    label: "微信",
    mode: "外部桥接",
    note: "个人微信没有官方机器人接口，需要外部桥接服务；当前版本未接入。",
  },
  {
    id: "dingtalk",
    label: "钉钉",
    mode: "Stream",
    note: "后续批次接入：钉钉 Stream 模式与卡片审批。",
  },
  {
    id: "whatsapp",
    label: "WhatsApp",
    mode: "外部桥接",
    note: "个人号需要 WhatsApp Web 协议桥接；官方 Cloud API 需要公网回调，当前版本未接入。",
  },
  {
    id: "wecom",
    label: "企业微信",
    mode: "公网回调",
    note: "企业微信机器人需要公网可达的回调地址，本机适配器无法直接接收。",
  },
  {
    id: "qq",
    label: "QQ",
    mode: "官方 Bot",
    note: "后续批次接入：QQ 官方 Bot 的 WebSocket 网关。",
  },
  {
    id: "slack",
    label: "Slack",
    mode: "Socket Mode",
    note: "后续批次接入：Slack Socket Mode 与交互回调。",
  },
];

const PLATFORM_LABELS: Record<string, string> = Object.fromEntries(
  PLATFORMS.map((platform) => [platform.id, platform.label]),
);

function field(label: string, input: string): string {
  return `<label class="ep-field"><span>${esc(label)}</span>${input}</label>`;
}

function statusChips(status: ImStatus | undefined, configured: boolean): string {
  if (!status) return "";
  const running = status.running
    ? `<span class="chip ok"><i></i>运行中</span>`
    : `<span class="chip">未运行</span>`;
  const config = configured
    ? `<span class="chip">已配置</span>`
    : `<span class="chip warn">未配置</span>`;
  return `${running}${config}`;
}

function errorLine(error: string | null): string {
  return error ? `<div class="ep-error" role="alert">${esc(error)}</div>` : "";
}

function phonePanel(): string {
  return epPanel(
    "手机连接",
    `<div class="im-phone">
      <div class="im-phone-head">
        <span class="im-phone-icon">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><rect x="7" y="3" width="10" height="18" rx="2.4"/><path d="M11 18h2"/></svg>
        </span>
        <div class="im-phone-copy">
          <strong>手机 App 扫码登录</strong>
          <p>用 IPX 手机 App 扫描一次性二维码，即可用同一账号查看任务、处理审批，数据仍留在当前租户。</p>
        </div>
        <button class="btn primary" type="button" data-im-action="pair-phone">生成配对二维码</button>
      </div>
      <dl class="im-phone-meta">
        <div><dt>配对方式</dt><dd>一次性二维码</dd></div>
        <div><dt>有效期</dt><dd>2 分钟内有效</dd></div>
        <div><dt>浏览器 / H5</dt><dd><span class="chip warn">未开放</span></dd></div>
      </dl>
    </div>
    <p class="ep-muted">浏览器远程访问与 Cloudflare 外出连接尚未接入；当前版本请使用手机 App 扫码。</p>`,
  );
}

function pairingPanel(view: ImView): string {
  const config = view.config;
  if (!config) return "";
  const code = config.pairing
    ? `<div class="im-pairing-code">
        <strong>${esc(config.pairing.code)}</strong>
        <span>有效期至 ${new Date(config.pairing.expires_at * 1000).toLocaleTimeString()}</span>
      </div>`
    : `<p class="ep-muted">还没有有效配对码。生成后 60 分钟内有效，只能使用一次。</p>`;
  const rows = config.paired_users.map(
    (user) => `<tr>
      <td>${esc(PLATFORM_LABELS[user.platform] ?? user.platform)}</td>
      <td><strong>${esc(user.display_name || user.user_id)}</strong><div class="ep-muted">${esc(user.user_id)}</div></td>
      <td>${esc(new Date(user.paired_at * 1000).toLocaleString())}</td>
      <td class="ep-actions-cell"><button class="btn small danger" type="button"
        data-im-action="revoke" data-im-platform="${esc(user.platform)}" data-im-user="${esc(user.user_id)}">解绑</button></td>
    </tr>`,
  );
  const table = rows.length
    ? `<div class="ep-table-wrap"><table class="ep-table">
        <thead><tr><th>平台</th><th>账号</th><th>配对时间</th><th>操作</th></tr></thead>
        <tbody>${rows.join("")}</tbody>
      </table></div>`
    : `<p class="ep-muted">还没有已配对账号。</p>`;
  return epPanel(
    "IM 账号配对",
    `${code}
      <div class="ep-form-actions">
        <button class="btn primary" type="button" data-im-action="pair">生成配对码</button>
        <span class="ep-muted">把 6 位码发给你自己的机器人私聊即可完成配对。</span>
      </div>
      ${table}`,
  );
}

function targetPanel(view: ImView): string {
  const config = view.config;
  if (!config) return "";
  const kbOptions = view.kbs
    .map(
      (kb) =>
        `<option value="${esc(kb.id)}"${kb.id === config.default_target.knowledge_base_id ? " selected" : ""}>${esc(kb.name)} · ${kb.document_count} 篇</option>`,
    )
    .join("");
  const agentOptions = [
    `<option value=""${config.default_target.agent_id ? "" : " selected"}>自动路由 Agent</option>`,
    ...view.agents.map(
      (agent) =>
        `<option value="${esc(agent.id)}"${agent.id === config.default_target.agent_id ? " selected" : ""}>${esc(agent.name)}</option>`,
    ),
  ].join("");
  const modes = [
    ["default", "默认审批"],
    ["auto", "自动执行（仅关键操作审批）"],
    ["read_only", "只读（仅低风险工具）"],
  ]
    .map(
      ([value, label]) =>
        `<option value="${value}"${value === config.default_target.permission_mode ? " selected" : ""}>${label}</option>`,
    )
    .join("");
  return epPanel(
    "默认目标",
    `<form class="ep-form" data-im-form="target">
      ${field("知识库（必填）", `<select id="im-kb"><option value="">请选择知识库</option>${kbOptions}</select>`)}
      ${field("Agent", `<select id="im-agent">${agentOptions}</select>`)}
      ${field("权限模式", `<select id="im-mode">${modes}</select>`)}
      <div class="ep-form-actions">
        <button class="btn primary" type="button" data-im-action="save-target">保存默认目标</button>
        <span class="ep-muted">IM 里的新会话会在这个知识库下执行；留空会提示先配置。</span>
      </div>
    </form>`,
  );
}

function telegramPanel(view: ImView): string {
  const platform = view.config?.platforms.telegram;
  const status = view.statuses.find((item) => item.platform === "telegram");
  const fields = platform?.fields ?? {};
  const tokenPlaceholder = fields.bot_token ? `已保存：${fields.bot_token}` : "123456:ABC-DEF…";
  return epPanel(
    "Telegram",
    `<p class="ep-muted">${esc(PLATFORMS[0].note)}只处理私聊，不处理群聊。</p>
    <div class="im-platform-status">${statusChips(status, Boolean(platform?.configured))}</div>
    <form class="ep-form" data-im-form="telegram">
      ${field("Bot Token", `<input id="im-bot-token" type="password" spellcheck="false" placeholder="${esc(tokenPlaceholder)}" />`)}
      ${field("API 地址（可选）", `<input id="im-api-base" spellcheck="false" placeholder="https://api.telegram.org" value="${esc(fields.api_base ?? "")}" />`)}
      ${field("允许的用户（可选，逗号分隔）", `<input id="im-allowed" spellcheck="false" placeholder="Telegram 用户 ID" value="${esc((platform?.allowed_users ?? []).join(", "))}" />`)}
      <label class="ep-check"><input id="im-enabled" type="checkbox"${platform?.enabled ? " checked" : ""} /> <span>启用 Telegram 适配器</span></label>
      <div class="ep-form-actions">
        <button class="btn primary" type="button" data-im-action="save-telegram">保存并启动</button>
        <button class="btn" type="button" data-im-action="stop" data-im-platform="telegram">停止</button>
      </div>
    </form>`,
  );
}

function pendingPanel(meta: PlatformMeta, view: ImView): string {
  const status = view.statuses.find((item) => item.platform === meta.id);
  return epPanel(
    meta.label,
    `<div class="im-platform-status">
      <span class="chip">${esc(meta.mode)}</span>
      ${status ? `<span class="chip">${status.running ? "运行中" : "未运行"}</span>` : ""}
      <span class="chip warn">未接入</span>
    </div>
    <p class="ep-muted">${esc(meta.note)}</p>`,
  );
}

export function renderIm(view: ImView): string {
  if (!view.available) {
    return `${epHead("手机与 IM", "手机扫码接入桌面端，或用 IM 私聊继续同一条会话。")}
      <section class="panel"><div class="panel-body">
        <strong>仅在桌面端应用内可用</strong>
        <p class="ep-muted">手机配对与 IM 适配器都运行在本机进程里，浏览器预览模式没有本地运行时，无法完成配对或接收平台消息。</p>
      </div></section>`;
  }
  const tabs = epTabs(
    PLATFORMS.map((platform) => ({ id: platform.id, label: platform.label })),
    view.tab,
    "data-im-tab",
  );
  const meta = PLATFORMS.find((platform) => platform.id === view.tab) ?? PLATFORMS[0];
  const body =
    view.tab === "telegram" ? telegramPanel(view) : pendingPanel(meta, view);

  return `${epHead(
    "手机与 IM",
    "手机扫码接入桌面端；也可以把飞书、Telegram 等私聊接到同一条会话。",
    `<button class="btn" type="button" data-im-action="start-all">启动已启用平台</button>
     <button class="btn" type="button" data-im-action="refresh">刷新</button>`,
  )}
    ${errorLine(view.error)}
    ${view.busy ? `<div class="ep-busy"><span class="spinner"></span>${esc(view.busy)}</div>` : ""}
    ${view.loading ? `<section class="panel"><div class="panel-body">加载 IM 配置…</div></section>` : ""}
    ${phonePanel()}
    ${pairingPanel(view)}
    ${targetPanel(view)}
    <section class="panel ep-panel">
      <div class="panel-head"><h2>平台</h2><span class="more">当前版本仅 Telegram 可用</span></div>
      <div class="panel-body">${tabs}${body}</div>
    </section>
    <p class="table-foot">配对成功的 IM 账号可以驱动 IPX Agent 执行任务并批准工具调用。只把配对码发给你自己，不要把机器人凭据提交进仓库。</p>`;
}
