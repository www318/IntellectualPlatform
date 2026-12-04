import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";

import type { DeviceItem, DeviceListResponse } from "../../types";
import { toast } from "../../ui";
import {
  defaultWorkspace,
  localMcp,
  localMcpAvailable,
  publishCatalog,
  runtimeStatus,
  startRuntime,
  stopRuntime,
  type CatalogService,
  type LocalMcpConfig,
  type LocalMcpState,
  type LocalMcpStatus,
  type RuntimeStatus,
} from "../../local-mcp";
import { api } from "../../api";
import { API_ORIGIN, client } from "../api";
import { useConfirm } from "../confirm";
import { goBack } from "../router";

const STATE_META: Record<LocalMcpState, { label: string; tone: string }> = {
  stopped: { label: "未启动", tone: "" },
  starting: { label: "启动中", tone: "warn" },
  initializing: { label: "初始化", tone: "warn" },
  ready: { label: "就绪", tone: "ok" },
  stopping: { label: "停止中", tone: "warn" },
  error: { label: "错误", tone: "danger" },
  backoff: { label: "重连中", tone: "warn" },
};

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function slug(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

function envText(env: Record<string, string>): string {
  return Object.entries(env)
    .map(([key, value]) => `${key}=${value}`)
    .join("\n");
}

function StateChip({ state }: { state: LocalMcpState | null }) {
  const meta = STATE_META[state ?? "stopped"];
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
}

function Panel({
  title,
  more,
  children,
}: {
  title: string;
  more?: ReactNode;
  children: ReactNode;
}) {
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

/**
 * 本地 MCP。
 *
 * 配置与子进程只在本机：这一页负责编辑启动配置、启停服务、查看日志，并把
 * 已发现的工具目录发布给服务端；发布依赖本机运行时与设备网关的连接。
 */
export function LocalMcpPage() {
  const [configs, setConfigs] = useState<LocalMcpConfig[]>([]);
  const [statuses, setStatuses] = useState<Record<string, LocalMcpStatus>>({});
  const [catalog, setCatalog] = useState<CatalogService[]>([]);
  const [runtime, setRuntime] = useState<RuntimeStatus>({ running: false, device_id: null });
  const [devices, setDevices] = useState<DeviceItem[]>([]);
  const [devicesError, setDevicesError] = useState<string | null>(null);
  const [deviceId, setDeviceId] = useState("");
  const [workspace, setWorkspace] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<LocalMcpConfig | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [logsFor, setLogsFor] = useState<string | null>(null);
  const [logs, setLogs] = useState<string[]>([]);
  const [published, setPublished] = useState<string | null>(null);
  const confirm = useConfirm();

  const load = useCallback(async () => {
    if (!localMcpAvailable) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const [configList, statusList, catalogList, runtimeState] = await Promise.all([
        localMcp.services(),
        localMcp.status(),
        localMcp.catalog(),
        runtimeStatus(),
      ]);
      setConfigs(configList);
      setStatuses(Object.fromEntries(statusList.map((item) => [item.id, item])));
      setCatalog(catalogList);
      setRuntime(runtimeState);
      setError(null);
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setLoading(false);
    }
  }, []);

  const loadDevices = useCallback(async () => {
    try {
      const list = await client.request<DeviceListResponse>("/devices");
      const active = list.devices.filter((item) => item.status === "active");
      setDevices(active);
      setDevicesError(null);
      setDeviceId((previous) => previous || active[0]?.id || "");
    } catch (cause) {
      setDevicesError(messageOf(cause));
    }
  }, []);

  useEffect(() => {
    if (!localMcpAvailable) {
      setLoading(false);
      return;
    }
    void load();
    void loadDevices();
    void defaultWorkspace()
      .then((path) => setWorkspace((previous) => previous || path))
      .catch(() => undefined);
  }, [load, loadDevices]);

  const toolCount = useMemo(
    () => catalog.reduce((total, service) => total + service.tools.length, 0),
    [catalog],
  );

  function openCreate() {
    setEditing(null);
    setFormOpen(true);
  }

  function openEdit(config: LocalMcpConfig) {
    setEditing(config);
    setFormOpen(true);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const text = (key: string) => String(data.get(key) ?? "").trim();
    const name = text("name");
    const id = text("id") || slug(name);
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(id)) {
      toast("服务 ID 只能包含字母、数字、点、下划线和短横线", "warn");
      return;
    }
    const command = text("command");
    if (!command) {
      toast("请填写可执行文件路径", "warn");
      return;
    }
    const env: Record<string, string> = {};
    for (const raw of text("env").split("\n")) {
      const line = raw.trim();
      if (!line || line.startsWith("#")) continue;
      const index = line.indexOf("=");
      if (index <= 0) {
        toast(`环境变量格式应为 KEY=VALUE：${line}`, "warn");
        return;
      }
      env[line.slice(0, index).trim()] = line.slice(index + 1);
    }
    const config: LocalMcpConfig = {
      id,
      name: name || id,
      command,
      args: text("args")
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean),
      cwd: text("cwd") || null,
      env,
      enabled: data.get("enabled") === "on",
    };
    setBusy("save");
    try {
      // 修改已启动的服务时必须先停止：进程持有的是旧配置。
      if (editing && statuses[editing.id]) {
        await localMcp.stop(editing.id).catch(() => undefined);
      }
      await localMcp.configure(config);
      toast("配置已保存；启动后才会运行子进程", "ok");
      setFormOpen(false);
      setEditing(null);
      await load();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function start(config: LocalMcpConfig) {
    setBusy(config.id);
    try {
      await localMcp.start(config);
      toast(`已启动 ${config.name}`, "ok");
      await load();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function stop(config: LocalMcpConfig) {
    setBusy(config.id);
    try {
      await localMcp.stop(config.id);
      toast(`已停止 ${config.name}`, "ok");
      if (logsFor === config.id) setLogsFor(null);
      await load();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function forget(config: LocalMcpConfig) {
    const ok = await confirm({
      title: `删除「${config.name}」？`,
      body: "本机配置会被删除，运行中的子进程会停止；服务端已登记的工具需要重新发布目录后才会移除。",
      confirmLabel: "删除配置",
      tone: "danger",
    });
    if (!ok) return;
    setBusy(config.id);
    try {
      await localMcp.forget(config.id);
      toast("已删除本地配置", "ok");
      if (logsFor === config.id) setLogsFor(null);
      await load();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function showLogs(id: string) {
    if (logsFor === id) {
      setLogsFor(null);
      return;
    }
    setLogsFor(id);
    setLogs([]);
    try {
      setLogs(await localMcp.logs(id));
    } catch {
      setLogs([]);
    }
  }

  async function connectRuntime() {
    if (!deviceId) {
      toast("先选择一台已批准且已授权能力的设备", "warn");
      return;
    }
    if (!workspace.trim()) {
      toast("请填写工作区目录", "warn");
      return;
    }
    setBusy("connect");
    try {
      const [me, token, discovered] = await Promise.all([
        api.me(),
        client.request<{ token: string }>(`/devices/${encodeURIComponent(deviceId)}/token`, {
          method: "POST",
        }),
        localMcp.catalog().catch(() => [] as CatalogService[]),
      ]);
      const snapshot = await client.request<{ revision: number }>(
        `/devices/${encodeURIComponent(deviceId)}/tool-catalog`,
      );
      const services = discovered.filter((service) => service.tools.length > 0);
      const gateway = `${API_ORIGIN.replace(/^https:/, "wss:").replace(/^http:/, "ws:")}/device/ws`;
      const status = await startRuntime({
        gateway,
        tenant_id: me.tenant_id,
        device_id: deviceId,
        token: token.token,
        workspace: workspace.trim(),
        catalog:
          services.length > 0
            ? { revision: Number(snapshot.revision ?? 0) + 1, services }
            : null,
      });
      setRuntime(status);
      toast("本地运行时已开始连接设备网关", "ok");
      await load();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function disconnectRuntime() {
    setBusy("disconnect");
    try {
      await stopRuntime();
      setRuntime({ running: false, device_id: null });
      toast("本地运行时已停止", "ok");
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function publish() {
    setBusy("publish");
    try {
      const discovered = await localMcp.catalog();
      const services = discovered.filter((service) => service.tools.length > 0);
      if (services.length === 0) {
        toast("还没有发现工具：先启动服务并确认 tools/list 成功", "warn");
        return;
      }
      const state = await runtimeStatus();
      if (!state.running || !state.device_id) {
        toast("本地运行时尚未连接；先连接设备运行时再发布", "warn");
        return;
      }
      const snapshot = await client.request<{ revision: number }>(
        `/devices/${encodeURIComponent(state.device_id)}/tool-catalog`,
      );
      const ack = await publishCatalog({
        revision: Number(snapshot.revision ?? 0) + 1,
        services,
      });
      setPublished(
        `已发布修订 ${ack.revision}：新增 ${ack.added.length}，更新 ${ack.updated.length}，移除 ${ack.removed.length}`,
      );
      toast("目录已发布", "ok");
      await load();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  function renderForm() {
    return (
      <section className="panel admin-form-panel">
        <div className="panel-head">
          <h2>{editing ? "编辑本地 MCP 服务" : "新增本地 MCP 服务"}</h2>
          <button className="more" type="button" onClick={() => setFormOpen(false)}>
            收起
          </button>
        </div>
        <form className="admin-form" key={editing?.id ?? "new"} onSubmit={(event) => void submit(event)}>
          <label>
            服务 ID
            <input
              name="id"
              defaultValue={editing?.id ?? ""}
              readOnly={Boolean(editing)}
              placeholder="local-files"
            />
          </label>
          <label>
            显示名称
            <input name="name" required defaultValue={editing?.name ?? ""} placeholder="本地文件服务" />
          </label>
          <label className="span-2">
            启动命令（可执行文件路径）
            <input
              name="command"
              required
              defaultValue={editing?.command ?? ""}
              placeholder="/usr/local/bin/mcp-server"
            />
          </label>
          <label className="span-2">
            参数（每行一个，不经过 shell）
            <textarea name="args" rows={4} defaultValue={editing?.args.join("\n") ?? ""} placeholder="--stdio" />
          </label>
          <label className="span-2">
            工作目录
            <input name="cwd" defaultValue={editing?.cwd ?? ""} placeholder="/Users/me/project（可留空）" />
          </label>
          <label className="span-2">
            环境变量（每行 KEY=VALUE）
            <textarea
              name="env"
              rows={4}
              defaultValue={editing ? envText(editing.env) : ""}
              placeholder="LOG_LEVEL=debug"
            />
          </label>
          <label className="admin-check">
            <input type="checkbox" name="enabled" defaultChecked={editing?.enabled ?? true} /> 启用
          </label>
          <div className="admin-form-actions">
            <button className="btn" type="button" onClick={() => setFormOpen(false)}>
              取消
            </button>
            <button className="btn primary" type="submit" disabled={busy === "save"}>
              保存配置
            </button>
          </div>
          <p className="admin-hint">
            保存只写入本机配置文件，不会自动启动进程；启动后才执行 initialize 与 tools/list。
            子进程以当前用户权限运行，工作目录不等于沙箱。
          </p>
        </form>
      </section>
    );
  }

  function renderRow(config: LocalMcpConfig) {
    const status = statuses[config.id] ?? null;
    const state = status?.state ?? "stopped";
    const running = state === "ready" || state === "starting" || state === "initializing";
    const working = busy === config.id;
    return (
      <div className="admin-block" key={config.id}>
        <div className="admin-row">
          <div className="admin-row-main">
            <div className="task-name">
              {config.name} <span className="admin-version">{config.id}</span>
            </div>
            <div className="task-sub mono">{config.command}</div>
            <div className="admin-meta">
              <StateChip state={state} />
              <span className={`chip${config.enabled ? " ok" : ""}`}>
                {config.enabled ? "已启用" : "已停用"}
              </span>
              <span className="chip">{status?.tools.length ?? 0} 个工具</span>
              {config.args.length > 0 ? <span className="chip">{config.args.length} 个参数</span> : null}
              {config.cwd ? <span className="chip">工作目录已设置</span> : null}
            </div>
            {status?.last_error ? (
              <div className="task-sub">最近错误：{status.last_error}</div>
            ) : null}
          </div>
          <div className="admin-row-actions">
            {running ? (
              <button className="btn sm" type="button" disabled={working} onClick={() => void stop(config)}>
                停止
              </button>
            ) : (
              <button
                className="btn sm primary"
                type="button"
                disabled={working || !config.enabled}
                onClick={() => void start(config)}
              >
                启动
              </button>
            )}
            <button className="btn sm" type="button" onClick={() => void showLogs(config.id)}>
              {logsFor === config.id ? "收起日志" : "日志"}
            </button>
            <button className="btn sm" type="button" onClick={() => openEdit(config)}>
              编辑
            </button>
            <button className="btn sm danger" type="button" disabled={working} onClick={() => void forget(config)}>
              删除
            </button>
          </div>
        </div>
        {logsFor === config.id ? (
          <pre className="admin-json">{logs.length > 0 ? logs.join("\n") : "（暂无 stderr 日志）"}</pre>
        ) : null}
      </div>
    );
  }

  function renderRuntime() {
    return (
      <Panel
        title="运行时连接"
        more={runtime.running ? `已连接${runtime.device_id ? ` · ${runtime.device_id}` : ""}` : "未连接"}
      >
        <div className="panel-body">
          {runtime.running ? (
            <>
              <p className="admin-hint">
                本地工具调用与目录发布都走这条出站连接；停止后服务端不会再向这台机器下发本地工具。
              </p>
              <div className="admin-row-actions">
                <button
                  className="btn sm danger"
                  type="button"
                  disabled={busy === "disconnect"}
                  onClick={() => void disconnectRuntime()}
                >
                  断开运行时
                </button>
              </div>
            </>
          ) : (
            <>
              <div className="admin-toolbar">
                <select
                  className="admin-select"
                  value={deviceId}
                  aria-label="选择已批准设备"
                  onChange={(event) => setDeviceId(event.target.value)}
                >
                  {devices.length === 0 ? <option value="">没有已批准的设备</option> : null}
                  {devices.map((device) => (
                    <option key={device.id} value={device.id}>
                      {device.name} · {device.capabilities.length} 项能力
                    </option>
                  ))}
                </select>
                <input
                  className="admin-search"
                  value={workspace}
                  aria-label="工作区目录"
                  placeholder="/Users/me/project"
                  onChange={(event) => setWorkspace(event.target.value)}
                />
                <button
                  className="btn sm primary"
                  type="button"
                  disabled={busy === "connect" || devices.length === 0}
                  onClick={() => void connectRuntime()}
                >
                  连接设备运行时
                </button>
              </div>
              <p className="admin-hint">
                运行时主动出站连接设备网关；设备令牌只在本机内存中使用，不写入磁盘。需要管理员权限读取设备列表。
              </p>
              {devicesError ? (
                <div className="io-block danger admin-error">无法读取设备列表：{devicesError}</div>
              ) : null}
            </>
          )}
        </div>
      </Panel>
    );
  }

  if (!localMcpAvailable) {
    return (
      <section className="view active" data-panel="local-mcp">
        <div className="page-head">
          <div>
            <h1>本地 MCP</h1>
            <p>配置本机 MCP 子进程，并把工具目录发布给服务端。</p>
          </div>
          <div className="actions">
            <button className="btn ghost" type="button" onClick={() => goBack("more")}>
              ← 返回
            </button>
          </div>
        </div>
        <section className="panel admin-form-panel">
          <div className="panel-head">
            <h2>仅桌面端可用</h2>
            <span className="more">浏览器预览没有本机命令</span>
          </div>
          <div className="panel-body">
            <p className="admin-hint">
              本地 MCP 需要启动本机子进程并读取本机配置；请在 Pegasus 桌面端应用中使用此页面。
            </p>
          </div>
        </section>
      </section>
    );
  }

  return (
    <section className="view active" data-panel="local-mcp">
      <div className="page-head admin-head">
        <div className="admin-head-main">
          <div className="admin-eyebrow">扩展中心 · 本机能力</div>
          <div className="admin-title-line">
            <h1>本地 MCP</h1>
            <span className="admin-scope">
              <i />
              仅本机
            </span>
          </div>
          <p>配置本机 MCP 子进程（命令、参数、工作目录与环境变量），启停服务并发布工具目录。</p>
        </div>
        <div className="actions admin-actions">
          <button className="btn ghost" type="button" onClick={() => goBack("more")}>
            ← 返回
          </button>
          <button className="btn" type="button" onClick={() => void load()}>
            刷新
          </button>
          <button className="btn primary" type="button" onClick={openCreate}>
            ＋ 新增服务
          </button>
        </div>
      </div>

      {error ? <div className="io-block danger admin-error">{error}</div> : null}

      <div className="stat-row admin-stats">
        <div className="stat-cell">
          <span>本地服务</span>
          <strong>{configs.length}</strong>
        </div>
        <div className="stat-cell">
          <span>运行中</span>
          <strong>{Object.values(statuses).filter((item) => item.state === "ready").length}</strong>
        </div>
        <div className="stat-cell">
          <span>已发现工具</span>
          <strong>{toolCount}</strong>
        </div>
        <div className="stat-cell">
          <span>运行时</span>
          <strong style={{ color: runtime.running ? "var(--ok)" : undefined }}>
            {runtime.running ? "已连接" : "未连接"}
          </strong>
        </div>
      </div>

      {renderRuntime()}

      {formOpen ? renderForm() : null}

      <Panel title="本地 MCP 服务" more={`${configs.length} 个`}>
        {loading && configs.length === 0 ? (
          <div className="panel-body muted-box">正在读取本机配置……</div>
        ) : configs.length === 0 ? (
          <div className="empty">
            <strong>还没有本地 MCP 服务</strong>
            <p>新增一个服务，填写可执行文件与参数；保存后点「启动」完成握手与工具发现。</p>
          </div>
        ) : (
          <div className="admin-list">{configs.map((config) => renderRow(config))}</div>
        )}
      </Panel>

      <Panel title="工具目录" more={`${catalog.length} 个服务 · ${toolCount} 个工具`}>
        <div className="panel-body">
          {catalog.length === 0 || toolCount === 0 ? (
            <p className="admin-hint">
              还没有发现工具：先启动服务并确认 tools/list 成功，再发布目录。
            </p>
          ) : (
            <div className="admin-list">
              {catalog.map((service) => (
                <div className="admin-row" key={service.local_service_id}>
                  <div className="admin-row-main">
                    <div className="task-name">
                      {service.local_service_id}{" "}
                      <span className="admin-version">{service.tools.length} 个工具</span>
                    </div>
                    <div className="admin-caps">
                      {service.tools.map((tool) => (
                        <span key={tool.remote_name} className="chip">
                          {tool.remote_name}
                        </span>
                      ))}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
          <div className="admin-row-actions">
            <button
              className="btn sm primary"
              type="button"
              disabled={busy === "publish" || !runtime.running || toolCount === 0}
              onClick={() => void publish()}
            >
              发布目录
            </button>
            <span className="admin-hint">
              发布使用服务端当前修订 +1；发布成功后服务端才能把调用路由到本机服务。
            </span>
          </div>
          {published ? <p className="admin-hint">{published}</p> : null}
        </div>
      </Panel>

      <p className="table-foot">
        本地 MCP 配置只存这台机器；子进程以当前用户权限运行，工作目录不等于沙箱。停止或删除服务后，
        已发布到服务端的工具会保留到下一次目录发布才被移除。
      </p>
    </section>
  );
}
