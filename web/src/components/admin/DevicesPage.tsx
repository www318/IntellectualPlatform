import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";

import { api } from "../../api";
import { formatDateTime } from "../../lib/format";
import type { DeviceItem, DeviceRequestItem, ToolDefinition } from "../../types";
import {
  ContentPanel,
  DataRow,
  EmptyHint,
  FactList,
  FilterTabs,
  InsightBanner,
  PageHeader,
  PrimaryButton,
  SearchField,
  StatePill,
} from "../content";
import type { Tone } from "../content";
import { Icon } from "../Icon";
import type { Notify } from "../Toast";

type DeviceFilter = "all" | "online" | "offline" | "revoked";

const FILTERS: { id: DeviceFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "online", label: "在线" },
  { id: "offline", label: "离线" },
  { id: "revoked", label: "已吊销" },
];

const CAPABILITY_LABELS: Record<string, string> = {
  local_read_file: "读取文件",
  local_list_dir: "列目录",
  computer_list_windows: "列出窗口",
  computer_ui_tree: "读取控件树",
  computer_click: "点击",
  computer_type: "输入文本",
  computer_key: "快捷键",
  computer_scroll: "滚动",
  computer_focus_app: "聚焦应用",
};

const REQUEST_STATUS_LABELS: Record<string, string> = {
  pending: "等待",
  ok: "成功",
  failed: "失败",
  timeout: "超时",
  offline: "离线",
};

function capabilityLabel(name: string): string {
  return CAPABILITY_LABELS[name] ?? name;
}

function deviceMeta(device: DeviceItem): { label: string; tone: Tone } {
  if (device.status === "revoked") return { label: "已吊销", tone: "bad" };
  if (device.online === true) return { label: "在线", tone: "ok" };
  if (device.online === false) return { label: "离线", tone: "warn" };
  return { label: "状态未知", tone: "neutral" };
}

function requestTone(status: string): Tone {
  if (status === "ok") return "ok";
  if (status === "pending") return "warn";
  if (status === "failed" || status === "timeout" || status === "offline") return "bad";
  return "neutral";
}

const EMPTY_DEVICE_FORM = { name: "", platform: "", workspace: "", capabilities: [] as string[] };

export function DevicesPage({ notify }: { notify: Notify }) {
  const [devices, setDevices] = useState<DeviceItem[]>([]);
  const [gateway, setGateway] = useState<"ok" | "unreachable">("ok");
  const [tools, setTools] = useState<ToolDefinition[]>([]);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<DeviceFilter>("all");
  const [selectedId, setSelectedId] = useState("");
  const [registerOpen, setRegisterOpen] = useState(false);
  const [form, setForm] = useState(EMPTY_DEVICE_FORM);
  const [pairing, setPairing] = useState<{ id: string; name: string; token: string } | null>(null);
  const [pairingOpen, setPairingOpen] = useState(false);
  const [renamingId, setRenamingId] = useState("");
  const [renameValue, setRenameValue] = useState("");
  const [capabilityEditor, setCapabilityEditor] = useState<{ id: string; name: string; capabilities: string[] } | null>(null);
  const [requestView, setRequestView] = useState<{ id: string; name: string } | null>(null);
  const [requests, setRequests] = useState<DeviceRequestItem[]>([]);
  const [requestFilter, setRequestFilter] = useState("");

  const loadDevices = useCallback(async () => {
    const result = await api.devices();
    setDevices(result.devices);
    setGateway(result.gateway);
  }, []);

  useEffect(() => {
    void Promise.all([loadDevices(), api.tools().then(setTools)]).catch((error: unknown) =>
      notify(error instanceof Error ? error.message : "加载设备失败"),
    );
  }, [loadDevices, notify]);

  useEffect(() => {
    if (selectedId || devices.length === 0) return;
    setSelectedId(devices[0].id);
  }, [devices, selectedId]);

  const visible = useMemo(() => {
    const keyword = query.trim().toLocaleLowerCase();
    return devices.filter((device) => {
      const matches = keyword.length === 0
        || `${device.name} ${device.platform} ${device.workspace}`.toLocaleLowerCase().includes(keyword);
      const state = deviceMeta(device).label;
      return matches && (filter === "all"
        || (filter === "online" && state === "在线")
        || (filter === "offline" && state !== "在线" && state !== "已吊销")
        || (filter === "revoked" && state === "已吊销"));
    });
  }, [devices, filter, query]);

  const selected = devices.find((device) => device.id === selectedId) ?? visible[0] ?? null;
  const deviceTools = tools.filter((tool) => tool.transport === "device" && tool.enabled);

  function toggleFormCapability(tool: string) {
    setForm((current) => ({
      ...current,
      capabilities: current.capabilities.includes(tool)
        ? current.capabilities.filter((item) => item !== tool)
        : [...current.capabilities, tool],
    }));
  }

  async function registerDevice(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = form.name.trim();
    if (!name || form.capabilities.length === 0) return;
    try {
      const created = await api.registerDevice({
        name,
        platform: form.platform.trim(),
        workspace: form.workspace.trim(),
        capabilities: form.capabilities,
      });
      setForm(EMPTY_DEVICE_FORM);
      setRegisterOpen(false);
      setPairing({ id: created.id, name: created.name, token: created.token });
      setPairingOpen(true);
      await loadDevices();
      notify("设备已注册，把令牌填进本地运行时");
    } catch (error) {
      notify(error instanceof Error ? error.message : "注册设备失败");
    }
  }

  async function renameDevice(device: DeviceItem) {
    const name = renameValue.trim();
    if (!name || name === device.name) {
      setRenamingId("");
      return;
    }
    try {
      await api.updateDevice(device.id, { name });
      setRenamingId("");
      setRenameValue("");
      await loadDevices();
      notify("设备已改名");
    } catch (error) {
      notify(error instanceof Error ? error.message : "改名失败");
    }
  }

  async function toggleDeviceStatus(device: DeviceItem) {
    const revoking = device.status === "active";
    if (revoking && !window.confirm(`吊销「${device.name}」？在线连接会立刻断开，重新启用前它连不上。`)) return;
    try {
      await api.updateDevice(device.id, { status: revoking ? "revoked" : "active" });
      await loadDevices();
      notify(revoking ? "设备已吊销" : "设备已重新启用");
    } catch (error) {
      notify(error instanceof Error ? error.message : "更新设备状态失败");
    }
  }

  async function saveCapabilities() {
    if (!capabilityEditor) return;
    try {
      const result = await api.setDeviceCapabilities(capabilityEditor.id, capabilityEditor.capabilities);
      setCapabilityEditor(null);
      await loadDevices();
      notify(result.disconnected ? "授权已更新；在线连接已断开，设备会按新能力重连" : "授权已更新");
    } catch (error) {
      notify(error instanceof Error ? error.message : "更新授权失败");
    }
  }

  function toggleEditorCapability(tool: string) {
    setCapabilityEditor((current) =>
      current
        ? {
            ...current,
            capabilities: current.capabilities.includes(tool)
              ? current.capabilities.filter((item) => item !== tool)
              : [...current.capabilities, tool],
          }
        : current,
    );
  }

  async function issueToken(device: DeviceItem) {
    try {
      const result = await api.deviceToken(device.id);
      setPairing({ id: result.device_id, name: device.name, token: result.token });
      setPairingOpen(true);
      notify("已重新生成配对信息");
    } catch (error) {
      notify(error instanceof Error ? error.message : "取令牌失败");
    }
  }

  async function copyToken() {
    if (!pairing) return;
    try {
      await navigator.clipboard.writeText(pairing.token);
      notify("令牌已复制");
    } catch {
      notify("复制失败，请手动选中令牌");
    }
  }

  async function loadRequests(device: DeviceItem, status = "") {
    try {
      const result = await api.deviceRequests(device.id, { limit: 50, status: status || undefined });
      setRequests(result.requests);
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载调用记录失败");
    }
  }

  function openRequests(device: DeviceItem) {
    setRequestView({ id: device.id, name: device.name });
    setRequestFilter("");
    setRequests([]);
    void loadRequests(device, "");
  }

  return (
    <section className="cx-admin">
      <PageHeader
        title="本地设备"
        subtitle="管理用户电脑上的受控运行时与工具授权。"
        actions={
          <PrimaryButton onClick={() => setRegisterOpen(true)}>
            <Icon name="plus" size={15} />
            注册设备
          </PrimaryButton>
        }
      />

      {gateway === "unreachable" ? (
        <InsightBanner
          heading="设备网关不可达"
          body="在线状态无法确认，本地工具调用会按离线处理。"
          action="刷新"
          onAction={() => void loadDevices().catch((error: unknown) => notify(error instanceof Error ? error.message : "刷新失败"))}
        />
      ) : (
        <InsightBanner
          heading="智能推荐"
          body="根据当前任务和权限，为你推荐合适的本地设备。"
          action="查看规则"
          onAction={() => notify("推荐规则：按授权能力、在线状态与最近连接时间排序；只读工具不会修改本地文件。")}
        />
      )}

      <div className="cx-layout">
        <div className="cx-stack">
          <ContentPanel
            title="本地设备目录"
            detail="按设备授权只读能力，查看连接和调用记录。"
            actions={<span className="cx-admin-count">显示 {visible.length} / {devices.length} 台</span>}
          >
            <SearchField value={query} onChange={setQuery} placeholder="搜索设备或工作区" />
            <FilterTabs tabs={FILTERS} active={filter} onChange={setFilter} />
            <ul className="cx-admin-list">
              {visible.map((device) => {
                const meta = deviceMeta(device);
                return (
                  <li key={device.id} className={selected?.id === device.id ? "is-active" : undefined}>
                    <DataRow
                      name={device.name}
                      detail={`${device.platform || "未知平台"} · ${device.workspace || "默认工作区"} · ${device.capabilities.length} 项能力`}
                      state={meta.label}
                      tone={meta.tone}
                      action="选择"
                      onAction={() => setSelectedId(device.id)}
                    />
                  </li>
                );
              })}
              {visible.length === 0 ? (
                <EmptyHint>{devices.length === 0 ? "还没有设备，点击右上角注册。" : "没有匹配的设备。"}</EmptyHint>
              ) : null}
            </ul>
          </ContentPanel>

          {requestView ? (
            <ContentPanel
              title={`调用明细 · ${requestView.name}`}
              detail="最近 50 条本地工具调用；参数与错误只读展示。"
              actions={
                <>
                  <select
                    className="device-request-filter"
                    value={requestFilter}
                    aria-label="按状态筛选"
                    onChange={(event) => {
                      setRequestFilter(event.target.value);
                      const device = devices.find((item) => item.id === requestView.id);
                      if (device) void loadRequests(device, event.target.value);
                    }}
                  >
                    <option value="">全部状态</option>
                    <option value="ok">成功</option>
                    <option value="failed">失败</option>
                    <option value="timeout">超时</option>
                    <option value="offline">离线</option>
                    <option value="pending">等待</option>
                  </select>
                  <button className="cx-link" type="button" onClick={() => setRequestView(null)}>收起</button>
                </>
              }
            >
              <div className="cx-stack-sm">
                {requests.map((item) => (
                  <div className="cx-admin-card" key={item.id}>
                    <strong>{item.tool_name}</strong>
                    <small>
                      {formatDateTime(item.created_at)} · {item.duration_ms ?? "-"}ms · {item.result_bytes} B
                      {item.error ? ` · ${item.error}` : ""}
                    </small>
                    <div className="cx-admin-actions">
                      <StatePill
                        label={REQUEST_STATUS_LABELS[item.status] ?? item.status}
                        tone={requestTone(item.status)}
                      />
                    </div>
                    <details>
                      <summary>参数</summary>
                      <pre className="approval-pre">{JSON.stringify(item.arguments, null, 2)}</pre>
                    </details>
                  </div>
                ))}
                {requests.length === 0 ? <EmptyHint>没有符合条件的调用记录。</EmptyHint> : null}
              </div>
            </ContentPanel>
          ) : null}
        </div>

        <div className="cx-stack">
          <ContentPanel title="设备权限" detail="先查看能力与边界，再启动操作。">
            {selected === null ? (
              <EmptyHint>在左侧选择设备。</EmptyHint>
            ) : (
              <>
                <FactList
                  facts={[
                    { label: "状态", value: <StatePill label={deviceMeta(selected).label} tone={deviceMeta(selected).tone} /> },
                    { label: "平台", value: selected.platform || "未知平台" },
                    { label: "工作区", value: selected.workspace || "默认工作区" },
                    { label: "授权能力", value: `${selected.capabilities.length} 项` },
                    { label: "最近连接", value: formatDateTime(selected.last_seen_at) },
                    { label: "配对令牌", value: "仅注册或取令牌时显示" },
                  ]}
                />
                <ul className="cx-admin-evidence">
                  {selected.capabilities.map((capability) => (
                    <li key={capability}>{capabilityLabel(capability)}<small>{capability}</small></li>
                  ))}
                  {selected.capabilities.length === 0 ? <li>暂无授权能力。</li> : null}
                </ul>

                {renamingId === selected.id ? (
                  <div className="inline-form" style={{ marginTop: 12 }}>
                    <input value={renameValue} onChange={(event) => setRenameValue(event.target.value)} aria-label="新设备名称" maxLength={120} />
                    <button className="button primary" type="button" onClick={() => void renameDevice(selected)}>保存</button>
                    <button className="button subtle" type="button" onClick={() => setRenamingId("")}>取消</button>
                  </div>
                ) : null}

                <div className="cx-admin-actions">
                  <PrimaryButton disabled={selected.status !== "active"} onClick={() => void issueToken(selected)}>
                    取令牌
                  </PrimaryButton>
                  <button
                    className="cx-secondary-button"
                    type="button"
                    onClick={() => setCapabilityEditor({ id: selected.id, name: selected.name, capabilities: [...selected.capabilities] })}
                  >
                    授权
                  </button>
                  <button
                    className="cx-secondary-button"
                    type="button"
                    onClick={() => {
                      setRenamingId(selected.id);
                      setRenameValue(selected.name);
                    }}
                  >
                    改名
                  </button>
                  <button className="cx-secondary-button" type="button" onClick={() => openRequests(selected)}>
                    调用明细
                  </button>
                  <button className="cx-secondary-button" type="button" onClick={() => void toggleDeviceStatus(selected)}>
                    {selected.status === "active" ? "吊销" : "重新启用"}
                  </button>
                </div>
              </>
            )}
          </ContentPanel>
        </div>
      </div>

      {registerOpen ? (
        <dialog className="cx-admin-dialog" open>
          <form onSubmit={registerDevice}>
            <div className="dialog-head">
              <div>
                <span className="eyebrow">本地运行时</span>
                <h2>注册设备</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setRegisterOpen(false)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <label>
              设备名称
              <input
                value={form.name}
                onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))}
                required
                maxLength={120}
                placeholder="例如：我的 MacBook"
              />
            </label>
            <div className="ds-grid">
              <label>
                平台
                <input
                  value={form.platform}
                  onChange={(event) => setForm((current) => ({ ...current, platform: event.target.value }))}
                  maxLength={40}
                  placeholder="darwin / win32 / linux"
                />
              </label>
              <label>
                工作区
                <input
                  value={form.workspace}
                  onChange={(event) => setForm((current) => ({ ...current, workspace: event.target.value }))}
                  maxLength={2000}
                  placeholder="/Users/me/project"
                />
              </label>
            </div>
            <fieldset className="device-capabilities">
              <legend>授权能力</legend>
              {deviceTools.length === 0 ? (
                <small className="workflow-hint">还没有 transport=device 的工具定义，先到「MCP 市场」注册。</small>
              ) : (
                deviceTools.map((tool) => (
                  <label key={tool.tool_id} className="device-capability">
                    <input
                      type="checkbox"
                      checked={form.capabilities.includes(tool.name)}
                      onChange={() => toggleFormCapability(tool.name)}
                    />
                    <span>{capabilityLabel(tool.name)}</span>
                    <code>{tool.name}</code>
                  </label>
                ))
              )}
            </fieldset>
            <p className="workflow-hint">令牌不落库，只在注册与「取令牌」时返回；吊销后设备立刻断线且无法重连。</p>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setRegisterOpen(false)}>取消</button>
              <button className="button primary" type="submit" disabled={!form.name.trim() || form.capabilities.length === 0}>
                注册设备
              </button>
            </div>
          </form>
        </dialog>
      ) : null}

      {pairing && pairingOpen ? (
        <dialog className="cx-admin-dialog" open>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              setPairingOpen(false);
            }}
          >
            <div className="dialog-head">
              <div>
                <span className="eyebrow">配对信息</span>
                <h2>{pairing.name}</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setPairingOpen(false)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <p className="workflow-hint">把下面的值填进本地运行时（--tenant、--device-id、--token）。</p>
            <pre className="cx-admin-pairing">{`device_id: ${pairing.id}\ntoken: ${pairing.token}`}</pre>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setPairingOpen(false)}>关闭</button>
              <button className="button primary" type="button" onClick={() => void copyToken()}>复制令牌</button>
            </div>
          </form>
        </dialog>
      ) : null}

      {capabilityEditor ? (
        <dialog className="cx-admin-dialog" open>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void saveCapabilities();
            }}
          >
            <div className="dialog-head">
              <div>
                <span className="eyebrow">授权</span>
                <h2>{capabilityEditor.name}</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setCapabilityEditor(null)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <p className="workflow-hint">勾选后保存会覆盖这套授权；在线连接会断开并重新握手。</p>
            <fieldset className="device-capabilities">
              <legend>授权能力</legend>
              {deviceTools.map((tool) => (
                <label key={tool.tool_id} className="device-capability">
                  <input
                    type="checkbox"
                    checked={capabilityEditor.capabilities.includes(tool.name)}
                    onChange={() => toggleEditorCapability(tool.name)}
                  />
                  <span>{capabilityLabel(tool.name)}</span>
                  <code>{tool.name}</code>
                </label>
              ))}
            </fieldset>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setCapabilityEditor(null)}>取消</button>
              <button className="button primary" type="submit">保存授权</button>
            </div>
          </form>
        </dialog>
      ) : null}
    </section>
  );
}
