//! 浏览器核心：标签、原生子 WebView 生命周期、导航与持久化。
//!
//! 业务状态（`BrowserTab`）与原生句柄（`Webview`）分开保存：React 只看到
//! 可序列化的标签状态，Rust 侧才持有原生视图。这样以后替换 WebView 实现
//! 不需要重写标签、历史或 Agent 接口。

use std::collections::VecDeque;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::Serialize;
use serde_json::{json, Value};
use tauri::webview::{DownloadEvent, PageLoadEvent};
use tauri::{
    AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, Url, Webview, WebviewBuilder,
    WebviewUrl, Window,
};

use super::actions::{self, ApprovalStore};
use super::downloads::reserve_download_path;
use super::egress::{self, EgressAudit, EgressPolicy, EgressProxy, SystemResolver};
use super::events::{self, Actor};
use super::risk;
use super::snapshot::{snapshot_script, BrowserSnapshot, SnapshotStore};
use super::store::{
    is_active_download, new_id, now_ms, store_path, AuditEntry, BrowserSettings, BrowserStore,
    DownloadRecord, StoredTab,
};
use super::url_policy::{same_document, UrlPolicy};

pub const DEVICE_TOOLS: [&str; 14] = [
    "browser_read_page",
    "browser_navigate",
    "browser_click",
    "browser_fill",
    "browser_task_create",
    "browser_task_get",
    "browser_task_list",
    "browser_task_pause",
    "browser_task_resume",
    "browser_task_cancel",
    "browser_task_approve",
    "browser_task_get_result",
    // BW-09-02：网关预算同步（网关推送 + 重连读取权威快照）。
    "browser_task_budget_sync",
    "browser_task_budget_snapshot",
];

const TAB_HISTORY_LIMIT: usize = 100;

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BrowserTab {
    pub id: String,
    pub url: String,
    pub title: String,
    pub loading: bool,
    pub can_go_back: bool,
    pub can_go_forward: bool,
    pub is_active: bool,
    pub is_pinned: bool,
    pub created_at: i64,
}

pub struct TabRuntime {
    pub meta: BrowserTab,
    pub webview: Option<Webview>,
    pub history: Vec<String>,
    pub index: isize,
    /// 页面代际：每次新导航 +1，用于让旧快照与旧动作失效。
    pub generation: u64,
    /// 当前导航 ID，快照与审批令牌都绑定它。
    pub navigation_id: String,
    /// 当前导航的发起时间（epoch 毫秒）。
    pub nav_started_at: i64,
    /// 当前 URL 是否来自可归属的导航事件。`false` 表示该地址由无法可靠归属的
    /// 完成事件（如重定向终点）按启发式接受，处于待确认状态；前端轮询到一致
    /// 的 `location.href` 后转为可信。无法归属的事件不会覆盖已确认的同址状态。
    pub url_confirmed: bool,
    /// 在途导航目标；用于识别旧导航迟到的完成事件。
    pub pending_url: Option<String>,
    /// 最近一次收到 NavigationStarted 的地址。
    pub last_started_url: String,
    /// 最近启动过的地址队列，用于判断完成事件是否属于旧导航。
    pub recent_starts: VecDeque<String>,
    /// 已应用事件序号，前端与审计可用于排序。
    pub event_sequence: u64,
    /// 最近一次导航的发起者，决定 URL 安全策略。
    pub actor: Actor,
    /// WebView 是否报告崩溃。
    pub crashed: bool,
    /// 由「前进/后退」触发的导航：完成时不要追加新的历史项。
    pub pending_history: Option<isize>,
    pub bounds: (f64, f64, f64, f64),
    /// BW-09-03：导航事件完整性统计（迟到丢弃 / 无法归属 / 一致性告警）。
    pub nav_stats: events::NavigationStats,
    /// BW-09-03：导航事件时间线（环形），供 UI 与审计追踪归属结论。
    pub nav_timeline: VecDeque<events::NavTimelineEntry>,
}

impl TabRuntime {
    /// 开启一次新导航：新代际、新导航 ID，并记录在途地址。
    pub fn begin_navigation(&mut self, url: &str, actor: Actor) {
        self.generation += 1;
        self.navigation_id = new_id("nav");
        self.nav_started_at = now_ms();
        self.url_confirmed = true;
        self.pending_url = Some(url.to_string());
        self.last_started_url = url.to_string();
        events::push_recent_start(&mut self.recent_starts, url);
        self.event_sequence += 1;
        self.actor = actor;
        self.crashed = false;
        self.meta.loading = true;
        self.meta.url = url.to_string();
    }

    pub fn record_history(&mut self, url: &str) {
        if url.is_empty() {
            return;
        }
        if self.pending_history.take().is_some() {
            return;
        }
        if self.index >= 0
            && self
                .history
                .get(self.index as usize)
                .map(|item| same_document(item, url))
                .unwrap_or(false)
        {
            self.history[self.index as usize] = url.to_string();
            return;
        }
        if self.index >= 0 {
            self.history.truncate((self.index + 1) as usize);
        }
        self.history.push(url.to_string());
        if self.history.len() > TAB_HISTORY_LIMIT {
            self.history.remove(0);
        }
        self.index = self.history.len() as isize - 1;
    }

    pub fn refresh_flags(&mut self) {
        self.meta.can_go_back = self.index > 0;
        self.meta.can_go_forward = self.index + 1 < self.history.len() as isize;
    }
}

pub struct BrowserManager {
    pub app: AppHandle,
    pub tabs: Vec<TabRuntime>,
    pub active: Option<String>,
    pub seq: u64,
    pub closed: Vec<StoredTab>,
    /// 浏览器面板是否在前台。关闭面板后 Agent 仍可导航/读取，但原生视图必须保持隐藏。
    pub panel_visible: bool,
    pub store: BrowserStore,
    pub store_path: PathBuf,
    pub snapshots: SnapshotStore,
    pub approvals: ApprovalStore,
    pub downloads_dir: PathBuf,
    /// BW-08：受控出口代理句柄（启动失败为 None，WebView 直连并记录降级）。
    pub egress: Option<Arc<EgressProxy>>,
    /// 出口策略热更新句柄（设置保存时写入，代理连接处理时读取）。
    pub egress_policy: Option<Arc<std::sync::RwLock<egress::EgressPolicy>>>,
    /// 出口决策环形日志（仅内存，供 UI 与排障）。
    pub egress_log: Vec<egress::EgressLogEntry>,
}

#[derive(Clone)]
pub struct BrowserState {
    pub manager: Arc<Mutex<BrowserManager>>,
}

impl BrowserState {
    pub fn new(app: AppHandle) -> Self {
        let config_dir = app
            .path()
            .app_config_dir()
            .unwrap_or_else(|_| std::env::temp_dir());
        let path = store_path(&config_dir);
        let store = BrowserStore::load(&path);
        let default_downloads = app
            .path()
            .download_dir()
            .unwrap_or_else(|_| config_dir.join("downloads"));
        let downloads_dir = if store.settings.download_dir.trim().is_empty() {
            default_downloads
        } else {
            PathBuf::from(store.settings.download_dir.trim())
        };
        let mut manager = BrowserManager {
            app,
            tabs: Vec::new(),
            active: None,
            seq: 0,
            closed: Vec::new(),
            panel_visible: false,
            store,
            store_path: path,
            snapshots: SnapshotStore::default(),
            approvals: ApprovalStore::default(),
            downloads_dir,
            egress: None,
            egress_policy: None,
            egress_log: Vec::new(),
        };
        manager.restore_session();
        // BW-06-05：应用重启后，把中断的运行中任务标记为 Recovering，
        // 由执行循环逐项核对标签 / WebView / URL / 快照 / 在途动作 / 审批。
        let recovered = super::task_repository::mark_interrupted_for_recovery(&mut manager.store);
        if !recovered.is_empty() {
            manager.persist();
        }
        let state = Self {
            manager: Arc::new(Mutex::new(manager)),
        };
        // BW-08：启动受控出口代理。绑定失败不阻塞启动——记录降级日志，
        // WebView 直连（此时只剩 BW-02 的顶层导航防护）。
        state.start_egress_proxy();
        for task_id in recovered {
            super::executor::start(state.clone(), task_id);
        }
        state
    }

    fn start_egress_proxy(&self) {
        let (blocked, allow_local) = match self.manager.lock() {
            Ok(manager) => (
                manager.store.settings.blocked_hosts.clone(),
                manager.store.settings.allow_local_egress,
            ),
            Err(_) => return,
        };
        let sink_manager = Arc::clone(&self.manager);
        let audit: egress::AuditSink = Arc::new(move |record: EgressAudit| {
            if let Ok(mut manager) = sink_manager.lock() {
                manager.record_egress(record);
            }
        });
        match EgressProxy::start(
            EgressPolicy::new(&blocked, allow_local),
            Arc::new(SystemResolver),
            audit,
        ) {
            Ok((proxy, policy)) => {
                let proxy = Arc::new(proxy);
                if let Ok(mut manager) = self.manager.lock() {
                    manager.egress = Some(proxy);
                    manager.egress_policy = Some(policy);
                }
            }
            Err(error) => {
                eprintln!("出口代理启动失败，WebView 将以直连模式运行：{error}");
                if let Ok(mut manager) = self.manager.lock() {
                    manager.record_egress(EgressAudit {
                        target: String::new(),
                        kind: "startup",
                        allowed: false,
                        reason: format!("出口代理启动失败：{error}"),
                    });
                }
            }
        }
    }
}

impl BrowserManager {
    fn restore_session(&mut self) {
        if !self.store.settings.restore_session {
            return;
        }
        for stored in self.store.tabs.clone() {
            if stored.url.is_empty() {
                continue;
            }
            self.seq += 1;
            // 会话恢复后编号必须越过已有最大值，否则新标签会与恢复的标签重号。
            if let Some(number) = stored
                .id
                .strip_prefix('t')
                .and_then(|value| value.parse().ok())
            {
                self.seq = self.seq.max(number);
            }
            self.tabs.push(TabRuntime {
                meta: BrowserTab {
                    id: stored.id,
                    url: stored.url.clone(),
                    title: stored.title,
                    loading: false,
                    can_go_back: false,
                    can_go_forward: false,
                    is_active: false,
                    is_pinned: stored.pinned,
                    created_at: now_ms(),
                },
                webview: None,
                history: vec![stored.url],
                index: 0,
                generation: 0,
                navigation_id: String::new(),
                nav_started_at: 0,
                url_confirmed: true,
                pending_url: None,
                last_started_url: String::new(),
                recent_starts: VecDeque::new(),
                event_sequence: 0,
                actor: Actor::User,
                crashed: false,
                pending_history: None,
                bounds: (0.0, 0.0, 1.0, 1.0),
                nav_stats: events::NavigationStats::default(),
                nav_timeline: VecDeque::new(),
            });
        }
        let wanted = self.store.active_tab_id.clone();
        if let Some(tab) = self.tabs.iter().find(|tab| tab.meta.id == wanted) {
            let id = tab.meta.id.clone();
            self.active = Some(id);
        } else if let Some(tab) = self.tabs.first() {
            let id = tab.meta.id.clone();
            self.active = Some(id);
        }
        for tab in &mut self.tabs {
            tab.meta.is_active = self.active.as_deref() == Some(tab.meta.id.as_str());
        }
    }

    pub fn tab(&self, id: &str) -> Option<&TabRuntime> {
        self.tabs.iter().find(|tab| tab.meta.id == id)
    }

    pub fn tab_mut(&mut self, id: &str) -> Option<&mut TabRuntime> {
        self.tabs.iter_mut().find(|tab| tab.meta.id == id)
    }

    pub fn active_tab_id(&self) -> Option<String> {
        self.active.clone()
    }

    pub fn payload(&self) -> Value {
        json!({
            "tabs": self.tabs.iter().map(|tab| tab.meta.clone()).collect::<Vec<_>>(),
            "activeId": self.active,
            "closedCount": self.closed.len(),
        })
    }

    pub fn emit_state(&self) {
        let _ = self.app.emit("browser-state", self.payload());
    }

    pub fn emit_downloads(&self) {
        let _ = self
            .app
            .emit("browser-downloads", self.store.downloads.clone());
    }

    fn sync_session(&mut self) {
        let stored: Vec<StoredTab> = self
            .tabs
            .iter()
            .filter(|tab| !tab.meta.url.is_empty())
            .map(|tab| StoredTab {
                id: tab.meta.id.clone(),
                url: tab.meta.url.clone(),
                title: tab.meta.title.clone(),
                pinned: tab.meta.is_pinned,
            })
            .collect();
        self.store.sync_tabs(&stored);
        self.store.active_tab_id = self.active.clone().unwrap_or_default();
    }

    pub fn persist(&mut self) {
        self.sync_session();
        if let Err(error) = self.store.save(&self.store_path) {
            eprintln!("保存浏览器数据失败: {error}");
        }
    }

    pub fn policy(&self) -> UrlPolicy {
        UrlPolicy::new(&self.store.settings.blocked_hosts)
            .with_local(self.store.settings.allow_local_egress)
    }

    /// 按发起者构造策略：Agent 使用更严格的导航策略。
    pub fn policy_with_actor(&self, actor: Actor) -> UrlPolicy {
        UrlPolicy::new(&self.store.settings.blocked_hosts)
            .with_local(self.store.settings.allow_local_egress)
            .with_agent_scope(actor == Actor::Agent)
    }

    /// 按标签当前的发起者选择策略。
    pub fn policy_for(&self, tab_id: &str) -> UrlPolicy {
        let actor = self.tab(tab_id).map(|tab| tab.actor).unwrap_or(Actor::User);
        self.policy_with_actor(actor)
    }

    pub fn settings(&self) -> BrowserSettings {
        self.store.settings.clone()
    }

    pub fn set_settings(&mut self, settings: BrowserSettings) {
        let dir = settings.download_dir.trim().to_string();
        let blocked = settings.blocked_hosts.clone();
        let allow_local = settings.allow_local_egress;
        self.store.settings = settings;
        if !dir.is_empty() {
            self.downloads_dir = PathBuf::from(dir);
        } else {
            self.downloads_dir = self
                .app
                .path()
                .download_dir()
                .unwrap_or_else(|_| self.store_path.with_file_name("downloads"));
        }
        // BW-08：把新策略热更新到运行中的出口代理。
        if let Some(policy) = &self.egress_policy {
            if let Ok(mut guard) = policy.write() {
                *guard = EgressPolicy::new(&blocked, allow_local);
            }
        }
        self.persist();
    }

    /// 记录一次出口决策：拒绝项进入持久审计，全部进入内存环形日志。
    pub fn record_egress(&mut self, record: EgressAudit) {
        let entry = egress::EgressLogEntry {
            target: record.target.clone(),
            kind: record.kind,
            allowed: record.allowed,
            reason: record.reason.clone(),
            created_at: now_ms(),
        };
        self.egress_log.push(entry);
        if self.egress_log.len() > egress::EGRESS_LOG_CAP {
            self.egress_log.remove(0);
        }
        if !record.allowed {
            self.store.audit(AuditEntry {
                id: new_id("au"),
                tab_id: String::new(),
                action: "egress_block".to_string(),
                target: record.target,
                snapshot_id: String::new(),
                action_hash: String::new(),
                approval_id: String::new(),
                actor: "egress".to_string(),
                result: record.reason,
                created_at: now_ms(),
            });
        }
    }

    pub fn audit(&mut self, entry: AuditEntry) {
        self.store.audit(entry);
        self.persist();
        let _ = self.app.emit("browser-audit", self.store.audit.clone());
    }

    pub fn ensure_active_visible(&mut self) {
        let panel_visible = self.panel_visible;
        for tab in &mut self.tabs {
            let active = self.active.as_deref() == Some(tab.meta.id.as_str());
            tab.meta.is_active = active;
            if let Some(webview) = tab.webview.as_ref() {
                let _ = if active && panel_visible {
                    webview.show()
                } else {
                    webview.hide()
                };
            }
        }
    }

    pub fn set_active(&mut self, tab_id: &str) -> Result<(), String> {
        if self.tab(tab_id).is_none() {
            return Err("标签页不存在".to_string());
        }
        self.active = Some(tab_id.to_string());
        self.ensure_active_visible();
        Ok(())
    }

    pub fn close_tab(&mut self, tab_id: &str) -> Result<Option<Webview>, String> {
        let index = self
            .tabs
            .iter()
            .position(|tab| tab.meta.id == tab_id)
            .ok_or_else(|| "标签页不存在".to_string())?;
        let mut tab = self.tabs.remove(index);
        if !tab.meta.url.is_empty() {
            self.closed.push(StoredTab {
                id: String::new(),
                url: tab.meta.url.clone(),
                title: tab.meta.title.clone(),
                pinned: tab.meta.is_pinned,
            });
            if self.closed.len() > 12 {
                self.closed.remove(0);
            }
        }
        let webview = tab.webview.take();
        self.snapshots.invalidate_tab(tab_id);
        if self.active.as_deref() == Some(tab_id) {
            self.active = self
                .tabs
                .get(index.saturating_sub(1))
                .or_else(|| self.tabs.first())
                .map(|tab| tab.meta.id.clone());
        }
        self.ensure_active_visible();
        self.persist();
        self.emit_state();
        Ok(webview)
    }

    pub fn reorder_tab(&mut self, from: usize, to: usize) -> Result<(), String> {
        if from >= self.tabs.len() || to >= self.tabs.len() || from == to {
            return Err("无效的排序位置".to_string());
        }
        let tab = self.tabs.remove(from);
        self.tabs.insert(to, tab);
        self.persist();
        self.emit_state();
        Ok(())
    }

    pub fn toggle_pin(&mut self, tab_id: &str) -> Result<(), String> {
        let tab = self
            .tab_mut(tab_id)
            .ok_or_else(|| "标签页不存在".to_string())?;
        tab.meta.is_pinned = !tab.meta.is_pinned;
        self.persist();
        self.emit_state();
        Ok(())
    }

    pub fn set_bounds(&mut self, tab_id: &str, x: f64, y: f64, width: f64, height: f64) {
        if let Some(tab) = self.tab_mut(tab_id) {
            tab.bounds = (x, y, width.max(1.0), height.max(1.0));
            if let Some(webview) = tab.webview.as_ref() {
                let _ = webview.set_position(LogicalPosition::new(x, y));
                let _ = webview.set_size(LogicalSize::new(width.max(1.0), height.max(1.0)));
            }
        }
    }

    pub fn hide_all(&mut self) {
        self.panel_visible = false;
        for tab in &mut self.tabs {
            if let Some(webview) = tab.webview.as_ref() {
                let _ = webview.hide();
            }
        }
    }

    pub fn show_active(&mut self) {
        self.panel_visible = true;
        if let Some(id) = self.active.clone() {
            if let Some(tab) = self.tab(&id) {
                if let Some(webview) = tab.webview.as_ref() {
                    let _ = webview.show();
                }
            }
        }
    }
}

pub fn next_tab_id(manager: &mut BrowserManager) -> String {
    manager.seq += 1;
    format!("t{}", manager.seq)
}

/// 在窗口里创建原生子 WebView，并把页面事件接回管理器。
pub fn build_webview(
    state: &BrowserState,
    window: &Window,
    tab_id: &str,
    url: Url,
    bounds: (f64, f64, f64, f64),
    visible: bool,
) -> Result<Webview, String> {
    let app = state
        .manager
        .lock()
        .map(|manager| manager.app.clone())
        .map_err(|_| "浏览器状态不可用".to_string())?;
    // BW-08：把该 WebView 的全部网络流量绑定到受控出口代理。
    let egress_proxy = state
        .manager
        .lock()
        .ok()
        .and_then(|manager| manager.egress.clone());
    let label = format!("ws-browser-{tab_id}");
    let arc = Arc::clone(&state.manager);

    let nav_arc = Arc::clone(&arc);
    let nav_app = app.clone();
    let nav_tab = tab_id.to_string();
    let download_arc = Arc::clone(&arc);
    let download_tab = tab_id.to_string();

    let mut builder = WebviewBuilder::new(label, WebviewUrl::External(url))
        .on_navigation(move |target| {
            let policy = nav_arc
                .lock()
                .map(|manager| manager.policy_for(&nav_tab))
                .unwrap_or_default();
            match policy.check(target) {
                Ok(()) => true,
                Err(reason) => {
                    let _ = nav_app.emit(
                        "browser-blocked",
                        json!({ "tabId": nav_tab, "url": target.to_string(), "reason": reason }),
                    );
                    false
                }
            }
        })
        .on_page_load({
            let arc = Arc::clone(&arc);
            let tab_id = tab_id.to_string();
            move |webview, payload| {
                let url = payload.url().to_string();
                let started = matches!(payload.event(), PageLoadEvent::Started);
                let mut navigation_id = String::new();
                let mut accepted = false;
                if let Ok(mut manager) = arc.lock() {
                    if let Some(tab) = manager.tab_mut(&tab_id) {
                        let applied = events::apply(
                            tab,
                            if started {
                                events::BrowserEvent::NavigationStarted { url: url.clone() }
                            } else {
                                events::BrowserEvent::NavigationCompleted { url: url.clone() }
                            },
                        );
                        accepted = applied.accepted;
                        navigation_id = tab.navigation_id.clone();
                    }
                    if accepted {
                        // 页面已变化：旧快照不能继续用于动作。
                        manager.snapshots.invalidate_tab(&tab_id);
                        manager.persist();
                        manager.emit_state();
                    }
                }
                if !started && accepted {
                    // 标题回调绑定导航 ID：旧导航迟到的回调不能覆盖新页面标题。
                    let title_arc = Arc::clone(&arc);
                    let title_tab = tab_id.clone();
                    let title_url = url.clone();
                    let title_nav = navigation_id;
                    let _ = webview.eval_with_callback("document.title", move |raw| {
                        let title = serde_json::from_str::<String>(&raw).unwrap_or_default();
                        if let Ok(mut manager) = title_arc.lock() {
                            let applied = manager.tab_mut(&title_tab).map(|tab| {
                                events::apply(
                                    tab,
                                    events::BrowserEvent::TitleChanged {
                                        navigation_id: title_nav.clone(),
                                        url: title_url.clone(),
                                        title: title.clone(),
                                    },
                                )
                            });
                            let Some(applied) = applied else {
                                return;
                            };
                            if !applied.accepted {
                                return;
                            }
                            if let Some(tab) = manager.tab(&title_tab) {
                                let final_title = tab.meta.title.clone();
                                let final_url = tab.meta.url.clone();
                                manager
                                    .store
                                    .record_visit(&title_tab, &final_url, &final_title);
                            }
                            manager.persist();
                            manager.emit_state();
                        }
                    });
                }
            }
        })
        .on_download(move |_webview, event| {
            let Ok(mut manager) = download_arc.lock() else {
                return false;
            };
            match event {
                DownloadEvent::Requested { url, destination } => {
                    // 由 Agent 控制的标签发起下载时，同样使用 Agent 的严格策略。
                    let policy = manager.policy_for(&download_tab);
                    if policy.check(&url).is_err() {
                        return false;
                    }
                    let Some(path) = reserve_download_path(&manager.downloads_dir, &url) else {
                        return false;
                    };
                    *destination = path.clone();
                    let file_name = path
                        .file_name()
                        .map(|name| name.to_string_lossy().to_string())
                        .unwrap_or_else(|| "download".to_string());
                    let now = now_ms();
                    manager.store.upsert_download(DownloadRecord {
                        id: new_id("d"),
                        url: url.to_string(),
                        file_name,
                        file_path: path.to_string_lossy().to_string(),
                        total_bytes: None,
                        received_bytes: 0,
                        status: "downloading".to_string(),
                        mode: "native".to_string(),
                        created_at: now,
                        updated_at: now,
                    });
                    manager.persist();
                    manager.emit_downloads();
                    true
                }
                DownloadEvent::Finished { url, path, success } => {
                    let target = match path {
                        Some(path) => {
                            let target_path = path.to_string_lossy().to_string();
                            manager
                                .store
                                .downloads
                                .iter()
                                .rev()
                                .find(|record| {
                                    record.file_path == target_path
                                        && is_active_download(&record.status)
                                })
                                .cloned()
                        }
                        None => manager
                            .store
                            .downloads
                            .iter()
                            .rev()
                            .find(|record| {
                                record.url == url.as_str() && is_active_download(&record.status)
                            })
                            .cloned(),
                    };
                    if let Some(record) = target {
                        let cancel_requested = record.status == "cancelRequested";
                        let mut updated = record;
                        // 原生下载没有中止句柄：只有 WebView 真正报告失败时才算取消，
                        // 成功完成时仍如实标记为已完成，不伪造取消结果。
                        updated.status = if success {
                            "completed".to_string()
                        } else if cancel_requested {
                            "cancelled".to_string()
                        } else {
                            "failed".to_string()
                        };
                        updated.updated_at = now_ms();
                        if let Ok(metadata) = std::fs::metadata(&updated.file_path) {
                            updated.received_bytes = metadata.len();
                            updated.total_bytes = Some(metadata.len());
                        }
                        let failed_path = updated.file_path.clone();
                        manager.store.upsert_download(updated);
                        if !success {
                            // 取消/失败的下载不留下空占位文件。
                            let _ = std::fs::remove_file(failed_path);
                        }
                        manager.persist();
                        manager.emit_downloads();
                    }
                    true
                }
                _ => true,
            }
        });

    if let Some(proxy) = egress_proxy {
        // BW-12 结论（实测）：WKWebView 无法从应用侧关闭本地网络子资源绕过——
        // NWProxyConfig 无公开 excludedDomains setter，内部 ivar 写入会触发
        // ObjC 异常崩溃。维持 wry proxy_url（非本地目标仍受代理强制），
        // Agent 可执行的完整出口强制由 ChromeDevToolsProvider 承担
        // （--proxyServer + <-loopback>，见 provider_chrome.rs 与 egress 文档 §7.6）。
        if let Ok(url) = Url::parse(&proxy.proxy_url()) {
            builder = builder.proxy_url(url);
        }
    }

    window
        .add_child(
            builder,
            LogicalPosition::new(bounds.0, bounds.1),
            LogicalSize::new(bounds.2.max(1.0), bounds.3.max(1.0)),
        )
        .inspect(|webview| {
            let _ = if visible {
                webview.show()
            } else {
                webview.hide()
            };
        })
        .map_err(|error| format!("无法创建浏览器视图: {error}"))
}

/// 异步版本：动作执行链路上不阻塞 Tauri 的异步工作线程。
pub async fn eval_raw_async(
    webview: &Webview,
    script: &str,
    timeout_ms: u64,
) -> Result<String, String> {
    let (sender, receiver) = tokio::sync::oneshot::channel();
    let sender = Arc::new(Mutex::new(Some(sender)));
    let callback_sender = Arc::clone(&sender);
    webview
        .eval_with_callback(script.to_string(), move |value| {
            if let Ok(mut pending) = callback_sender.lock() {
                if let Some(sender) = pending.take() {
                    let _ = sender.send(value);
                }
            }
        })
        .map_err(|error| error.to_string())?;
    tokio::time::timeout(Duration::from_millis(timeout_ms), receiver)
        .await
        .map_err(|_| "浏览器页面响应超时".to_string())?
        .map_err(|_| "浏览器页面已关闭".to_string())
}

pub async fn eval_json_async(
    webview: &Webview,
    script: &str,
    timeout_ms: u64,
) -> Result<Value, String> {
    let raw = eval_raw_async(webview, script, timeout_ms).await?;
    let value: Value =
        serde_json::from_str(&raw).map_err(|_| "浏览器返回了无法解析的数据".to_string())?;
    if let Some(error) = value.get("error").and_then(Value::as_str) {
        return Err(error.to_string());
    }
    Ok(value)
}

fn webview_of(manager: &BrowserManager, tab_id: &str) -> Result<Webview, String> {
    manager
        .tab(tab_id)
        .and_then(|tab| tab.webview.clone())
        .ok_or_else(|| "该标签页还没有加载网页".to_string())
}

/// 读取页面快照。动作执行后会再次调用，确保 Agent 始终基于最新页面决策。
pub async fn read_snapshot(state: &BrowserState, tab_id: &str) -> Result<BrowserSnapshot, String> {
    let (webview, generation, navigation_id) = {
        let manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        let tab = manager
            .tab(tab_id)
            .ok_or_else(|| "标签页不存在".to_string())?;
        (
            webview_of(&manager, tab_id)?,
            tab.generation,
            tab.navigation_id.clone(),
        )
    };
    let raw = eval_raw_async(&webview, snapshot_script(), 12_000).await?;
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    // 快照生成期间如果页面又导航了，旧快照会被拒绝执行，但不会覆盖当前状态。
    manager
        .snapshots
        .from_raw(tab_id, generation, &navigation_id, &raw)
}

pub struct ActionResult {
    pub value: Value,
}

pub async fn execute_action(
    state: &BrowserState,
    tab_id: &str,
    snapshot_id: &str,
    ref_id: &str,
    kind: &str,
    value: &str,
    approval_id: Option<&str>,
) -> Result<ActionResult, String> {
    let (resolved, webview) = {
        let manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        let tab = manager
            .tab(tab_id)
            .ok_or_else(|| "标签页不存在".to_string())?;
        let snapshot = manager
            .snapshots
            .get(snapshot_id)
            .ok_or_else(|| "快照不存在或已过期，请重新读取页面".to_string())?;
        let resolved = actions::resolve(
            tab_id,
            &tab.meta.url,
            tab.generation,
            &tab.navigation_id,
            snapshot,
            ref_id,
            kind,
            value,
        )?;
        (resolved, webview_of(&manager, tab_id)?)
    };

    let risk = risk::classify(kind, &resolved.element);
    if risk.level == risk::RiskLevel::Critical {
        return Err(format!("操作已被策略禁止：{}", risk.reason));
    }
    if risk.level == risk::RiskLevel::High && approval_id.is_none() {
        return Err(format!(
            "该操作属于高风险动作，需要人工审批后携带 approval_id 执行：{}",
            risk.reason
        ));
    }

    if let Some(approval) = approval_id {
        let mut manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        manager
            .approvals
            .consume(approval, &resolved.action_hash, tab_id, snapshot_id)?;
    }

    let script = actions::action_script(&resolved, kind, value);
    let outcome = eval_json_async(&webview, &script, 12_000).await?;
    let result_text = outcome
        .get("status")
        .and_then(Value::as_str)
        .unwrap_or("done")
        .to_string();

    {
        let mut manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        manager.audit(AuditEntry {
            id: new_id("au"),
            tab_id: tab_id.to_string(),
            action: kind.to_string(),
            target: format!("{} \"{}\"", resolved.element.role, resolved.element.name),
            snapshot_id: snapshot_id.to_string(),
            action_hash: resolved.action_hash.clone(),
            approval_id: approval_id.unwrap_or_default().to_string(),
            actor: Actor::Agent.as_str().to_string(),
            result: result_text,
            created_at: now_ms(),
        });
    }

    tokio::time::sleep(Duration::from_millis(250)).await;

    let snapshot = read_snapshot(state, tab_id).await.ok();
    Ok(ActionResult {
        value: json!({
            "status": "ok",
            "action": kind,
            "target": resolved.element.name,
            "actionHash": resolved.action_hash,
            "risk": risk,
            "snapshot": snapshot,
        }),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tab() -> TabRuntime {
        TabRuntime {
            meta: BrowserTab {
                id: "t1".into(),
                url: String::new(),
                title: String::new(),
                loading: false,
                can_go_back: false,
                can_go_forward: false,
                is_active: true,
                is_pinned: false,
                created_at: now_ms(),
            },
            webview: None,
            history: Vec::new(),
            index: -1,
            generation: 0,
            navigation_id: String::new(),
            nav_started_at: 0,
            url_confirmed: true,
            pending_url: None,
            last_started_url: String::new(),
            recent_starts: VecDeque::new(),
            event_sequence: 0,
            actor: Actor::User,
            crashed: false,
            pending_history: None,
            bounds: (0.0, 0.0, 1.0, 1.0),
            nav_stats: events::NavigationStats::default(),
            nav_timeline: VecDeque::new(),
        }
    }

    #[test]
    fn tab_history_records_and_flags_back_forward() {
        let mut tab = tab();
        tab.record_history("https://a.com/1");
        tab.record_history("https://a.com/2");
        tab.refresh_flags();
        assert_eq!(tab.history.len(), 2);
        assert_eq!(tab.index, 1);
        assert!(tab.meta.can_go_back);
        assert!(!tab.meta.can_go_forward);
    }

    #[test]
    fn navigating_after_back_truncates_forward_entries() {
        let mut tab = tab();
        tab.record_history("https://a.com/1");
        tab.record_history("https://a.com/2");
        tab.record_history("https://a.com/3");
        tab.index = 0;
        tab.pending_history = Some(0);
        tab.record_history("https://a.com/1");
        tab.record_history("https://a.com/9");
        tab.refresh_flags();
        assert_eq!(tab.history, vec!["https://a.com/1", "https://a.com/9"]);
        assert_eq!(tab.index, 1);
        assert!(!tab.meta.can_go_forward);
    }

    #[test]
    fn pending_history_navigation_does_not_append() {
        let mut tab = tab();
        tab.record_history("https://a.com/1");
        tab.record_history("https://a.com/2");
        tab.index = 0;
        tab.pending_history = Some(0);
        tab.record_history("https://a.com/1");
        assert_eq!(tab.history.len(), 2);
        assert_eq!(tab.index, 0);
    }
}
