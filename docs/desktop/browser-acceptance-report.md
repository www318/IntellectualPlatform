# IPX Browser 生产验收报告（BW-10 / BW-11）

本报告按 BW-10 的 15 项验收清单逐项给出**证据与状态**，并附 BW-11 的真实执行结果。
状态只有四种：

- **已验证**：有自动化测试证据（本轮已执行通过）。
- **已实现未验证**：代码已落地，但缺少真实网络/真实 GUI/跨平台执行证据。
- **未通过**：真实执行后结论为不成立（附证据）。
- **未实现**：能力不存在。

> 硬性原则：未经真实网络连接与真实 GUI 验证的能力，一律不标记为完成。

## 0. 门禁基线

| 项 | 结果 |
| --- | --- |
| Rust 单元测试 | **165 通过**（BW-10 的 154 + 控制通道 7 + 出口启动回归 1 + 用户策略 2 + 其余增量） |
| Rust fmt | 通过 |
| browser 子系统 clippy | **0 警告**（无关模块 im/runtime/workspace 的既有警告未触碰） |
| 前端测试 | 207 通过（27 个文件通过）；`dispatch.test.ts` 无法加载 |
| 前端 typecheck / 生产构建 | **当前不通过**：2 个错误，均来自并行会话未完成的 `PluginDetailPage` / `PluginMarketPage`（与 BW-11 无关） |
| 网关 Python 测试（预算推送） | 7 通过 |
| Release 不含调试桥/控制通道 | `desktop/scripts/check-release-no-e2e.sh` 通过 |

## 1. 验收清单

| # | 验收项 | 状态 | 证据 / 缺口 |
| --- | --- | --- | --- |
| 1 | DNS Rebinding | **顶层已验证 / 子资源未通过** | 代理只解析一次并连接已校验 IP（`rebinding_second_answer_cannot_take_effect`）；顶层导航新增导航前解析校验。**子资源层未关闭**：本地网络目标不经代理，策略与 WebView 解析之间仍存在窗口 |
| 2 | SSRF | **顶层已验证 / 子资源未通过** | 顶层：Agent 11 个目标 + 用户策略 10 个危险目标全部拒绝，被拒时代理审计 0 条、夹具与内网 0 请求（真实执行）。**子资源未通过**：回环与链路本地子资源绕过代理 |
| 3 | 私有网络访问 | **顶层已验证 / 子资源未通过** | 顶层由 `check_user_target` 按 `allowLocalEgress` 判定（与代理同一套 IP 规则）；子资源仍可直达内网 |
| 4 | IPv6 绕过 | **顶层已验证 / 子资源未通过** | 顶层覆盖 `::1` / `fc00::` / `fe80::` / `::ffff:x`；实测 `[::1]` 子资源无代理决策 |
| 5 | 重定向绕过 | **顶层已验证** | 链尾元数据地址未被加载（标签 host 仍为夹具、页面无元数据特征）；链上每一跳都到达夹具。链尾拦截依赖 `on_navigation` 策略（单测覆盖），本机无法从网络侧区分「策略拦截」与「连接失败」 |
| 6 | 子资源访问 | **WKWebView 未通过（应用侧不可关闭）/ Chrome 后端已验证** | BW-12 实测定论：NWProxyConfig 无公开 excludedDomains setter，内部 ivar 写入触发 ObjC 崩溃，WKWebView 本地绕过无法应用侧关闭（见 egress 文档 §7.6）；ChromeDevToolsProvider 经 `--proxyServer` + `<-loopback>` 强制全部子资源过代理，E2E 实测 8 条内网子资源均有代理放行条目、严格策略下代理拒绝 |
| 7 | 代理绕过 | **已验证（单元）** | `proxy_loopback_target_is_denied`；origin-form 请求直接 400；目标即代理自身被拒绝 |
| 8 | 多标签竞态 | **已实现未验证（GUI）** | 导航事件归属（Current/Stale/Unknown）+ 时间线 + 一致性告警已实现并单测；真实多 WebView 竞态需 GUI E2E |
| 9 | 任务中断恢复 | **已验证（单元）** | 恢复六项检查、不确定步骤禁止盲目重放（`executor.rs` / `task_repository.rs` 测试）；E2E 规格已写未执行 |
| 10 | 幂等执行 | **已验证（单元）** | 执行循环 `claim/release` 幂等；预算事件按 sequence 去重（`budget_sync.rs` 5 项测试） |
| 11 | 预算一致性 | **已验证（单元/网关）** | 网关权威推送 + 桌面端 sequence 去重 + 权威快照；事件不含 limits，桌面端无法抬高预算 |
| 12 | GUI E2E | **部分执行** | macOS 上 tauri-driver 不可用，改用 `desktop/e2e-macos` 回环控制通道执行安全三组（结果见第 3 节）；`desktop/e2e` 的 12 个 spec 仍**未执行**（仅 Linux/Windows 可跑） |
| 13 | 资源泄漏 | **未验证** | 无长时间运行与内存/句柄泄漏测量 |
| 14 | 长时间运行 | **未验证** | 无 soak 测试 |
| 15 | Windows / Linux 兼容性 | **未验证** | 出口代理绑定、`proxy_url` 跨平台行为、GUI E2E 均未验证 |

## 2. 本轮新增能力（BW-09-02 / BW-09-03）

### BW-09-02 预算事件同步

- **契约**：`browser-task.budget.updated`（网关 → 桌面），字段 `task_id / root_run_id / sequence / tokens / cost_microusd / steps / at`，**不含 limits**。
- **桌面消费**：`budget_sync.rs` 只接受严格递增 sequence，重复/乱序事件幂等忽略；应用后广播 `browser-task-budget` 事件供 UI 展示权威用量。
- **权威快照**：`browser_task_budget_snapshot`（设备工具 + Tauri 命令）返回 sequence、网关用量与预算上限，供重连补推与对账。
- **网关发布**：`services/agent_runtime/browser_budget.py` 从 `model_usage` / `cost_entries` 实时派生权威用量，在每次 `browser_task_*` 工具调用后推送；失败只记日志（旁路语义）。
- **无新迁移**：用量由账本派生、sequence 用单调毫秒时间戳，避免与并行迁移会话产生版本竞态。

### BW-09-03 导航事件完整性

- 事件归属显式分为 `Current` / `Stale` / `Unknown`。
- **无法归属的事件默认不覆盖可信状态**：空闲状态下收到未知完成事件、导航 ID 匹配但地址不一致的标题事件，一律丢弃并计入一致性告警。
- 统计（applied / staleDropped / unknown / unknownDropped / consistencyWarnings）与环形时间线（32 条）通过 `browser_navigation_integrity` 暴露给 UI。

## 3. BW-11 真实执行结果（macOS）

### 3.1 执行通道变更（如实记录）

`tauri-driver` v2.2.0 只在 Linux / Windows 编译真实实现，macOS 直接 `exit(1)`
（`tauri-driver is not supported on this platform`）；`safaridriver` 无法附加 Tauri 内部 WKWebView。
因此 macOS 的真实 E2E 改用**调试态回环控制通道**（`browser/e2e_control.rs`）：

- 仅调试构建编译、仅 `IPX_E2E=1` 监听、仅绑 127.0.0.1、随机令牌（常量时间比对）、
  **拒绝带 `Origin` 头的请求**、`Host` 必须是 `127.0.0.1:<端口>`。
- 被测应用用独立 `identifier`（`ai.ipx.desktop.e2e`）构建，不读写真实用户数据；不配置网关，不连任何后端。
- 夹具不含任何凭证。
- 7 项控制通道单测通过；Release 门禁脚本校验 Release 产物不含任何调试动作/通道字符串。

### 3.2 顺带修复的生产缺陷

真实启动应用后立即暴露：**应用启动即 panic**
（`egress.rs` 在 `setup` 主线程同步调用 `TcpListener::from_std` → `there is no reactor running`）。
BW-08 的单测都在 `#[tokio::test]` 里跑，从未覆盖真实启动路径。
已修复（转换移入运行时任务）并补回归测试 `proxy_starts_outside_a_tokio_runtime`（普通 `#[test]`）。

### 3.3 安全三组结果（顶层策略收紧后）

| 组 | 结果 | 关键证据 |
| --- | --- | --- |
| BW-11-02 SSRF（Agent 顶层） | **通过** | 11 个目标全部被 Agent URL 策略拒绝，代理审计 0 条（无连接尝试） |
| BW-11-02 SSRF（用户顶层） | **通过** | 严格策略下 3 个本地目标、放开后 7 个危险目标全部被 URL 策略拒绝；被拒时代理审计 0 条、夹具与内网 0 请求 |
| BW-11-02 重定向 | **通过** | 链上每跳到达夹具；链尾元数据未被加载（标签 host 仍为夹具、页面无元数据特征）；同源多跳正常完成 |
| BW-11-04 子资源 | **未通过** | 内网 8 条子资源请求全部到达内网服务，**代理放行 0 条**；`allowLocalEgress=false` 下仍到达 6 条 |

本轮 `desktop/e2e-macos` 汇总：断言 72 条，通过 62，失败 10（全部集中在子资源组），观察项 6。

完整矩阵、机制定位（wry 未清空 `excludedDomains`）与未决项见
[`browser-egress-security.md` 第 7 节](browser-egress-security.md)。

### 3.4 已实施的缓解（顶层策略收紧）

代理无法覆盖本地网络目标，因此顶层导航的执行点改到 URL 策略层：
`UrlPolicy` 新增 `allow_local`（默认拒绝本地）、`check_user_target` 与代理共用同一套 IP 判定；
`browser_navigate` 导航前做一次解析校验（任一解析结果违规即拒绝）；`on_navigation` 覆盖重定向每一跳。

### 3.5 仍然开放的 P0 风险

1. **子资源绕过受控出口**：`allowLocalEgress` 对子资源无效；回环与链路本地子资源可直达。
2. **Agent SSRF 路径仍开放**：Agent 顶层导航被挡，但页面可发起回环/元数据子资源请求，
   再由 `read_page` 把内容带回模型。
3. **顶层导航的 DNS rebinding 窗口**：策略解析一次，WebView 建连时再解析一次。

## 4. 已知限制（不得标记为完成）

1. **子资源绕过受控出口代理**（P0，见第 3 节与 egress 文档第 7 节）。
2. **QUIC / HTTP3 与 WebRTC**：UDP 行为完全未验证。
3. **GUI 交互层未覆盖**：回环控制通道不驱动真实鼠标/键盘（标签栏、地址栏、下载面板）。
4. **tauri-driver 套件未执行**：仅 Linux / Windows 可跑，两平台均未验证。
5. **macOS 14+ 与私有 API**：`macos-proxy` 依赖 Network.framework 代理配置；低版本回退直连并记录降级。
6. **Windows / Linux**：全部未验证。
7. **资源泄漏与长时间运行**：无测量数据。

## 5. 结论

IPX Browser 的**功能完成度**成立（Browser Core、任务运行时、预算同步、导航完整性、URL 策略均有单测/集成证据），
但**生产验收完成度不成立**：

- 顶层导航的 SSRF / 重定向防护已在真实 macOS WKWebView 上验证通过；
- **子资源隔离未通过**，根因是 WebView 平台机制（Network.framework 代理例外）使受控出口无法覆盖本地网络目标，
  且 Agent 可借页面子资源 + `read_page` 形成 SSRF 回路。
- 在子资源绕过路径关闭或以 OS 级网络控制替代之前，**内置浏览器不得标记为生产可用**。

## 6. 最终门禁

| 项 | 结果 |
| --- | --- |
| Rust 单元测试 | **165 通过，0 失败**（含控制通道 7 项 + 启动回归 1 项 + 用户策略 2 项） |
| Rust fmt | 通过 |
| browser 子系统 clippy | 0 警告（debug 与 release 均无 browser 警告） |
| 前端测试 | 207 通过（27 个文件通过）；`dispatch.test.ts` 无法加载（缺 `PluginDetailPage` / `PluginMarketPage`，并行会话未完成） |
| 前端 typecheck | **2 个错误**，同上原因；`BrowserPanel.test.tsx` 15 项通过 |
| 前端生产构建 | 未复跑（typecheck 未通过） |
| 网关 Python 测试（预算推送） | 7 通过 |
| Release 不含调试桥/控制通道 | `check-release-no-e2e.sh` 通过 |
| 真实 macOS E2E（安全三组） | **已执行：顶层两组通过，子资源组未通过**（见第 3 节） |
| 真实 GUI E2E（tauri-driver 套件） | **未执行**（macOS 不支持，Linux/Windows 未验证） |

