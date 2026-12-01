import type { DeviceItem, DeviceRequestItem, ToolDefinition } from "../types";
import { emptyState, esc, fmtTime } from "../ui";
import {
  adminHead,
  adminInsight,
  adminPanel,
  adminStats,
  adminTabs,
  deviceRequestChip,
  jsonBlock,
} from "./admin";

export type DeviceFilter = "all" | "online" | "offline" | "revoked";

export interface DevicesInput {
  devices: DeviceItem[];
  gateway: "ok" | "unreachable";
  tools: ToolDefinition[];
  query: string;
  filter: DeviceFilter;
  formOpen: boolean;
  editing: { id: string; kind: "rename" | "caps" } | null;
  selectedId: string | null;
  requests: DeviceRequestItem[];
  requestsLoading: boolean;
  requestStatus: string;
  token: { deviceId: string; token: string } | null;
  busy: string | null;
  error: string | null;
  runtime: {
    available: boolean;
    running: boolean;
    deviceId: string | null;
    message: string;
    tone: "" | "ok" | "warn" | "danger";
  };
  runtimeBusy: string | null;
}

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

function onlineMeta(device: DeviceItem, gateway: "ok" | "unreachable"): { label: string; tone: string } {
  if (device.status === "revoked") return { label: "已吊销", tone: "" };
  if (device.online === null) return { label: gateway === "unreachable" ? "网关不可达" : "未知", tone: "warn" };
  return device.online ? { label: "在线", tone: "ok" } : { label: "离线", tone: "" };
}

function deviceRow(input: DevicesInput, device: DeviceItem): string {
  const online = onlineMeta(device, input.gateway);
  const revoked = device.status === "revoked";
  const editing = input.editing?.id === device.id ? input.editing.kind : null;
  return `<div class="admin-block">
    <div class="admin-row">
      <div class="admin-row-main">
        <div class="task-name">${esc(device.name)} <span class="admin-version">${esc(device.platform || "未知平台")}</span></div>
        <div class="task-sub mono">${esc(device.workspace || "未填写工作区")}</div>
        <div class="admin-meta">
          <span class="chip${online.tone ? ` ${online.tone}` : ""}">${esc(online.label)}</span>
          <span class="chip">${device.capabilities.length} 项能力授权</span>
          <span class="chip">最近在线 ${esc(fmtTime(device.last_seen_at))}</span>
          <span class="chip">注册 ${esc(fmtTime(device.created_at))}</span>
        </div>
        ${device.capabilities.length > 0 ? `<div class="admin-caps">${device.capabilities.map((cap) => `<span class="chip brand">${esc(cap)}</span>`).join("")}</div>` : `<div class="task-sub">没有任何工具能力，设备无法被调用。</div>`}
      </div>
      <div class="admin-row-actions">
        <button class="btn sm" type="button" data-dev-requests="${esc(device.id)}">调用明细</button>
        ${
          revoked
            ? `<button class="btn sm" type="button" data-dev-restore="${esc(device.id)}" ${input.busy === `restore:${device.id}` ? "disabled" : ""}>重新启用</button>`
            : `<button class="btn sm" type="button" data-dev-token="${esc(device.id)}" ${input.busy === `token:${device.id}` ? "disabled" : ""}>配对令牌</button>
               <button class="btn sm" type="button" data-dev-edit="${esc(device.id)}">改名</button>
               <button class="btn sm" type="button" data-dev-caps="${esc(device.id)}">授权</button>
               <button class="btn sm danger" type="button" data-dev-revoke="${esc(device.id)}" ${input.busy === `revoke:${device.id}` ? "disabled" : ""}>吊销</button>`
        }
      </div>
    </div>
    ${editing === "rename" ? renameForm(device) : ""}
    ${editing === "caps" ? capsForm(input, device) : ""}
  </div>`;
}

function renameForm(device: DeviceItem): string {
  return `<form class="admin-form admin-inline-form" data-form="device-rename">
    <input type="hidden" name="device_id" value="${esc(device.id)}" />
    <label>名称<input name="name" required maxlength="120" value="${esc(device.name)}" /></label>
    <label>平台<input name="platform" maxlength="40" value="${esc(device.platform)}" placeholder="macOS / Windows / Linux" /></label>
    <label>工作区<input name="workspace" maxlength="2000" value="${esc(device.workspace)}" placeholder="/Users/me/project" /></label>
    <div class="admin-form-actions">
      <button class="btn" type="button" data-dev-edit-cancel>取消</button>
      <button class="btn primary" type="submit">保存</button>
    </div>
  </form>`;
}

function capsForm(input: DevicesInput, device: DeviceItem): string {
  const deviceTools = input.tools.filter((tool) => tool.transport === "device" && tool.enabled);
  const hasComputerUse = deviceTools.some((tool) => tool.name.startsWith("computer_"));
  return `<form class="admin-form admin-inline-form" data-form="device-caps">
    <input type="hidden" name="device_id" value="${esc(device.id)}" />
    <div class="span-2">
      <span class="admin-field-label">授权能力（覆盖式，保存后会主动断开在线连接并要求重新握手）</span>
      ${
        deviceTools.length === 0
          ? `<p class="admin-hint">当前租户还没有 transport=device 且启用的工具。</p>`
          : `<div class="admin-checks">${deviceTools
              .map(
                (tool) => `<label class="admin-check"><input type="checkbox" name="capability" value="${esc(tool.name)}" ${device.capabilities.includes(tool.name) ? "checked" : ""} /> ${esc(tool.name)}</label>`,
              )
              .join("")}</div>
             ${hasComputerUse ? computerUseNotice() : ""}
             ${deviceTools.some((tool) => tool.name === "local_run_command")
               ? `<p class="admin-hint"><strong>命令执行：</strong>在该设备工作区内以当前系统用户权限运行；每次调用仍需用户在手机上审批。</p>`
               : ""}`
      }
    </div>
    <div class="admin-form-actions">
      <button class="btn" type="button" data-dev-edit-cancel>取消</button>
      <button class="btn primary" type="submit">保存授权</button>
    </div>
  </form>`;
}

function registerForm(input: DevicesInput): string {
  const deviceTools = input.tools.filter((tool) => tool.transport === "device" && tool.enabled);
  const hasComputerUse = deviceTools.some((tool) => tool.name.startsWith("computer_"));
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>注册本地设备</h2>
      <button class="more" type="button" data-dev-form-cancel>收起</button></div>
    <form class="admin-form" data-form="device-register">
      <label>名称<input name="name" required maxlength="120" placeholder="我的 MacBook" /></label>
      <label>平台<input name="platform" maxlength="40" placeholder="macOS" /></label>
      <label class="span-2">工作区<input name="workspace" maxlength="2000" placeholder="/Users/me/Documents/project" /></label>
      <div class="span-2">
        <span class="admin-field-label">授权能力（至少一项）</span>
        ${
          deviceTools.length === 0
            ? `<p class="admin-hint">还没有 transport=device 的工具；先在 MCP 市场或后端定义本地只读工具。</p>`
            : `<div class="admin-checks">${deviceTools
                .map(
                  (tool) => `<label class="admin-check"><input type="checkbox" name="capability" value="${esc(tool.name)}" /> ${esc(tool.name)} <span class="admin-hint">${esc(tool.description)}</span></label>`,
                )
                .join("")}</div>
               ${hasComputerUse ? computerUseNotice() : ""}
               ${deviceTools.some((tool) => tool.name === "local_run_command")
                 ? `<p class="admin-hint"><strong>命令执行：</strong>默认不勾选。勾选后该设备可在工作区内执行 Agent 规划的命令，每一条都必须在手机上审批；命令以当前系统用户权限运行。</p>`
                 : ""}`
        }
      </div>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-dev-form-cancel>取消</button>
        <button class="btn primary" type="submit">注册并生成令牌</button>
      </div>
      <p class="admin-hint">令牌只在注册与重新配对时返回一次，请立即填入本地运行时；数据库里只有派生规则。</p>
    </form>
  </section>`;
}

function computerUseNotice(): string {
  return `<p class="admin-hint"><strong>电脑操作：</strong>macOS 使用系统辅助功能；Windows/Linux 需安装 agent-desktop 并在设备运行环境中可执行。依赖应用提供可访问性控件树；不可访问的自绘界面无法按控件操作。点击、输入、按键、滚动与切换前台都会逐次请求审批。</p>`;
}

function runtimePanel(input: DevicesInput): string {
  const runtime = input.runtime;
  if (!runtime.available) {
    return `<section class="panel admin-form-panel">
      <div class="panel-head"><h2>本机反向连接</h2><span class="more">仅桌面端可用</span></div>
      <div class="panel-body">
        <p class="admin-hint">浏览器预览不会建立设备连接；请在 IPX Desktop 应用中使用。</p>
      </div>
    </section>`;
  }

  if (runtime.running) {
    const device = input.devices.find((item) => item.id === runtime.deviceId);
    const label = runtime.tone === "ok" ? "已连接" : runtime.tone === "danger" ? "异常" : "连接中";
    return `<section class="panel admin-form-panel">
      <div class="panel-head"><h2>本机反向连接</h2>
        <span class="chip${runtime.tone === "ok" ? " ok" : runtime.tone === "danger" ? " danger" : " warn"}">${label}</span></div>
      <div class="panel-body">
        <dl class="kv two">
          <dt>设备</dt><dd>${esc(device?.name ?? runtime.deviceId ?? "—")}</dd>
          <dt>设备 ID</dt><dd class="mono">${esc(runtime.deviceId ?? "—")}</dd>
          <dt>工作区</dt><dd class="mono">${esc(device?.workspace ?? "—")}</dd>
        </dl>
        ${runtime.message ? `<p class="admin-hint">${esc(runtime.message)}</p>` : ""}
        <div class="admin-row-actions">
          <button class="btn" type="button" data-dev-disconnect ${input.runtimeBusy === "disconnect" ? "disabled" : ""}>断开本机连接</button>
        </div>
        <p class="admin-hint">连接由桌面端主动发起；断开后手机端与 Agent 都无法再调用这台机器。</p>
      </div>
    </section>`;
  }

  const connectable = input.devices.filter(
    (item) => item.status !== "revoked" && item.capabilities.length > 0,
  );
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>本机反向连接</h2><span class="more">出站连接，无需公网 IP</span></div>
    <div class="panel-body">
      <p class="admin-hint">选择一台已授权设备，桌面应用会主动连到云端设备网关；手机端随后可以调用这台机器的只读工具或经审批的受控命令。</p>
      ${runtime.message ? `<p class="admin-hint">${esc(runtime.message)}</p>` : ""}
      ${
        connectable.length === 0
          ? `<p class="admin-hint">还没有已授权能力的设备；先在上方注册并勾选能力。</p>`
          : `<div class="admin-row-actions">${connectable
              .map(
                (device) => `<button class="btn primary" type="button" data-dev-connect="${esc(device.id)}" ${input.runtimeBusy ? "disabled" : ""}>连接「${esc(device.name)}」</button>`,
              )
              .join("")}</div>`
      }
      <p class="admin-hint">设备工作区为空或目录不存在时连接会失败；令牌只在本次连接中使用，不写入磁盘。</p>
    </div>
  </section>`;
}

function tokenPanel(input: DevicesInput): string {
  if (!input.token) return "";
  const device = input.devices.find((item) => item.id === input.token?.deviceId);
  return `<section class="panel admin-token-panel">
    <div class="panel-head"><h2>配对信息 · ${esc(device?.name ?? "本地设备")}</h2>
      <button class="more" type="button" data-dev-token-close>关闭</button></div>
    <div class="panel-body">
      <dl class="kv two">
        <dt>设备 ID</dt><dd class="mono">${esc(input.token.deviceId)}</dd>
        <dt>令牌</dt><dd class="mono admin-token">${esc(input.token.token)}</dd>
      </dl>
      <div class="admin-row-actions">
        <button class="btn sm" type="button" data-dev-copy-token>复制令牌</button>
      </div>
      <p class="admin-hint">本地运行时启动参数：--gateway ws://127.0.0.1:8110/device/ws --tenant &lt;tenant&gt; --device-id &lt;上方 ID&gt; --token &lt;上方令牌&gt;</p>
    </div>
  </section>`;
}

function requestsPanel(input: DevicesInput): string {
  const device = input.devices.find((item) => item.id === input.selectedId);
  if (!device) return "";
  return `<section class="panel">
    <div class="panel-head"><h2>调用明细 · ${esc(device.name)}</h2>
      <span class="more">网关下发审计，只读</span></div>
    <div class="panel-body">
      ${adminTabs(REQUEST_FILTERS, input.requestStatus, "data-dev-request-filter")}
      ${
        input.requestsLoading
          ? `<div class="muted-box">正在读取调用明细……</div>`
          : input.requests.length === 0
            ? emptyState("还没有下发记录", "Agent 调用这台设备上的工具后，这里会出现参数、结果大小与耗时")
            : `<table class="tbl admin-table">
                <thead><tr><th>工具</th><th>状态</th><th>参数</th><th>结果</th><th>耗时</th><th>时间</th></tr></thead>
                <tbody>${input.requests
                  .map(
                    (request) => `<tr>
                      <td class="mono">${esc(request.tool_name)}</td>
                      <td>${deviceRequestChip(request.status)}</td>
                      <td>${jsonBlock(request.arguments, 180)}</td>
                      <td>${request.error ? `<div class="io-block danger">${esc(request.error)}</div>` : `${request.result_bytes} B`}</td>
                      <td class="num">${request.duration_ms === null ? "—" : `${request.duration_ms} ms`}</td>
                      <td>${esc(fmtTime(request.created_at))}</td>
                    </tr>`,
                  )
                  .join("")}</tbody>
              </table>`
      }
      <p class="admin-hint">当前显示最近 ${input.requests.length} 条${input.requestStatus ? `「${input.requestStatus}」` : ""}记录。</p>
    </div>
  </section>`;
}

export function renderDevices(input: DevicesInput): string {
  const keyword = input.query.trim().toLowerCase();
  const visible = input.devices.filter((device) => {
    const matches = keyword.length === 0
      || `${device.name} ${device.platform} ${device.workspace}`.toLowerCase().includes(keyword);
    if (!matches) return false;
    if (input.filter === "revoked") return device.status === "revoked";
    if (input.filter === "online") return device.status !== "revoked" && device.online === true;
    if (input.filter === "offline") return device.status !== "revoked" && device.online !== true;
    return true;
  });
  const onlineCount = input.devices.filter((device) => device.status !== "revoked" && device.online === true).length;
  const revoked = input.devices.filter((device) => device.status === "revoked").length;

  return `${adminHead(
    "本地设备",
    "注册本机运行时，覆盖式授权工具能力，查看网关下发的调用明细。",
    `<button class="btn" type="button" data-refresh>刷新</button>
     <button class="btn primary" type="button" data-dev-form-toggle>＋ 注册设备</button>`,
  )}

  ${input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}
  ${
    input.gateway === "unreachable"
      ? `<div class="io-block danger admin-error">设备网关不可达：无法判断在线状态，注册与授权仍会写库，但要等网关恢复后设备才能连上。</div>`
      : ""
  }

  ${
    input.devices.length === 0
      ? adminInsight("还没有设备：注册本机后先复制一次性令牌，由设备网关完成配对，再按需勾选能力。")
      : input.gateway === "unreachable"
        ? adminInsight("网关不可达，在线状态暂时不可信；恢复后设备会自动重连，无需重新注册。", "warn")
        : adminInsight(`${onlineCount} 台设备在线，${revoked} 台已吊销；授权是覆盖式，保存后立即生效。`, onlineCount > 0 ? "ok" : "warn")
  }

  ${adminStats([
    { label: "设备", value: input.devices.length },
    { label: "在线", value: onlineCount, tone: "ok" },
    { label: "已吊销", value: revoked },
    { label: "网关", value: input.gateway === "ok" ? "可达" : "不可达", tone: input.gateway === "ok" ? "ok" : "danger" },
  ])}

  ${runtimePanel(input)}

  ${input.formOpen ? registerForm(input) : ""}
  ${tokenPanel(input)}

  <div class="admin-stack">
  ${adminPanel(
    "设备列表",
    `<div class="admin-toolbar">
      <input id="dev-search" class="admin-search" value="${esc(input.query)}" placeholder="搜索名称、平台或工作区" />
      <button class="btn sm" type="button" data-dev-search>搜索</button>
    </div>
    ${adminTabs(FILTERS, input.filter, "data-dev-filter")}
    ${
      visible.length === 0
        ? emptyState(
            input.devices.length === 0 ? "还没有注册设备" : "没有匹配的设备",
            input.devices.length === 0 ? "注册后把 device_id 与令牌填入本地运行时" : "换个关键词或筛选条件",
          )
        : `<div class="admin-list">${visible.map((device) => deviceRow(input, device)).join("")}</div>`
    }`,
    `显示 ${visible.length} / ${input.devices.length}`,
  )}

  ${requestsPanel(input)}
  </div>

  <p class="table-foot">设备通道仍只读；吊销是软删除，保留调用审计。调用明细只展示最近 50 条。</p>`;
}
