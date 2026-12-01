# 任务清单：手机 H5 远程接入 + 桌面端反向连接

对应规格：`specs/phone-h5-remote-access/spec.md`
执行前置：用户批准规格。

## T1 网关按设备定向调用

- [x] `services/device_gateway/server.py`：`InvokeBody` 增加可选 `device_id`。
- [x] `/internal/invoke`：优先按 `tenant_id + device_id` 选择本机会话；不在本机则查
      `presence.owner` 并 `_forward`；都不存在返回 404；校验该会话能力。
- [x] `services/agent_runtime/device_tools.py`：`call_device_tool` 增加 `device_id` 参数并写入请求体。
- 验证：`pytest tests/ -k device`（现有设备网关用例）+ 新增定向用例。

## T2 手机控制台后端 API

- [x] 新增 `services/api/routers/phone.py`：`GET /api/phone/devices`、
      `POST /api/phone/devices/{device_id}/invoke`，按规格实现权限、能力、工具定义、
      参数、审计与错误映射。
- [x] `services/api/routers/__init__.py`：注册 `phone` router。
- [x] 新增 `tests/test_phone_console.py`：403、列表、未授权工具、跨租户、成功、失败审计。
- 验证：`pytest tests/test_phone_console.py -q`。

## T3 手机 H5 页面

- [x] `web/src/types.ts`：新增 `PhoneDevice`、`PhoneDeviceList`、`PhoneInvokeResult`。
- [x] `web/src/api.ts`：`pairing-codes/redeem` 设为匿名；新增 `redeemPairingCode`、
      `phoneDevices`、`phoneInvoke`。
- [x] 新增 `web/src/phone/PhoneConsole.tsx`：配对码兑换、管理员登录、设备列表、
      工具与参数、下发结果、403 说明、退出。
- [x] 新增 `web/src/phone/phone.css`：移动优先样式，复用设计变量。
- [x] `web/src/main.tsx`：`/phone` 渲染 `PhoneConsole`。
- [x] `services/api/main.py`：`/phone` 与 `/phone/` 返回 SPA `index.html`。
- 验证：`cd web && npm run typecheck && npm run build`；本地启动 API，Playwright
  375×812 视口完成登录→列表→下发。

## T4 Web API 与页面联调

- [x] 用演示租户管理员登录 `/phone`，确认非管理员 403 文案与管理员正常列表。
- [x] 网关不可达时显示“网关不可达”，不下发、不伪造结果。
- 验证：手动/Playwright 截图与 console 无错误。

## T5 桌面端反向连接

- [x] 新增 `desktop/src/runtime.ts`：包装 `start_runtime` / `stop_runtime` /
      `runtime_status` / `runtime-event`，并提供 `gatewayFromApiOrigin`。
- [x] `desktop/src/views/devices.ts`：新增“本机反向连接”面板与连接/断开按钮。
- [x] 桌面端设备页的真实状态、事件监听与连接/断开逻辑已在 `desktop/src/main.ts` 接线；
      令牌只在内存中使用。
- [x] `desktop/src/api.ts`：`API_ORIGIN` 支持 `VITE_API_ORIGIN`，默认本地地址不变。
- 验证：`cd desktop && npm run typecheck && npm run build` 通过；
      `cargo test --manifest-path desktop/src-tauri/Cargo.toml` 通过；
      `ipx-local-runtime` 以公网 `wss` 上线并完成真实调用（同一运行时库）；
      Tauri 命令契约（`request` / `runtime-event`）与前端封装逐字段核对一致。

## T6 配对弹窗补充 H5 入口

- [x] `desktop/index.html`：二维码下方增加配对码明文、复制按钮、H5 地址提示。
- [x] `desktop/src/pair.ts`：填充/清空配对码明文，复制按钮行为，保留 `ipx://` 二维码。
- 验证：桌面端预览中生成二维码，明文与二维码内容一致；关闭后清空；无 console 错误。

## T7 公网 edge 转发设备 WS

- [x] 检查 `deployments/nginx/tls.conf`（及 dev 配置）现有 server 块。
- [x] 增加 `/device/ws` 反向代理与 Upgrade 头，指向 `device-gateway:8110`（现有配置已具备，无需修改）。
- 验证：本地 `nginx -t`（如可用）或部署后 `wss` 握手测试。

## T8 部署预检（只读）

- [x] 本地 `source .env`（不回显密码），用 `sshpass` 登录服务器。
- [x] 记录容器、镜像 ID、实际 compose 命令、`/opt/ipx` 目录状态。
- [x] 确认 Web 构建输出路径与 API 镜像 COPY 路径。
- 产出：一份执行记录（不包含任何密钥）。

## T9 构建与增量部署

- [x] `cd web && npm run build`。
- [x] `rsync` 同步 `services/api/`、`services/device_gateway/`、
      `services/agent_runtime/device_tools.py`、`deployments/nginx/`；
      排除 `.env`、`secrets/`、`data/`、`__pycache__`。
- [x] `docker compose ... build api device-gateway`。
- [x] `docker compose ... up -d --no-deps api device-gateway edge`（edge 因网关容器 IP 变化单独重建）。
- [x] 检查 `docker ps` 与三容器日志。
- 验证：`/api/health` 200、`/phone` 200。

## T10 公网端到端验收

- [x] 演示管理员登录，`GET /api/phone/devices` 200。
- [x] 本地 `ipx-local-runtime` 以 `wss://116.62.62.79.sslip.io/device/ws` 注册并上线。
- [x] H5 下发 `local_list_dir` 返回真实目录；断开后返回离线错误。
- [x] 非管理员访问返回 403（本地用例）；公网跨租户返回 404。
- [x] 检查 `device_requests` 与 `audit_logs` 有对应记录。
- 产出：验收结果汇总（不含令牌/密码）。

## T11 文档与清理

- [x] 如实现细节与 `docs/desktop-local-runtime.md` 不一致，最小更新该文档中
      “如何连接”的说明（仅当行为变化需要）。
- [x] 确认没有新增临时脚本、构建缓存或调试文件进入工作区（临时脚本均在 `/tmp`）。
- 验证：工作区原本就有大量未提交改动；本次仅新增/修改预期文件，相关测试重新通过。
