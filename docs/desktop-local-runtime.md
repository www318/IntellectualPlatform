# IPX Desktop 与本地运行时（设备通道）

本地工具不在服务器上执行：用户电脑上的 Rust 运行时**主动出站**连到网关，服务端需要时把调用下发过去。服务端从不反向拨号，也不需要知道用户的 IP。当前支持工作区内读文件/列目录、逐次审批的受控命令，以及 macOS 原生、Windows/Linux 经 agent-desktop 的辅助功能 Computer Use。

```
┌────────────────┐   WS /device/ws    ┌──────────────────┐   POST /internal/invoke   ┌────────────┐
│ IPX Desktop    │ ─────────────────► │  device gateway  │ ◄──────────────────────── │  API /     │
│ (Tauri 2)      │   hello / result   │  (单实例, 8110)   │   X-IPX-Internal          │  Agent 运行时│
│ + local runtime│ ◄───────────────── │  帧转发 + 审计    │ ─────────────────────────► │ 执行器      │
└────────────────┘   invoke / ping    └──────────────────┘     404 / 504 / 502        └────────────┘
        │                                     │
        ├── 工作区文件/命令（命令逐次审批）       └── devices / device_capabilities / device_requests
        ├── macOS AX Computer Use（操作逐次审批）
        └── Windows UI Automation / Linux AT-SPI（agent-desktop，操作逐次审批）
```

## 1. 组件

| 位置 | 作用 |
| --- | --- |
| `services/device_gateway/protocol.py` | 帧编解码、设备令牌与内部令牌派生（HMAC-SHA256） |
| `services/device_gateway/registry.py` | 进程内在线表：按租户 + 能力选设备、按 `request_id` 关联结果、超时 |
| `services/device_gateway/server.py` | FastAPI：`WS /device/ws`、`POST /internal/invoke`、`GET /internal/devices`、`GET /health` |
| `services/agent_runtime/device_tools.py` | API 侧调用网关的客户端，把 404/504/502 翻成 `DeviceError` |
| `services/agent_runtime/execution.py` | 执行器 `transport='device'` 分支（`asyncio.to_thread`，期限小于步骤预算） |
| `desktop/runtime/` | Rust 本地运行时（协议、工作区边界、本地工具、跨平台 Computer Use、重连） |
| `desktop/src-tauri/` | Tauri 2 命令层：启动/停止运行时、本地试运行、事件转发 |
| `desktop/src/` | 界面（Vite + TS） |
| `scripts/device_gateway_smoke.py` | 端到端冒烟：注册设备 → 模拟设备 → invoke → 校验审计 |
| `deployments/postgres/migrations/V046__devices_and_local_tools.sql` | 三张表、RLS、`transport='device'` 工具定义 |

## 2. 协议

窄协议，只有四种帧：

| 方向 | type | 关键字段 |
| --- | --- | --- |
| 设备 → 服务端 | `hello` | `tenant`, `device_id`, `token`, `workspace`, `platform`, `capabilities` |
| 服务端 → 设备 | `hello_ok` | `device_id`, `capabilities`（**授权交集**） |
| 服务端 → 设备 | `hello_rejected` | `reason` |
| 服务端 → 设备 | `invoke` | `request_id`, `tool`, `arguments`, `deadline_ms` |
| 设备 → 服务端 | `result` | `request_id`, `ok`, `result` 或 `error`, `elapsed_ms` |
| 双向 | `ping` / `pong` | — |

单帧上限 2 MB（两侧一致）。设备声明的能力必须与服务端 `device_capabilities.granted`
取交集，为空直接拒绝握手——设备不能靠自报能力获得未授权的工具。

关闭码：`4408` 握手超时、`4400` 帧解码失败、`4403` 令牌/状态/能力不通过。

`POST /internal/invoke` 的异常映射：`404` 无在线设备、`504` 设备超时、`502` 设备执行失败。
每次下发（含失败）都会写一行 `device_requests`；离线时 `device_id` 为空。

## 3. 安全边界

* **令牌**：`HMAC(IPX_INTERNAL_HMAC_SECRET, "ipx-device:{tenant}:{device}")`，确定性派生，
  不单独存表。轮换密钥即吊销全部设备；单台吊销把 `devices.status` 置 `revoked`。
* **内部接口**：`X-IPX-Internal` 头，令牌由同一密钥派生且与设备令牌不同域。
* **工作区**：运行时的三道检查——拒绝绝对路径、拒绝 `..`、`canonicalize` 后比对前缀
  （挡住指向工作区外的符号链接）。`Workspace::resolve` 是唯一入口。
* **工作区文件**：`local_read_file` / `local_list_dir` 只能访问已授权工作区；`local_run_command` 也限定工作目录，但命令以当前操作系统用户权限运行，且每次调用必须经过审批。
* **Computer Use**：macOS 使用系统 Accessibility API；Windows/Linux 通过 Apache-2.0 的 agent-desktop 原生 CLI 调用 UI Automation / AT-SPI，需在设备运行环境安装并能从 `PATH` 找到 `agent-desktop`，或设置 `IPX_AGENT_DESKTOP_BIN`。控件操作使用带快照作用域的 ref；坐标操作会使用可见输入。点击、输入、快捷键、滚动与切换前台均逐次审批。工具只在外部后端可用时向服务端注册。
* **界面覆盖范围**：操作读取系统可访问性树；目标应用若不暴露可访问性元素，语义操作无法可靠执行。macOS 需要辅助功能授权；Linux 需要图形会话和可达的 AT-SPI 总线（Wayland 的物理坐标操作受限）；Windows 需要交互式桌面会话。无需复制 cc-haha 的受限制源码。

Windows/Linux 安装原生桥接工具：`npm install --global agent-desktop`。如果运行 IPX Desktop 时 npm 全局目录不在 `PATH`，在启动桌面应用前设置 `IPX_AGENT_DESKTOP_BIN` 为可执行文件的完整路径。运行时检测到桥接工具后才向设备网关声明 Computer Use 能力；桥接工具应与 IPX Desktop 在同一个已登录的图形会话中运行。
* **出站**：网关不监听公网端口，设备连接经 edge 的 `/device/ws`（wss）转发。

## 4. 设备注册接口

管理员在网页上完成配对，不需要手工写 SQL。全部位于 `services/api/routers/devices.py`，
要求租户管理员角色（`require_admin`），每一步都写审计事件。

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| `POST` | `/api/devices` | 注册设备并**同时授权**能力，返回一次设备令牌 |
| `GET` | `/api/devices` | 列表，附 `online` 与会话能力；`gateway` 字段区分"无设备在线"与"网关不可达" |
| `PATCH` | `/api/devices/{id}` | 改名 / 改平台 / 改工作区 / `status=active\|revoked` |
| `PUT` | `/api/devices/{id}/capabilities` | 用完整集合覆盖授权，返回 `reconnect_required` |
| `DELETE` | `/api/devices/{id}` | 软吊销（`status='revoked'`），并让网关断开在线连接 |
| `POST` | `/api/devices/{id}/token` | 重新配对：把派生令牌再给一次；已吊销返回 `409` |
| `GET` | `/api/devices/{id}/requests` | 调用明细：最近下发审计（工具、状态、参数、错误、耗时），可按 `status` 过滤、`limit` ≤ 200 |

几点约束：

* `capabilities` 必须是该租户已定义且 `transport='device'` 的工具名，未知工具整单 `400`，
  不会留下"注册了一半"的设备行；
* 令牌不落库，只在注册与重新配对时返回；轮换 `IPX_INTERNAL_HMAC_SECRET` 即吊销全部设备；
* 改授权与吊销都会调用网关的 `disconnect`，让在线连接立刻按新状态重新握手——
  只改数据库不会让已建立的 WebSocket 失效。

管理界面在左侧导航「本地设备」：注册表单勾选授权能力，注册成功后就地显示
`device_id` 与令牌（可复制）；列表里每台设备可改名、改授权、取令牌、吊销/启用，
`online` 与 `gateway` 状态直接来自上表的两个字段；「调用明细」按设备展开最近的
下发审计，可按状态筛选。相关前端在 `web/src/components/AdminWorkspace.tsx`
（`devices` 模块）与 `web/src/api.ts`。

## 5. 部署

设备网关**必须单实例**：连接只存在于持有 WebSocket 的那个进程里，多副本会出现
“设备在线却提示离线”。`deployments/compose/compose.yaml` 里已按此注释，并且
`edge` 会在网关 healthy 后才启动（nginx 启动时即解析 upstream）。

```bash
# 只起设备通道所需的最小集合（数据库 + 迁移 + 网关）
docker compose --env-file .env -f deployments/compose/compose.yaml \
  --profile core up -d --build postgres db-migrate device-gateway

# 迁移版本应为 46
docker compose --env-file .env -f deployments/compose/compose.yaml \
  exec -T postgres psql -U ipx -d ipx -c \
  "select max(version::int) from flyway_schema_history where success"
```

edge 配置（`deployments/nginx/nginx.conf`、`tls.conf`）新增：

```nginx
location = /device/ws {
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_buffering off;
    proxy_read_timeout 3600s;
    proxy_pass http://ipx_device;
}
```

环境变量：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `IPX_DEVICE_GATEWAY_PORT` | `8110` | 网关监听端口 |
| `IPX_DEVICE_GATEWAY_HOST` | `0.0.0.0` | 监听地址 |
| `IPX_DEVICE_GATEWAY_URL` | `http://device-gateway:8110` | API 侧调用网关的内部地址 |
| `IPX_INTERNAL_HMAC_SECRET` | — | 派生设备令牌/内部令牌；生产必须配置且足够长 |

## 6. 运行本地运行时

```bash
cd desktop/runtime
cargo build --release

./target/release/ipx-local-runtime \
  --gateway wss://ipx.example.com/device/ws \
  --tenant  <tenant uuid> \
  --device-id <device uuid> \
  --token <服务端派生的设备令牌> \
  --workspace /Users/me/Documents/project
```

也支持同名环境变量（`IPX_DEVICE_GATEWAY_URL`、`IPX_TENANT_ID`、`IPX_DEVICE_ID`、
`IPX_DEVICE_TOKEN`、`IPX_WORKSPACE`、`IPX_DEVICE_CAPABILITIES`、`IPX_DEVICE_MAX_BYTES`）。
握手被拒（令牌错/设备吊销/无授权能力）时进程以退出码 `3` 结束，不会无限重连；
网络断开按 1/2/4/…/30 秒退避，握手成功后重新从 1 秒起算。

## 7. 桌面端

```bash
cd desktop
npm install
npm run tauri dev      # 开发
VITE_API_ORIGIN=https://ipx.example.com npm run tauri build   # 指向云端后端
npm run tauri build    # 打包（macOS 需签名/公证后才可分发）
```

桌面端默认连接 `http://localhost:18000`；构建正式包时用 `VITE_API_ORIGIN` 指向公网
HTTPS 域名，反向连接会自动换成 `wss://`。

界面做三件事：一键连接/断开本机运行时、看运行事件（上线/断线/工具调用）、在本地
试运行只读工具（不经过服务端，用来确认工作区边界）。「本地设备」页顶部的
“本机反向连接”会为选中的已授权设备取派生令牌并启动 Tauri 内嵌运行时，主动连到
`wss://<API 域名>/device/ws`；设备令牌只在本机内存中传递，不写入磁盘。

手机浏览器可打开同一 SPA 的 `/phone`：用租户管理员账号或一次性配对码登录，查看
设备在线状态并下发已授权的只读工具。该接口要求管理员角色，且每次都按 `device_id`
定向到选中的设备。

## 8. 验证

```bash
# 运行时：协议、工作区越界、结果帧、握手被拒、退避重置
cd desktop/runtime && cargo test

# 桌面命令层
cd desktop/src-tauri && cargo test

# 服务端：注册接口、迁移、握手、审计（需要 PostgreSQL，测试库会被重建）
python3 -m pytest tests/test_devices_api.py tests/test_device_gateway.py \
  tests/test_device_gateway_db.py tests/test_device_presence.py -q

# 端到端（容器内执行，网关不对外暴露）
docker compose --env-file .env -f deployments/compose/compose.yaml \
  exec -T device-gateway python scripts/device_gateway_smoke.py \
  --tenant-id <tenant uuid> --user-id <user uuid>
```

冒烟脚本会建一台一次性设备、握手、下发一次读文件、再下发一次越界路径（必须被
设备拒绝成 502），最后检查 `device_requests` 里 `ok` 与 `failed` 两行都存在。

## 9. 已知限制

* 网关单实例，没有多副本广播；要做 HA 需要按设备路由的粘性层。
* UI 中的点击/输入/按键会改变目标应用状态；每次操作经审批，但不提供独立虚拟桌面。用户同时操作同一应用时可能产生干扰。
* 网页设备面板只做注册/改名/授权/吊销/取令牌，不展示历史调用明细；
  设备行也可以由 `scripts/device_gateway_smoke.py` 这类脚本直接写入用于快速验证。
* Tauri 打包需要各平台签名配置；仓库内只提供 `icons/` 与 `tauri.conf.json`。
