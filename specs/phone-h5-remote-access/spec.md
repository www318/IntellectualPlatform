# 手机 H5 远程接入 + 桌面端本地设备反向连接

状态：待批准（Spec Mode）
范围：手机浏览器 → 云端 API → device-gateway → 桌面端本地运行时 → 只读本地工具
语言：中文

## 1. 背景与现状

已经存在、可直接复用的能力：

- `services/device_gateway/`：`WS /device/ws` 接受设备出站长连接；`POST /internal/invoke`
  把调用转发给在线设备。协议只有 hello / hello_ok / invoke / result / ping / pong。
- `desktop/runtime`（`ipx-local-runtime`）：桌面端与无头运行时共用的连接库，只实现
  `local_read_file` 和 `local_list_dir` 两个只读工具，并在本地再次校验工作区边界。
- `desktop/src-tauri/src/lib.rs`：Tauri 后端**已经**内嵌该运行时，暴露
  `start_runtime` / `stop_runtime` / `runtime_status`，并通过 `runtime-event` 上报状态。
  但桌面端前端从未调用这些命令，设备页仍在提示用户手动启动 CLI。
- `services/api/routers/devices.py`：注册、列表、授权、吊销、令牌、调用审计，全部管理员可见。
- 手机配对：桌面端生成 `ipx://pair?code=...` 二维码；`POST /api/auth/pairing-codes/redeem`
  可匿名用一次性码换取完整令牌会话（`access_token` / `refresh_token`）。Expo App 的解析器
  **只接受** `ipx://pair` 或裸配对码，因此不能改二维码载荷。
- Web SPA（`web/src`）由 API 容器同源托管；`/` 返回 `index.html`，目前没有 `/phone` 路由。

缺口：

1. 云端没有“以登录用户身份、指定某台设备、调用某个已授权工具”的公开 API；
2. 网关 `/internal/invoke` 只能按工具挑设备，不能指定设备，手机端选中设备会被忽略；
3. 没有手机可用的 H5 页面；
4. 桌面端前端没有接上已有的 `start_runtime`；
5. 公网 edge 未必转发 `/device/ws`；
6. 服务器 `/opt/ipx` 还是旧版本。

## 2. 目标

1. `/phone` 提供手机 H5 控制台：用一次性配对码或管理员账号登录，查看本租户设备在线状态，
   选择一台设备，下发 `local_list_dir` / `local_read_file`，看到真实返回结果。
2. 桌面端设备页提供“一键反向连接/断开”：取设备令牌，调用已有 Tauri 命令，把本机连到云端
   设备网关；界面显示 connecting / online / rejected / disconnected / tool_called 状态。
3. 网关支持按 `device_id` 定向调用，保证手机端选哪台就在哪台执行。
4. 把改动部署到 `116.62.62.79` 的 `/opt/ipx`，重建必要容器并在公网验证完整链路。

## 3. 非目标

- 不新增写文件、执行命令、端口转发、任意远程桌面能力；设备通道仍然只读。
- 不开放给普通成员：手机控制台仅租户管理员可用（与“本地设备”管理权限一致）。
- 不修改 Expo App 的扫码协议；二维码仍为 `ipx://pair`。
- 不做设备直连 P2P、不做多副本设备粘性路由（沿用现有单实例网关约束）。
- 不修改 `.env`、不覆盖服务器 `secrets/`，任何令牌/密码不写入代码、日志或回复。

## 4. 权限与安全模型

手机 H5 的每次请求都必须同时满足：

1. `Authorization: Bearer <access_token>` 由 `current_user` 验签；
2. `require_admin(db, auth)` —— 非管理员返回 403，不返回任何设备信息；
3. 设备 `devices.tenant_id == auth["tenant"]`，跨租户一律 404；
4. 设备 `status='active'`；
5. 工具在 `device_capabilities.granted=TRUE`；
6. 工具在 `tool_definitions` 中 `transport='device'`、`enabled=TRUE`；
7. 本地运行时再次校验路径位于用户授权工作区；
8. 每次下发写 `audit_logs`（`phone.device.invoke`），设备网关另写 `device_requests`。

配对码换取令牌的接口保持匿名但一次性、短有效期；H5 不把配对码写入日志或 URL 历史
（兑换成功后 `history.replaceState` 清掉 `code`）。设备令牌只在前端内存与 Tauri 命令参数中
短暂存在，不落 localStorage、不落库。

## 5. 架构

```
手机浏览器 /phone
  │  Bearer token（配对码兑换或管理员登录）
  ▼
POST /api/phone/devices/{device_id}/invoke
  │  校验 admin + 租户 + 设备 + 能力 + 工具定义 + 审计
  ▼
services.agent_runtime.device_tools.call_device_tool(..., device_id=...)
  │  POST device-gateway /internal/invoke（带 device_id）
  ▼
device-gateway 定向选择该设备的 WebSocket → invoke 帧
  ▼
桌面端 ipx-local-runtime（Tauri 内嵌或独立进程）
  │  Workspace 边界校验 + 只读工具
  ▼
result 帧原路返回
```

## 6. 后端改动（精确到文件与函数）

### 6.1 `services/api/routers/phone.py`（新增）

- `router = APIRouter()`，沿用现有风格直接写 `/api/phone/...` 路径。
- 请求模型 `PhoneInvokeRequest`：
  - `tool: str`（必填，最长 120）
  - `arguments: dict = {}`
  - `timeout_ms: int = 30000`，范围 1000–60000
- `GET /api/phone/devices`
  - 依赖 `current_user` + `get_db`；先 `require_admin`。
  - 查询本租户 `status='active'` 的设备，按 `name, id` 排序。
  - 能力：`SELECT tool_name FROM device_capabilities WHERE tenant_id=? AND device_id=? AND granted=TRUE`。
  - 在线集合：`online_device_ids(tenant)`；不可达时 `gateway="unreachable"`、`online=null`。
  - 返回 `{ "devices": [{id,name,platform,workspace,capabilities,online,last_seen_at}], "gateway": "ok"|"unreachable" }`。
- `POST /api/phone/devices/{device_id}/invoke`
  - `require_admin`；`_device_or_404(db, tenant, device_id)`；`status` 必须 `active`。
  - 校验 `tool in granted`，否则 400，错误文案列出已授权能力。
  - 校验 `tool_definitions` 中存在 `name=? AND tenant_id=? AND transport='device' AND enabled=TRUE`，
    否则 400。
  - `arguments` 必须是对象；`local_read_file` 的 `path` 必须是非空字符串，
    `local_list_dir` 的 `path` 若存在必须是字符串；其余工具交给设备侧校验。
  - 用 `fastapi.concurrency.run_in_threadpool(call_device_tool, tenant, tool, arguments, timeout_ms, None, device_id)`
    执行，避免阻塞事件循环（`call_device_tool` 是同步 httpx）。
  - 成功：写 `audit(db, auth, "phone.device.invoke", "device", device_id,
    {"tool": tool, "timeout_ms": timeout_ms})` 并 commit；返回
    `{"device_id": device_id, "tool": tool, "result": <result>}`。
  - 失败：捕获 `DeviceError`，写同名审计（`details.status="failed"`、`details.error` 截断 500 字符）
    并 commit，然后返回 502，`detail` 用设备网关的真实原因（离线/超时/执行失败都在消息中）。
- 所有查询显式带 `tenant_id`，不 import `devices.py` 的私有函数。

### 6.2 `services/api/routers/__init__.py`

- 在 `ROUTERS` 中加入 `phone.router`。实现时按该文件现有导入/排序方式追加。

### 6.3 `services/agent_runtime/device_tools.py`

- `call_device_tool(tenant_id, tool_name, arguments, timeout_ms=DEFAULT_TIMEOUT_MS,
  run_id=None, device_id: str | None = None)`。
- `payload` 中仅在 `device_id` 非空时加入 `"device_id": device_id`，保持旧调用兼容。

### 6.4 `services/device_gateway/server.py`

- `InvokeBody` 增加 `device_id: str | None = None`。
- `/internal/invoke` 的定向逻辑（仅当 `body.device_id` 非空）：
  1. 在本进程 `registry` 中按 `tenant_id + device_id` 找在线会话；
  2. 找到则校验 `tool in session.capabilities`，不满足返回 403/502 的明确错误；
     通过后调用 `_dispatch(body, session)`；
  3. 本机没有则查 `presence.owner(tenant_id, device_id)`；有远端实例则 `_forward(instance, body)`，
     转发失败按离线处理；
  4. 都没有返回 404 `no online device with id ...`。
- `body.device_id` 为空时保持现有“按工具选负载最轻设备”的行为。
- `/internal/forward` 继续复用同一 `InvokeBody`，无需新增字段处理。

### 6.5 `services/api/main.py`

- 增加 `@app.get("/phone", include_in_schema=False)` 与 `@app.get("/phone/", include_in_schema=False)`，
  返回 `FileResponse(os.path.join(STATIC_DIR, "index.html"))`，让 H5 深链可直达。
- 不改静态目录挂载和 SPA 根路由。

### 6.6 测试 `tests/test_phone_console.py`（新增）

按现有测试夹具风格（FastAPI `TestClient` + 依赖覆盖/数据库夹具）覆盖：

1. 非管理员 `GET /api/phone/devices` → 403；
2. 管理员列表返回本租户设备与 `gateway` 状态；
3. 调用未授权工具 → 400；
4. 跨租户 `device_id` → 404；
5. 成功调用：monkeypatch `call_device_tool` 返回真实形状，断言响应与审计行；
6. `DeviceError` → 502 且审计包含 failed。
7. 网关定向：在 `tests/` 已有 device gateway 测试文件中补充“指定 device_id 只投递到该设备”的用例；
   如无现成夹具，用 `DeviceRegistry` 单测覆盖 pick/session 分支即可。

## 7. Web 手机 H5 改动

### 7.1 `web/src/types.ts`

新增：

```ts
export interface PhoneDevice {
  id: string;
  name: string;
  platform: string;
  workspace: string;
  capabilities: string[];
  online: boolean | null;
  last_seen_at: string | null;
}
export interface PhoneDeviceList {
  devices: PhoneDevice[];
  gateway: "ok" | "unreachable";
}
export interface PhoneInvokeResult {
  device_id: string;
  tool: string;
  result: unknown;
}
```

### 7.2 `web/src/api.ts`

- `request()` 的 `anonymous` 判断加入 `/auth/pairing-codes/redeem`。
- 新增：
  - `redeemPairingCode(code: string)` → `request<AuthResult>("/auth/pairing-codes/redeem",
    {method:"POST", body:{code}})`；
  - `phoneDevices()`；
  - `phoneInvoke(deviceId, input: { tool; arguments; timeout_ms? })`。

### 7.3 `web/src/phone/PhoneConsole.tsx`（新增）

- 启动流程：
  1. 读取 URL `code`；有 code 且当前无会话时调用 `api.redeemPairingCode`，成功后
     `session.set(access_token, undefined, refresh_token)`，再 `history.replaceState(null, "",
     "/phone")`；
  2. 有会话则 `api.me()` 恢复；失败清会话回到登录态；
  3. 无会话显示登录卡：企业标识、邮箱、密码（复用 `api.login`），另有“使用配对码”输入框。
- 登录后：
  - 标题“手机接入”，显示当前用户与“退出”；
  - `api.phoneDevices()` 加载；`gateway="unreachable"` 显示明确告警；
  - 设备卡片：名称、平台、工作区、在线/离线、能力 chips；离线设备不可选；
  - 工具下拉只列该设备 `capabilities` 中的项；`local_read_file` 必填路径，
    `local_list_dir` 路径可空；其它工具提供 JSON 参数文本框；
  - “下发”按钮调用 `api.phoneInvoke`，期间禁用并显示“执行中…”；
  - 结果区用 `<pre>` 展示 JSON 或文本，显示设备 ID、工具、耗时（前端计时）；
  - 403 时显示“手机控制台仅对管理员开放”，不展示设备数据；
  - 所有请求失败显示后端 `detail`，不伪造成功。
- 不引入路由库；页面内状态足够。

### 7.4 `web/src/phone/phone.css`（新增）

- 移动优先：`min-height: 100dvh`、安全区内边距、单列卡片、44px 触控高度；
- 复用现有设计变量（tokens.css / ui.css 中的颜色、圆角、边框），不引入新色板；
- 桌面浏览器宽度下限制 `max-width: 560px` 居中。

### 7.5 `web/src/main.tsx`

- 当 `window.location.pathname` 为 `/phone` 或 `/phone/` 时渲染 `<PhoneConsole />`，
  否则保持现有 `<App />`；导入 `./phone/phone.css`。

## 8. 桌面端反向连接改动

### 8.1 `desktop/src/runtime.ts`（新增）

- 基于 `@tauri-apps/api/core` 的 `invoke` / `isTauri`，以及 `@tauri-apps/api/event` 的 `listen`。
- 导出：
  - `runtimeAvailable = isTauri()`；
  - `startDeviceRuntime(input: {gateway, tenant_id, device_id, token, workspace})`；
  - `stopDeviceRuntime()`；`runtimeStatus()`；
  - `onRuntimeEvent(handler)` 监听 `runtime-event`，返回 `UnlistenFn`；
  - `gatewayFromApiOrigin(origin)`：`http→ws`、`https→wss`，末尾拼 `/device/ws`。
- 浏览器预览模式直接 reject “本地设备连接需要在桌面端应用内使用”，不伪造在线。

### 8.2 `desktop/src/views/devices.ts`

- `DevicesInput` 增加：
  - `runtime: { available: boolean; running: boolean; deviceId: string | null;
    message: string; tone: "" | "ok" | "warn" | "danger" }`；
  - `runtimeBusy: string | null`。
- 在统计卡下方新增“本机反向连接”面板：
  - 未运行：说明“选择一台已授权设备，本机会主动连到云端设备网关”，列出可连接设备按钮
    `data-dev-connect="<id>"`；
  - 运行中：显示设备 ID、最近事件（online / rejected / disconnected / tool_called），
    提供 `data-dev-disconnect`；
  - 非 Tauri 预览：显示“仅桌面端可用”，按钮禁用；
  - 工作区为空或目录不存在的错误原样展示。

### 8.3 `desktop/src/pages.ts`

- 设备页状态增加 `runtime` 与 `runtimeBusy`。
- 进入设备页时调用 `runtimeStatus()` 同步真实状态；`initPages` 时注册一次
  `onRuntimeEvent`，把事件映射成中文状态文案。
- 点击 `data-dev-connect`：
  1. 从当前登录用户取 `tenant_id`；
  2. `api.deviceToken(id)` 取一次性派生令牌；
  3. 用设备行的 `workspace`（为空则报错，不猜测目录）；
  4. `startDeviceRuntime({gateway: gatewayFromApiOrigin(API_ORIGIN), ...})`；
  5. 成功后刷新状态，失败展示错误。
- 点击 `data-dev-disconnect` 调 `stopDeviceRuntime()` 并刷新。
- 不把 token 写入 DOM、console 或持久化存储。

### 8.4 `desktop/src/api.ts`

- `API_ORIGIN` 改为 `(import.meta.env.VITE_API_ORIGIN ?? "http://localhost:18000").replace(/\/+$/, "")`，
  便于桌面构建指向公网 HTTPS 域名；默认值保持本地开发不变。

### 8.5 `desktop/src/pair.ts` + `desktop/index.html`

- 二维码载荷保持 `ipx://pair?code=...`（Expo 兼容）。
- 在二维码下方新增：
  - 配对码明文（mono 字体，`id="pair-code-text"`）与“复制配对码”按钮；
  - 一行提示：“手机浏览器打开 `<API_ORIGIN>/phone`，输入上方配对码即可登录。”
- 关闭弹窗时清空明文与提示。

## 9. 公网部署改动

### 9.1 `deployments/nginx/tls.conf`（以及 dev 的 nginx.conf，如有对应 server 块）

- 新增 `/device/ws` location，转发到 `http://device-gateway:8110`，必须带：
  - `proxy_http_version 1.1;`
  - `proxy_set_header Upgrade $http_upgrade;`
  - `proxy_set_header Connection "upgrade";`
  - `proxy_read_timeout 1h;`
- 不改 TLS、证书与其它 location。

## 10. 部署与验证步骤（执行阶段）

### 10.1 只读预检

- 本地 `source .env` 取 `IPX_SERVER_NAME` / `IPX_SERVER_PASSWORD`，不 echo。
- `sshpass -e ssh root@116.62.62.79`：
  - `docker ps --format '{{.Names}}\t{{.Image}}\t{{.Status}}'`
  - `cd /opt/ipx && docker compose ls` 与 `docker inspect ipx-api-1` 读取实际 compose 命令；
  - `ls -la /opt/ipx`，确认无 git、属主与写权限；
  - 记录 `ipx-api-1` / `ipx-device-gateway-1` 当前镜像 ID，便于回滚。
- 检查 `web/vite.config.ts` 的 `build.outDir` 与 API Dockerfile 的静态文件 COPY 路径，
  确认 `npm run build` 会更新 `services/api/static`。

### 10.2 同步与重建

- 本地 `cd web && npm run build`（typecheck + build）；
- `rsync -az` 仅同步：
  - `services/api/`（排除 `__pycache__`）
  - `services/device_gateway/`
  - `services/agent_runtime/device_tools.py`
  - `deployments/nginx/`
  - 不覆盖 `.env`、`secrets/`、`data/`
- 在 `/opt/ipx` 使用预检得到的 compose 命令：
  - `docker compose ... build api device-gateway`
  - `docker compose ... up -d --no-deps api device-gateway edge`
- nginx 配置变更后 reload/restart edge；观察 `docker logs --tail 100` 无异常。

### 10.3 公网验收

1. `curl -kfsS https://116.62.62.79.sslip.io/api/health` → 200；
2. `curl -kfsS https://116.62.62.79.sslip.io/phone` → 200 且返回 SPA HTML；
3. 用演示管理员登录，`GET /api/phone/devices` → 200；
4. 在本地用构建好的 `ipx-local-runtime` 以 `wss://116.62.62.79.sslip.io/device/ws`
   连接一台新注册设备，确认网关日志出现 `device ... connected`；
5. 手机 H5（Playwright 移动视口或真实浏览器）选择该设备，下发 `local_list_dir`，
   返回真实目录内容；
6. 断开运行时后再次下发，返回 502 且提示设备离线，证明没有缓存假结果；
7. 非管理员账号访问 `/api/phone/devices` → 403。

### 10.4 回滚

- 重建前记录旧镜像 ID；失败时 `docker tag <old-image> ipx-api:rollback` 并把容器
  指回旧镜像，`docker compose up -d --no-deps api`；nginx 配置恢复备份文件后 reload。

## 11. 验收标准

- 手机 H5 能通过配对码或管理员账号登录，看到真实设备在线状态；
- 选中的设备与实际执行设备一致（网关按 `device_id` 定向）；
- 桌面端一键连接后设备变为在线，断开后离线；
- 非管理员与跨租户访问被服务端拒绝；
- 所有下发都有 `audit_logs` 与 `device_requests` 记录；
- 公网地址可访问 `/phone` 与 `/device/ws`，部署后完整链路实测通过；
- 代码、日志、提交与回复中不出现任何密码、令牌或 `.env` 内容。

## 12. 需要批准的决定

1. 手机控制台 v1 **仅租户管理员**可用（与设备管理权限一致）。
2. 手机端只暴露设备已授权的只读工具，不提供写操作。
3. 二维码载荷保持不变，H5 通过“配对码 + 网页地址”进入，避免破坏 Expo App。
4. 部署只重建 `api`、`device-gateway`、`edge`，不动数据库与其它容器。

请批准后进入实现。
