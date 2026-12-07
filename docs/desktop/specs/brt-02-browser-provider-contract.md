# BRT-02 提案：BrowserProvider 统一接口契约（草案 v0.1）

- 状态：契约已实现（`provider.rs` + `TauriWebViewProvider`）；BRT-03 ChromeDevTools Provider 已实现（`provider_chrome.rs`）；BRT-04 任务级 Provider 选择已实现（`BrowserTask.provider` + `execute_agent_tool_with_provider` + 迁移 V148 schema 1.1.0，2026-12-07）
- 日期：2026-12-07
- 前置阅读：`docs/desktop/browser-brt-audit.md`（BRT-01 审计）、`docs/desktop/browser-task-runtime.md`、`docs/desktop/browser-architecture.md`
- 目标模块：`desktop/src-tauri/src/browser/`

## 1. 目标与非目标

### 目标

1. 为浏览器执行层定义**单一 Provider 契约**，使 Browser Task Runtime 不再与 WKWebView 实现硬绑定（当前 `core.rs:609` 直接构造 `WebviewBuilder`）。
2. 为后续 BRT-03（Chrome DevTools MCP Adapter）提供接入点：新增后端不改动任务状态机、预算、审批、URL 策略等既有安全链路。
3. 通过**能力发现（capabilities）**机制，让 Agent 工具池与 UI 严格匹配当前 Provider 真实支持的功能，延续「不为未实现功能制造虚假交互」的既有约束。

### 非目标

1. **不重构任务层。** `BrowserTask` 状态机（11 态）、`TaskBudget`/`BudgetUsage`、`ApprovalToken`、执行器 claim/release 幂等逻辑全部保持在 Provider 之上，Provider 不感知 Task。
2. 不在本提案中实现任何新 Provider（BRT-03 负责 Chrome Adapter；Remote Provider 未排期）。
3. 不改变现有网关工具契约（V119 的 8 个 `browser_task_*` 与 4 个页面动作工具名称、参数、风险等级保持不变）。
4. 不涉及 DevTools Inspector UI（BRT-14，已明确延后）。

## 2. 分层模型

```
┌─────────────────────────────────────────────────┐
│ Gateway / Agent 工具层（不变）                     │
│   browser_task_* ×8 · browser_read_page/navigate │
│   /click/fill · 风险等级 · requires_approval      │
├─────────────────────────────────────────────────┤
│ Task Runtime 层（不变，Provider 无关）             │
│   状态机 · 预算 · 审批令牌 · 恢复检查 · 幂等        │
├─────────────────────────────────────────────────┤
│ 安全编排层（不变，跨 Provider 强制）               │
│   url_policy · risk · snapshot 敏感过滤 · egress  │
├──────────────┬──────────────┬───────────────────┤
│ BrowserProvider 契约（本提案新增）                 │
│  TauriWebView  ChromeDevTools  (未来 Remote)      │
│  Provider      Provider        Provider          │
└──────────────┴──────────────┴───────────────────┘
```

关键原则：**安全编排层在契约之上，Provider 无权绕过。** URL 策略、风险评估、审批令牌校验、快照敏感字段过滤发生在调用 Provider 之前，而不是 Provider 内部职责。egress 代理目前仅约束 WKWebView；Chrome Provider 的出口管控在 BRT-03 中单独设计（见 §8）。

## 3. 契约定义（Rust）

新增 `desktop/src-tauri/src/browser/provider.rs`：

```rust
//! BRT-02：Browser Provider 统一契约。
//! Provider 只负责「在一个会话里驱动一个页面」，不感知 Task、审批与预算。

use async_trait::async_trait;
use serde::{Deserialize, Serialize};

/// 契约版本。Provider 启动时回报，不匹配即拒绝注册。
pub const PROVIDER_CONTRACT_VERSION: &str = "1.0.0";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum ProviderKind {
    /// Tauri 原生子 WebView（macOS 为 WKWebView），默认后端。
    TauriWebView,
    /// Chrome DevTools MCP（独立 Chrome 实例，CDP 驱动）。
    ChromeDevTools,
    /// 预留：远端浏览器服务。
    Remote,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProviderCapabilities {
    // ---- 基础动作 ----
    pub navigate: bool,
    pub click: bool,
    pub fill: bool,
    pub keyboard: bool,       // press_key / type_text
    pub hover_drag: bool,
    pub file_upload: bool,
    pub native_select: bool,  // 操作系统级下拉弹层处理
    // ---- 观测 ----
    pub semantic_snapshot: bool,
    pub screenshot: bool,
    pub console_log: bool,
    pub network_log: bool,
    pub evaluate_script: bool,
    // ---- 诊断（默认不暴露给 Agent，仅诊断类会话启用）----
    pub performance_trace: bool,
    pub heap_snapshot: bool,
}

/// 会话创建意图。Actor 沿用 events.rs 的用户/Agent 双策略语义。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SessionSpec {
    pub session_id: String,
    pub actor: Actor,
    /// 初始 URL（可选）。Provider 侧不做策略判断，调用方已校验。
    pub initial_url: Option<String>,
    /// 是否允许 Provider 使用持久化用户数据目录。企业默认 false。
    pub persistent_profile: bool,
}

/// 元素引用：仅在所属快照内有效。跨快照复用是 Provider 优化，不是契约承诺。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ElementRef {
    pub ref_id: String,
    pub snapshot_id: String,
    /// 导航代际。页面导航后旧引用必须失效（沿用 generation 校验语义）。
    pub generation: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ActionKind {
    Navigate,
    Click,
    Fill,
    Wait,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PageAction {
    pub kind: ActionKind,
    pub target: Option<ElementRef>,
    pub url: Option<String>,
    pub value: Option<String>,
    /// 调用方（安全编排层）已完成风险判断与令牌消费，Provider 只执行。
}

/// 结构化错误：kind 枚举供执行器做恢复决策，message 仅用于日志与审计。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProviderError {
    pub kind: ProviderErrorKind,
    pub message: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ProviderErrorKind {
    SessionGone,      // 标签/浏览器进程消失 → 触发恢复检查
    NavigationBlocked,
    ElementStale,     // 代际或引用失效 → 要求重新快照
    Timeout,
    BackendUnavailable, // CDP 连接断开等 → 重连策略归上层
    Unsupported,      // capabilities() 已声明不支持，防御性兜底
    Internal,
}

#[async_trait]
pub trait BrowserProvider: Send + Sync {
    fn kind(&self) -> ProviderKind;
    fn contract_version(&self) -> &str;
    async fn capabilities(&self) -> ProviderCapabilities;

    async fn create_session(&self, spec: SessionSpec) -> Result<(), ProviderError>;
    async fn close_session(&self, session_id: &str) -> Result<(), ProviderError>;

    async fn navigate(
        &self,
        session_id: &str,
        url: &str,
    ) -> Result<NavigationResult, ProviderError>;

    /// 语义快照。返回结构与 snapshot.rs 的 BrowserSnapshot 对齐，
    /// 敏感字段过滤在调用方完成，Provider 返回原始语义集。
    async fn snapshot(&self, session_id: &str) -> Result<BrowserSnapshot, ProviderError>;

    async fn execute(
        &self,
        session_id: &str,
        action: PageAction,
    ) -> Result<ActionOutcome, ProviderError>;

    // ---- 观测类：不支持时返回 Unsupported ----
    async fn screenshot(&self, session_id: &str) -> Result<Vec<u8>, ProviderError>;
    async fn console_messages(
        &self,
        session_id: &str,
        limit: u32,
    ) -> Result<Vec<ConsoleEntry>, ProviderError>;
    async fn network_entries(
        &self,
        session_id: &str,
        limit: u32,
    ) -> Result<Vec<NetworkEntry>, ProviderError>;
}
```

实现说明：

- `BrowserSnapshot` / `BrowserElement` 直接复用 `snapshot.rs` 现有类型，不新建平行结构。
- `ConsoleEntry` / `NetworkEntry` 为本契约新增类型，字段设计从简（level/text/timestamp；method/url/status/duration），BRT-07 实现时再扩展，**脱敏在 Collector 层完成**（Token/Cookie/Header 不落 Evidence）。
- `NavigationResult` 至少携带 `final_url`、`navigation_id`、`generation`，供 events.rs 的代际归属逻辑复用。
- trait 为 async；现有 WKWebView 路径以命令回调为主，`TauriWebViewProvider` 实现内部用 oneshot channel 适配，不要求改动 `core.rs` 的事件流。

## 4. 能力矩阵与工具可见性

Provider 注册时上报 capabilities，桌面端据此过滤设备工具清单（复用 `DEVICE_TOOLS` 机制），网关侧工具定义不变：

| 能力 | TauriWebView（现状） | ChromeDevTools（BRT-03 目标） |
|------|---------------------|------------------------------|
| navigate / click / fill / wait | ✅ | ✅ |
| semantic_snapshot | ✅（JS 注入启发式） | ✅（CDP AX Tree） |
| keyboard / hover_drag / file_upload / native_select | ❌ | ✅ |
| screenshot / console_log / network_log | ❌ | ✅ |
| evaluate_script | 内部使用，不对 Agent 开放 | 受控开放（HIGH 风险，逐次审批） |
| performance_trace / heap_snapshot | ❌ | ✅（仅诊断会话，默认关闭） |

规则：

1. 能力缺失的工具**不出现在该会话的工具池**，而不是出现后报错——与确定性规划器「禁止选择必然失败的工具」的既有约束一致。
2. `evaluate_script`、`performance_trace`、`heap_snapshot` 即使 Provider 支持，也默认不绑定给常规 Agent，需管理员显式授权（对齐文档《十五、企业级安全设计》的风险分级）。

## 5. Provider 选择策略

- 选择发生在**任务创建时**，运行中不得切换 Provider（避免元素引用、审批令牌、导航代际跨后端漂移）。
- 默认 `TauriWebView`。选择 `ChromeDevTools` 需同时满足：
  1. 任务显式声明 `provider: "chrome_devtools"`（`browser_task_create` 增加可选参数，默认值不变，向后兼容）；
  2. 租户已启用该能力（tool_definitions / 能力开关）；
  3. 本机 Chrome 可用且通过健康检查。
- 选择结果记录在任务元数据并进入审计事件，UI 与 Evidence 展示 Provider 后端。

## 6. 跨 Provider 安全不变量（契约承诺）

以下行为由 Provider 之上的层强制，任何 Provider 实现不得削弱，验收时逐项检查：

1. **导航前 URL 策略**：`navigate` 与 `create_session(initial_url)` 均先过 `url_policy`（用户/Agent 双策略），Provider 收到的永远是已放行 URL。
2. **动作先校验后执行**：`execute` 前完成快照归属、代际、元素 TTL、风险分级与一次性审批令牌消费（`actions.rs` 现有链路），Provider 不做二次裁量。
3. **快照敏感过滤**：password/token/otp 等字段在进入 Agent 上下文前过滤（`snapshot.rs:69-84` 逻辑上提为调用方职责，Chrome Provider 的 AX Tree 同样过这套过滤器）。
4. **会话隔离**：Chrome Provider 必须使用独立临时用户目录（`--isolated` 语义），禁止连接用户日常浏览器；CDP 端口仅绑定 127.0.0.1，禁止公网暴露。
5. **版本固定**：chrome-devtools-mcp 以经过测试的固定 npm 版本接入，禁止 `@latest`；版本写入审计。
6. **Evidence 脱敏**：console/network 采集结果落 Evidence 前统一脱敏，与 Run/Trace 关联沿用 root_run_id 机制。

## 7. 现有实现映射（TauriWebViewProvider）

| 契约方法 | 现有实现 | 备注 |
|----------|---------|------|
| create_session / close_session | `core.rs` 标签创建 / `close_tab`(L490) | 增加 persistent_profile=false 强制 |
| navigate | `commands.rs` browser_navigate 链路 | 策略校验保留在调用方 |
| snapshot | `snapshot.rs` SNAPSHOT_SCRIPT | 类型零改动 |
| execute | `actions.rs` click/fill 脚本 | wait 由执行器实现，Provider 不感知 |
| screenshot / console / network | 返回 `Unsupported` | 如实反映现状 |

迁移方式：先把 `core.rs` 对外函数包一层 `TauriWebViewProvider`（纯适配，无行为变化），执行器改走契约；旧命令入口保留并内部转发，前端与网关无感知。

## 8. ChromeDevToolsProvider 预研要点（BRT-03 输入，不在本契约实现范围）

- 接入形态优先 **MCP 协议客户端 → chrome-devtools-mcp 子进程**（统一工具契约与权限控制），而非直连裸 CDP；CLI 入口不作为 IPX 生产路径。
- 出口管控：Chrome 进程需继承等效代理策略（`--proxy-server` 指向受控代理），子资源绕过问题（验收报告第 6 项）在 Chrome 侧不存在代理旁路，但需实测确认。
- 崩溃/重连：参照 BrowserManager 设计（mutex + initPromise + 有限重试），映射到 `ProviderErrorKind::BackendUnavailable`，恢复决策归执行器。
- 元素引用：CDP `loaderId_backendNodeId` 可提供跨快照 UID 复用，作为 Chrome Provider 的私有优化，不写入契约承诺。

## 9. 验收标准（本契约阶段）

1. Rust 单测：契约版本协商、capabilities 过滤、`Unsupported` 语义、错误分类映射恢复决策。
2. 行为回归：迁移后现有 165 项 browser 单测全绿，`browser_task_*` 工具契约与网关侧零 diff。
3. 安全回归：§6 不变量逐项有测试或审计证据；release 构建不含调试通道（沿用 `check-release-no-e2e.sh`）。
4. 真实验证：桌面端内嵌浏览器打开真实页面，navigate/read_page/click/fill 全链路经契约路径人工 + E2E 复核（遵守「代码 + 测试 + 真实 UI 验证 + Git 交付」四件套）。

## 10. 开放问题（评审时确认）

1. `browser_task_create` 增加 `provider` 可选参数的 schema 变更，走新迁移（V12x）还是就地扩展现有 1.0.0 定义？（建议新迁移、版本 1.1.0，保持幂等 ON CONFLICT 语义）
2. `ConsoleEntry`/`NetworkEntry` 的 limit 与截断大小是否需要进入 TaskBudget（如 `maxConsoleBytes`）？
3. 多 Provider 并存时，单任务 `max_tabs` 预算是否按 Provider 分别计数？（建议全局计数，语义不变）
4. Chrome 实例的启动/复用归属：每任务独立实例（隔离强、开销大）vs 会话池复用（需解决状态泄漏）——BRT-03 前定案。
