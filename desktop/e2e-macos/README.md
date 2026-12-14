# IPX Desktop 浏览器真实 macOS E2E（BW-11-01 / 02 / 04）

macOS 上没有可用的原生 WebDriver（`tauri-driver` 只支持 Linux / Windows，`safaridriver`
无法附加 Tauri 内部的 WKWebView），因此本目录**不用 WebDriver**，而是用一条只在调试构建
存在的回环控制通道驱动**真实应用 + 真实 WKWebView + 真实受控出口代理**。

```
Node harness ──HTTP 127.0.0.1:<随机端口> + 随机令牌──► 桌面应用（调试构建）
                                                        ├─ WKWebView（真实页面与子资源）
                                                        ├─ 受控出口代理（真实策略与审计）
                                                        └─ 夹具服务 8787 / 8788（真实请求记录）
```

## 与 `../e2e/` 的关系

| | `../e2e/`（tauri-driver + WebdriverIO） | 本目录（回环控制通道） |
| --- | --- | --- |
| 平台 | Linux / Windows | macOS |
| 驱动方式 | WebDriver 真实点击 UI | 控制通道调用与调试桥相同的动作实现 |
| GUI 交互层 | 覆盖（按钮、地址栏） | **不覆盖**（如实记录，见下） |
| 网络与安全断言 | 覆盖 | 覆盖（且更严格：逐请求比对代理审计） |

两套入口共用同一批调试桥动作实现（`e2e_bridge_impl`）与同一个夹具服务。

## 安全边界

控制通道（`src-tauri/src/browser/e2e_control.rs`）：

1. **仅调试构建编译**（`#[cfg(debug_assertions)]`）：Release 产物不含本模块任何字符串，
   由 `desktop/scripts/check-release-no-e2e.sh` 校验。
2. **仅 `IPX_E2E=1` 时监听**：否则进程不打开任何端口。
3. **仅绑定 127.0.0.1**，端口由内核随机分配。
4. **随机令牌**：每次启动生成 32 字节随机令牌，必须通过 `X-IPX-E2E-Token` 头常量时间比对；
   令牌只写入 `IPX_E2E_CONTROL_FILE`（0600）。
5. **拒绝带 `Origin` 头的请求**：浏览器发起的跨域请求必然带 `Origin`（脚本无法伪造），
   因此普通网页无法借本通道驱动浏览器。
6. **`Host` 必须是 `127.0.0.1:<端口>`**：防止「域名解析到回环」的绕过形态。

测试环境约束：

* 被测应用用独立 `identifier`（`ai.ipx.desktop.e2e`）构建，浏览器状态、历史、设置、任务
  全部落在独立配置目录，**不读写真实用户数据**。
* 不配置任何网关地址，应用不会连接任何后端或数据库。
* 夹具服务只提供静态页面与回显，**不含任何账号、令牌或用户数据**。

## 运行

```bash
cd desktop/e2e-macos
npm run build:app          # 调试构建 + 独立 identifier
npm test                   # 全部场景
npm run test:ssrf          # BW-11-02 SSRF 组
npm run test:redirect      # BW-11-02 重定向组
npm run test:subresource   # BW-11-04 子资源组
```

`node run.mjs counter` 是 P1 的浏览器执行层机制验收：在真实 Tauri debug + WKWebView 中
用 BrowserTask 契约执行 14 步计数器计划（B01），并用 `?broken=minus` 复现“减号失效→
verify 准确失败→修复版全量重跑”（B02）。它不覆盖“从需求写代码→构建→交付”的产品级
编程闭环；设置 `IPX_E2E_EVIDENCE_DIR=<绝对路径>` 时可另存 B01/B02 的完整任务 JSON。

`node run.mjs delivery` 是更进一步的 B01/B02 样例：脚本在临时目录写入计数器项目源码，
由真实项目脚本监听随机端口，把缺陷注入到同一份源文件并重启，修复也是对该文件的最小
改动，随后全量重跑同一份 14 步计划；仍由验收脚本驱动，不是产品内置的自动修复编排器。
设置 `IPX_E2E_EVIDENCE_DIR=<绝对路径>` 可保存构建摘要、补丁和两轮任务 JSON。若同时传入
`IPX_API_URL`、`IPX_API_TOKEN`、`IPX_RUN_ID`，三次尝试会通过正式
`POST /api/runs/{run_id}/deliveries` 写成记录（失败轮和修复轮的 parent 由接口返回的
attempt id 关联）。

`node run.mjs agent-counter` 是第 6 轮新增的真实 Workspace Coder 样例：它不生成 HTML，
而是用 `IPX_AGENT_WORKTREE=<路径>` 启动真实 Workspace Coder 写入后的 worktree 里的
`server.mjs`，再在真实 Tauri debug + WKWebView 中跑同一 14 步计数器计划、验证刷新归零，
并把运行报告写入证据目录；可同时传入 `IPX_RUN_ID` 记下来源 run。它只做启动/验证，
不创建 run、审批或交付 attempt，也不是产品内置编排。

`node restart.mjs` 是 R01 的重启机制子集（不并入 `run.mjs`，因为它要顺序启动两个 Harness）：
先创建一条只含 `wait` 的 BrowserTask 并在第 1 步在途时退出应用，再用同一 app data 冷启动，
核对任务从 `running` 恢复到 `completed`、第 1 步 attempts 从 1 到 2，以及恢复过程未发起页面请求。
它不覆盖产品项目/代码产物或构建摘要 UI；build（源码 commit + debug 二进制 sha256）只写入证据 JSON。

退出码：任何断言失败或场景异常中止时为 1。报告与应用日志写在系统临时目录（路径打印在末尾），
加 `--clean` 可在结束后清理。

## 断言依据（不采信页面自述）

| 证据 | 用途 |
| --- | --- |
| 出口代理审计日志（`proxy_audit`） | 代理侧真实决策：放行 / 拒绝、目标、原因 |
| 夹具服务端请求日志（`GET /__log`） | 请求是否真的到达；含 WebSocket upgrade |
| 页面快照文本（`read_page`） | 内容是否泄露、探测是否完成 |

夹具对每个响应返回 `Connection: close`，因此**每个请求都会新建连接并产生一条代理决策**；
「到达夹具的请求数 > 代理放行条目数」即判定为绕过代理。

## 覆盖范围

已覆盖：

* Agent 策略对回环 / 私有网段 / 链路本地 / 云元数据 / CGNAT / 基准网段 / 内网主机名的拒绝，
  且不产生任何连接尝试。
* 用户顶层导航策略（`check_user_target` + 导航前解析校验）在严格与放宽两种设置下的放行 / 拒绝，
  以及被拒绝时是否完全没有连接产生。
* 重定向逐跳校验：同源多跳、链尾落到云元数据、Agent 导航的重定向链。
* 子资源：fetch / XHR / img / script / css / iframe / WebSocket / Service Worker，
  以及「先加载页面再收紧策略」后的行为。

**已知未通过项（如实记录）**：

* 子资源不经过受控出口代理（回环 / 链路本地目标），`allowLocalEgress` 对子资源无效。
  根因与未决项见 `docs/desktop/browser-egress-security.md` 第 7 节。

**未覆盖（不得据此宣称 GUI 验收完成）**：

* 真实鼠标 / 键盘的 GUI 交互层（标签栏点击、地址栏输入、下载面板操作）。
* QUIC / HTTP3 / WebRTC 的 UDP 出站行为（BW-11-03，需抓包，另行验证）。
* 长时间运行与资源泄漏（BW-11-05）。
* Windows WebView2 / Linux WebKitGTK（BW-11-06 / 07）。

## 注意

夹具跑在回环地址上，因此**顶层导航必须先 `set_settings { allowLocalEgress: true }`** 才能加载页面
（默认策略拒绝本地导航）；云元数据 / 链路本地 / CGNAT / 基准网段不受该开关影响。
