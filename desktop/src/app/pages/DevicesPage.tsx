import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import type {
  DeviceItem,
  DeviceListResponse,
  DeviceRequestItem,
  ToolDefinition,
} from "../../types";
import { fmtTime, toast } from "../../ui";
import { nativeWorkspace } from "../../workspace";
import { client } from "../api";
import { useConfirm } from "../confirm";
import { goBack } from "../router";

type DeviceFilter = "all" | "online" | "offline" | "revoked";

const FILTERS: { id: DeviceFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "online", label: "在线" },
  { id: "offline", label: "离线" },
  { id: "revoked", label: "已吊销" },
];

const REQUEST_FILTERS: { id: string; label: string }[] = [
  { id: "", label: "全部" },
  { id: "ok", label: "成功" },
  { id: "failed", label: "失败" },
  { id: "timeout", label: "超时" },
  { id: "offline", label: "离线" },
  { id: "pending", label: "待下发" },
];

const DEVICE_REQUEST_STATUS: Record<string, { label: string; tone: string }> = {
  pending: { label: "待下发", tone: "warn" },
  ok: { label: "成功", tone: "ok" },
  failed: { label: "失败", tone: "danger" },
  timeout: { label: "超时", tone: "warn" },
  offline: { label: "离线", tone: "" },
};

const SPARK = (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" aria-hidden="true">
    <path d="M11 3.5l1.7 4.6 4.6 1.7-4.6 1.7L11 16.1 9.3 11.5 4.7 9.8l4.6-1.7z" />
    <path d="M18.4 15.2l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7z" />
  </svg>
);

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function onlineMeta(device: DeviceItem, gateway: "ok" | "unreachable"): { label: string; tone: string } {
  if (device.status === "revoked") return { label: "已吊销", tone: "" };
  if (device.status === "pending") return { label: "待批准", tone: "warn" };
  if (device.online === null) return { label: gateway === "unreachable" ? "网关不可达" : "未知", tone: "warn" };
  return device.online ? { label: "在线", tone: "ok" } : { label: "离线", tone: "" };
}

function jsonText(value: unknown, limit = 600): string {
  if (value === null || value === undefined) return "—";
  let text: string;
  try {
    text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  } catch {
    text = String(value);
  }
  if (!text) return "—";
  return text.length > limit ? `${text.slice(0, limit)}…` : text;
}

function JsonBlock({ value, limit = 600 }: { value: unknown; limit?: number }) {
  const text = jsonText(value, limit);
  if (text === "—") return <div className="admin-json muted">（空）</div>;
  return <pre className="admin-json">{text}</pre>;
}

function DeviceRequestChip({ status }: { status: string }) {
  const meta = DEVICE_REQUEST_STATUS[status] ?? { label: status || "未知", tone: "" };
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
}

function Panel({ title, more, children }: { title: string; more?: ReactNode; children: ReactNode }) {
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{title}</h2>
        {more ? <span className="more">{more}</span> : null}
      </div>
      {children}
    </section>
  );
}

function EmptyState({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="empty">
      <div className="empty-mark">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
          <path d="M4 6h16M4 12h16M4 18h10" />
        </svg>
      </div>
      <strong>{title}</strong>
      <p>{hint}</p>
    </div>
  );
}

function Insight({ text, tone = "info" }: { text: string; tone?: "info" | "warn" | "ok" }) {
  const label = tone === "warn" ? "需要关注" : tone === "ok" ? "运行良好" : "智能提示";
  return (
    <div className={`admin-insight${tone === "info" ? "" : ` is-${tone}`}`}>
      <span className="admin-insight-glyph">{SPARK}</span>
      <div className="admin-insight-copy"><strong>{label}</strong><span>{text}</span></div>
    </div>
  );
}

function Stats({ cells }: { cells: { label: string; value: string | number; tone?: "danger" | "ok" }[] }) {
  const hasValue = cells.some((cell) => {
    const numeric = typeof cell.value === "number" ? cell.value : Number.parseFloat(String(cell.value));
    return !Number.isFinite(numeric) || numeric !== 0;
  });
  if (!hasValue) return null;
  return (
    <div className="stat-row admin-stats">
      {cells.map((cell) => (
        <div key={cell.label} className={`stat-cell${cell.tone ? ` is-${cell.tone}` : ""}`}>
          <span>{cell.label}</span>
          <strong style={cell.tone ? { color: `var(--${cell.tone})` } : undefined}>{cell.value}</strong>
        </div>
      ))}
    </div>
  );
}

function AdminHead({
  title,
  description,
  onMore,
  actions,
}: {
  title: string;
  description: string;
  onMore: () => void;
  actions: ReactNode;
}) {
  return (
    <div className="page-head admin-head">
      <div className="admin-head-main">
        <div className="admin-eyebrow">
          <span className="admin-eyebrow-glyph">{SPARK}</span>
          扩展中心 · 智能管理
        </div>
        <div className="admin-title-line">
          <h1>{title}</h1>
          <span className="admin-scope"><i></i>租户级</span>
        </div>
        <p>{description}</p>
      </div>
      <div className="actions admin-actions">
        <button className="btn ghost" type="button" onClick={onMore}>← 返回</button>
        {actions}
      </div>
    </div>
  );
}

function ComputerUseNotice() {
  return (
    <p className="admin-hint">
      <strong>电脑操作：</strong>macOS 使用系统辅助功能；Windows/Linux 需安装 agent-desktop 并在设备运行环境中可执行。依赖应用提供可访问性控件树；不可访问的自绘界面无法按控件操作。点击、输入、按键、滚动与切换前台都会逐次请求审批。
    </p>
  );
}

/**
 * 本地设备。
 *
 * 覆盖注册、改名、授权覆盖、吊销/恢复、一次性令牌与调用明细。
 * 运行时连接（启动/停止本地 agent）依赖 Tauri 侧的后台进程生命周期，
 * 仍留在经典入口，本页只呈现状态占位。
 */
export function DevicesPage() {
  const [list, setList] = useState<DeviceListResponse | null>(null);
  const [tools, setTools] = useState<ToolDefinition[]>([]);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<DeviceFilter>("all");
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<{ id: string; kind: "rename" | "caps" } | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [requests, setRequests] = useState<DeviceRequestItem[]>([]);
  const [requestsLoading, setRequestsLoading] = useState(false);
  const [requestStatus, setRequestStatus] = useState("");
  const [token, setToken] = useState<{ deviceId: string; token: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const searchRef = useRef<HTMLInputElement | null>(null);
  const confirm = useConfirm();

  const load = useCallback(async (alive: () => boolean = () => true) => {
    try {
      const [devices, toolList] = await Promise.all([
        client.request<DeviceListResponse>("/devices"),
        client.request<ToolDefinition[]>("/tools"),
      ]);
      if (!alive()) return;
      setList(devices);
      setTools(toolList);
      setError(null);
    } catch (cause) {
      if (alive()) setError(messageOf(cause));
    }
  }, []);

  const loadRequests = useCallback(async (deviceId: string, status: string) => {
    setRequestsLoading(true);
    try {
      const payload = await client.request<{ requests: DeviceRequestItem[] }>(
        `/devices/${encodeURIComponent(deviceId)}/requests?limit=50${status ? `&status=${status}` : ""}`,
      );
      setRequests(payload.requests ?? []);
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setRequestsLoading(false);
    }
  }, []);

  useEffect(() => {
    let live = true;
    void load(() => live);
    return () => {
      live = false;
    };
  }, [load]);

  async function patchDevice(id: string, body: Record<string, unknown>, label: string) {
    setBusy(id);
    try {
      await client.request(`/devices/${encodeURIComponent(id)}`, { method: "PATCH", body });
      toast(label, "ok");
      await load();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function submitRegister(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const text = (key: string) => String(data.get(key) ?? "").trim();
    const name = text("name");
    if (!name) {
      toast("请填写设备名称", "warn");
      return;
    }
    try {
      setBusy("register");
      const created = await client.request<{ id: string; token?: string }>("/devices", {
        method: "POST",
        body: {
          name,
          platform: text("platform"),
          workspace: text("workspace"),
          capabilities: data.getAll("capability").map(String),
        },
      });
      setFormOpen(false);
      toast("设备已注册", "ok");
      if (created.token) setToken({ deviceId: created.id, token: created.token });
      await load();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function submitRename(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const text = (key: string) => String(data.get(key) ?? "").trim();
    const id = text("device_id");
    if (!id) return;
    await patchDevice(
      id,
      { name: text("name"), platform: text("platform"), workspace: text("workspace") },
      "设备信息已更新",
    );
    setEditing(null);
  }

  async function submitCaps(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const id = String(data.get("device_id") ?? "").trim();
    if (!id) return;
    try {
      setBusy(id);
      await client.request(`/devices/${encodeURIComponent(id)}/capabilities`, {
        method: "PUT",
        body: { capabilities: data.getAll("capability").map(String) },
      });
      toast("授权已更新，设备需要重连生效", "ok");
      setEditing(null);
      await load();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function purgeDevice(device: DeviceItem) {
    if (busy) return;
    const ok = await confirm({
      title: `永久删除「${device.name}」？`,
      body: "设备、能力授权与全部调用审计都会被删除，无法恢复。若只想断开连接并保留审计，请改用「吊销」。",
      confirmLabel: "永久删除",
      tone: "danger",
    });
    if (!ok) return;
    setBusy(device.id);
    try {
      await client.request(`/devices/${encodeURIComponent(device.id)}/purge`, { method: "DELETE" });
      toast("设备已永久删除", "ok");
      if (selectedId === device.id) {
        setSelectedId(null);
        setRequests([]);
      }
      if (token?.deviceId === device.id) setToken(null);
      await load();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  function refresh() {
    void load();
  }

  function applySearch() {
    setQuery(searchRef.current?.value ?? "");
  }

  function openRequests(id: string) {
    setSelectedId(id);
    void loadRequests(id, requestStatus);
  }

  function selectRequestStatus(status: string) {
    setRequestStatus(status);
    if (selectedId) void loadRequests(selectedId, status);
  }

  function requestToken(id: string) {
    setBusy(id);
    void client
      .request<{ token: string }>(`/devices/${encodeURIComponent(id)}/token`, { method: "POST" })
      .then((result) => setToken({ deviceId: id, token: result.token }))
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setBusy(null));
  }

  function approve(id: string) {
    setBusy(id);
    void client
      .request(`/devices/${encodeURIComponent(id)}/approve`, { method: "POST" })
      .then(() => load())
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setBusy(null));
  }

  function copyToken() {
    if (!token) return;
    const clipboard = navigator.clipboard;
    if (!clipboard) {
      toast("当前环境不支持剪贴板", "warn");
      return;
    }
    void clipboard
      .writeText(token.token)
      .then(() => toast("令牌已复制", "ok"))
      .catch((cause: unknown) => toast(messageOf(cause), "error"));
  }

  function autoRegister() {
    toast("自动注册本机依赖本地工作区扫描，当前页暂不提供；请手动注册设备。", "info");
  }

  const devices: DeviceItem[] = list?.devices ?? [];
  const gateway = list?.gateway ?? "ok";
  const keyword = query.trim().toLowerCase();
  const visible = devices.filter((device) => {
    const matches = keyword.length === 0
      || `${device.name} ${device.platform} ${device.workspace}`.toLowerCase().includes(keyword);
    if (!matches) return false;
    if (filter === "revoked") return device.status === "revoked";
    if (filter === "online") return device.status !== "revoked" && device.online === true;
    if (filter === "offline") return device.status !== "revoked" && device.online !== true;
    return true;
  });
  const onlineCount = devices.filter((device) => device.status !== "revoked" && device.online === true).length;
  const revoked = devices.filter((device) => device.status === "revoked").length;
  const pending = devices.filter((device) => device.status === "pending").length;
  const deviceTools = tools.filter((tool) => tool.transport === "device" && tool.enabled);
  const hasComputerUse = deviceTools.some((tool) => tool.name.startsWith("computer_"));
  const hasLocalRunCommand = deviceTools.some((tool) => tool.name === "local_run_command");

  function renderDeviceRow(device: DeviceItem) {
    const online = onlineMeta(device, gateway);
    const isRevoked = device.status === "revoked";
    const isPending = device.status === "pending";
    const working = busy === device.id;
    const editingKind = editing?.id === device.id ? editing.kind : null;

    return (
      <div key={device.id} className="admin-block">
        <div className="admin-row">
          <div className="admin-row-main">
            <div className="task-name">
              {device.name} <span className="admin-version">{device.platform || "未知平台"}</span>
            </div>
            <div className="task-sub mono">{device.workspace || "未填写工作区"}</div>
            <div className="admin-meta">
              <span className={`chip${online.tone ? ` ${online.tone}` : ""}`}>{online.label}</span>
              <span className="chip">{device.capabilities.length} 项能力授权</span>
              <span className="chip">最近在线 {fmtTime(device.last_seen_at)}</span>
              <span className="chip">注册 {fmtTime(device.created_at)}</span>
            </div>
            {device.capabilities.length > 0 ? (
              <div className="admin-caps">
                {device.capabilities.map((cap) => (
                  <span key={cap} className="chip brand">{cap}</span>
                ))}
              </div>
            ) : (
              <div className="task-sub">没有任何工具能力，设备无法被调用。</div>
            )}
            {isPending ? (
              <div className="task-sub">待批准的设备无法完成网关握手：核对工作区与能力清单后点「批准配对」。</div>
            ) : null}
          </div>
          <div className="admin-row-actions">
            <button className="btn sm" type="button" onClick={() => openRequests(device.id)}>调用明细</button>
            {isRevoked ? (
              <>
                <button className="btn sm" type="button" disabled={working} onClick={() => void patchDevice(device.id, { status: "active" }, "设备已恢复")}>重新启用</button>
                <button className="btn sm danger" type="button" disabled={working} onClick={() => void purgeDevice(device)}>删除</button>
              </>
            ) : isPending ? (
              <>
                <button className="btn sm" type="button" onClick={() => setEditing({ id: device.id, kind: "rename" })}>改名</button>
                <button className="btn sm" type="button" onClick={() => setEditing({ id: device.id, kind: "caps" })}>授权</button>
                <button className="btn sm primary" type="button" disabled={working} onClick={() => approve(device.id)}>批准配对</button>
                <button className="btn sm danger" type="button" disabled={working} onClick={() => void patchDevice(device.id, { status: "revoked" }, "已拒绝该设备")}>拒绝</button>
              </>
            ) : (
              <>
                <button className="btn sm" type="button" disabled={working} onClick={() => requestToken(device.id)}>配对令牌</button>
                <button className="btn sm" type="button" onClick={() => setEditing({ id: device.id, kind: "rename" })}>改名</button>
                <button className="btn sm" type="button" onClick={() => setEditing({ id: device.id, kind: "caps" })}>授权</button>
                <button className="btn sm danger" type="button" disabled={working} onClick={() => void patchDevice(device.id, { status: "revoked" }, "设备已吊销")}>吊销</button>
              </>
            )}
          </div>
        </div>
        {editingKind === "rename" ? (
          <form className="admin-form admin-inline-form" onSubmit={(event) => void submitRename(event)}>
            <input type="hidden" name="device_id" value={device.id} />
            <label>名称<input name="name" required maxLength={120} defaultValue={device.name} /></label>
            <label>平台<input name="platform" maxLength={40} defaultValue={device.platform} placeholder="macOS / Windows / Linux" /></label>
            <label>工作区<input name="workspace" maxLength={2000} defaultValue={device.workspace} placeholder="/Users/me/project" /></label>
            <div className="admin-form-actions">
              <button className="btn" type="button" onClick={() => setEditing(null)}>取消</button>
              <button className="btn primary" type="submit">保存</button>
            </div>
          </form>
        ) : null}
        {editingKind === "caps" ? (
          <form className="admin-form admin-inline-form" onSubmit={(event) => void submitCaps(event)}>
            <input type="hidden" name="device_id" value={device.id} />
            <div className="span-2">
              <span className="admin-field-label">授权能力（覆盖式，保存后会主动断开在线连接并要求重新握手）</span>
              {deviceTools.length === 0 ? (
                <p className="admin-hint">当前租户还没有 transport=device 且启用的工具。</p>
              ) : (
                <>
                  <div className="admin-checks">
                    {deviceTools.map((tool) => (
                      <label key={tool.name} className="admin-check">
                        <input type="checkbox" name="capability" value={tool.name} defaultChecked={device.capabilities.includes(tool.name)} /> {tool.name}
                      </label>
                    ))}
                  </div>
                  {hasComputerUse ? <ComputerUseNotice /> : null}
                  {hasLocalRunCommand ? (
                    <p className="admin-hint"><strong>命令执行：</strong>在该设备工作区内运行；macOS 上受 Seatbelt 沙箱约束，写操作只允许落在工作区与临时目录；每次调用仍需审批。</p>
                  ) : null}
                </>
              )}
            </div>
            <div className="admin-form-actions">
              <button className="btn" type="button" onClick={() => setEditing(null)}>取消</button>
              <button className="btn primary" type="submit">保存授权</button>
            </div>
          </form>
        ) : null}
      </div>
    );
  }

  function renderRuntime() {
    if (!nativeWorkspace) {
      return (
        <section className="panel admin-form-panel">
          <div className="panel-head"><h2>本机反向连接</h2><span className="more">仅桌面端可用</span></div>
          <div className="panel-body">
            <p className="admin-hint">浏览器预览不会建立设备连接；请在 Pegasus 应用中使用。</p>
          </div>
        </section>
      );
    }

    const connectable = devices.filter((item) => item.status === "active" && item.capabilities.length > 0);
    const pendingCount = devices.filter((item) => item.status === "pending").length;
    return (
      <section className="panel admin-form-panel">
        <div className="panel-head"><h2>本机反向连接</h2><span className="more">出站连接，无需公网 IP</span></div>
        <div className="panel-body">
          <p className="admin-hint">选择一台已授权设备，桌面应用会主动连到云端设备网关；手机端随后可以调用这台机器的只读工具或经审批的受控命令。</p>
          <p className="admin-hint">本页只管理注册与授权；启动本地运行时仍在经典界面</p>
          {pendingCount > 0 ? <p className="admin-hint">有 {pendingCount} 台设备等待批准配对，批准后才能连接。</p> : null}
          {connectable.length === 0 ? (
            <p className="admin-hint">还没有已授权能力的设备；先在上方注册并勾选能力。</p>
          ) : (
            <p className="admin-hint">连接状态：未连接；启动与停止仍由经典界面的本地运行时负责，本页只呈现状态占位。</p>
          )}
          <p className="admin-hint">设备工作区为空或目录不存在时连接会失败；令牌只在本次连接中使用，不写入磁盘。</p>
        </div>
      </section>
    );
  }

  const selectedDevice = devices.find((item) => item.id === selectedId);
  const tokenDevice = devices.find((item) => item.id === token?.deviceId);

  return (
    <section className="view active" data-panel="devices">
      <AdminHead
        title="本地设备"
        description="注册本机运行时，覆盖式授权工具能力，查看网关下发的调用明细。"
        onMore={() => goBack("more")}
        actions={(
          <>
            <button className="btn" type="button" onClick={refresh}>刷新</button>
            <button className="btn" type="button" onClick={autoRegister}>自动注册本机</button>
            <button className="btn primary" type="button" onClick={() => setFormOpen((open) => !open)}>＋ 注册设备</button>
          </>
        )}
      />

      {error ? <div className="io-block danger admin-error">{error}</div> : null}
      {gateway === "unreachable" ? (
        <div className="io-block danger admin-error">设备网关不可达：无法判断在线状态，注册与授权仍会写库，但要等网关恢复后设备才能连上。</div>
      ) : null}

      {devices.length === 0 ? (
        <Insight text="还没有设备：点右上角「自动注册本机」用当前工作区一键提交配对，或手动注册后复制一次性令牌；设备网关完成配对后才能连接。" />
      ) : gateway === "unreachable" ? (
        <Insight text="网关不可达，在线状态暂时不可信；恢复后设备会自动重连，无需重新注册。" tone="warn" />
      ) : (
        <Insight text={`${onlineCount} 台设备在线，${pending} 台待批准，${revoked} 台已吊销；授权是覆盖式，保存后立即生效。`} tone={onlineCount > 0 ? "ok" : "warn"} />
      )}

      <Stats cells={[
        { label: "设备", value: devices.length },
        { label: "在线", value: onlineCount, tone: "ok" },
        { label: "待批准", value: pending },
        { label: "已吊销", value: revoked },
        { label: "网关", value: gateway === "ok" ? "可达" : "不可达", tone: gateway === "ok" ? "ok" : "danger" },
      ]} />

      {renderRuntime()}

      {formOpen ? (
        <section className="panel admin-form-panel">
          <div className="panel-head">
            <h2>注册本地设备</h2>
            <button className="more" type="button" onClick={() => setFormOpen(false)}>收起</button>
          </div>
          <form className="admin-form" onSubmit={(event) => void submitRegister(event)}>
            <label>名称<input name="name" required maxLength={120} placeholder="我的 MacBook" /></label>
            <label>平台<input name="platform" maxLength={40} placeholder="macOS" /></label>
            <label className="span-2">工作区<input name="workspace" maxLength={2000} placeholder="/Users/me/Documents/project" /></label>
            <div className="span-2">
              <span className="admin-field-label">授权能力（至少一项）</span>
              {deviceTools.length === 0 ? (
                <p className="admin-hint">还没有 transport=device 的工具；先在 MCP 市场或后端定义本地只读工具。</p>
              ) : (
                <>
                  <div className="admin-checks">
                    {deviceTools.map((tool) => (
                      <label key={tool.name} className="admin-check">
                        <input type="checkbox" name="capability" value={tool.name} /> {tool.name} <span className="admin-hint">{tool.description}</span>
                      </label>
                    ))}
                  </div>
                  {hasComputerUse ? <ComputerUseNotice /> : null}
                  {hasLocalRunCommand ? (
                    <p className="admin-hint"><strong>命令执行：</strong>默认不勾选。勾选后该设备可在工作区内执行 Agent 规划的命令，每一条都必须审批；macOS 上命令受 Seatbelt 沙箱约束，写操作只允许落在工作区与临时目录。</p>
                  ) : null}
                </>
              )}
            </div>
            <div className="admin-form-actions">
              <button className="btn" type="button" onClick={() => setFormOpen(false)}>取消</button>
              <button className="btn primary" type="submit">提交配对请求</button>
            </div>
            <p className="admin-hint">令牌只在提交时返回一次，请立即填入本地运行时；提交后设备处于待批准状态，管理员批准之前无法握手。</p>
          </form>
        </section>
      ) : null}

      {token ? (
        <section className="panel admin-token-panel">
          <div className="panel-head">
            <h2>配对信息 · {tokenDevice?.name ?? "本地设备"}</h2>
            <button className="more" type="button" onClick={() => setToken(null)}>关闭</button>
          </div>
          <div className="panel-body">
            <dl className="kv two">
              <dt>设备 ID</dt><dd className="mono">{token.deviceId}</dd>
              <dt>令牌</dt><dd className="mono admin-token">{token.token}</dd>
            </dl>
            <div className="admin-row-actions">
              <button className="btn sm" type="button" onClick={copyToken}>复制令牌</button>
            </div>
            <p className="admin-hint">
              {"本地运行时启动参数：--gateway ws://127.0.0.1:8110/device/ws --tenant <tenant> --device-id <上方 ID> --token <上方令牌>"}
            </p>
          </div>
        </section>
      ) : null}

      <div className="admin-stack">
        <Panel title="设备列表" more={`显示 ${visible.length} / ${devices.length}`}>
          <div className="admin-toolbar">
            <input id="dev-search" className="admin-search" defaultValue={query} ref={searchRef} placeholder="搜索名称、平台或工作区" />
            <button className="btn sm" type="button" onClick={applySearch}>搜索</button>
          </div>
          <div className="tabs admin-tabs">
            {FILTERS.map((tab) => (
              <button
                key={tab.id}
                className={`tab${tab.id === filter ? " active" : ""}`}
                type="button"
                onClick={() => setFilter(tab.id)}
              >
                {tab.label}
              </button>
            ))}
          </div>
          {visible.length === 0 ? (
            <EmptyState
              title={devices.length === 0 ? "还没有注册设备" : "没有匹配的设备"}
              hint={devices.length === 0 ? "注册后把 device_id 与令牌填入本地运行时" : "换个关键词或筛选条件"}
            />
          ) : (
            <div className="admin-list">{visible.map((device) => renderDeviceRow(device))}</div>
          )}
        </Panel>

        {selectedDevice ? (
          <section className="panel">
            <div className="panel-head">
              <h2>调用明细 · {selectedDevice.name}</h2>
              <span className="more">网关下发审计，只读</span>
            </div>
            <div className="panel-body">
              <div className="tabs admin-tabs">
                {REQUEST_FILTERS.map((tab) => (
                  <button
                    key={tab.id || "all"}
                    className={`tab${tab.id === requestStatus ? " active" : ""}`}
                    type="button"
                    onClick={() => selectRequestStatus(tab.id)}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
              {requestsLoading ? (
                <div className="muted-box">正在读取调用明细……</div>
              ) : requests.length === 0 ? (
                <EmptyState title="还没有下发记录" hint="Agent 调用这台设备上的工具后，这里会出现参数、结果大小与耗时" />
              ) : (
                <table className="tbl admin-table">
                  <thead><tr><th>工具</th><th>状态</th><th>参数</th><th>结果</th><th>耗时</th><th>时间</th></tr></thead>
                  <tbody>
                    {requests.map((request) => (
                      <tr key={request.id}>
                        <td className="mono">{request.tool_name}</td>
                        <td><DeviceRequestChip status={request.status} /></td>
                        <td><JsonBlock value={request.arguments} limit={180} /></td>
                        <td>{request.error ? <div className="io-block danger">{request.error}</div> : `${request.result_bytes} B`}</td>
                        <td className="num">{request.duration_ms === null ? "—" : `${request.duration_ms} ms`}</td>
                        <td>{fmtTime(request.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              <p className="admin-hint">当前显示最近 {requests.length} 条{requestStatus ? `「${requestStatus}」` : ""}记录。</p>
            </div>
          </section>
        ) : null}
      </div>

      <p className="table-foot">设备通道仍只读；吊销是软删除，保留调用审计；删除用于已吊销设备，会连同授权与调用记录一起移除。调用明细只展示最近 50 条。</p>
    </section>
  );
}
