import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { bindImSession, im, imAvailable, type ImConfig, type ImStatus } from "../../im";
import type { AgentDirectoryEntry, KnowledgeBase } from "../../types";
import { client } from "../api";
import { toast } from "../../ui";
import { PairingDialog } from "./PairingDialog";
import { DataTable } from "../ui";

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

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="panel ep-panel">
      <div className="panel-head"><h2>{title}</h2></div>
      {children}
    </section>
  );
}

function StatusChips({ status, configured }: { status: ImStatus | undefined; configured: boolean }) {
  if (!status) return null;
  return (
    <>
      {status.running ? <span className="chip ok"><i></i>运行中</span> : <span className="chip">未运行</span>}
      {configured ? <span className="chip">已配置</span> : <span className="chip warn">未配置</span>}
    </>
  );
}

export function ImPage() {
  const [available, setAvailable] = useState(imAvailable);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [tab, setTab] = useState("telegram");
  const [config, setConfig] = useState<ImConfig | null>(null);
  const [statuses, setStatuses] = useState<ImStatus[]>([]);
  const [kbs, setKbs] = useState<KnowledgeBase[]>([]);
  const [agents, setAgents] = useState<AgentDirectoryEntry[]>([]);
  const [targetKb, setTargetKb] = useState("");
  const [targetAgent, setTargetAgent] = useState("");
  const [permissionMode, setPermissionMode] = useState("default");
  const [botToken, setBotToken] = useState("");
  const [apiBase, setApiBase] = useState("");
  const [allowedUsers, setAllowedUsers] = useState("");
  const [telegramEnabled, setTelegramEnabled] = useState(false);
  const [pairingOpen, setPairingOpen] = useState(false);
  const requestId = useRef(0);

  const load = useCallback(async () => {
    const request = ++requestId.current;
    setAvailable(imAvailable);
    if (!imAvailable) {
      setLoading(false);
      setError(null);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      // 适配器用自己的刷新令牌续期；这里失败不影响配置页本身的读取。
      await bindImSession().catch(() => null);
      const [configPayload, statusPayload, kbList, agentList] = await Promise.all([
        im.config(),
        im.statuses(),
        client.request<KnowledgeBase[]>("/knowledge-bases"),
        client.request<AgentDirectoryEntry[]>("/agents/directory"),
      ]);
      if (request !== requestId.current) return;
      setConfig(configPayload);
      setStatuses(statusPayload);
      setKbs(kbList);
      setAgents(agentList);
    } catch (cause) {
      if (request === requestId.current) setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (request === requestId.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    return () => { requestId.current += 1; };
  }, [load]);

  useEffect(() => {
    if (!config) return;
    setTargetKb(config.default_target.knowledge_base_id ?? "");
    setTargetAgent(config.default_target.agent_id ?? "");
    setPermissionMode(config.default_target.permission_mode || "default");
    const platform = config.platforms.telegram;
    setApiBase(platform?.fields.api_base ?? "");
    setAllowedUsers((platform?.allowed_users ?? []).join(", "));
    setTelegramEnabled(Boolean(platform?.enabled));
    setBotToken("");
  }, [config]);

  async function guard(label: string, action: () => Promise<void>): Promise<boolean> {
    if (busy) return false;
    setBusy(label);
    setError(null);
    try {
      await action();
      return true;
    } catch (cause) {
      const text = cause instanceof Error ? cause.message : String(cause);
      const message = `${label}：${text}`;
      setError(message);
      toast(message, "error");
      return false;
    } finally {
      setBusy(null);
    }
  }

  async function generatePairing() {
    await guard("生成配对码", async () => {
      await im.generatePairing();
      await load();
      toast("配对码已生成，60 分钟内有效", "ok");
    });
  }

  async function revoke(platform: string, userId: string) {
    await guard("解绑账号", async () => {
      await im.revokePairing(platform, userId);
      await load();
      toast("已解绑", "ok");
    });
  }

  async function startAll() {
    await guard("启动适配器", async () => {
      setStatuses(await im.startAll());
      await load();
    });
  }

  async function stop(platform: string) {
    await guard("停止适配器", async () => {
      setStatuses(await im.stop(platform));
    });
  }

  async function saveTarget() {
    if (!targetKb) {
      toast("请先选择默认知识库", "warn");
      return;
    }
    await guard("保存默认目标", async () => {
      const updated = await im.setTarget({
        knowledge_base_id: targetKb,
        agent_id: targetAgent || null,
        permission_mode: permissionMode || "default",
      });
      setConfig(updated);
      toast("默认目标已保存", "ok");
    });
  }

  async function saveTelegram() {
    const fields: Record<string, string> = { api_base: apiBase.trim() };
    const token = botToken.trim();
    if (token) fields.bot_token = token;
    const allowed = allowedUsers.split(",").map((item) => item.trim()).filter(Boolean);
    const enabled = telegramEnabled;
    await guard("保存 Telegram", async () => {
      await im.savePlatform("telegram", { enabled, fields, allowed_users: allowed });
      if (enabled) {
        try {
          await im.start("telegram");
        } catch (cause) {
          toast(cause instanceof Error ? cause.message : String(cause), "error");
        }
      }
      await load();
      toast("Telegram 配置已保存", "ok");
    });
    setBotToken("");
  }

  if (!available) {
    return (
      <section className="view active" data-panel="im">
        <header className="page-head">
          <div><h1>手机与 IM</h1><p>手机扫码接入桌面端，或用 IM 私聊继续同一条会话。</p></div>
        </header>
        <section className="panel"><div className="panel-body">
          <strong>仅在桌面端应用内可用</strong>
          <p className="ep-muted">手机配对与 IM 适配器都运行在本机进程里，浏览器预览模式没有本地运行时，无法完成配对或接收平台消息。</p>
        </div></section>
      </section>
    );
  }

  const meta = PLATFORMS.find((platform) => platform.id === tab) ?? PLATFORMS[0];
  const telegramPlatform = config?.platforms.telegram;
  const telegramStatus = statuses.find((item) => item.platform === "telegram");
  const activeStatus = statuses.find((item) => item.platform === meta.id);
  const tokenPlaceholder = telegramPlatform?.fields.bot_token
    ? `已保存：${telegramPlatform.fields.bot_token}`
    : "123456:ABC-DEF…";

  const pairingCode = config?.pairing ? (
    <div className="im-pairing-code">
      <strong>{config.pairing.code}</strong>
      <span>有效期至 {new Date(config.pairing.expires_at * 1000).toLocaleTimeString()}</span>
    </div>
  ) : (
    <p className="ep-muted">还没有有效配对码。生成后 60 分钟内有效，只能使用一次。</p>
  );

  return (
    <section className="view active" data-panel="im">
      <header className="page-head">
        <div><h1>手机与 IM</h1><p>手机扫码接入桌面端；也可以把飞书、Telegram 等私聊接到同一条会话。</p></div>
        <div className="actions">
          <button className="btn" type="button" disabled={Boolean(busy)} onClick={() => void startAll()}>启动已启用平台</button>
          <button className="btn" type="button" disabled={Boolean(busy)} onClick={() => void load()}>刷新</button>
        </div>
      </header>
      {error && <div className="ep-error" role="alert">{error}</div>}
      {busy && <div className="ep-busy"><span className="spinner"></span>{busy}</div>}
      {loading && <section className="panel"><div className="panel-body">加载 IM 配置…</div></section>}

      <Panel title="手机连接">
        <div className="im-phone">
          <div className="im-phone-head">
            <span className="im-phone-icon">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7"><rect x="7" y="3" width="10" height="18" rx="2.4" /><path d="M11 18h2" /></svg>
            </span>
            <div className="im-phone-copy">
              <strong>手机 App 扫码登录</strong>
              <p>用 IPX 手机 App 扫描一次性二维码，即可用同一账号查看任务、处理审批，数据仍留在当前租户。</p>
            </div>
            <button
              className="btn primary"
              type="button"
              onClick={() => setPairingOpen(true)}
            >
              生成配对二维码
            </button>
          </div>
          <dl className="im-phone-meta">
            <div><dt>配对方式</dt><dd>一次性二维码</dd></div>
            <div><dt>有效期</dt><dd>2 分钟内有效</dd></div>
            <div><dt>浏览器 / H5</dt><dd><span className="chip warn">未开放</span></dd></div>
          </dl>
        </div>
        <p className="ep-muted">浏览器远程访问与 Cloudflare 外出连接尚未接入；当前版本请使用手机 App 扫码。</p>
      </Panel>

      {config && (
        <Panel title="IM 账号配对">
          {pairingCode}
          <div className="ep-form-actions">
            <button className="btn primary" type="button" disabled={Boolean(busy)} onClick={() => void generatePairing()}>生成配对码</button>
            <span className="ep-muted">把 6 位码发给你自己的机器人私聊即可完成配对。</span>
          </div>
          {config.paired_users.length ? (
                        <DataTable<ImConfig["paired_users"][number]>
              columns={[
                {
                  key: "platform",
                  header: "平台",
                  render: (user) => PLATFORM_LABELS[user.platform] ?? user.platform,
                },
                {
                  key: "account",
                  header: "账号",
                  render: (user) => (
                    <>
                      <strong>{user.display_name || user.user_id}</strong>
                      <div className="ep-muted">{user.user_id}</div>
                    </>
                  ),
                },
                {
                  key: "paired_at",
                  header: "配对时间",
                  render: (user) => new Date(user.paired_at * 1000).toLocaleString(),
                },
                {
                  key: "actions",
                  header: "操作",
                  cellClassName: "ep-actions-cell",
                  render: (user) => (
                    <button
                      className="btn small danger"
                      type="button"
                      disabled={Boolean(busy)}
                      onClick={() => void revoke(user.platform, user.user_id)}
                    >
                      解绑
                    </button>
                  ),
                },
              ]}
              rows={config.paired_users}
              rowKey={(user) => `${user.platform}-${user.user_id}`}
            />
          ) : <p className="ep-muted">还没有已配对账号。</p>}
        </Panel>
      )}

      {config && (
        <Panel title="默认目标">
          <form className="ep-form" onSubmit={(event) => { event.preventDefault(); void saveTarget(); }}>
            <label className="ep-field"><span>知识库（必填）</span>
              <select value={targetKb} onChange={(event) => setTargetKb(event.target.value)}>
                <option value="">请选择知识库</option>
                {kbs.map((kb) => <option key={kb.id} value={kb.id}>{`${kb.name} · ${kb.document_count} 篇`}</option>)}
              </select>
            </label>
            <label className="ep-field"><span>Agent</span>
              <select value={targetAgent} onChange={(event) => setTargetAgent(event.target.value)}>
                <option value="">自动路由 Agent</option>
                {agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
              </select>
            </label>
            <label className="ep-field"><span>权限模式</span>
              <select value={permissionMode} onChange={(event) => setPermissionMode(event.target.value)}>
                <option value="default">默认审批</option>
                <option value="auto">自动执行（仅关键操作审批）</option>
                <option value="read_only">只读（仅低风险工具）</option>
              </select>
            </label>
            <div className="ep-form-actions">
              <button className="btn primary" type="submit" disabled={Boolean(busy)}>保存默认目标</button>
              <span className="ep-muted">IM 里的新会话会在这个知识库下执行；留空会提示先配置。</span>
            </div>
          </form>
        </Panel>
      )}

      <section className="panel ep-panel">
        <div className="panel-head"><h2>平台</h2><span className="more">当前版本仅 Telegram 可用</span></div>
        <div className="panel-body">
          <div className="tabs ep-tabs">
            {PLATFORMS.map((platform) => (
              <button
                key={platform.id}
                className={`tab${platform.id === tab ? " active" : ""}`}
                type="button"
                onClick={() => setTab(platform.id)}
              >
                {platform.label}
              </button>
            ))}
          </div>
          {tab === "telegram" ? (
            <Panel title="Telegram">
              <p className="ep-muted">{PLATFORMS[0].note}只处理私聊，不处理群聊。</p>
              <div className="im-platform-status">
                <StatusChips status={telegramStatus} configured={Boolean(telegramPlatform?.configured)} />
              </div>
              <form className="ep-form" onSubmit={(event) => { event.preventDefault(); void saveTelegram(); }}>
                <label className="ep-field"><span>Bot Token</span>
                  <input type="password" spellCheck={false} placeholder={tokenPlaceholder} value={botToken} onChange={(event) => setBotToken(event.target.value)} />
                </label>
                <label className="ep-field"><span>API 地址（可选）</span>
                  <input spellCheck={false} placeholder="https://api.telegram.org" value={apiBase} onChange={(event) => setApiBase(event.target.value)} />
                </label>
                <label className="ep-field"><span>允许的用户（可选，逗号分隔）</span>
                  <input spellCheck={false} placeholder="Telegram 用户 ID" value={allowedUsers} onChange={(event) => setAllowedUsers(event.target.value)} />
                </label>
                <label className="ep-check">
                  <input type="checkbox" checked={telegramEnabled} onChange={(event) => setTelegramEnabled(event.target.checked)} /> <span>启用 Telegram 适配器</span>
                </label>
                <div className="ep-form-actions">
                  <button className="btn primary" type="submit" disabled={Boolean(busy)}>保存并启动</button>
                  <button className="btn" type="button" disabled={Boolean(busy)} onClick={() => void stop("telegram")}>停止</button>
                </div>
              </form>
            </Panel>
          ) : (
            <Panel title={meta.label}>
              <div className="im-platform-status">
                <span className="chip">{meta.mode}</span>
                {activeStatus && <span className="chip">{activeStatus.running ? "运行中" : "未运行"}</span>}
                <span className="chip warn">未接入</span>
              </div>
              <p className="ep-muted">{meta.note}</p>
            </Panel>
          )}
        </div>
      </section>

      <p className="table-foot">配对成功的 IM 账号可以驱动 IPX Agent 执行任务并批准工具调用。只把配对码发给你自己，不要把机器人凭据提交进仓库。</p>
      <PairingDialog open={pairingOpen} onClose={() => setPairingOpen(false)} />
    </section>
  );
}
