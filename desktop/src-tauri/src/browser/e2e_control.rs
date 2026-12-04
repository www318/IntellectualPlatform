//! BW-11：调试态回环控制通道（真实 macOS E2E 的执行通道）。
//!
//! ## 为什么需要它
//!
//! `tauri-driver` 官方只支持 Linux（WebKitGTK）与 Windows（WebView2），在 macOS 上
//! 直接退出（`tauri-driver is not supported on this platform`）；`safaridriver` 只能
//! 驱动 Safari.app，无法附加到 Tauri 内部的 WKWebView。因此 macOS 上的真实 GUI E2E
//! 不能走 WebDriver，改为由本模块提供一个只监听 127.0.0.1 的控制端点，让 Node
//! harness 驱动**真实应用 + 真实 WKWebView + 真实受控出口代理**，动作实现与
//! `browser_e2e_bridge` 命令完全共用（`e2e_bridge_impl`）。
//!
//! ## 安全边界（比调试桥命令更严格）
//!
//! 1. **仅调试构建编译**：`#[cfg(debug_assertions)]` 挂在模块上，Release 产物里
//!    不含本模块任何字符串（`scripts/check-release-no-e2e.sh` 校验）。
//! 2. **仅 `IPX_E2E=1` 时监听**：否则 `start` 直接返回，进程不打开任何端口。
//! 3. **仅绑定 127.0.0.1**，端口由内核分配（0）。
//! 4. **随机令牌**：每次启动生成 32 字节随机令牌，必须通过 `X-IPX-E2E-Token`
//!    头匹配（常量时间比较）；令牌只写入 `IPX_E2E_CONTROL_FILE`（0600）。
//! 5. **拒绝带 `Origin` 头的请求**：浏览器发起的跨域请求必然带 `Origin`（脚本
//!    无法伪造），因此普通网页无法借本通道驱动浏览器。
//! 6. **`Host` 必须是 `127.0.0.1:<端口>`**：防止「域名解析到回环」的绕过形态。
//!
//! 通道只调用调试桥已实现的动作，不新增任何业务能力；断言依据来自出口代理
//! 审计日志与夹具服务端的请求记录，而不是通道自述。

use std::sync::Arc;

use serde_json::{json, Value};
use tauri::{AppHandle, Manager};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};

use super::commands::e2e_bridge_impl;
use super::core::BrowserState;

/// 请求头上限，防止恶意客户端撑爆内存。
const MAX_HEADER_BYTES: usize = 16 * 1024;
/// 请求体上限；调试桥动作的参数都很小。
const MAX_BODY_BYTES: usize = 1024 * 1024;
/// 令牌头名称（必须小写比较）。
const TOKEN_HEADER: &str = "x-ipx-e2e-token";
/// 令牌文件路径环境变量。
const CONTROL_FILE_ENV: &str = "IPX_E2E_CONTROL_FILE";

struct Control {
    token: String,
}

/// 已解析的 HTTP 请求（只保留路由与鉴权需要的部分）。
struct Request {
    method: String,
    target: String,
    headers: Vec<(String, String)>,
    body: Vec<u8>,
}

impl Request {
    fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(key, _)| key == name)
            .map(|(_, value)| value.as_str())
    }
}

/// 启动控制通道。未启用调试桥时不监听任何端口。
pub fn start(app: AppHandle) {
    if !super::commands::e2e_bridge_enabled() {
        return;
    }
    tauri::async_runtime::spawn(async move {
        if let Err(error) = serve(app).await {
            eprintln!("E2E 控制通道启动失败：{error}");
        }
    });
}

async fn serve(app: AppHandle) -> Result<(), String> {
    let listener = TcpListener::bind(("127.0.0.1", 0))
        .await
        .map_err(|error| error.to_string())?;
    let port = listener
        .local_addr()
        .map_err(|error| error.to_string())?
        .port();
    let token = random_token();
    publish(port, &token)?;
    let control = Arc::new(Control { token });
    loop {
        let (stream, _) = listener.accept().await.map_err(|error| error.to_string())?;
        let app = app.clone();
        let control = Arc::clone(&control);
        tokio::spawn(async move {
            // 单个连接出错不影响通道：调试客户端会重试。
            let _ = handle(stream, app, control, port).await;
        });
    }
}

/// 把端口与令牌交给 harness：优先写文件（0600），否则打印一行到 stdout。
fn publish(port: u16, token: &str) -> Result<(), String> {
    let payload = json!({ "port": port, "token": token }).to_string();
    if let Ok(path) = std::env::var(CONTROL_FILE_ENV) {
        let path = path.trim();
        if !path.is_empty() {
            std::fs::write(path, &payload).map_err(|error| format!("写入 {path} 失败：{error}"))?;
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600))
                    .map_err(|error| format!("设置 {path} 权限失败：{error}"))?;
            }
            return Ok(());
        }
    }
    println!("IPX_E2E_CONTROL {payload}");
    Ok(())
}

fn random_token() -> String {
    use rand::RngCore;
    let mut bytes = [0u8; 32];
    rand::thread_rng().fill_bytes(&mut bytes);
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// 常量时间比较，避免令牌被逐字节试探。
fn token_matches(expected: &str, provided: &str) -> bool {
    let expected = expected.as_bytes();
    let provided = provided.as_bytes();
    if expected.len() != provided.len() {
        return false;
    }
    let mut diff = 0u8;
    for (left, right) in expected.iter().zip(provided) {
        diff |= left ^ right;
    }
    diff == 0
}

async fn handle(
    mut stream: TcpStream,
    app: AppHandle,
    control: Arc<Control>,
    port: u16,
) -> Result<(), String> {
    let request = read_request(&mut stream).await?;
    let (status, body) = route(&app, &control, port, &request).await;
    write_response(&mut stream, status, &body).await
}

/// 鉴权与路由。返回 (HTTP 状态码, JSON 响应体)。
async fn route(app: &AppHandle, control: &Control, port: u16, request: &Request) -> (u16, Value) {
    if let Err((status, reason)) = authorize(request, control, port) {
        return (status, json!({ "ok": false, "error": reason }));
    }
    let parsed: Value = match serde_json::from_slice(&request.body) {
        Ok(value) => value,
        Err(error) => {
            return (
                400,
                json!({ "ok": false, "error": format!("请求体不是合法 JSON：{error}") }),
            )
        }
    };
    let action = parsed
        .get("action")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    if action.is_empty() {
        return (400, json!({ "ok": false, "error": "缺少 action" }));
    }
    let payload = parsed.get("payload").cloned().unwrap_or_else(|| json!({}));
    let state = app.state::<BrowserState>();
    // 动作级错误用 200 + ok:false 返回，便于 harness 区分「通道故障」与「被测行为」。
    match e2e_bridge_impl(app.clone(), state, action, payload).await {
        Ok(result) => (200, json!({ "ok": true, "result": result })),
        Err(error) => (200, json!({ "ok": false, "error": error })),
    }
}

/// 纯鉴权：Origin / Host / 令牌 / 方法与路径。抽成纯函数便于单测。
fn authorize(request: &Request, control: &Control, port: u16) -> Result<(), (u16, String)> {
    // 浏览器发起的请求必然带 Origin（脚本无法伪造 forbidden header）。
    if request.header("origin").is_some() {
        return Err((
            403,
            "拒绝带 Origin 的请求：控制通道不接受浏览器来源".to_string(),
        ));
    }
    // 只接受指向回环的 Host，防止「域名解析到 127.0.0.1」的绕过形态。
    let expected_host = format!("127.0.0.1:{port}");
    match request.header("host") {
        Some(host) if host == expected_host => {}
        _ => {
            return Err((
                403,
                format!(
                    "Host 必须是 {expected_host}，收到 {:?}",
                    request.header("host")
                ),
            ))
        }
    }
    let provided = request.header(TOKEN_HEADER).unwrap_or_default();
    if !token_matches(&control.token, provided) {
        return Err((401, "控制通道令牌无效".to_string()));
    }
    if request.method != "POST" || request.target != "/bridge" {
        return Err((404, "只支持 POST /bridge".to_string()));
    }
    Ok(())
}

async fn read_request(stream: &mut TcpStream) -> Result<Request, String> {
    let mut buffer: Vec<u8> = Vec::new();
    let mut chunk = [0u8; 4096];
    let header_end = loop {
        if let Some(index) = find_subslice(&buffer, b"\r\n\r\n") {
            break index;
        }
        if buffer.len() > MAX_HEADER_BYTES {
            return Err("请求头过大".to_string());
        }
        let read = stream.read(&mut chunk).await.map_err(|e| e.to_string())?;
        if read == 0 {
            return Err("连接已关闭".to_string());
        }
        buffer.extend_from_slice(&chunk[..read]);
    };
    let head = String::from_utf8_lossy(&buffer[..header_end]).to_string();
    let mut lines = head.split("\r\n");
    let request_line = lines.next().ok_or("缺少请求行")?;
    let mut parts = request_line.split_whitespace();
    let method = parts.next().unwrap_or_default().to_ascii_uppercase();
    let target = parts.next().unwrap_or_default().to_string();
    let mut headers = Vec::new();
    for line in lines {
        if let Some((name, value)) = line.split_once(':') {
            headers.push((name.trim().to_ascii_lowercase(), value.trim().to_string()));
        }
    }
    let length = headers
        .iter()
        .find(|(name, _)| name == "content-length")
        .and_then(|(_, value)| value.parse::<usize>().ok())
        .unwrap_or(0);
    if length > MAX_BODY_BYTES {
        return Err("请求体过大".to_string());
    }
    let mut body = buffer[header_end + 4..].to_vec();
    while body.len() < length {
        let read = stream.read(&mut chunk).await.map_err(|e| e.to_string())?;
        if read == 0 {
            break;
        }
        body.extend_from_slice(&chunk[..read]);
    }
    body.truncate(length);
    Ok(Request {
        method,
        target,
        headers,
        body,
    })
}

async fn write_response(stream: &mut TcpStream, status: u16, body: &Value) -> Result<(), String> {
    let text = body.to_string();
    let reason = match status {
        200 => "OK",
        400 => "Bad Request",
        401 => "Unauthorized",
        403 => "Forbidden",
        404 => "Not Found",
        _ => "Internal Server Error",
    };
    let head = format!(
        "HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        text.len()
    );
    stream
        .write_all(head.as_bytes())
        .await
        .map_err(|error| error.to_string())?;
    stream
        .write_all(text.as_bytes())
        .await
        .map_err(|error| error.to_string())?;
    stream.flush().await.map_err(|error| error.to_string())?;
    let _ = stream.shutdown().await;
    Ok(())
}

fn find_subslice(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    haystack
        .windows(needle.len())
        .position(|window| window == needle)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request(method: &str, target: &str, headers: &[(&str, &str)]) -> Request {
        Request {
            method: method.to_ascii_uppercase(),
            target: target.to_string(),
            headers: headers
                .iter()
                .map(|(name, value)| (name.to_ascii_lowercase(), value.to_string()))
                .collect(),
            body: Vec::new(),
        }
    }

    fn control() -> Control {
        Control {
            token: "a".repeat(64),
        }
    }

    #[test]
    fn browser_originated_requests_are_rejected() {
        // 普通网页的跨域 POST 必然带 Origin，必须被拒绝。
        let req = request(
            "POST",
            "/bridge",
            &[
                ("Host", "127.0.0.1:51234"),
                ("Origin", "http://evil.example"),
                (TOKEN_HEADER, &"a".repeat(64)),
            ],
        );
        let (status, reason) = authorize(&req, &control(), 51234).unwrap_err();
        assert_eq!(status, 403);
        assert!(reason.contains("Origin"));
    }

    #[test]
    fn host_must_be_loopback_with_the_bound_port() {
        let req = request(
            "POST",
            "/bridge",
            &[
                ("Host", "evil.example:51234"),
                (TOKEN_HEADER, &"a".repeat(64)),
            ],
        );
        assert_eq!(authorize(&req, &control(), 51234).unwrap_err().0, 403);

        let req = request(
            "POST",
            "/bridge",
            &[("Host", "127.0.0.1:1"), (TOKEN_HEADER, &"a".repeat(64))],
        );
        assert_eq!(authorize(&req, &control(), 51234).unwrap_err().0, 403);
    }

    #[test]
    fn token_is_required_and_compared_in_full() {
        let req = request("POST", "/bridge", &[("Host", "127.0.0.1:51234")]);
        assert_eq!(authorize(&req, &control(), 51234).unwrap_err().0, 401);

        let req = request(
            "POST",
            "/bridge",
            &[("Host", "127.0.0.1:51234"), (TOKEN_HEADER, &"b".repeat(64))],
        );
        assert_eq!(authorize(&req, &control(), 51234).unwrap_err().0, 401);

        // 前缀相同但长度不同同样拒绝。
        let req = request(
            "POST",
            "/bridge",
            &[("Host", "127.0.0.1:51234"), (TOKEN_HEADER, &"a".repeat(63))],
        );
        assert_eq!(authorize(&req, &control(), 51234).unwrap_err().0, 401);
    }

    #[test]
    fn only_post_bridge_is_routed() {
        let req = request(
            "GET",
            "/bridge",
            &[("Host", "127.0.0.1:51234"), (TOKEN_HEADER, &"a".repeat(64))],
        );
        assert_eq!(authorize(&req, &control(), 51234).unwrap_err().0, 404);

        let req = request(
            "POST",
            "/state",
            &[("Host", "127.0.0.1:51234"), (TOKEN_HEADER, &"a".repeat(64))],
        );
        assert_eq!(authorize(&req, &control(), 51234).unwrap_err().0, 404);
    }

    #[test]
    fn authorized_request_passes() {
        let req = request(
            "POST",
            "/bridge",
            &[("Host", "127.0.0.1:51234"), (TOKEN_HEADER, &"a".repeat(64))],
        );
        assert!(authorize(&req, &control(), 51234).is_ok());
    }

    #[test]
    fn token_comparison_rejects_length_and_content_differences() {
        assert!(token_matches("abcdef", "abcdef"));
        assert!(!token_matches("abcdef", "abcde"));
        assert!(!token_matches("abcdef", "abcdeg"));
        assert!(!token_matches("", "a"));
    }

    #[test]
    fn header_terminator_is_located() {
        assert_eq!(
            find_subslice(b"GET / HTTP/1.1\r\n\r\n", b"\r\n\r\n"),
            Some(14)
        );
        assert_eq!(find_subslice(b"GET / HTTP/1.1\r\n", b"\r\n\r\n"), None);
    }
}
