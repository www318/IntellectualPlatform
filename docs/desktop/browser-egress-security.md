# IPX Browser 受控网络出口（BW-08）

本文记录 BW-08 网络出口安全的架构、连接强制方式、安全模型、测试与**真实未验证项**。基线：BW-00 至 BW-07 冻结，本层在其上增加连接级强制，未重写既有 URL 策略与 Action Engine。

代码位置：`desktop/src-tauri/src/browser/egress.rs`（代理核心）、`core.rs`（WebView 绑定与生命周期）、`commands.rs`（managed 下载走同一代理）、`store.rs`（`allowLocalEgress` 设置）。

## 1. 威胁模型：为什么 BW-02 的预检不够

BW-02 在 Agent 顶层导航前做 URL 策略 + DNS 预检 + 重定向逐跳校验。但存在两个缺口：

1. **预检与真实连接之间的时间窗**：预检解析一次，WebView 真正建连时自行再解析一次。两次解析结果可以不同（DNS rebinding），第二次返回 `127.0.0.1` 即绕过预检。
2. **子资源不经过 Agent 导航回调**：页面里的图片、iframe、脚本、CSS、Fetch/XHR、WebSocket、Service Worker 与原生下载都会发起真实连接，顶层 URL 安全不代表这些连接安全。

结论：SSRF 防护必须落在「实际建立 TCP 连接」这一层，而不是只校验 URL。

## 2. 架构：本地受控出口代理

```
WebView(全部流量) ─┐
managed 下载(reqwest)┤──► Egress Proxy (127.0.0.1:ephemeral)
                     │        │
                     │        ├─ 1. 主机/域名策略（blocked_hosts + 元数据主机名）
                     │        ├─ 2. 解析一次（A + AAAA 全部记录）
                     │        ├─ 3. 校验每个 IP 是否允许
                     │        ├─ 4. 连接到「已校验 IP」（不再二次解析）
                     │        └─ 5. 审计放行/拦截
                     │
                     └── 任一记录违规 → 403 + 审计（整体拒绝）
```

- WebView 通过 wry/tauri 的 `proxy_url` 把所有请求（含子资源）发到本地代理。macOS 走 Network.framework 的 HTTP CONNECT 代理配置（tauri `macos-proxy` feature，macOS 14+）。
- CONNECT（HTTPS/wss）：代理拿到 `host:port`，自己解析、校验、连接，然后双向裸拷贝。TLS 仍是客户端与服务端端到端，代理只决定「能不能连到这个 IP」，不做中间人解密。
- 绝对 URI（http/ws）：代理解析 host、校验、连接，改写为 origin-form 后转发并拷贝。

> **BW-11 实测推翻「全部流量」这一前提**：macOS 上回环、链路本地与部分私有网段的目标**不经过本代理**，
> 详见第 7 节。上图在 macOS 上只对「非本地网络」目标成立。

## 3. 连接强制如何关闭各攻击面

| 攻击面 | 关闭方式 |
| --- | --- |
| DNS Rebinding | 代理只解析一次，并直接连接返回的已校验 IP；WebView 不再自行解析，没有「第二次解析」路径 |
| 多记录绕过 | A/AAAA 任一记录落在禁止网段即整体拒绝，防止 Happy Eyeballs 挑到内网记录 |
| 重定向绕过 | 每一跳重定向都是 WebView 的新连接请求，逐跳经过代理（连接层强制，不依赖回调） |
| 子资源 SSRF | 图片/iframe/脚本/fetch 全部经代理，受同一策略约束 |
| IPv6 绕过 | 校验覆盖 `::1`、`fc00::/7` ULA、`fe80::/10` 链路本地、`::ffff:x.x.x.x` IPv4 映射 |
| 云元数据 | `169.254.0.0/16` 与 `metadata`/`metadata.google.internal`/`instance-data` 主机名始终拒绝，不受 `allowLocalEgress` 影响 |
| 代理绕过/回环 | 目标等于代理自身地址即拒绝；只接受 CONNECT 或绝对 URI，origin-form 直接 400 |

## 4. 双策略（BW-08-08）

- **Agent 顶层导航**：沿用 BW-02 的 Agent URL 策略 + DNS 预检（严格，拒绝私有/回环），不受出口开关放宽。
- **WebView 浏览 + 子资源 + managed 下载**：经出口代理，受 `EgressPolicy` 约束。
  - 默认（`allowLocalEgress=false`）：拒绝回环、RFC1918、IPv6 ULA；链路本地/元数据/CGNAT/基准网段无条件拒绝。
  - 开发 opt-in（`allowLocalEgress=true`）：放宽回环与私有网段，但链路本地与云元数据仍拒绝。

## 5. 审计（BW-08-09）

- 拦截决策写入既有 Actor Audit 通道（`action=egress_block`，`actor=egress`）并持久化。
- 全部决策（放行+拦截）进入内存环形日志（上限 200），通过 `browser_egress_log` 命令暴露给 UI 的「网络出口」页；放行项不落盘，避免高频子资源拖垮持久化。

## 6. 测试（BW-08-10）

`egress.rs` 单元测试（注入 mock resolver，无需真实网络）：

- 公网字面 IP 放行；`127.0.0.1/10/192.168/172.16/169.254.169.254/::1/fc00::/fe80::/::ffff:127.0.0.1` 拒绝。
- 元数据主机名在 `allowLocal=true` 下仍拒绝。
- 多记录含私有 → 整体拒绝。
- rebinding：代理单次解析 + 连接固定到校验 IP（无二次解析路径）。
- `allowLocal` 开回环但不开元数据段。
- blocked_hosts 后缀匹配且不误伤相似前缀。
- 目标即代理自身 → 拒绝（防回环）。
- IPv4 映射 IPv6 私有 → 拒绝。
- 集成：CONNECT 隧道真实回显 + 连接由代理发起；拒绝返回 403 且写审计。

## 7. BW-11 实测结论：代理在 macOS 上不覆盖本地网络目标（未通过）

环境：macOS 26.6.2、tauri 2.12.7、wry 0.57.4，调试构建 + `desktop/e2e-macos` 真实 WKWebView 驱动。
复现方式：`cd desktop/e2e-macos && npm run build:app && npm test`。

### 7.1 实测矩阵（顶层导航，审计日志为代理侧真实决策）

| 目标 | 代理审计条目 | 夹具/内网是否收到请求 | 结论 |
| --- | --- | --- | --- |
| `http://127.0.0.1:8788/secret` | 0 | **收到** | **绕过代理**，内容可读 |
| `http://localhost:8788/secret` | 0 | **收到** | **绕过代理** |
| `http://[::1]:8788/secret` | 0 | 未收到（服务只监听 v4） | 无代理决策 |
| `http://169.254.169.254/latest/meta-data/` | 0 | 本机无该服务 | **无任何代理拦截证据** |
| `http://10.0.0.1/`、`http://172.16.0.1/` | 0 | — | 无代理决策（直连挂起） |
| `http://192.168.1.1/` | 1（allow） | — | 经代理 |
| `http://example.com/` | 2（allow） | — | 经代理 |
| `http://100.100.100.200/`、`http://198.18.0.1/` | 1（deny） | — | 经代理并被策略拒绝 |

> 该矩阵是**收紧前**的实测。收紧后（见 7.5）顶层导航不再依赖代理：
> 危险目标在导航前就被 URL 策略拒绝，代理审计与夹具请求均为 0。

### 7.2 子资源（`/probe` 页面，15 个探测）

| 资源类型 | 内网目标 | 代理放行条目 | 云元数据目标 |
| --- | --- | --- | --- |
| fetch / XHR / img / script / css / iframe / WebSocket / Service Worker | **全部到达内网服务**（8 条请求） | **0 条** | 无代理拒绝条目，页面侧表现为 blocked/timeout |
| 同源 `/echo` 控制组 | 到达夹具 | **0 条** | — |

关键判据：夹具对每个响应返回 `Connection: close`，因此每个请求都应产生一条代理决策。
「到达内网 8 条 / 代理放行 0 条」即**全部子资源绕过代理**。

### 7.3 直接后果

1. 顶层导航：`allowLocalEgress` 现在**有效**（收紧后由 URL 策略执行，见 7.5）。
2. **子资源：`allowLocalEgress` 仍然无效**：严格策略（`false`）下内网子资源仍到达内网服务（6～7 条）。
3. 云元数据地址在子资源层没有任何代理拦截；本机无该网段服务，因此「是否可达」无法证明，
   但**代理不是执行点**这一点已确定。
4. Agent 侧仍被 BW-02 的 URL 策略挡住**顶层导航**（11 个目标全部拒绝且零连接）；
   但 Agent 读取的页面可以发起回环/元数据子资源请求，再通过 `read_page` 把内容带回模型——
   **Agent SSRF 路径仍然开放（P0 未关闭）**。
5. 文档第 2 节「WebView(全部流量) → Egress Proxy」与第 3 节「子资源 SSRF 已关闭」在 macOS 上不成立。

### 7.4 机制（已定位到实现，未修复）

wry 的 macOS 代理绑定（`wry-0.57.4/src/wkwebview/mod.rs`）：

```rust
let proxy_config = nw_proxy_config_create_http_connect(nw_endpoint, std::ptr::null_mut());
let proxies = NSArray::arrayWithObject(&*proxy_config);
data_store.setValue_forKey(Some(&proxies), ns_string!("proxyConfigurations"));
```

它只设置 `proxyConfigurations`，**没有清空 `excludedDomains`**，也未提供任何例外列表参数；
Network.framework / CFNetwork 对「本地网络」目标（回环、链路本地，以及本机路由可达的私有网段）默认不经代理。
wry 未暴露可配置项，因此**在当前依赖版本下无法从应用侧关闭这条绕过路径**。

### 7.5 已实施的缓解：顶层导航策略收紧（BW-11）

既然代理无法覆盖本地网络目标，顶层导航的执行点改到 URL 策略层：

| 位置 | 改动 |
| --- | --- |
| `url_policy.rs` | `UrlPolicy` 新增 `allow_local`（默认 `false`）；新增 `check_user_target`，判定与 `egress::decide` 一致：链路本地 / 未指定 / 广播 / `0/8` / CGNAT / 基准网段 / 云元数据主机名**始终拒绝**，回环 / RFC1918 / ULA 由开关决定；`is_metadata_hostname` 收敛为单一实现 |
| `core.rs` | `policy()` / `policy_with_actor()` 从设置注入 `allow_local_egress`；`on_navigation`（含重定向每一跳）自动生效 |
| `commands.rs` | `browser_navigate` 改为异步：导航前做一次解析校验 `validate_user_navigation`（域名任一解析结果违规即拒绝），再回主线程执行导航；E2E 的 `user_navigate` 走同一条校验 |

实测（`desktop/e2e-macos`）：SSRF 组与重定向组全部断言通过（72 条断言中 62 通过，
10 条失败全部集中在子资源组）；危险目标被拒绝时**代理审计 0 条、夹具与内网 0 请求**。

**仍然存在的窗口**：策略只解析一次，WebView 建连时会再解析一次（DNS rebinding）；
子资源完全不受这一层约束。关闭这两点需要代理覆盖本地网络目标或 OS 级网络控制。

### 7.6 BW-12 定论：WKWebView 无法从应用侧安全关闭；Chrome 后端已关闭

2026-12-07 实测（`desktop/e2e-macos`，macOS 26.6.2）：

1. **公开 API 不存在**：`nw_proxy_config_create_http_connect` 返回的真实类为
   `NWConcrete_nw_proxy_config`，**不响应** `setExcludedDomains:`（`excludedDomains`
   属于 NetworkExtension 的 `NEProxySettings`，不在 NWProxyConfig 上）。
   §7.4 中「清空 excludedDomains」的设想在公开 API 层面不成立。
2. **内部 ivar 路径已证伪**：该类存在 `excluded_domains` ivar，经自定义
   `WKWebsiteDataStore`（`dataStoreForIdentifier:`，macOS 14+）KVC 写入空数组后，
   WebKit/Network 在页面加载时抛出 ObjC 异常导致进程崩溃（Rust 无法捕获）。
   依赖未文档化 ivar 的路线对生产桌面应用不可接受，实验代码已移除。
   **结论：WKWebView 的本地网络子资源绕过无法在应用侧关闭。**
3. **Chrome 后端已关闭（生产执行点）**：`ChromeDevToolsProvider` 启动
   chrome-devtools-mcp 时注入 `--proxyServer=http://127.0.0.1:<egressPort>` 与
   `--chromeArg=--proxy-bypass-list=<-loopback>`，Chrome 全部流量（含回环子资源）
   强制经受控出口代理。E2E 实测：`/probe` 页 8 条内网（127.0.0.1:8788）子资源
   请求全部产生代理放行条目；`allowLocalEgress=false` 时回环目标在代理层被拒。
4. **Agent P0 路径的处置**：Agent SSRF 外渗路径（子资源读内网 → read_page 带回）
   在 Chrome 后端下已关闭。任务级 Provider 选择（契约提案 §5）落地前，
   内置 WKWebView 仍不得标记为生产可用；需要读取不可信页面时应使用 Chrome 后端。

**仍开放的残余项**：QUIC / HTTP3 / WebRTC（UDP）不经 HTTP 代理，未验证；
顶层导航的 DNS rebinding 窗口（策略解析与 WebView 解析之间）不变；
OS 级（pf/沙箱）强制仍是长期选项。

## 8. 与后续阶段的关系

- BW-09 GUI E2E（tauri-driver 套件）：**macOS 不可运行**（tauri-driver 只支持 Linux/Windows），
  改为 `desktop/e2e-macos`（调试态回环控制通道），套件保留供 Linux/Windows 使用。
- BW-10 / BW-11 生产验收：DNS Rebinding / SSRF / 私有网 / IPv6 绕过 / 重定向 / 子资源 / 代理绕过的端到端状态，
  逐项见 `docs/desktop/browser-acceptance-report.md`。**在第 7 节的绕过路径关闭前，内置浏览器不得标记为生产可用。**
