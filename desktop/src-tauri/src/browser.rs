//! 工作区内嵌浏览器：Tauri 原生子 WebView。
//!
//! iframe 会受 X-Frame-Options、CSP frame-ancestors 与第三方 Cookie/存储限制，
//! 大量站点无法预览。这里改为在窗口里创建原生子 WebView，前端只负责把宿主
//! 元素的位置和尺寸同步过来。子 WebView 与应用主 WebView 相互独立，也没有
//! 配置远程域 IPC 权限。

use std::time::Duration;

use tauri::{
    AppHandle, LogicalPosition, LogicalSize, Manager, Webview, WebviewBuilder, WebviewUrl, Window,
};

const LABEL: &str = "ws-browser";

fn existing(app: &AppHandle) -> Option<Webview> {
    app.get_webview(LABEL)
}

fn parse_url(url: &str) -> Result<tauri::Url, String> {
    let parsed: tauri::Url = url.parse().map_err(|_| "无效的网址".to_string())?;
    if parsed.scheme() != "http" && parsed.scheme() != "https" {
        return Err("仅支持 http/https 地址".to_string());
    }
    Ok(parsed)
}

fn place(webview: &Webview, x: f64, y: f64, width: f64, height: f64) -> Result<(), String> {
    webview
        .set_position(LogicalPosition::new(x, y))
        .map_err(|error| error.to_string())?;
    webview
        .set_size(LogicalSize::new(width.max(1.0), height.max(1.0)))
        .map_err(|error| error.to_string())
}

/// 导航前探测地址是否可达，避免子 WebView 只留下一片空白。
#[tauri::command]
pub async fn browser_check(url: String) -> Result<(), String> {
    let parsed = parse_url(&url)?;
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(6))
        .user_agent("IPX Desktop")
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

/// 打开或复用内嵌浏览器，并把它对齐到宿主元素。
#[tauri::command]
pub fn browser_open(
    app: AppHandle,
    window: Window,
    url: String,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
) -> Result<(), String> {
    let parsed = parse_url(&url)?;
    if let Some(webview) = existing(&app) {
        webview
            .navigate(parsed)
            .map_err(|error| error.to_string())?;
        place(&webview, x, y, width, height)?;
        webview.show().map_err(|error| error.to_string())?;
        return Ok(());
    }
    window
        .add_child(
            WebviewBuilder::new(LABEL, WebviewUrl::External(parsed)),
            LogicalPosition::new(x, y),
            LogicalSize::new(width.max(1.0), height.max(1.0)),
        )
        .map_err(|error| error.to_string())?;
    Ok(())
}

/// 跟随布局移动/缩放子 WebView。
#[tauri::command]
pub fn browser_bounds(
    app: AppHandle,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
) -> Result<(), String> {
    match existing(&app) {
        Some(webview) => place(&webview, x, y, width, height),
        None => Ok(()),
    }
}

#[tauri::command]
pub fn browser_show(app: AppHandle) -> Result<(), String> {
    match existing(&app) {
        Some(webview) => webview.show().map_err(|error| error.to_string()),
        None => Ok(()),
    }
}

#[tauri::command]
pub fn browser_hide(app: AppHandle) -> Result<(), String> {
    match existing(&app) {
        Some(webview) => webview.hide().map_err(|error| error.to_string()),
        None => Ok(()),
    }
}

#[tauri::command]
pub fn browser_reload(app: AppHandle) -> Result<(), String> {
    match existing(&app) {
        Some(webview) => webview.reload().map_err(|error| error.to_string()),
        None => Ok(()),
    }
}

#[tauri::command]
pub fn browser_close(app: AppHandle) -> Result<(), String> {
    match existing(&app) {
        Some(webview) => webview.close().map_err(|error| error.to_string()),
        None => Ok(()),
    }
}
