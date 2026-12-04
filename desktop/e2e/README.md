# IPX Desktop 浏览器 GUI E2E（tauri-driver + WebdriverIO）

本目录用 **tauri-driver + WebdriverIO** 驱动真实的原生 WebView，验证浏览器子系统的
原生行为（多标签、导航、下载、Agent 操作、任务运行时、出口安全）。

> **重要：tauri-driver 不支持 macOS。**
> `tauri-driver` v2.2.0 的 `main.rs` 只在 `linux` / `windows` 下编译真实实现，其他平台
> 直接打印 `tauri-driver is not supported on this platform` 并 `exit(1)`；
> `safaridriver` 只能驱动 Safari.app，无法附加到 Tauri 内部的 WKWebView。
> 因此**本套件只能在 Linux（WebKitGTK）与 Windows（WebView2）上运行**。
> macOS 的真实 E2E 走 [`../e2e-macos/`](../e2e-macos/README.md)（调试态回环控制通道）。

## 为什么不用 Playwright 直接驱动

Playwright 只能驱动 Chromium/Firefox/WebKit 的**独立浏览器**，无法附加到 Tauri 内部的
WebView。Tauri 官方的原生 GUI 自动化路径是 `tauri-driver`（Linux 基于 WebKitGTK 的
WebDriver，Windows 基于 WebView2），因此本套 E2E 采用 WebdriverIO + tauri-driver。
Playwright 不适用于「原生 WebView 特有行为」的验收，这里不伪造等价性。

## 目录结构

```
desktop/e2e/
├── package.json            依赖与脚本
├── wdio.conf.ts            WebdriverIO 配置（自动拉起夹具与 tauri-driver）
├── tauri.e2e.json          仅 E2E 使用的 Tauri 配置（打开 withGlobalTauri）
├── fixtures/server.mjs     被测页面 + 「内网服务」两个本地 HTTP 服务
├── helpers/bridge.ts       调试桥调用、轮询、状态读取
└── specs/
    ├── browser/            tabs / navigation / downloads / agent-actions
    ├── browser-task/       create-task / approval / pause-resume / cancellation / recovery
    └── security/           redirect / ssrf / permissions
```

## 前置条件

1. **构建 E2E 版应用**（只给 E2E 打开 `withGlobalTauri`，生产构建不受影响）：
   ```bash
   cd desktop
   npm run tauri -- build --debug --no-bundle --config ../e2e/tauri.e2e.json
   ```
   说明：仓库没有 `cargo tauri` 子命令，必须走 `npm run tauri`（`@tauri-apps/cli`）。
   必须带 `--debug`：调试桥的实现只在 `cfg(debug_assertions)` 下编译，Release 构建里没有它。
2. **安装 tauri-driver**（WebDriver 服务）：
   ```bash
   cargo install tauri-driver
   ```
   仅 Linux / Windows 可用；macOS 上执行会直接退出（见顶部说明）。
3. **安装依赖**：
   ```bash
   cd desktop/e2e && npm install
   ```

## 测试环境安全约束（必须遵守）

| 约束 | 说明 |
| --- | --- |
| **不连生产数据库/网关** | E2E 运行前必须把 `IPX_DEVICE_GATEWAY_URL` 等环境变量指向测试环境，或直接不配置网关；调试桥只操作本机浏览器状态，不写数据库 |
| **夹具不使用真实凭证** | `fixtures/server.mjs` 只提供静态页面与回显服务，没有任何账号、令牌或用户数据 |
| **调试桥三层隔离** | ① 仅调试构建存在（Release 由 `scripts/check-release-no-e2e.sh` 校验）；② 仅主窗口可调用（子 WebView 一律拒绝）；③ 仅 `IPX_E2E=1` 启用 |
| **Release 门禁** | `bash desktop/scripts/check-release-no-e2e.sh` 必须通过：Release 产物不含任何 E2E 动作字符串 |
| **普通网页不可调用** | Tauri 自带「远程源禁止自定义命令」防护（以 `Origin` 头判定，脚本无法伪造）；调试桥再叠加调用方 webview 标签校验 |

## 运行

```bash
cd desktop/e2e
npm test                # 全量
npm run test:browser    # 浏览器基础行为
npm run test:task       # 任务运行时
npm run test:security   # 出口安全
```

`wdio.conf.ts` 的 `onPrepare` 会自动启动夹具服务（127.0.0.1:8787 / 8788）与 `tauri-driver`，
并设置 `IPX_E2E=1` 以启用调试桥；`onComplete` 负责清理。

## 调试桥（`browser_e2e_bridge`）

真实 GUI 自动化拿不到网关侧的 Agent 通道，因此桌面端提供一个**仅在 `IPX_E2E=1` 时可用**
的 Tauri 命令，让 E2E 能驱动 Agent / 任务 / 安全场景：

| action | 用途 |
| --- | --- |
| `state` | 标签、活动标签、出口代理端口、任务列表 |
| `agent_navigate` | 走 Agent 严格策略导航（安全场景断言拒绝行为） |
| `user_navigate` | 走用户策略 + 受控出口代理导航 |
| `read_page` | 读取页面快照（页面内容在子 WebView，WebDriver 无法直接读） |
| `task_create` / `task_control` | 创建任务、暂停/恢复/取消/审批 |
| `simulate_interrupt` | 把在途任务标记为待恢复（模拟崩溃） |
| `budget_push` | 模拟网关预算事件（验证 sequence 去重） |
| `set_settings` | 覆盖 `allowLocalEgress` / `agentEnabled` / `blockedHosts` |
| `proxy_audit` | 读取出口代理审计日志（安全断言的权威依据） |
| `nav_integrity` | 读取导航事件完整性统计与时间线（BW-09-03 复核） |
| `reset_tabs` | 关闭全部标签并销毁原生 WebView（场景隔离） |
| `panel_show` | 把浏览器面板切到前台并给活动标签可见矩形（避免隐藏视图节流定时器） |

macOS 的 `../e2e-macos/` 通过回环控制通道调用**同一批动作实现**，因此上表对两套入口同时成立。

**生产构建不会设置 `IPX_E2E`，该命令直接返回错误。**

## 夹具与安全断言的关系

夹具服务跑在回环地址上，因此多数用例需要 `allowLocalEgress=true` 才能加载页面。
这不影响安全断言，因为：

- **云元数据（169.254.169.254）与链路本地地址不受 `allowLocalEgress` 影响**，始终被拒绝；
- **Agent 策略**对私有/回环/元数据地址始终拒绝，与出口开关无关；
- 关闭 `allowLocalEgress` 后，回环地址的连接会在出口代理层被拒绝。

## 当前状态（如实说明）

| 项 | 状态 |
| --- | --- |
| 规格与脚手架 | 已完成（12 个 spec 文件，覆盖标签/导航/下载/Agent/任务/安全） |
| 调试桥与夹具 | 已实现，随应用构建 |
| **真实 GUI 执行** | **未执行**：本套件依赖 tauri-driver，macOS 无法运行；Linux / Windows 尚未验证 |
| macOS | 由 `../e2e-macos/` 承担（回环控制通道），见该目录 README 与验收报告 |

因此本套 E2E 目前是「可运行的验收套件」，**不是已通过的验收结果**。
在 Linux / Windows 真实环境跑通前，本套件不得标记为完成。
