//! 浏览器命令层：React 与 Agent 都只通过这里访问浏览器核心。

use std::io::Write;
use std::net::ToSocketAddrs;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde_json::{json, Value};
use tauri::{AppHandle, Manager, State, Url, Window};

use super::actions::{self, ApprovalToken};
use super::core::{
    build_webview, eval_raw_async, next_tab_id, read_snapshot, BrowserManager, BrowserState,
    BrowserTab, TabRuntime,
};
use super::downloads::reserve_download_path;
use super::events::Actor;
use super::provider::{
    ActionKind, BrowserProvider, ElementRef, PageAction, SessionSpec, TauriWebViewProvider,
    PROVIDER_CONTRACT_VERSION,
};
use super::snapshot::BrowserSnapshot;
use super::store::{
    is_active_download, new_id, now_ms, AuditEntry, Bookmark, BrowserSettings, DownloadRecord,
    HistoryEntry,
};
use super::url_policy::{is_forbidden_ip, same_document, UrlPolicy};

const CREATE_BOUNDS: (f64, f64, f64, f64) = (0.0, 0.0, 1.0, 1.0);

fn tab_meta(state: &BrowserState, tab_id: &str) -> Result<BrowserTab, String> {
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    manager
        .tab(tab_id)
        .map(|tab| tab.meta.clone())
        .ok_or_else(|| "标签页不存在".to_string())
}

fn ensure_webview(window: &Window, state: &BrowserState, tab_id: &str) -> Result<(), String> {
    let (url, need, bounds) = {
        let manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        let tab = manager
            .tab(tab_id)
            .ok_or_else(|| "标签页不存在".to_string())?;
        (tab.meta.url.clone(), tab.webview.is_none(), tab.bounds)
    };
    if !need || url.is_empty() {
        return Ok(());
    }
    let parsed = {
        let manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        manager.policy().parse(&url)?
    };
    // 先创建为隐藏状态，由 activate_tab 在拿到正确矩形后再显示，
    // 避免原生视图以占位矩形短暂盖住工具栏。
    let webview = build_webview(state, window, tab_id, parsed, bounds, false)?;
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    if let Some(tab) = manager.tab_mut(tab_id) {
        tab.webview = Some(webview);
    }
    manager.emit_state();
    Ok(())
}

fn create_tab_inner(
    window: &Window,
    state: &BrowserState,
    url: Option<String>,
    bounds: (f64, f64, f64, f64),
    reuse_blank: bool,
    actor: Actor,
) -> Result<BrowserTab, String> {
    let parsed = match url
        .as_deref()
        .map(str::trim)
        .filter(|value| !value.is_empty())
    {
        Some(raw) => {
            let manager = state
                .manager
                .lock()
                .map_err(|_| "浏览器状态不可用".to_string())?;
            Some(manager.policy_with_actor(actor).parse(raw)?)
        }
        None => None,
    };
    let tab_id = {
        let mut manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        // StrictMode 会重复执行挂载副作用；空白标签的创建必须幂等。
        if reuse_blank && parsed.is_none() {
            if let Some(id) = manager.active.clone() {
                if let Some(tab) = manager.tab(&id) {
                    if tab.meta.url.is_empty() {
                        return Ok(tab.meta.clone());
                    }
                }
            }
        }
        let id = next_tab_id(&mut manager);
        let meta = BrowserTab {
            id: id.clone(),
            url: parsed
                .as_ref()
                .map(|url| url.to_string())
                .unwrap_or_default(),
            title: String::new(),
            loading: parsed.is_some(),
            can_go_back: false,
            can_go_forward: false,
            is_active: true,
            is_pinned: false,
            created_at: now_ms(),
        };
        let mut history = Vec::new();
        if let Some(url) = parsed.as_ref() {
            history.push(url.to_string());
        }
        manager.tabs.push(TabRuntime {
            meta,
            webview: None,
            history,
            index: if parsed.is_some() { 0 } else { -1 },
            generation: 0,
            navigation_id: String::new(),
            nav_started_at: 0,
            url_confirmed: true,
            pending_url: None,
            last_started_url: String::new(),
            recent_starts: std::collections::VecDeque::new(),
            event_sequence: 0,
            actor,
            crashed: false,
            pending_history: None,
            bounds,
            nav_stats: super::events::NavigationStats::default(),
            nav_timeline: std::collections::VecDeque::new(),
        });
        manager.active = Some(id.clone());
        manager.set_bounds(&id, bounds.0, bounds.1, bounds.2, bounds.3);
        manager.ensure_active_visible();
        manager.persist();
        manager.emit_state();
        id
    };
    if parsed.is_some() {
        ensure_webview(window, state, &tab_id)?;
    }
    tab_meta(state, &tab_id)
}

fn navigate_inner(
    window: &Window,
    state: &BrowserState,
    tab_id: &str,
    raw: &str,
    actor: Actor,
) -> Result<BrowserTab, String> {
    let parsed = {
        let manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        manager.policy_with_actor(actor).parse(raw)?
    };
    let existing = {
        let manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        manager
            .tab(tab_id)
            .ok_or_else(|| "标签页不存在".to_string())?
            .webview
            .clone()
    };
    if let Some(webview) = existing {
        webview
            .navigate(parsed.clone())
            .map_err(|error| error.to_string())?;
        let mut manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        if let Some(tab) = manager.tab_mut(tab_id) {
            tab.begin_navigation(parsed.as_str(), actor);
        }
        manager.audit(AuditEntry {
            id: new_id("au"),
            tab_id: tab_id.to_string(),
            action: "navigate".to_string(),
            target: parsed.to_string(),
            snapshot_id: String::new(),
            action_hash: String::new(),
            approval_id: String::new(),
            actor: actor.as_str().to_string(),
            result: "requested".to_string(),
            created_at: now_ms(),
        });
        manager.persist();
        manager.emit_state();
    } else {
        {
            let mut manager = state
                .manager
                .lock()
                .map_err(|_| "浏览器状态不可用".to_string())?;
            if let Some(tab) = manager.tab_mut(tab_id) {
                tab.begin_navigation(parsed.as_str(), actor);
            }
        }
        ensure_webview(window, state, tab_id)?;
        if let Ok(mut manager) = state.manager.lock() {
            manager.ensure_active_visible();
        }
    }
    tab_meta(state, tab_id)
}

fn step_history(
    window: &Window,
    state: &BrowserState,
    tab_id: &str,
    delta: isize,
) -> Result<BrowserTab, String> {
    let target = {
        let mut manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        let tab = manager
            .tab_mut(tab_id)
            .ok_or_else(|| "标签页不存在".to_string())?;
        let next = tab.index + delta;
        if next < 0 || next >= tab.history.len() as isize {
            return Err("已经到达历史记录边界".to_string());
        }
        tab.index = next;
        tab.pending_history = Some(next);
        tab.refresh_flags();
        tab.history
            .get(next as usize)
            .cloned()
            .ok_or_else(|| "历史记录不存在".to_string())?
    };
    match navigate_inner(window, state, tab_id, &target, Actor::User) {
        Ok(tab) => Ok(tab),
        Err(error) => {
            // 导航失败时回滚索引，避免地址栏与内部状态错位。
            if let Ok(mut manager) = state.manager.lock() {
                if let Some(tab) = manager.tab_mut(tab_id) {
                    tab.index -= delta;
                    tab.pending_history = None;
                    tab.refresh_flags();
                }
                manager.emit_state();
            }
            Err(error)
        }
    }
}

#[tauri::command]
pub fn browser_state(state: State<'_, BrowserState>) -> Result<Value, String> {
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    Ok(manager.payload())
}

#[tauri::command]
pub fn browser_create_tab(
    window: Window,
    state: State<'_, BrowserState>,
    url: Option<String>,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
) -> Result<BrowserTab, String> {
    create_tab_inner(
        &window,
        &state,
        url,
        (x, y, width, height),
        false,
        Actor::User,
    )
}

/// 打开浏览器时确保至少有一个标签；重复调用不会创建空白标签。
#[tauri::command]
pub fn browser_ensure_tab(
    window: Window,
    state: State<'_, BrowserState>,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
) -> Result<BrowserTab, String> {
    create_tab_inner(
        &window,
        &state,
        None,
        (x, y, width, height),
        true,
        Actor::User,
    )
}

#[tauri::command]
pub fn browser_open(
    window: Window,
    state: State<'_, BrowserState>,
    url: String,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
) -> Result<BrowserTab, String> {
    let active = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?
        .active_tab_id();
    match active {
        Some(tab_id) => {
            {
                let mut manager = state
                    .manager
                    .lock()
                    .map_err(|_| "浏览器状态不可用".to_string())?;
                manager.set_bounds(&tab_id, x, y, width, height);
            }
            navigate_inner(&window, &state, &tab_id, &url, Actor::User)
        }
        None => create_tab_inner(
            &window,
            &state,
            Some(url),
            (x, y, width, height),
            false,
            Actor::User,
        ),
    }
}

#[tauri::command]
pub fn browser_activate_tab(
    window: Window,
    state: State<'_, BrowserState>,
    tab_id: String,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
) -> Result<BrowserTab, String> {
    {
        let mut manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        manager.set_active(&tab_id)?;
        manager.set_bounds(&tab_id, x, y, width, height);
        manager.persist();
        manager.emit_state();
    }
    ensure_webview(&window, &state, &tab_id)?;
    {
        let mut manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        manager.set_bounds(&tab_id, x, y, width, height);
        manager.ensure_active_visible();
        manager.emit_state();
    }
    tab_meta(&state, &tab_id)
}

#[tauri::command]
pub fn browser_reopen_tab(
    window: Window,
    state: State<'_, BrowserState>,
) -> Result<BrowserTab, String> {
    let stored = {
        let mut manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        manager
            .closed
            .pop()
            .ok_or_else(|| "没有可恢复的标签页".to_string())?
    };
    create_tab_inner(
        &window,
        &state,
        Some(stored.url),
        CREATE_BOUNDS,
        false,
        Actor::User,
    )
}

#[tauri::command]
pub fn browser_close_tab(state: State<'_, BrowserState>, tab_id: String) -> Result<(), String> {
    let webview = {
        let mut manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        manager.close_tab(&tab_id)?
    };
    // 原生视图销毁不持有管理器锁，避免回调重入时互等。
    if let Some(webview) = webview {
        let _ = webview.close();
    }
    Ok(())
}

#[tauri::command]
pub fn browser_close_all(state: State<'_, BrowserState>) -> Result<(), String> {
    let webviews = {
        let mut manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        let ids: Vec<String> = manager.tabs.iter().map(|tab| tab.meta.id.clone()).collect();
        let mut webviews = Vec::new();
        for id in ids {
            if let Some(webview) = manager.close_tab(&id)? {
                webviews.push(webview);
            }
        }
        webviews
    };
    for webview in webviews {
        let _ = webview.close();
    }
    Ok(())
}

#[tauri::command]
pub fn browser_reorder_tab(
    state: State<'_, BrowserState>,
    from: usize,
    to: usize,
) -> Result<(), String> {
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    manager.reorder_tab(from, to)
}

#[tauri::command]
pub fn browser_toggle_pin(state: State<'_, BrowserState>, tab_id: String) -> Result<(), String> {
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    manager.toggle_pin(&tab_id)
}

/// 用户导航：先做一次解析校验（域名可能指向回环 / 私有 / 元数据地址），
/// 再回到主线程执行——子 WebView 的创建与导航必须在主线程。
#[tauri::command]
pub async fn browser_navigate(
    app: AppHandle,
    state: State<'_, BrowserState>,
    tab_id: String,
    url: String,
) -> Result<BrowserTab, String> {
    let (blocked, allow_local) = {
        let manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        (
            manager.store.settings.blocked_hosts.clone(),
            manager.store.settings.allow_local_egress,
        )
    };
    validate_user_navigation(&url, &blocked, allow_local).await?;
    let state_inner = state.inner().clone();
    let app_for_main = app.clone();
    run_on_main(&app, move || {
        let window = main_window(&app_for_main)?;
        navigate_inner(&window, &state_inner, &tab_id, &url, Actor::User)
    })?
}

#[tauri::command]
pub fn browser_back(
    window: Window,
    state: State<'_, BrowserState>,
    tab_id: String,
) -> Result<BrowserTab, String> {
    step_history(&window, &state, &tab_id, -1)
}

#[tauri::command]
pub fn browser_forward(
    window: Window,
    state: State<'_, BrowserState>,
    tab_id: String,
) -> Result<BrowserTab, String> {
    step_history(&window, &state, &tab_id, 1)
}

#[tauri::command]
pub fn browser_reload(state: State<'_, BrowserState>, tab_id: String) -> Result<(), String> {
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let webview = manager
        .tab(&tab_id)
        .and_then(|tab| tab.webview.clone())
        .ok_or_else(|| "该标签页还没有加载网页".to_string())?;
    webview.reload().map_err(|error| error.to_string())
}

#[tauri::command]
pub fn browser_stop(state: State<'_, BrowserState>, tab_id: String) -> Result<(), String> {
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let webview = manager
        .tab(&tab_id)
        .and_then(|tab| tab.webview.clone())
        .ok_or_else(|| "该标签页还没有加载网页".to_string())?;
    webview
        .eval_with_callback("window.stop()", |_| {})
        .map_err(|error| error.to_string())
}

#[tauri::command]
pub fn browser_set_bounds(
    state: State<'_, BrowserState>,
    tab_id: String,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
) -> Result<(), String> {
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    manager.set_bounds(&tab_id, x, y, width, height);
    Ok(())
}

#[tauri::command]
pub fn browser_hide(state: State<'_, BrowserState>) -> Result<(), String> {
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    manager.hide_all();
    Ok(())
}

#[tauri::command]
pub fn browser_show(state: State<'_, BrowserState>) -> Result<(), String> {
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    manager.show_active();
    Ok(())
}

#[tauri::command]
pub async fn browser_sync_url(
    state: State<'_, BrowserState>,
    tab_id: String,
) -> Result<Option<String>, String> {
    let webview = {
        let manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        manager.tab(&tab_id).and_then(|tab| tab.webview.clone())
    };
    let Some(webview) = webview else {
        return Ok(None);
    };
    let raw = eval_raw_async(&webview, "location.href", 4_000).await?;
    let url = serde_json::from_str::<String>(&raw).unwrap_or_default();
    if url.is_empty() {
        return Ok(None);
    }
    let changed = {
        let mut manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        match manager.tab_mut(&tab_id) {
            Some(tab) if tab.meta.url != url => {
                let document_changed = !same_document(&tab.meta.url, &url);
                tab.meta.url = url.clone();
                // location.href 是对当前页面的直接观测，可将待确认地址转正。
                tab.url_confirmed = true;
                if document_changed {
                    tab.record_history(&url);
                }
                tab.refresh_flags();
                manager.persist();
                manager.emit_state();
                true
            }
            Some(tab) => {
                // 地址一致：轮询确认当前 URL 可信（重定向终点的待确认状态转正）。
                if !tab.url_confirmed {
                    tab.url_confirmed = true;
                    manager.emit_state();
                }
                false
            }
            None => false,
        }
    };
    Ok(if changed { Some(url) } else { None })
}

#[tauri::command]
pub async fn browser_snapshot(
    state: State<'_, BrowserState>,
    tab_id: String,
) -> Result<BrowserSnapshot, String> {
    read_snapshot(&state, &tab_id).await
}

#[tauri::command]
pub fn browser_history(
    state: State<'_, BrowserState>,
    query: Option<String>,
    limit: Option<usize>,
) -> Result<Vec<HistoryEntry>, String> {
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    Ok(manager
        .store
        .history_matches(query.as_deref().unwrap_or(""), limit.unwrap_or(200)))
}

#[tauri::command]
pub fn browser_history_delete(state: State<'_, BrowserState>, id: String) -> Result<(), String> {
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    manager.store.history.retain(|entry| entry.id != id);
    manager.persist();
    Ok(())
}

#[tauri::command]
pub fn browser_history_clear(state: State<'_, BrowserState>) -> Result<(), String> {
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    manager.store.history.clear();
    manager.persist();
    Ok(())
}

#[tauri::command]
pub fn browser_bookmarks(state: State<'_, BrowserState>) -> Result<Vec<Bookmark>, String> {
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    Ok(manager.store.bookmarks.clone())
}

#[tauri::command]
pub fn browser_bookmark_add(
    state: State<'_, BrowserState>,
    url: String,
    title: Option<String>,
) -> Result<Bookmark, String> {
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    manager.policy().parse(&url)?;
    let title = title
        .filter(|value| !value.trim().is_empty())
        .unwrap_or_else(|| url.clone());
    let bookmark = manager.store.add_bookmark(&url, &title);
    manager.persist();
    Ok(bookmark)
}

#[tauri::command]
pub fn browser_bookmark_remove(state: State<'_, BrowserState>, id: String) -> Result<(), String> {
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    manager.store.remove_bookmark(&id);
    manager.persist();
    Ok(())
}

#[tauri::command]
pub fn browser_downloads(state: State<'_, BrowserState>) -> Result<Vec<DownloadRecord>, String> {
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let mut records = manager.store.downloads.clone();
    // 原生下载没有进度回调；读取时按文件大小补上实时进度。
    for record in records
        .iter_mut()
        .filter(|item| is_active_download(&item.status))
    {
        if let Ok(metadata) = std::fs::metadata(&record.file_path) {
            record.received_bytes = metadata.len();
        }
    }
    Ok(records)
}

#[tauri::command]
pub fn browser_download_cancel(state: State<'_, BrowserState>, id: String) -> Result<(), String> {
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    if let Some(record) = manager
        .store
        .downloads
        .iter_mut()
        .find(|item| item.id == id)
    {
        if is_active_download(&record.status) {
            // 原生下载没有中止句柄：只登记「取消请求」，等 WebView 真正结束后
            // 再落为 cancelled，不在此刻伪造取消成功。
            record.status = "cancelRequested".to_string();
            record.updated_at = now_ms();
        }
    }
    manager.persist();
    manager.emit_downloads();
    Ok(())
}

fn patch_download(
    manager: &Arc<Mutex<BrowserManager>>,
    id: &str,
    patch: impl FnOnce(&mut DownloadRecord),
) {
    if let Ok(mut guard) = manager.lock() {
        if let Some(record) = guard.store.downloads.iter_mut().find(|item| item.id == id) {
            patch(record);
            record.updated_at = now_ms();
        }
        guard.emit_downloads();
    }
}

fn download_cancelled(manager: &Arc<Mutex<BrowserManager>>, id: &str) -> bool {
    manager
        .lock()
        .ok()
        .and_then(|guard| {
            guard
                .store
                .downloads
                .iter()
                .find(|item| item.id == id)
                .map(|record| record.status == "cancelRequested")
        })
        .unwrap_or(false)
}

async fn stream_download(
    url: &str,
    path: &str,
    manager: &Arc<Mutex<BrowserManager>>,
    id: &str,
    egress_port: Option<u16>,
) -> Result<(), String> {
    // BW-08：managed 下载绑定到受控出口代理，复用同一 IP 校验与连接绑定；
    // 代理不可用时回退到系统默认（顶层导航仍受 BW-02 保护）。
    let mut builder = reqwest::Client::builder()
        .timeout(Duration::from_secs(600))
        .redirect(reqwest::redirect::Policy::limited(8))
        .user_agent("Pegasus");
    if let Some(port) = egress_port {
        if let Ok(proxy) = reqwest::Proxy::all(format!("http://127.0.0.1:{port}")) {
            builder = builder.proxy(proxy);
        }
    }
    let client = builder.build().map_err(|error| error.to_string())?;
    let mut response = client
        .get(url)
        .send()
        .await
        .map_err(|error| format!("下载请求失败：{error}"))?;
    if !response.status().is_success() {
        return Err(format!("下载失败：HTTP {}", response.status()));
    }
    let total = response.content_length();
    // 先写临时文件，完成后再原子替换，避免半截文件被当成完整下载。
    let part = format!("{path}.part");
    let mut file = std::fs::File::create(&part).map_err(|error| error.to_string())?;
    patch_download(manager, id, |record| {
        record.status = "downloading".to_string();
        record.total_bytes = total;
    });
    let mut received = 0u64;
    let mut last_emit = now_ms();
    while let Some(chunk) = response
        .chunk()
        .await
        .map_err(|error| format!("下载中断：{error}"))?
    {
        if download_cancelled(manager, id) {
            drop(file);
            let _ = std::fs::remove_file(&part);
            patch_download(manager, id, |record| {
                record.status = "cancelled".to_string();
                record.received_bytes = received;
            });
            return Ok(());
        }
        if let Err(error) = file.write_all(&chunk) {
            drop(file);
            let _ = std::fs::remove_file(&part);
            return Err(format!("写入下载文件失败：{error}"));
        }
        received += chunk.len() as u64;
        if now_ms() - last_emit >= 300 {
            patch_download(manager, id, |record| {
                record.received_bytes = received;
                record.total_bytes = total;
            });
            last_emit = now_ms();
        }
    }
    file.flush().map_err(|error| error.to_string())?;
    drop(file);
    if download_cancelled(manager, id) {
        let _ = std::fs::remove_file(&part);
        patch_download(manager, id, |record| {
            record.status = "cancelled".to_string();
            record.received_bytes = received;
        });
        return Ok(());
    }
    // 占位文件是空文件；先移除再 rename，兼容 Windows 不允许覆盖已存在目标的语义。
    let _ = std::fs::remove_file(path);
    std::fs::rename(&part, path).map_err(|error| {
        let _ = std::fs::remove_file(&part);
        format!("无法完成下载文件：{error}")
    })?;
    patch_download(manager, id, |record| {
        record.status = "completed".to_string();
        record.received_bytes = received;
        record.total_bytes = total.or(Some(received));
    });
    Ok(())
}

/// 重新下载失败或已取消的记录。原生 WebView 没有「重试」接口，这里由应用
/// 自己流式拉取，顺带补上原生下载无法提供的进度。
#[tauri::command]
pub async fn browser_download_retry(
    state: State<'_, BrowserState>,
    id: String,
) -> Result<DownloadRecord, String> {
    let (url, dir) = {
        let manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        let record = manager
            .store
            .downloads
            .iter()
            .find(|item| item.id == id)
            .ok_or_else(|| "下载记录不存在".to_string())?;
        (record.url.clone(), manager.downloads_dir.clone())
    };
    let parsed: Url = {
        let manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        manager.policy().parse(&url)?
    };
    let path =
        reserve_download_path(&dir, &parsed).ok_or_else(|| "无法在下载目录创建文件".to_string())?;
    let file_name = path
        .file_name()
        .map(|name| name.to_string_lossy().to_string())
        .unwrap_or_else(|| "download".to_string());
    let now = now_ms();
    let record = DownloadRecord {
        id: new_id("d"),
        url: url.clone(),
        file_name,
        file_path: path.to_string_lossy().to_string(),
        total_bytes: None,
        received_bytes: 0,
        status: "starting".to_string(),
        mode: "managed".to_string(),
        created_at: now,
        updated_at: now,
    };
    {
        let mut manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        manager.store.upsert_download(record.clone());
        manager.persist();
        manager.emit_downloads();
    }
    let manager = state.manager.clone();
    let task_record = record.clone();
    let egress_port = state
        .manager
        .lock()
        .ok()
        .and_then(|guard| guard.egress.as_ref().map(|proxy| proxy.port));
    tauri::async_runtime::spawn(async move {
        let result = stream_download(
            &task_record.url,
            &task_record.file_path,
            &manager,
            &task_record.id,
            egress_port,
        )
        .await;
        if let Err(error) = result {
            eprintln!("下载重试失败: {error}");
            patch_download(&manager, &task_record.id, |item| {
                item.status = "failed".to_string();
            });
            let _ = std::fs::remove_file(&task_record.file_path);
            let _ = std::fs::remove_file(format!("{}.part", task_record.file_path));
        }
    });
    Ok(record)
}

#[tauri::command]
pub fn browser_settings(state: State<'_, BrowserState>) -> Result<BrowserSettings, String> {
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    Ok(manager.settings())
}

#[tauri::command]
pub fn browser_settings_save(
    state: State<'_, BrowserState>,
    settings: BrowserSettings,
) -> Result<BrowserSettings, String> {
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    manager.set_settings(settings);
    Ok(manager.settings())
}

#[tauri::command]
pub fn browser_audit(
    state: State<'_, BrowserState>,
    limit: Option<usize>,
) -> Result<Vec<AuditEntry>, String> {
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let mut entries = manager.store.audit.clone();
    entries.reverse();
    entries.truncate(limit.unwrap_or(100));
    Ok(entries)
}

#[tauri::command]
pub fn browser_approval_grant(
    state: State<'_, BrowserState>,
    tab_id: String,
    snapshot_id: String,
    ref_id: String,
    kind: String,
    value: Option<String>,
) -> Result<ApprovalToken, String> {
    let mut manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let navigation_id = manager
        .snapshots
        .get(&snapshot_id)
        .filter(|snapshot| snapshot.tab_id == tab_id)
        .map(|snapshot| snapshot.navigation_id.clone())
        .ok_or_else(|| "快照不存在或不属于该标签页".to_string())?;
    let hash = actions::hash_action(
        &kind,
        &tab_id,
        &navigation_id,
        &snapshot_id,
        &ref_id,
        value.as_deref().unwrap_or(""),
    );
    Ok(manager
        .approvals
        .grant(&hash, &tab_id, &snapshot_id, 120_000))
}

#[tauri::command]
pub fn browser_devtools(state: State<'_, BrowserState>, tab_id: String) -> Result<(), String> {
    #[cfg(debug_assertions)]
    {
        let manager = state
            .manager
            .lock()
            .map_err(|_| "浏览器状态不可用".to_string())?;
        let webview = manager
            .tab(&tab_id)
            .and_then(|tab| tab.webview.clone())
            .ok_or_else(|| "该标签页还没有加载网页".to_string())?;
        webview.open_devtools();
        Ok(())
    }
    #[cfg(not(debug_assertions))]
    {
        let _ = (state, tab_id);
        Err("开发者工具仅在调试构建中可用".to_string())
    }
}

#[tauri::command]
pub async fn browser_check(url: String) -> Result<(), String> {
    let parsed: tauri::Url = url.parse().map_err(|_| "无效的网址".to_string())?;
    if !matches!(parsed.scheme(), "http" | "https") {
        return Err("仅支持 http/https 地址".to_string());
    }
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(6))
        .user_agent("Pegasus")
        .build()
        .map_err(|error| error.to_string())?;
    client
        .get(parsed)
        .header(reqwest::header::RANGE, "bytes=0-0")
        .send()
        .await
        .map(|_| ())
        .map_err(|error| {
            if error.is_timeout() {
                "连接超时，请检查地址或网络".to_string()
            } else if error.is_connect() {
                "无法连接该地址，请确认域名和端口正确、服务已启动".to_string()
            } else {
                format!("无法访问该地址：{error}")
            }
        })
}

/* ---------------- Agent 工具入口 ---------------- */

fn required_string<'a>(arguments: &'a Value, keys: &[&str]) -> Result<&'a str, String> {
    for key in keys {
        if let Some(value) = arguments.get(*key).and_then(Value::as_str) {
            let value = value.trim();
            if !value.is_empty() {
                return Ok(value);
            }
        }
    }
    Err(format!("缺少 {}", keys.first().copied().unwrap_or("参数")))
}

fn optional_string<'a>(arguments: &'a Value, keys: &[&str]) -> Option<&'a str> {
    keys.iter()
        .find_map(|key| arguments.get(*key).and_then(Value::as_str))
        .map(str::trim)
        .filter(|value| !value.is_empty())
}

fn agent_tab_id(state: &BrowserState, arguments: &Value) -> Result<Option<String>, String> {
    if let Some(tab_id) = optional_string(arguments, &["tab_id", "tabId"]) {
        return Ok(Some(tab_id.to_string()));
    }
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    Ok(manager.active_tab_id())
}

fn run_on_main<T: Send + 'static>(
    app: &AppHandle,
    work: impl FnOnce() -> T + Send + 'static,
) -> Result<T, String> {
    let (sender, receiver) = std::sync::mpsc::channel();
    app.run_on_main_thread(move || {
        let _ = sender.send(work());
    })
    .map_err(|error| error.to_string())?;
    receiver
        .recv_timeout(Duration::from_secs(15))
        .map_err(|_| "等待主线程超时".to_string())
}

fn main_window(app: &AppHandle) -> Result<Window, String> {
    app.get_window("main")
        .ok_or_else(|| "主窗口不存在".to_string())
}

pub(crate) fn ensure_agent_tab(
    app: &AppHandle,
    state: &BrowserState,
    url: Option<&str>,
) -> Result<BrowserTab, String> {
    if let Some(tab_id) = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?
        .active_tab_id()
    {
        return tab_meta(state, &tab_id);
    }
    let state = state.clone();
    let app_for_main = app.clone();
    let url = url.map(str::to_string);
    run_on_main(app, move || {
        let window = main_window(&app_for_main)?;
        create_tab_inner(&window, &state, url, CREATE_BOUNDS, false, Actor::Agent)
    })?
}

pub(crate) fn agent_navigate(
    app: &AppHandle,
    state: &BrowserState,
    tab_id: &str,
    url: &str,
) -> Result<BrowserTab, String> {
    let state = state.clone();
    let app_for_main = app.clone();
    let tab_id = tab_id.to_string();
    let url = url.to_string();
    run_on_main(app, move || {
        let window = main_window(&app_for_main)?;
        navigate_inner(&window, &state, &tab_id, &url, Actor::Agent)
    })?
}

/// Agent 导航前的完整校验：协议/凭据/字面 IP + DNS 解析结果。
///
/// 同步的 `on_navigation` 回调只能做字面目标检查；域名可能解析到 127.0.0.1
/// 或云元数据地址，因此 Agent 导航必须在执行前额外做一次 DNS 校验。
async fn validate_agent_navigation(raw: &str, blocked_hosts: &[String]) -> Result<Url, String> {
    let policy = UrlPolicy::agent(blocked_hosts);
    let url = policy.parse(raw)?;
    let host = url
        .host_str()
        .ok_or_else(|| "地址缺少有效域名".to_string())?
        .to_string();
    if super::url_policy::ip_of_host(&host).is_some() {
        // 字面 IP 已在 policy.check 中校验。
        return Ok(url);
    }
    let port = url.port_or_known_default().unwrap_or(443);
    let lookup = host.clone();
    let addresses = tokio::task::spawn_blocking(move || {
        (lookup.as_str(), port)
            .to_socket_addrs()
            .map(|iter| iter.map(|addr| addr.ip()).collect::<Vec<_>>())
    })
    .await
    .map_err(|_| "DNS 解析任务失败".to_string())?
    .map_err(|error| format!("无法解析目标域名：{error}"))?;
    if addresses.is_empty() {
        return Err(format!("目标域名没有可用地址：{host}"));
    }
    for address in addresses {
        if is_forbidden_ip(address) {
            return Err(format!("Agent 不能访问私有或本地地址：{address}"));
        }
    }
    Ok(url)
}

/// 用户导航前的解析校验：与 `validate_agent_navigation` 同构，但按用户策略与
/// 「允许浏览本地/内网」开关判定。BW-11 实测证明 macOS 上本地网络流量不经过
/// 出口代理，因此这一层是顶层导航唯一的执行点。
///
/// 仍然存在的窗口：这里解析一次，WebView 建连时会再解析一次（DNS rebinding）。
/// 关闭该窗口需要代理覆盖本地网络目标或 OS 级网络控制，见 egress 文档第 7 节。
async fn validate_user_navigation(
    raw: &str,
    blocked_hosts: &[String],
    allow_local: bool,
) -> Result<Url, String> {
    let policy = UrlPolicy::new(blocked_hosts).with_local(allow_local);
    let url = policy.parse(raw)?;
    let host = url
        .host_str()
        .ok_or_else(|| "地址缺少有效域名".to_string())?
        .to_string();
    if super::url_policy::ip_of_host(&host).is_some() {
        // 字面 IP 已在 policy.check 中校验。
        return Ok(url);
    }
    let port = url.port_or_known_default().unwrap_or(443);
    let lookup = host.clone();
    let addresses = tokio::task::spawn_blocking(move || {
        (lookup.as_str(), port)
            .to_socket_addrs()
            .map(|iter| iter.map(|addr| addr.ip()).collect::<Vec<_>>())
    })
    .await
    .map_err(|_| "DNS 解析任务失败".to_string())?
    .map_err(|error| format!("无法解析目标域名：{error}"))?;
    if addresses.is_empty() {
        return Err(format!("目标域名没有可用地址：{host}"));
    }
    for address in addresses {
        if !super::egress::ip_allowed(address, allow_local) {
            return Err(format!("出口策略禁止连接目标地址：{address}"));
        }
    }
    Ok(url)
}

/// Agent 侧浏览器工具。网页没有 Tauri IPC 权限，Agent 也不能提交任意 JavaScript。
pub async fn execute_agent_tool(
    app: AppHandle,
    tool: &str,
    arguments: Value,
) -> Result<Value, String> {
    let state = app
        .try_state::<BrowserState>()
        .map(|value| value.inner().clone())
        .ok_or_else(|| "浏览器子系统尚未初始化".to_string())?;
    if !state
        .manager
        .lock()
        .map(|manager| manager.settings().agent_enabled)
        .unwrap_or(false)
    {
        return Err("Agent 浏览器访问已在设置中关闭".to_string());
    }

    match tool {
        "browser_navigate" => {
            let raw = required_string(&arguments, &["url"])?;
            let blocked_hosts = state
                .manager
                .lock()
                .map(|manager| manager.store.settings.blocked_hosts.clone())
                .unwrap_or_default();
            let url = validate_agent_navigation(raw, &blocked_hosts).await?;
            let url = url.as_str().to_string();
            // BRT-02：页面动作统一经 Provider 契约执行；策略校验保留在本层。
            let provider = TauriWebViewProvider::new(app.clone(), state.clone());
            let tab_id = match agent_tab_id(&state, &arguments)? {
                Some(tab_id) => tab_id,
                None => provider
                    .create_session(SessionSpec {
                        actor: Actor::Agent,
                        initial_url: Some(url.clone()),
                        persistent_profile: false,
                    })
                    .await
                    .map_err(|error| error.message)?,
            };
            let result = provider
                .navigate(&tab_id, &url)
                .await
                .map_err(|error| error.message)?;
            Ok(json!({
                "status": "navigated",
                "tabId": result.tab_id,
                "url": result.final_url,
            }))
        }
        "browser_read_page" => {
            let provider = TauriWebViewProvider::new(app.clone(), state.clone());
            let tab_id = match agent_tab_id(&state, &arguments)? {
                Some(tab_id) => tab_id,
                None => provider
                    .create_session(SessionSpec {
                        actor: Actor::Agent,
                        initial_url: None,
                        persistent_profile: false,
                    })
                    .await
                    .map_err(|error| error.message)?,
            };
            let snapshot = provider
                .snapshot(&tab_id)
                .await
                .map_err(|error| error.message)?;
            Ok(serde_json::to_value(snapshot).map_err(|error| error.to_string())?)
        }
        "browser_click" => {
            let tab_id = agent_tab_id(&state, &arguments)?
                .ok_or_else(|| "请先在桌面端打开浏览器标签页".to_string())?;
            let snapshot_id = required_string(&arguments, &["snapshot_id", "snapshotId"])?;
            let ref_id = required_string(&arguments, &["ref", "ref_id", "refId"])?;
            let approval = optional_string(&arguments, &["approval_id", "approvalId"]);
            let provider = TauriWebViewProvider::new(app.clone(), state.clone());
            let result = provider
                .execute(
                    &tab_id,
                    PageAction {
                        kind: ActionKind::Click,
                        target: Some(ElementRef {
                            ref_id: ref_id.to_string(),
                            snapshot_id: snapshot_id.to_string(),
                            generation: None,
                        }),
                        url: None,
                        value: None,
                        approval_id: approval.map(str::to_string),
                    },
                )
                .await
                .map_err(|error| error.message)?;
            Ok(result)
        }
        "browser_fill" => {
            let tab_id = agent_tab_id(&state, &arguments)?
                .ok_or_else(|| "请先在桌面端打开浏览器标签页".to_string())?;
            let snapshot_id = required_string(&arguments, &["snapshot_id", "snapshotId"])?;
            let ref_id = required_string(&arguments, &["ref", "ref_id", "refId"])?;
            let text = required_string(&arguments, &["text", "value"])?;
            if text.len() > 4_000 {
                return Err("填写内容超过 4000 字节".to_string());
            }
            let approval = optional_string(&arguments, &["approval_id", "approvalId"]);
            let provider = TauriWebViewProvider::new(app.clone(), state.clone());
            let result = provider
                .execute(
                    &tab_id,
                    PageAction {
                        kind: ActionKind::Fill,
                        target: Some(ElementRef {
                            ref_id: ref_id.to_string(),
                            snapshot_id: snapshot_id.to_string(),
                            generation: None,
                        }),
                        url: None,
                        value: Some(text.to_string()),
                        approval_id: approval.map(str::to_string),
                    },
                )
                .await
                .map_err(|error| error.message)?;
            Ok(result)
        }
        "browser_task_create" => {
            let value = super::task_tools::create(&state, &arguments)?;
            Ok(value)
        }
        "browser_task_get" => Ok(super::task_tools::get(&state, &arguments)?),
        "browser_task_list" => Ok(super::task_tools::list(&state, &arguments)?),
        "browser_task_pause" => Ok(super::task_tools::pause(&state, &arguments)?),
        "browser_task_resume" => Ok(super::task_tools::resume(&state, &arguments)?),
        "browser_task_cancel" => Ok(super::task_tools::cancel(&state, &arguments)?),
        "browser_task_approve" => Ok(super::task_tools::approve(&state, &arguments)?),
        "browser_task_get_result" => {
            Ok(super::task_tools::wait_for_result(&state, &arguments).await?)
        }
        // BW-09-02：网关推送权威预算用量 / 读取权威快照。
        "browser_task_budget_sync" => Ok(super::task_tools::budget_sync(&state, &arguments)?),
        "browser_task_budget_snapshot" => {
            Ok(super::task_tools::budget_snapshot(&state, &arguments)?)
        }
        _ => Err(format!("不支持的浏览器工具：{tool}")),
    }
}

/// BRT-04：任务级后端派发入口。`chrome_devtools` 任务的页面动作走
/// ChromeDevToolsProvider；URL 策略、DNS 预检与错误语义与 WKWebView
/// 路径共用同一编排（安全不变量不因后端而变）。任务控制类工具
/// （browser_task_*）与后端无关，始终走默认入口。
pub async fn execute_agent_tool_with_provider(
    app: AppHandle,
    tool: &str,
    arguments: Value,
    provider: &str,
) -> Result<Value, String> {
    if provider != super::task_tools::CHROME_PROVIDER {
        return execute_agent_tool(app, tool, arguments).await;
    }
    let state = app
        .try_state::<BrowserState>()
        .map(|value| value.inner().clone())
        .ok_or_else(|| "浏览器子系统尚未初始化".to_string())?;
    if !state
        .manager
        .lock()
        .map(|manager| manager.settings().agent_enabled)
        .unwrap_or(false)
    {
        return Err("Agent 浏览器访问已在设置中关闭".to_string());
    }

    match tool {
        "browser_navigate" => {
            let raw = required_string(&arguments, &["url"])?;
            let blocked_hosts = state
                .manager
                .lock()
                .map(|manager| manager.store.settings.blocked_hosts.clone())
                .unwrap_or_default();
            // 与 WKWebView 路径同一套 Agent 严格策略 + DNS 预检。
            let url = validate_agent_navigation(raw, &blocked_hosts)
                .await?
                .as_str()
                .to_string();
            let chrome = super::provider_chrome::ChromeDevToolsProvider::connect(state.clone())
                .await
                .map_err(|error| error.message)?;
            let session_id = match optional_string(&arguments, &["tab_id", "tabId"]) {
                Some(session_id) => {
                    chrome
                        .navigate(session_id, &url)
                        .await
                        .map_err(|error| error.message)?;
                    session_id.to_string()
                }
                None => chrome
                    .create_session(SessionSpec {
                        actor: Actor::Agent,
                        initial_url: Some(url.clone()),
                        persistent_profile: false,
                    })
                    .await
                    .map_err(|error| error.message)?,
            };
            Ok(json!({ "status": "navigated", "tabId": session_id, "url": url }))
        }
        "browser_read_page" => {
            let chrome = super::provider_chrome::ChromeDevToolsProvider::connect(state.clone())
                .await
                .map_err(|error| error.message)?;
            let session_id = match optional_string(&arguments, &["tab_id", "tabId"]) {
                Some(session_id) => session_id.to_string(),
                None => chrome
                    .create_session(SessionSpec {
                        actor: Actor::Agent,
                        initial_url: None,
                        persistent_profile: false,
                    })
                    .await
                    .map_err(|error| error.message)?,
            };
            let snapshot = chrome
                .snapshot(&session_id)
                .await
                .map_err(|error| error.message)?;
            serde_json::to_value(snapshot).map_err(|error| error.to_string())
        }
        "browser_click" | "browser_fill" => {
            let session_id = optional_string(&arguments, &["tab_id", "tabId"])
                .ok_or_else(|| "Chrome 任务缺少会话（请先 navigate）".to_string())?;
            let snapshot_id = required_string(&arguments, &["snapshot_id", "snapshotId"])?;
            let ref_id = required_string(&arguments, &["ref", "ref_id", "refId"])?;
            let approval = optional_string(&arguments, &["approval_id", "approvalId"]);
            let text = if tool == "browser_fill" {
                let value = required_string(&arguments, &["text", "value"])?;
                if value.len() > 4_000 {
                    return Err("填写内容超过 4000 字节".to_string());
                }
                Some(value.to_string())
            } else {
                None
            };
            let chrome = super::provider_chrome::ChromeDevToolsProvider::connect(state.clone())
                .await
                .map_err(|error| error.message)?;
            chrome
                .execute(
                    session_id,
                    PageAction {
                        kind: if tool == "browser_fill" {
                            ActionKind::Fill
                        } else {
                            ActionKind::Click
                        },
                        target: Some(ElementRef {
                            ref_id: ref_id.to_string(),
                            snapshot_id: snapshot_id.to_string(),
                            generation: None,
                        }),
                        url: None,
                        value: text,
                        approval_id: approval.map(str::to_string),
                    },
                )
                .await
                .map_err(|error| error.message)
        }
        _ => execute_agent_tool(app, tool, arguments).await,
    }
}

/* ---------------- 任务工作台命令（BW-07 UI 入口） ---------------- */
/// BRT-02：上报当前浏览器后端与能力矩阵，供 UI 展示与工具池过滤。
#[tauri::command]
pub fn browser_provider_info(
    app: AppHandle,
    state: State<'_, BrowserState>,
) -> Result<Value, String> {
    let provider = TauriWebViewProvider::new(app, state.inner().clone());
    Ok(json!({
        "kind": provider.kind(),
        "contractVersion": PROVIDER_CONTRACT_VERSION,
        "capabilities": provider.capabilities(),
    }))
}

#[tauri::command]
pub fn browser_tasks(
    state: State<'_, BrowserState>,
    status: Option<String>,
    limit: Option<u32>,
) -> Result<Value, String> {
    let arguments = json!({
        "status": status,
        "limit": limit.unwrap_or(20),
    });
    super::task_tools::list(&state, &arguments)
}

#[tauri::command]
pub fn browser_task_detail(
    state: State<'_, BrowserState>,
    task_id: String,
) -> Result<Value, String> {
    super::task_tools::get(&state, &json!({ "task_id": task_id }))
}

#[tauri::command]
pub fn browser_task_pause(
    state: State<'_, BrowserState>,
    task_id: String,
) -> Result<Value, String> {
    super::task_tools::pause(&state, &json!({ "task_id": task_id }))
}

#[tauri::command]
pub fn browser_task_resume(
    state: State<'_, BrowserState>,
    task_id: String,
    accept_uncertain: Option<bool>,
) -> Result<Value, String> {
    super::task_tools::resume(
        &state,
        &json!({ "task_id": task_id, "accept_uncertain": accept_uncertain.unwrap_or(false) }),
    )
}

#[tauri::command]
pub fn browser_task_cancel(
    state: State<'_, BrowserState>,
    task_id: String,
) -> Result<Value, String> {
    super::task_tools::cancel(&state, &json!({ "task_id": task_id }))
}

#[tauri::command]
pub fn browser_task_approve(
    state: State<'_, BrowserState>,
    task_id: String,
    decision: String,
) -> Result<Value, String> {
    super::task_tools::approve(&state, &json!({ "task_id": task_id, "decision": decision }))
}

/// BW-08：读取出口代理决策环形日志与代理端口（None 表示已降级为直连）。
#[tauri::command]
pub fn browser_egress_log(
    state: State<'_, BrowserState>,
    limit: Option<usize>,
) -> Result<Value, String> {
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let limit = limit.unwrap_or(100).clamp(1, super::egress::EGRESS_LOG_CAP);
    let mut entries = manager.egress_log.clone();
    entries.reverse();
    entries.truncate(limit);
    Ok(json!({ "port": manager.egress.as_ref().map(|proxy| proxy.port), "entries": entries }))
}

/// BW-09-02：读取任务预算权威快照（网关重连补推 / UI 校对用）。
#[tauri::command]
pub fn browser_task_budget_snapshot(
    state: State<'_, BrowserState>,
    task_id: String,
) -> Result<Value, String> {
    super::task_tools::budget_snapshot(&state, &json!({ "task_id": task_id }))
}

/// BW-09-03：导航事件完整性（归属结论 / 迟到丢弃统计 / 导航时间线）。
#[tauri::command]
pub fn browser_navigation_integrity(
    state: State<'_, BrowserState>,
    tab_id: Option<String>,
) -> Result<Value, String> {
    let manager = state
        .manager
        .lock()
        .map_err(|_| "浏览器状态不可用".to_string())?;
    let mut tabs: Vec<Value> = Vec::new();
    for tab in &manager.tabs {
        if tab_id
            .as_deref()
            .map(|want| want == tab.meta.id)
            .unwrap_or(true)
        {
            tabs.push(super::events::integrity(tab));
        }
    }
    Ok(json!({ "tabs": tabs }))
}

/// BW-09：GUI E2E 调试桥。三层硬保证：
/// 1. **仅调试构建存在**（`cfg!(debug_assertions)`）：Release 构建里实现被编译掉，
///    只剩一个直接拒绝的桩，`scripts/check-release-no-e2e.sh` 会校验这一点。
/// 2. **仅主窗口可调用**：调用方 webview 标签必须是 `main`（浏览器页面所在的
///    子 WebView 一律拒绝），叠加 Tauri 自带的「远程源禁止自定义命令」防护。
/// 3. **仅 IPX_E2E=1 时启用**：生产/测试环境不设该变量时直接拒绝。
#[tauri::command]
pub async fn browser_e2e_bridge(
    app: AppHandle,
    state: State<'_, BrowserState>,
    webview: tauri::Webview,
    action: String,
    payload: Value,
) -> Result<Value, String> {
    if webview.label() != "main" {
        return Err("E2E 调试桥只允许主窗口调用".to_string());
    }
    e2e_bridge_impl(app, state, action, payload).await
}

/// 调试桥是否可用：调试构建 + 显式环境变量。抽成函数便于单测。
/// 只在调试构建里存在：Release 侧没有任何调用点（调试桥实现被编译掉）。
#[cfg(debug_assertions)]
pub fn e2e_bridge_enabled() -> bool {
    cfg!(debug_assertions) && std::env::var("IPX_E2E").ok().as_deref() == Some("1")
}

#[cfg(debug_assertions)]
pub(super) async fn e2e_bridge_impl(
    app: AppHandle,
    state: State<'_, BrowserState>,
    action: String,
    payload: Value,
) -> Result<Value, String> {
    if !e2e_bridge_enabled() {
        return Err("E2E 调试桥未启用（需要调试构建 + IPX_E2E=1）".to_string());
    }
    match action.as_str() {
        // 验收专用：让真实的 Tauri 窗口连上设备网关，从而带上 browser_sender。
        // 生产 UI 走自己的设备配对页，不依赖这个调试入口。
        "runtime_start" => {
            let request: crate::StartRequest = serde_json::from_value(payload)
                .map_err(|error| format!("start_runtime 参数无效：{error}"))?;
            let runtime_state = app.state::<crate::RuntimeState>();
            let status = crate::start_runtime(app.clone(), runtime_state, request).await?;
            serde_json::to_value(status).map_err(|error| error.to_string())
        }
        "runtime_status" => {
            let status = crate::runtime_status(app.state::<crate::RuntimeState>()).await?;
            serde_json::to_value(status).map_err(|error| error.to_string())
        }
        "runtime_stop" => {
            crate::stop_runtime(app.state::<crate::RuntimeState>()).await?;
            Ok(json!({"stopped": true}))
        }
        // 状态快照：标签、活动标签、出口代理端口、任务列表。
        "state" => {
            let manager = state
                .manager
                .lock()
                .map_err(|_| "浏览器状态不可用".to_string())?;
            Ok(json!({
                "tabs": manager.tabs.iter().map(|tab| json!({
                    "id": tab.meta.id,
                    "url": tab.meta.url,
                    "title": tab.meta.title,
                    "loading": tab.meta.loading,
                    "crashed": tab.crashed,
                    "urlConfirmed": tab.url_confirmed,
                })).collect::<Vec<_>>(),
                "activeTabId": manager.active_tab_id(),
                "egressPort": manager.egress.as_ref().map(|proxy| proxy.port),
                "allowLocalEgress": manager.store.settings.allow_local_egress,
                "agentEnabled": manager.store.settings.agent_enabled,
                "tasks": manager.store.tasks.iter().map(|task| task.summary()).collect::<Vec<_>>(),
            }))
        }
        // Agent 严格策略导航（安全场景用：验证私有网段 / 元数据被拒绝）。
        "agent_navigate" => {
            let url = required_string(&payload, &["url"])?.to_string();
            let blocked = state
                .manager
                .lock()
                .map(|manager| manager.store.settings.blocked_hosts.clone())
                .unwrap_or_default();
            let parsed = validate_agent_navigation(&url, &blocked).await?;
            let url = parsed.as_str().to_string();
            let tab_id = match agent_tab_id(&state, &payload)? {
                Some(tab_id) => tab_id,
                None => ensure_agent_tab(&app, &state, Some(&url))?.id,
            };
            let tab = agent_navigate(&app, &state, &tab_id, &url)?;
            Ok(json!({ "tabId": tab.id, "url": tab.url }))
        }
        // 用户策略导航（验证 allow_local_egress 开关对用户浏览的影响）。
        "user_navigate" => {
            let url = required_string(&payload, &["url"])?.to_string();
            let (blocked, allow_local) = {
                let manager = state
                    .manager
                    .lock()
                    .map_err(|_| "浏览器状态不可用".to_string())?;
                (
                    manager.store.settings.blocked_hosts.clone(),
                    manager.store.settings.allow_local_egress,
                )
            };
            validate_user_navigation(&url, &blocked, allow_local).await?;
            let tab_id = match agent_tab_id(&state, &payload)? {
                Some(tab_id) => tab_id,
                None => ensure_agent_tab(&app, &state, None)?.id,
            };
            let state_inner = state.inner().clone();
            let tab = commands_user_navigate(&app, &state_inner, &tab_id, &url, allow_local)?;
            Ok(json!({ "tabId": tab.id, "url": tab.url }))
        }
        "read_page" => {
            let tab_id = match agent_tab_id(&state, &payload)? {
                Some(tab_id) => tab_id,
                None => ensure_agent_tab(&app, &state, None)?.id,
            };
            let snapshot = read_snapshot(&state, &tab_id).await?;
            serde_json::to_value(snapshot).map_err(|error| error.to_string())
        }
        "task_create" => super::task_tools::create(&state, &payload),
        "task_get" => super::task_tools::get(&state, &payload),
        "task_control" => {
            let verb = required_string(&payload, &["verb"])?.to_string();
            let mut arguments = payload.clone();
            if let Some(map) = arguments.as_object_mut() {
                map.remove("verb");
            }
            match verb.as_str() {
                "pause" => super::task_tools::pause(&state, &arguments),
                "resume" => super::task_tools::resume(&state, &arguments),
                "cancel" => super::task_tools::cancel(&state, &arguments),
                "approve" => super::task_tools::approve(&state, &arguments),
                other => Err(format!("不支持的任务控制动作：{other}")),
            }
        }
        // 模拟崩溃：把所有在途任务标记为待恢复，并启动恢复检查。
        "simulate_interrupt" => {
            let recovered = {
                let mut manager = state
                    .manager
                    .lock()
                    .map_err(|_| "浏览器状态不可用".to_string())?;
                let ids = super::task_repository::mark_interrupted_for_recovery(&mut manager.store);
                manager.persist();
                ids
            };
            for task_id in &recovered {
                super::executor::start(state.inner().clone(), task_id.clone());
            }
            Ok(json!({ "recovered": recovered }))
        }
        "budget_push" => {
            // 模拟网关推送（E2E 验证 sequence 去重与权威快照）。
            super::task_tools::budget_sync(&state, &payload)
        }
        // 出口代理审计日志：安全断言的唯一权威依据（代理侧真实决策）。
        "proxy_audit" => {
            let limit = payload
                .get("limit")
                .and_then(Value::as_u64)
                .map(|value| value as usize);
            browser_egress_log(state, limit)
        }
        // 导航事件完整性（BW-09-03 的真实 GUI 复核）。
        "nav_integrity" => {
            let tab_id = payload
                .get("tab_id")
                .or_else(|| payload.get("tabId"))
                .and_then(Value::as_str)
                .map(str::to_string);
            browser_navigation_integrity(state, tab_id)
        }
        // 清空标签，便于场景之间隔离（会真正销毁原生 WebView）。
        "reset_tabs" => {
            browser_close_all(state)?;
            Ok(json!({ "reset": true }))
        }
        // 把浏览器面板切到前台并给活动标签一个可见矩形：
        // 1×1 的隐藏视图会被系统当作遮挡而节流定时器，页面内的延迟探测会失真。
        "panel_show" => {
            let x = payload.get("x").and_then(Value::as_f64).unwrap_or(0.0);
            let y = payload.get("y").and_then(Value::as_f64).unwrap_or(80.0);
            let width = payload
                .get("width")
                .and_then(Value::as_f64)
                .unwrap_or(1200.0);
            let height = payload
                .get("height")
                .and_then(Value::as_f64)
                .unwrap_or(700.0);
            let mut manager = state
                .manager
                .lock()
                .map_err(|_| "浏览器状态不可用".to_string())?;
            manager.panel_visible = true;
            if let Some(tab_id) = manager.active.clone() {
                manager.set_bounds(&tab_id, x, y, width, height);
            }
            manager.ensure_active_visible();
            Ok(json!({
                "visible": manager.panel_visible,
                "activeTabId": manager.active_tab_id(),
            }))
        }
        // 合并设置（只允许 E2E 覆盖与安全相关的开关）。
        "set_settings" => {
            let mut manager = state
                .manager
                .lock()
                .map_err(|_| "浏览器状态不可用".to_string())?;
            let mut settings = manager.store.settings.clone();
            if let Some(value) = payload.get("allowLocalEgress").and_then(Value::as_bool) {
                settings.allow_local_egress = value;
            }
            if let Some(value) = payload.get("agentEnabled").and_then(Value::as_bool) {
                settings.agent_enabled = value;
            }
            if let Some(value) = payload.get("blockedHosts").and_then(Value::as_array) {
                settings.blocked_hosts = value
                    .iter()
                    .filter_map(|item| item.as_str().map(str::to_string))
                    .collect();
            }
            manager.set_settings(settings);
            Ok(json!({
                "allowLocalEgress": manager.store.settings.allow_local_egress,
                "agentEnabled": manager.store.settings.agent_enabled,
                "blockedHosts": manager.store.settings.blocked_hosts,
            }))
        }
        // ---- BRT-03：Chrome DevTools MCP Provider 验证入口（仅调试构建） ----
        "chrome_status" => Ok(json!({
            "version": super::provider_chrome::CHROME_DEVTOOLS_MCP_VERSION,
            "contractVersion": PROVIDER_CONTRACT_VERSION,
        })),
        "chrome_navigate" => {
            let url = required_string(&payload, &["url"])?.to_string();
            let provider =
                super::provider_chrome::ChromeDevToolsProvider::connect(state.inner().clone())
                    .await
                    .map_err(|error| error.message)?;
            let session_id = match optional_string(&payload, &["sessionId", "session_id"]) {
                Some(session_id) => {
                    let session_id = session_id.to_string();
                    provider
                        .navigate(&session_id, &url)
                        .await
                        .map_err(|error| error.message)?;
                    session_id
                }
                None => provider
                    .create_session(SessionSpec {
                        actor: Actor::Agent,
                        initial_url: Some(url),
                        persistent_profile: false,
                    })
                    .await
                    .map_err(|error| error.message)?,
            };
            let snapshot = provider
                .snapshot(&session_id)
                .await
                .map_err(|error| error.message)?;
            Ok(json!({ "sessionId": session_id, "url": snapshot.url }))
        }
        "chrome_snapshot" => {
            let session_id = required_string(&payload, &["sessionId", "session_id"])?;
            let provider =
                super::provider_chrome::ChromeDevToolsProvider::connect(state.inner().clone())
                    .await
                    .map_err(|error| error.message)?;
            let snapshot = provider
                .snapshot(session_id)
                .await
                .map_err(|error| error.message)?;
            serde_json::to_value(snapshot).map_err(|error| error.to_string())
        }
        "chrome_execute" => {
            let session_id = required_string(&payload, &["sessionId", "session_id"])?;
            let kind = required_string(&payload, &["kind"])?;
            let snapshot_id = required_string(&payload, &["snapshotId", "snapshot_id"])?;
            let ref_id = required_string(&payload, &["ref", "ref_id", "refId"])?;
            let value = optional_string(&payload, &["value", "text"]).map(str::to_string);
            let approval_id =
                optional_string(&payload, &["approvalId", "approval_id"]).map(str::to_string);
            let provider =
                super::provider_chrome::ChromeDevToolsProvider::connect(state.inner().clone())
                    .await
                    .map_err(|error| error.message)?;
            provider
                .execute(
                    session_id,
                    PageAction {
                        kind: if kind == "fill" {
                            ActionKind::Fill
                        } else {
                            ActionKind::Click
                        },
                        target: Some(ElementRef {
                            ref_id: ref_id.to_string(),
                            snapshot_id: snapshot_id.to_string(),
                            generation: None,
                        }),
                        url: None,
                        value,
                        approval_id,
                    },
                )
                .await
                .map_err(|error| error.message)
        }
        "chrome_console" => {
            let session_id = required_string(&payload, &["sessionId", "session_id"])?;
            let limit = payload.get("limit").and_then(Value::as_u64).unwrap_or(50) as u32;
            let provider =
                super::provider_chrome::ChromeDevToolsProvider::connect(state.inner().clone())
                    .await
                    .map_err(|error| error.message)?;
            let entries = provider
                .console_messages(session_id, limit)
                .await
                .map_err(|error| error.message)?;
            Ok(json!({ "entries": entries }))
        }
        "chrome_network" => {
            let session_id = required_string(&payload, &["sessionId", "session_id"])?;
            let limit = payload.get("limit").and_then(Value::as_u64).unwrap_or(50) as u32;
            let provider =
                super::provider_chrome::ChromeDevToolsProvider::connect(state.inner().clone())
                    .await
                    .map_err(|error| error.message)?;
            let entries = provider
                .network_entries(session_id, limit)
                .await
                .map_err(|error| error.message)?;
            Ok(json!({ "entries": entries }))
        }
        "chrome_screenshot" => {
            let session_id = required_string(&payload, &["sessionId", "session_id"])?;
            let provider =
                super::provider_chrome::ChromeDevToolsProvider::connect(state.inner().clone())
                    .await
                    .map_err(|error| error.message)?;
            let bytes = provider
                .screenshot(session_id)
                .await
                .map_err(|error| error.message)?;
            Ok(json!({ "bytes": bytes.len(), "png": bytes.starts_with(&[0x89, b'P', b'N', b'G']) }))
        }
        "chrome_close" => {
            let session_id = required_string(&payload, &["sessionId", "session_id"])?;
            let provider =
                super::provider_chrome::ChromeDevToolsProvider::connect(state.inner().clone())
                    .await
                    .map_err(|error| error.message)?;
            provider
                .close_session(session_id)
                .await
                .map_err(|error| error.message)?;
            Ok(json!({ "closed": session_id }))
        }
        "chrome_shutdown" => {
            Ok(json!({ "killed": super::provider_chrome::shutdown_chrome_server() }))
        }
        // BRT-08：证据采集验证（不发布——E2E 应用不配置网关）。
        "chrome_evidence" => {
            let session_id = required_string(&payload, &["sessionId", "session_id"])?;
            let bundle = super::evidence::collect_evidence(state.inner(), session_id, None)
                .await
                .map_err(|error| error)?;
            let report: Value =
                serde_json::from_slice(&bundle.report).map_err(|error| error.to_string())?;
            Ok(json!({
                "reportBytes": bundle.report.len(),
                "screenshotBytes": bundle.screenshot.as_ref().map(Vec::len),
                "network": report["network"],
                "console": report["console"],
                "page": report["page"],
            }))
        }
        other => Err(format!("不支持的 E2E 动作：{other}")),
    }
}

/// Release 构建的桩：调试桥实现被编译掉，任何调用都直接拒绝。
/// 这样 Release 二进制里不包含 E2E 动作字符串（见 scripts/check-release-no-e2e.sh）。
#[cfg(not(debug_assertions))]
pub(super) async fn e2e_bridge_impl(
    _app: AppHandle,
    _state: State<'_, BrowserState>,
    _action: String,
    _payload: Value,
) -> Result<Value, String> {
    Err("E2E 调试桥只存在于调试构建".to_string())
}

/// E2E 用的用户策略导航：走用户 URL 策略 + 受控出口代理，不走 Agent 严格策略。
#[cfg(debug_assertions)]
fn commands_user_navigate(
    app: &AppHandle,
    state: &BrowserState,
    tab_id: &str,
    url: &str,
    allow_local: bool,
) -> Result<BrowserTab, String> {
    let blocked = state
        .manager
        .lock()
        .map(|manager| manager.store.settings.blocked_hosts.clone())
        .unwrap_or_default();
    let parsed = UrlPolicy::new(&blocked)
        .with_local(allow_local)
        .parse(url)?;
    let state = state.clone();
    let app_for_main = app.clone();
    let tab_id = tab_id.to_string();
    let url = parsed.as_str().to_string();
    run_on_main(app, move || {
        let window = main_window(&app_for_main)?;
        navigate_inner(&window, &state, &tab_id, &url, Actor::User)
    })?
}

#[cfg(test)]
mod e2e_bridge_tests {
    use super::e2e_bridge_enabled;

    #[test]
    fn bridge_is_disabled_without_explicit_flag() {
        // 未显式设置 IPX_E2E 时必须关闭：生产与普通测试环境都不应启用。
        std::env::remove_var("IPX_E2E");
        assert!(!e2e_bridge_enabled());
    }

    #[test]
    fn release_builds_never_enable_the_bridge() {
        // cfg!(debug_assertions) 是必要条件：Release 构建即使设置环境变量也不启用。
        if !cfg!(debug_assertions) {
            std::env::set_var("IPX_E2E", "1");
            assert!(!e2e_bridge_enabled());
            std::env::remove_var("IPX_E2E");
        }
    }
}
