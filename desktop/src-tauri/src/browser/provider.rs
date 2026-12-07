//! BRT-02：Browser Provider 统一契约。
//!
//! Provider 只负责「在一个会话里驱动一个页面」，不感知 Task、预算与审批决策。
//! 安全编排（URL 策略、DNS 预检、风险分级、一次性审批令牌、快照敏感过滤）
//! 全部发生在调用方（`commands::execute_agent_tool` 与执行器），任何 Provider
//! 实现不得削弱这些不变量——详见 `docs/desktop/specs/brt-02-browser-provider-contract.md`。
//!
//! 当前唯一实现是 [`TauriWebViewProvider`]（WKWebView 纯适配，无行为变化）。
//! Chrome DevTools MCP 后端属于 BRT-03，接入时新增实现并如实上报 capabilities，
//! 不支持的工具不进入该会话的工具池。

use std::future::Future;
use std::pin::Pin;

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tauri::{AppHandle, Webview};

use super::commands::{agent_navigate, ensure_agent_tab};
use super::core::{read_snapshot, BrowserState};
use super::events::Actor;
use super::snapshot::BrowserSnapshot;

/// 契约版本。Provider 启动时回报，不匹配即拒绝注册。
pub const PROVIDER_CONTRACT_VERSION: &str = "1.0.0";

/// 无 async-trait 依赖的对象安全异步契约：方法返回装箱 future。
pub type BoxFuture<T> = Pin<Box<dyn Future<Output = T> + Send>>;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ProviderKind {
    /// Tauri 原生子 WebView（macOS 为 WKWebView），默认后端。
    TauriWebView,
    /// Chrome DevTools MCP（独立 Chrome 实例，CDP 驱动）。BRT-03 接入。
    ChromeDevTools,
    /// 预留：远端浏览器服务。
    Remote,
}

/// 能力声明。桌面端据此过滤设备工具清单：能力缺失的工具不出现在工具池，
/// 而不是出现后报错（对齐确定性规划器「禁止选择必然失败的工具」约束）。
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProviderCapabilities {
    // ---- 基础动作 ----
    pub navigate: bool,
    pub click: bool,
    pub fill: bool,
    /// press_key / type_text。
    pub keyboard: bool,
    pub hover_drag: bool,
    pub file_upload: bool,
    /// 操作系统级原生下拉弹层处理。
    pub native_select: bool,
    // ---- 观测 ----
    pub semantic_snapshot: bool,
    pub screenshot: bool,
    pub console_log: bool,
    pub network_log: bool,
    /// 任意 JavaScript 执行。即使支持也默认不绑定给常规 Agent。
    pub evaluate_script: bool,
    // ---- 诊断（仅诊断类会话启用，默认不暴露给 Agent）----
    pub performance_trace: bool,
    pub heap_snapshot: bool,
}

/// 会话创建意图。`actor` 沿用 events.rs 的用户/Agent 双策略语义。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SessionSpec {
    pub actor: Actor,
    /// 初始 URL（可选）。Provider 侧不做策略判断，调用方已校验放行。
    pub initial_url: Option<String>,
    /// 是否允许 Provider 使用持久化用户数据目录。企业默认 false。
    pub persistent_profile: bool,
}

/// 元素引用：仅在所属快照内有效。跨快照复用是 Provider 私有优化
/// （如 CDP loaderId_backendNodeId），不是契约承诺。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ElementRef {
    pub ref_id: String,
    pub snapshot_id: String,
    /// 导航代际。页面导航后旧引用必须失效；调用方可不填，由 Provider 校验。
    pub generation: Option<u64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ActionKind {
    Navigate,
    Click,
    Fill,
}

impl ActionKind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Navigate => "navigate",
            Self::Click => "click",
            Self::Fill => "fill",
        }
    }
}

/// 页面动作。风险判断与审批令牌消费已由调用方完成，Provider 只执行。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PageAction {
    pub kind: ActionKind,
    pub target: Option<ElementRef>,
    pub url: Option<String>,
    pub value: Option<String>,
    /// 高风险动作的一次性审批令牌（actions.rs ApprovalToken），普通动作为 None。
    pub approval_id: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct NavigationResult {
    pub tab_id: String,
    pub final_url: String,
}

/// 观测条目（BRT-07 扩展）。脱敏在 Collector 层完成，Provider 返回原始值。
#[allow(dead_code)]
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ConsoleEntry {
    pub level: String,
    pub text: String,
    pub timestamp: i64,
}

#[allow(dead_code)]
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct NetworkEntry {
    pub method: String,
    pub url: String,
    pub status: u16,
    pub duration_ms: i64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ProviderErrorKind {
    /// 标签/页面消失 → 触发恢复检查。
    SessionGone,
    /// 导航被策略或解析拒绝。
    NavigationBlocked,
    /// 代际或快照引用失效 → 要求重新 read_page。
    ElementStale,
    /// 页面响应超时。
    Timeout,
    /// 后端进程/连接不可用（如 CDP 断开）→ 重连策略归上层。
    BackendUnavailable,
    /// capabilities() 已声明不支持，防御性兜底。
    Unsupported,
    /// 其余错误。
    Internal,
}

/// 结构化错误。`message` 保留底层原始文案（执行器的
/// `error_means_uncertain` 依赖既有措辞判定可重试性），`kind` 只做增量分类。
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ProviderError {
    pub kind: ProviderErrorKind,
    pub message: String,
}

impl ProviderError {
    pub fn new(kind: ProviderErrorKind, message: impl Into<String>) -> Self {
        Self {
            kind,
            message: message.into(),
        }
    }

    /// 契约预留：观测类能力的统一错误入口（BRT-07 接入后使用）。
    #[allow(dead_code)]
    pub fn unsupported(name: &str) -> Self {
        Self::new(
            ProviderErrorKind::Unsupported,
            format!("当前浏览器后端不支持{name}"),
        )
    }

    /// 把底层 `Err(String)` 分类为契约错误，消息逐字保留。
    pub fn classify(message: impl Into<String>) -> Self {
        let message = message.into();
        let kind = classify_message(&message);
        Self { kind, message }
    }
}

fn classify_message(message: &str) -> ProviderErrorKind {
    // 顺序有意义：更具体的分类在前。「超时」既可能是页面响应也可能是主线程等待。
    const SESSION_GONE: [&str; 5] = [
        "标签页不存在",
        "浏览器状态不可用",
        "浏览器页面已关闭",
        "还没有加载网页",
        "主窗口不存在",
    ];
    const ELEMENT_STALE: [&str; 4] = ["快照不存在", "页面已导航", "页面已发生变化", "元素引用"];
    const NAVIGATION_BLOCKED: [&str; 4] = [
        "策略禁止",
        "无法解析目标域名",
        "没有可用地址",
        "私有或本地地址",
    ];
    if SESSION_GONE.iter().any(|marker| message.contains(marker)) {
        return ProviderErrorKind::SessionGone;
    }
    if ELEMENT_STALE.iter().any(|marker| message.contains(marker)) {
        return ProviderErrorKind::ElementStale;
    }
    if NAVIGATION_BLOCKED
        .iter()
        .any(|marker| message.contains(marker))
    {
        return ProviderErrorKind::NavigationBlocked;
    }
    if message.contains("等待主线程超时") {
        return ProviderErrorKind::BackendUnavailable;
    }
    if message.contains("超时") {
        return ProviderErrorKind::Timeout;
    }
    ProviderErrorKind::Internal
}

/// 按能力过滤页面动作工具。任务层工具（browser_task_*）与 Provider 无关，
/// 一律放行（`_ => true`）。契约预留：BRT-03 多后端接入后用于工具池过滤。
#[allow(dead_code)]
pub fn tool_allowed(tool: &str, capabilities: &ProviderCapabilities) -> bool {
    match tool {
        "browser_navigate" => capabilities.navigate,
        "browser_read_page" => capabilities.semantic_snapshot,
        "browser_click" => capabilities.click,
        "browser_fill" => capabilities.fill,
        _ => true,
    }
}

/// 统一 Provider 契约。实现必须满足契约提案 §6 跨 Provider 安全不变量。
/// 观测类与 close_session 为契约预留面（BRT-03/07 接入后使用）。
#[allow(dead_code)]
pub trait BrowserProvider: Send + Sync {
    fn kind(&self) -> ProviderKind;
    fn contract_version(&self) -> &'static str;
    fn capabilities(&self) -> ProviderCapabilities;

    /// 创建会话，返回 Provider 侧的会话（标签）ID。
    fn create_session(&self, spec: SessionSpec) -> BoxFuture<Result<String, ProviderError>>;
    fn close_session(&self, session_id: &str) -> BoxFuture<Result<(), ProviderError>>;

    /// 导航到已放行的 URL。URL 策略与 DNS 预检由调用方完成。
    fn navigate(
        &self,
        session_id: &str,
        url: &str,
    ) -> BoxFuture<Result<NavigationResult, ProviderError>>;

    /// 语义快照。敏感字段过滤由调用方在入库/下发前完成。
    fn snapshot(&self, session_id: &str) -> BoxFuture<Result<BrowserSnapshot, ProviderError>>;

    /// 执行页面动作，返回与既有工具结果一致的 JSON。
    fn execute(
        &self,
        session_id: &str,
        action: PageAction,
    ) -> BoxFuture<Result<Value, ProviderError>>;

    // ---- 观测类：不支持时返回 Unsupported ----
    fn screenshot(&self, session_id: &str) -> BoxFuture<Result<Vec<u8>, ProviderError>>;
    fn console_messages(
        &self,
        session_id: &str,
        limit: u32,
    ) -> BoxFuture<Result<Vec<ConsoleEntry>, ProviderError>>;
    fn network_entries(
        &self,
        session_id: &str,
        limit: u32,
    ) -> BoxFuture<Result<Vec<NetworkEntry>, ProviderError>>;
}

/// 现有 WKWebView 实现的纯适配层：只转发，不新增行为。
#[derive(Clone)]
pub struct TauriWebViewProvider {
    app: AppHandle,
    state: BrowserState,
}

impl TauriWebViewProvider {
    pub fn new(app: AppHandle, state: BrowserState) -> Self {
        Self { app, state }
    }

    /// 关闭标签页并销毁原生视图（与 browser_close_tab 相同的链路）。
    fn close_tab_sync(state: &BrowserState, tab_id: &str) -> Result<(), ProviderError> {
        let webview = {
            let mut manager = state.manager.lock().map_err(|_| {
                ProviderError::new(ProviderErrorKind::SessionGone, "浏览器状态不可用")
            })?;
            manager.close_tab(tab_id).map_err(ProviderError::classify)?
        };
        // 原生视图销毁不持有管理器锁，避免回调重入时互等。
        if let Some(webview) = webview {
            close_webview(webview);
        }
        Ok(())
    }
}

/// `Webview::close` 在主线程之外按现有命令链路直接调用（与 browser_close_tab 一致）。
fn close_webview(webview: Webview) {
    let _ = webview.close();
}

impl BrowserProvider for TauriWebViewProvider {
    fn kind(&self) -> ProviderKind {
        ProviderKind::TauriWebView
    }

    fn contract_version(&self) -> &'static str {
        PROVIDER_CONTRACT_VERSION
    }

    fn capabilities(&self) -> ProviderCapabilities {
        ProviderCapabilities {
            navigate: true,
            click: true,
            fill: true,
            semantic_snapshot: true,
            // 其余能力如实反映现状（BRT-01 审计 §07/§08：无 console/network/截图）。
            ..Default::default()
        }
    }

    fn create_session(&self, spec: SessionSpec) -> BoxFuture<Result<String, ProviderError>> {
        let app = self.app.clone();
        let state = self.state.clone();
        Box::pin(async move {
            let tab = ensure_agent_tab(&app, &state, spec.initial_url.as_deref())
                .map_err(ProviderError::classify)?;
            Ok(tab.id)
        })
    }

    fn close_session(&self, session_id: &str) -> BoxFuture<Result<(), ProviderError>> {
        let state = self.state.clone();
        let session_id = session_id.to_string();
        Box::pin(async move { Self::close_tab_sync(&state, &session_id) })
    }

    fn navigate(
        &self,
        session_id: &str,
        url: &str,
    ) -> BoxFuture<Result<NavigationResult, ProviderError>> {
        let app = self.app.clone();
        let state = self.state.clone();
        let session_id = session_id.to_string();
        let url = url.to_string();
        Box::pin(async move {
            let tab =
                agent_navigate(&app, &state, &session_id, &url).map_err(ProviderError::classify)?;
            Ok(NavigationResult {
                tab_id: tab.id,
                final_url: tab.url,
            })
        })
    }

    fn snapshot(&self, session_id: &str) -> BoxFuture<Result<BrowserSnapshot, ProviderError>> {
        let state = self.state.clone();
        let session_id = session_id.to_string();
        Box::pin(async move {
            read_snapshot(&state, &session_id)
                .await
                .map_err(ProviderError::classify)
        })
    }

    fn execute(
        &self,
        session_id: &str,
        action: PageAction,
    ) -> BoxFuture<Result<Value, ProviderError>> {
        let state = self.state.clone();
        let session_id = session_id.to_string();
        Box::pin(async move {
            let target = action
                .target
                .ok_or_else(|| ProviderError::new(ProviderErrorKind::Internal, "缺少元素引用"))?;
            let result = super::core::execute_action(
                &state,
                &session_id,
                &target.snapshot_id,
                &target.ref_id,
                action.kind.as_str(),
                action.value.as_deref().unwrap_or_default(),
                action.approval_id.as_deref(),
            )
            .await
            .map_err(ProviderError::classify)?;
            Ok(result.value)
        })
    }

    fn screenshot(&self, _session_id: &str) -> BoxFuture<Result<Vec<u8>, ProviderError>> {
        Box::pin(async { Err(ProviderError::unsupported("页面截图")) })
    }

    fn console_messages(
        &self,
        _session_id: &str,
        _limit: u32,
    ) -> BoxFuture<Result<Vec<ConsoleEntry>, ProviderError>> {
        Box::pin(async { Err(ProviderError::unsupported("Console 读取")) })
    }

    fn network_entries(
        &self,
        _session_id: &str,
        _limit: u32,
    ) -> BoxFuture<Result<Vec<NetworkEntry>, ProviderError>> {
        Box::pin(async { Err(ProviderError::unsupported("Network 读取")) })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn contract_version_is_stable() {
        assert_eq!(PROVIDER_CONTRACT_VERSION, "1.0.0");
    }

    #[test]
    fn error_classification_preserves_original_message() {
        // 执行器的 error_means_uncertain 依赖原始文案，分类不得改写消息。
        let error = ProviderError::classify("快照不存在或已过期，请重新读取页面");
        assert_eq!(error.kind, ProviderErrorKind::ElementStale);
        assert_eq!(error.message, "快照不存在或已过期，请重新读取页面");

        assert_eq!(
            ProviderError::classify("标签页不存在").kind,
            ProviderErrorKind::SessionGone
        );
        assert_eq!(
            ProviderError::classify("操作已被策略禁止：支付").kind,
            ProviderErrorKind::NavigationBlocked
        );
        assert_eq!(
            ProviderError::classify("浏览器页面响应超时").kind,
            ProviderErrorKind::Timeout
        );
        assert_eq!(
            ProviderError::classify("等待主线程超时").kind,
            ProviderErrorKind::BackendUnavailable
        );
        assert_eq!(
            ProviderError::classify("未知故障").kind,
            ProviderErrorKind::Internal
        );
    }

    #[test]
    fn capability_filter_keeps_supported_page_tools_only() {
        let tauri = ProviderCapabilities {
            navigate: true,
            click: true,
            fill: true,
            semantic_snapshot: true,
            ..Default::default()
        };
        assert!(tool_allowed("browser_navigate", &tauri));
        assert!(tool_allowed("browser_read_page", &tauri));
        assert!(tool_allowed("browser_click", &tauri));
        assert!(tool_allowed("browser_fill", &tauri));
        // 任务层工具与 Provider 无关，一律放行。
        assert!(tool_allowed("browser_task_create", &tauri));

        let mut minimal = tauri;
        minimal.click = false;
        minimal.semantic_snapshot = false;
        assert!(!tool_allowed("browser_click", &minimal));
        assert!(!tool_allowed("browser_read_page", &minimal));
        assert!(tool_allowed("browser_navigate", &minimal));
    }

    #[test]
    fn page_action_serializes_with_camel_case() {
        let action = PageAction {
            kind: ActionKind::Click,
            target: Some(ElementRef {
                ref_id: "e3".to_string(),
                snapshot_id: "s1".to_string(),
                generation: Some(2),
            }),
            url: None,
            value: None,
            approval_id: None,
        };
        let value = serde_json::to_value(&action).unwrap();
        assert_eq!(value["kind"], json!("click"));
        assert_eq!(value["target"]["refId"], json!("e3"));
        assert_eq!(value["target"]["snapshotId"], json!("s1"));
        let back: PageAction = serde_json::from_value(value).unwrap();
        assert_eq!(back.kind, ActionKind::Click);
        assert_eq!(back.target.unwrap().ref_id, "e3");
    }

    #[test]
    fn session_spec_round_trips() {
        let spec = SessionSpec {
            actor: Actor::Agent,
            initial_url: Some("https://example.com".to_string()),
            persistent_profile: false,
        };
        let value = serde_json::to_value(&spec).unwrap();
        assert_eq!(value["actor"], json!("agent"));
        assert_eq!(value["initialUrl"], json!("https://example.com"));
        let back: SessionSpec = serde_json::from_value(value).unwrap();
        assert_eq!(back.actor, Actor::Agent);
        assert!(!back.persistent_profile);
    }
}
