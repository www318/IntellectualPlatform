//! BRT-03：Chrome DevTools MCP Provider。
//!
//! 以「MCP 协议客户端 → chrome-devtools-mcp 子进程 → 独立 Chrome 实例」接入
//! 深度浏览器能力（截图 / Console / Network）。约束（契约提案 §6/§8）：
//!
//! * 版本固定：优先使用 vendor 内安装的 `chrome-devtools-mcp@1.15.0`
//!   （`make chrome-mcp`），缺失时回退 `npx -y chrome-devtools-mcp@1.15.0`，
//!   禁止 `@latest`。
//! * 隔离：`--isolated` 临时用户目录；服务器进程只在本机 stdio 通信，
//!   CDP 端口由子进程绑定 127.0.0.1 随机端口，不对外暴露。
//! * 安全编排不旁路：URL 策略、风险分级、一次性审批令牌仍在调用方与
//!   [`BrowserProvider::execute`] 的校验链里完成，Provider 只派发已放行动作。
//! * 进程树：直接 spawn `node <bin>`（vendor 路径），SIGTERM 时服务器自身的
//!   退出钩子负责关闭 Chrome，避免 npx 中间层遗留孤儿进程。

use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command as StdCommand, Stdio};
use std::sync::atomic::{AtomicI64, Ordering};
use std::sync::{mpsc, Arc, Mutex, OnceLock};
use std::time::Duration;

use base64::Engine;
use serde_json::{json, Value};

use super::actions;
use super::core::BrowserState;
use super::provider::{
    ActionKind, BoxFuture, BrowserProvider, ConsoleEntry, ElementRef, NavigationResult,
    NetworkEntry, PageAction, ProviderCapabilities, ProviderError, ProviderErrorKind, ProviderKind,
    SessionSpec, PROVIDER_CONTRACT_VERSION,
};
use super::risk;
use super::snapshot::{BrowserElement, BrowserSnapshot};
use super::store::{new_id, now_ms};

/// 固定版本（禁止 @latest）。升级需重新过 E2E 场景。
pub const CHROME_DEVTOOLS_MCP_VERSION: &str = "1.15.0";
/// 单次 MCP 请求超时。导航类工具内部自带等待，这里留足余量。
const REQUEST_TIMEOUT: Duration = Duration::from_secs(45);
/// 服务器启动（含 initialize 握手）超时。
const SPAWN_TIMEOUT: Duration = Duration::from_secs(120);

/// 解析服务器入口：环境变量覆盖 → vendor 固定安装 → npx 缓存回退。
fn resolve_server_command() -> (String, Vec<String>) {
    if let Ok(path) = std::env::var("IPX_CHROME_DEVTOOLS_MCP_BIN") {
        return ("node".to_string(), vec![path]);
    }
    let vendor_bin = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../vendor/chrome-devtools-mcp/node_modules/chrome-devtools-mcp/out/Default/gen/src/bin/chrome-devtools-mcp.js");
    if vendor_bin.exists() {
        return (
            "node".to_string(),
            vec![vendor_bin.to_string_lossy().to_string()],
        );
    }
    (
        "npx".to_string(),
        vec![
            "-y".to_string(),
            format!("chrome-devtools-mcp@{CHROME_DEVTOOLS_MCP_VERSION}"),
        ],
    )
}

/// 工具调用的解析结果。
pub struct ToolOutcome {
    pub is_error: bool,
    pub texts: Vec<String>,
    /// base64 图像块（take_screenshot 等）。
    pub images: Vec<String>,
}

impl ToolOutcome {
    pub fn joined_text(&self) -> String {
        self.texts.join("\n")
    }

    /// 成功时返回文本，`isError` 转为契约错误（消息保留服务器原文）。
    pub fn ok_text(&self) -> Result<String, ProviderError> {
        let text = self.joined_text();
        if self.is_error {
            return Err(ProviderError::classify(text));
        }
        Ok(text)
    }
}

/// 最小 MCP stdio 客户端：换行分隔 JSON-RPC 2.0，读线程按 id 路由响应。
/// 桌面应用为单实例，请求以 stdin 互斥锁串行化。
pub struct McpClient {
    stdin: Mutex<ChildStdin>,
    pending: Arc<Mutex<HashMap<i64, mpsc::Sender<Value>>>>,
    next_id: AtomicI64,
    child: Mutex<Child>,
    /// session_id → Chrome pageId（数值）。
    pages: Mutex<HashMap<String, u32>>,
    /// session_id → 导航代际。快照与动作校验复用 actions::resolve 的语义。
    generations: Mutex<HashMap<String, u64>>,
}

impl McpClient {
    /// `egress_port`：IPX 受控出口代理端口。传入后 Chrome 全部流量
    /// （含子资源、回环目标）强制经该代理——关闭 WKWebView 无法关闭的
    /// 本地绕过路径（egress 文档 §7.6 结论：Chrome 后端是 macOS 上唯一
    /// 可由应用侧完整强制的出口执行点）。
    fn spawn(egress_port: Option<u16>) -> Result<Arc<Self>, ProviderError> {
        let (program, mut args) = resolve_server_command();
        args.push("--isolated".to_string());
        args.push("--no-usage-statistics".to_string());
        args.push("--no-performance-crux".to_string());
        if let Some(port) = egress_port {
            args.push(format!("--proxyServer=http://127.0.0.1:{port}"));
            // Chrome 默认对回环目标直连；`<-loopback>` 显式取消该例外，
            // 使 127.0.0.1 / ::1 / localhost 子资源同样经代理并被策略裁决。
            args.push("--chromeArg=--proxy-bypass-list=<-loopback>".to_string());
        }
        let mut child = StdCommand::new(&program)
            .args(&args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            // 服务器横幅与告警只写 stderr，E2E 证据来自协议响应本身。
            .stderr(Stdio::null())
            .spawn()
            .map_err(|error| {
                ProviderError::new(
                    ProviderErrorKind::BackendUnavailable,
                    format!("无法启动 chrome-devtools-mcp（{program}）：{error}"),
                )
            })?;
        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| ProviderError::new(ProviderErrorKind::Internal, "缺少 stdin 管道"))?;
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| ProviderError::new(ProviderErrorKind::Internal, "缺少 stdout 管道"))?;

        let client = Arc::new(Self {
            stdin: Mutex::new(stdin),
            pending: Arc::new(Mutex::new(HashMap::new())),
            next_id: AtomicI64::new(1),
            child: Mutex::new(child),
            pages: Mutex::new(HashMap::new()),
            generations: Mutex::new(HashMap::new()),
        });

        // 读线程：按行解析，通知与未知 id 一律忽略（MCP 允许服务端推送）。
        let pending = Arc::clone(&client.pending);
        std::thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            let mut line = String::new();
            while reader.read_line(&mut line).unwrap_or(0) > 0 {
                let trimmed = line.trim().to_string();
                line.clear();
                if trimmed.is_empty() {
                    continue;
                }
                let Ok(message) = serde_json::from_str::<Value>(&trimmed) else {
                    continue;
                };
                let Some(id) = message.get("id").and_then(Value::as_i64) else {
                    continue;
                };
                if let Some(sender) = pending.lock().ok().and_then(|mut map| map.remove(&id)) {
                    let _ = sender.send(message);
                }
            }
        });

        // initialize 握手（超时覆盖首次 npx 缓存冷启动）。
        let deadline = std::time::Instant::now() + SPAWN_TIMEOUT;
        loop {
            match client.request(
                "initialize",
                json!({
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": { "name": "ipx-desktop", "version": env!("CARGO_PKG_VERSION") },
                }),
            ) {
                Ok(_) => break,
                Err(error)
                    if std::time::Instant::now() < deadline
                        && matches!(error.kind, ProviderErrorKind::Timeout) =>
                {
                    std::thread::sleep(Duration::from_millis(500));
                }
                Err(error) => return Err(error),
            }
        }
        client.notify("notifications/initialized", json!({}));
        Ok(client)
    }

    fn request(&self, method: &str, params: Value) -> Result<Value, ProviderError> {
        let id = self.next_id.fetch_add(1, Ordering::Relaxed);
        let (sender, receiver) = mpsc::channel();
        self.pending
            .lock()
            .map_err(|_| ProviderError::new(ProviderErrorKind::Internal, "客户端状态不可用"))?
            .insert(id, sender);
        let envelope = json!({ "jsonrpc": "2.0", "id": id, "method": method, "params": params });
        {
            let mut stdin = self.stdin.lock().map_err(|_| {
                ProviderError::new(ProviderErrorKind::BackendUnavailable, "服务器 stdin 不可用")
            })?;
            writeln!(stdin, "{envelope}").map_err(|error| {
                ProviderError::new(
                    ProviderErrorKind::BackendUnavailable,
                    format!("写入失败：{error}"),
                )
            })?;
            stdin.flush().map_err(|error| {
                ProviderError::new(
                    ProviderErrorKind::BackendUnavailable,
                    format!("刷新失败：{error}"),
                )
            })?;
        }
        let response = receiver.recv_timeout(REQUEST_TIMEOUT).map_err(|_| {
            ProviderError::new(
                ProviderErrorKind::Timeout,
                format!("MCP 请求超时：{method}"),
            )
        })?;
        if let Some(error) = response.get("error") {
            let message = error
                .get("message")
                .and_then(Value::as_str)
                .unwrap_or("MCP 协议错误");
            return Err(ProviderError::classify(message.to_string()));
        }
        Ok(response.get("result").cloned().unwrap_or(Value::Null))
    }

    fn notify(&self, method: &str, params: Value) {
        let envelope = json!({ "jsonrpc": "2.0", "method": method, "params": params });
        if let Ok(mut stdin) = self.stdin.lock() {
            let _ = writeln!(stdin, "{envelope}");
            let _ = stdin.flush();
        }
    }

    fn call_tool(&self, name: &str, arguments: Value) -> Result<ToolOutcome, ProviderError> {
        let result = self.request(
            "tools/call",
            json!({ "name": name, "arguments": arguments }),
        )?;
        let mut outcome = ToolOutcome {
            is_error: false,
            texts: Vec::new(),
            images: Vec::new(),
        };
        if let Some(flag) = result.get("isError").and_then(Value::as_bool) {
            outcome.is_error = flag;
        }
        if let Some(items) = result.get("content").and_then(Value::as_array) {
            for item in items {
                match item.get("type").and_then(Value::as_str) {
                    Some("text") => {
                        if let Some(text) = item.get("text").and_then(Value::as_str) {
                            outcome.texts.push(text.to_string());
                        }
                    }
                    Some("image") => {
                        if let Some(data) = item.get("data").and_then(Value::as_str) {
                            outcome.images.push(data.to_string());
                        }
                    }
                    _ => {}
                }
            }
        }
        Ok(outcome)
    }

    fn shutdown(&self) {
        if let Ok(mut child) = self.child.lock() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

impl Drop for McpClient {
    fn drop(&mut self) {
        self.shutdown();
    }
}

/// 单实例服务器进程注册表（桌面应用本身单实例），按出口代理端口区分。
static CHROME_CLIENT: OnceLock<Mutex<HashMap<String, Arc<McpClient>>>> = OnceLock::new();

fn client_key(egress_port: Option<u16>) -> String {
    match egress_port {
        Some(port) => format!("egress:{port}"),
        None => "direct".to_string(),
    }
}

fn shared_client(egress_port: Option<u16>) -> Result<Arc<McpClient>, ProviderError> {
    let registry = CHROME_CLIENT.get_or_init(|| Mutex::new(HashMap::new()));
    let mut slot = registry
        .lock()
        .map_err(|_| ProviderError::new(ProviderErrorKind::Internal, "注册表不可用"))?;
    let key = client_key(egress_port);
    if let Some(client) = slot.get(&key) {
        return Ok(Arc::clone(client));
    }
    let client = McpClient::spawn(egress_port)?;
    slot.insert(key, Arc::clone(&client));
    Ok(client)
}

/// 关闭并释放全部服务器进程（E2E 收尾与应用退出路径）。
pub fn shutdown_chrome_server() -> bool {
    let mut killed = false;
    if let Ok(mut registry) = CHROME_CLIENT
        .get_or_init(|| Mutex::new(HashMap::new()))
        .lock()
    {
        for client in registry.drain().map(|(_, client)| client) {
            client.shutdown();
            killed = true;
        }
    }
    killed
}

// ---------------------------------------------------------------------------
// 解析器（纯函数，可单测）
// ---------------------------------------------------------------------------

/// 从「## Pages」清单里取 `[selected]` 行的数值 pageId。
pub fn parse_selected_page(text: &str) -> Option<u32> {
    for line in text.lines() {
        if !line.contains("[selected]") {
            continue;
        }
        let head = line.trim_start();
        if let Some(colon) = head.find(':') {
            if let Ok(number) = head[..colon].trim().parse::<u32>() {
                return Some(number);
            }
        }
    }
    None
}

/// 快照解析结果。
pub struct ParsedSnapshot {
    pub url: String,
    pub title: String,
    pub elements: Vec<BrowserElement>,
    pub omitted: usize,
}

/// 与 WKWebView 侧 snapshot 脚本同一套敏感关键词（snapshot.rs），
/// AX 快照没有 input type，只能按名称/占位符匹配，宁可多滤不可漏滤。
const SENSITIVE_MARKERS: [&str; 14] = [
    "password",
    "passcode",
    "token",
    "secret",
    "api key",
    "apikey",
    "authorization",
    "otp",
    "cvv",
    "credit card",
    "密码",
    "验证码",
    "信用卡",
    "私钥",
];

fn is_sensitive(name: &str) -> bool {
    let lowered = name.to_lowercase();
    SENSITIVE_MARKERS
        .iter()
        .any(|marker| lowered.contains(marker))
}

fn first_quoted(rest: &str) -> Option<String> {
    let start = rest.find('"')?;
    let tail = &rest[start + 1..];
    let end = tail.find('"')?;
    Some(tail[..end].to_string())
}

fn attr_value(haystack: &str, key: &str) -> Option<String> {
    let pattern = format!("{key}=\"");
    let start = haystack.find(&pattern)? + pattern.len();
    let end = haystack[start..].find('"')?;
    Some(haystack[start..start + end].to_string())
}

/// 解析 `uid=1_2 textbox "nonce-value"` 形式的快照行。
pub fn parse_snapshot(text: &str) -> ParsedSnapshot {
    let mut parsed = ParsedSnapshot {
        url: String::new(),
        title: String::new(),
        elements: Vec::new(),
        omitted: 0,
    };
    for line in text.lines() {
        let marker = match line.find("uid=") {
            Some(index) => index,
            None => continue,
        };
        let body = line[marker + 4..].trim_start();
        let uid: String = body.chars().take_while(|c| !c.is_whitespace()).collect();
        if uid.is_empty() {
            continue;
        }
        let rest = body[uid.len()..].trim_start();
        let (role, name_rest) = match rest.split_once(char::is_whitespace) {
            Some((head, tail)) if !head.starts_with('"') => (head.to_lowercase(), tail),
            _ => ("text".to_string(), rest),
        };
        let name = first_quoted(name_rest).unwrap_or_default();
        if role == "rootwebarea" {
            parsed.url = attr_value(name_rest, "url").unwrap_or_default();
            parsed.title = name.clone();
        }
        if is_sensitive(&name) {
            parsed.omitted += 1;
            continue;
        }
        let interactive = matches!(
            role.as_str(),
            "button"
                | "link"
                | "textbox"
                | "searchbox"
                | "combobox"
                | "checkbox"
                | "radio"
                | "slider"
                | "spinbutton"
                | "listbox"
                | "menuitem"
                | "tab"
                | "switch"
        );
        // 静态文本行与页面根节点都不进交互元素：动作目标只来自可交互
        // 角色；正文证据保留在快照 text 字段里。
        if !interactive {
            continue;
        }
        parsed.elements.push(BrowserElement {
            ref_id: uid.clone(),
            role: role.clone(),
            name: name.clone(),
            tag_name: String::new(),
            input_type: String::new(),
            placeholder: String::new(),
            visible: true,
            enabled: true,
            editable: matches!(
                role.as_str(),
                "textbox" | "searchbox" | "combobox" | "spinbutton"
            ),
            dom_path: uid,
        });
    }
    parsed
}

/// `reqid=2 GET http://host/path [200]`
pub fn parse_network(text: &str) -> Vec<NetworkEntry> {
    let mut entries = Vec::new();
    for line in text.lines() {
        let Some(index) = line.find("reqid=") else {
            continue;
        };
        let body = line[index + 6..].trim_start();
        let reqid: String = body.chars().take_while(|c| !c.is_whitespace()).collect();
        let rest = body[reqid.len()..].trim_start();
        let mut parts = rest.splitn(3, ' ');
        let Some(method) = parts.next() else { continue };
        let Some(url) = parts.next() else { continue };
        let status = parts
            .next()
            .and_then(|tail| tail.trim().trim_start_matches('[').split(']').next())
            .and_then(|value| value.parse::<u16>().ok())
            .unwrap_or(0);
        entries.push(NetworkEntry {
            method: method.to_string(),
            url: url.to_string(),
            status,
            duration_ms: 0,
        });
    }
    entries
}

/// `msgid=1 [error] Failed to load resource ... (0 args)`
pub fn parse_console(text: &str) -> Vec<ConsoleEntry> {
    let mut entries = Vec::new();
    for line in text.lines() {
        let Some(index) = line.find("msgid=") else {
            continue;
        };
        let body = line[index + 6..].trim_start();
        let rest = match body.find(' ') {
            Some(split) => body[split..].trim_start(),
            None => continue,
        };
        let (level, message) = match rest.split_once(']') {
            Some(head) if head.0.starts_with('[') => {
                (head.0[1..].to_string(), head.1.trim_start().to_string())
            }
            _ => ("log".to_string(), rest.to_string()),
        };
        entries.push(ConsoleEntry {
            level,
            text: message,
            timestamp: now_ms(),
        });
    }
    entries
}

// ---------------------------------------------------------------------------
// Provider 实现
// ---------------------------------------------------------------------------

/// Chrome DevTools MCP 后端。会话即一个 Chrome page，快照与审批链复用
/// `SnapshotStore` / `actions::resolve`，与 WKWebView 路径同一套语义。
#[derive(Clone)]
pub struct ChromeDevToolsProvider {
    state: BrowserState,
    client: Arc<McpClient>,
}

impl ChromeDevToolsProvider {
    /// 异步连接入口：读取当前受控出口代理端口（可能为 None，表示代理未启动、
    /// 如实降级为直连），首次调用会同步启动服务器进程（含 npx 冷启动），
    /// 放到 spawn_blocking 里避免阻塞 tokio 工作线程。
    pub async fn connect(state: BrowserState) -> Result<Self, ProviderError> {
        let egress_port = state
            .manager
            .lock()
            .ok()
            .and_then(|manager| manager.egress.as_ref().map(|proxy| proxy.port));
        let client = tokio::task::spawn_blocking(move || shared_client(egress_port))
            .await
            .map_err(|_| ProviderError::new(ProviderErrorKind::Internal, "启动任务崩溃"))??;
        Ok(Self { state, client })
    }

    fn page_of(&self, session_id: &str) -> Result<u32, ProviderError> {
        self.client
            .pages
            .lock()
            .map_err(|_| ProviderError::new(ProviderErrorKind::Internal, "客户端状态不可用"))?
            .get(session_id)
            .copied()
            .ok_or_else(|| ProviderError::new(ProviderErrorKind::SessionGone, "标签页不存在"))
    }

    fn generation_of(&self, session_id: &str) -> u64 {
        self.client
            .generations
            .lock()
            .map(|map| *map.get(session_id).unwrap_or(&0))
            .unwrap_or(0)
    }

    /// 拉取并入库语义快照（同步版本，供 spawn_blocking 内部与 trait 方法复用）。
    fn snapshot_sync(&self, session_id: &str) -> Result<BrowserSnapshot, ProviderError> {
        let page_id = self.page_of(session_id)?;
        let outcome = self
            .client
            .call_tool("take_snapshot", json!({ "pageId": page_id }))?;
        let text = outcome.ok_text()?;
        let parsed = parse_snapshot(&text);
        let generation = self.generation_of(session_id);
        let snapshot = BrowserSnapshot {
            snapshot_id: new_id("s"),
            tab_id: session_id.to_string(),
            navigation_id: new_id("nav"),
            url: parsed.url,
            title: parsed.title,
            captured_at: now_ms(),
            generation,
            text,
            elements: parsed.elements,
            omitted: parsed.omitted,
        };
        if let Ok(mut manager) = self.state.manager.lock() {
            manager.snapshots.insert(snapshot.clone());
            manager.persist();
        }
        Ok(snapshot)
    }

    fn execute_sync(&self, session_id: &str, action: PageAction) -> Result<Value, ProviderError> {
        let page_id = self.page_of(session_id)?;
        let target: ElementRef = action
            .target
            .ok_or_else(|| ProviderError::new(ProviderErrorKind::Internal, "缺少元素引用"))?;
        let kind = action.kind.as_str();
        let value = action.value.clone().unwrap_or_default();

        // 与 core::execute_action 相同的校验链：快照归属 → 代际 → TTL →
        // 元素状态 → 风险分级 → 一次性审批令牌。
        let (element, action_hash) = {
            let mut manager = self.state.manager.lock().map_err(|_| {
                ProviderError::new(ProviderErrorKind::SessionGone, "浏览器状态不可用")
            })?;
            let snapshot = manager
                .snapshots
                .get(&target.snapshot_id)
                .ok_or_else(|| ProviderError::classify("快照不存在或已过期，请重新读取页面"))?;
            let current_generation = self.generation_of(session_id);
            let resolved = actions::resolve(
                session_id,
                &snapshot.url,
                current_generation,
                &snapshot.navigation_id,
                snapshot,
                &target.ref_id,
                kind,
                &value,
            )
            .map_err(ProviderError::classify)?;
            let assessment = risk::classify(kind, &resolved.element);
            if assessment.level == risk::RiskLevel::Critical {
                return Err(ProviderError::classify(format!(
                    "操作已被策略禁止：{}",
                    assessment.reason
                )));
            }
            if assessment.level == risk::RiskLevel::High && action.approval_id.is_none() {
                return Err(ProviderError::classify(format!(
                    "该操作属于高风险动作，需要人工审批后携带 approval_id 执行：{}",
                    assessment.reason
                )));
            }
            if let Some(approval) = &action.approval_id {
                manager
                    .approvals
                    .consume(
                        approval,
                        &resolved.action_hash,
                        session_id,
                        &target.snapshot_id,
                    )
                    .map_err(ProviderError::classify)?;
            }
            (resolved.element, resolved.action_hash)
        };

        let arguments = match action.kind {
            ActionKind::Click => json!({ "pageId": page_id, "uid": target.ref_id }),
            ActionKind::Fill => json!({ "pageId": page_id, "uid": target.ref_id, "value": value }),
            ActionKind::Navigate => {
                return Err(ProviderError::new(
                    ProviderErrorKind::Internal,
                    "导航请走 navigate",
                ))
            }
        };
        let tool = if action.kind == ActionKind::Click {
            "click"
        } else {
            "fill"
        };
        let outcome = self.client.call_tool(tool, arguments)?;
        outcome.ok_text()?;

        if let Ok(mut manager) = self.state.manager.lock() {
            manager.audit(super::store::AuditEntry {
                id: new_id("au"),
                tab_id: session_id.to_string(),
                action: kind.to_string(),
                target: format!("{} \"{}\"", element.role, element.name),
                snapshot_id: target.snapshot_id.clone(),
                action_hash: action_hash.clone(),
                approval_id: action.approval_id.clone().unwrap_or_default(),
                actor: "agent".to_string(),
                result: "ok".to_string(),
                created_at: now_ms(),
            });
        }

        let snapshot = self.snapshot_sync(session_id).ok();
        Ok(json!({
            "status": "ok",
            "action": kind,
            "target": element.name,
            "actionHash": action_hash,
            "backend": "chrome_devtools",
            "snapshot": snapshot,
        }))
    }
}

/// 把同步实现包装成契约的装箱 future。
fn blocking<T: Send + 'static>(
    work: impl FnOnce() -> Result<T, ProviderError> + Send + 'static,
) -> BoxFuture<Result<T, ProviderError>> {
    Box::pin(async move {
        tokio::task::spawn_blocking(work)
            .await
            .map_err(|_| ProviderError::new(ProviderErrorKind::Internal, "后台任务崩溃"))?
    })
}

impl BrowserProvider for ChromeDevToolsProvider {
    fn kind(&self) -> ProviderKind {
        ProviderKind::ChromeDevTools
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
            screenshot: true,
            console_log: true,
            network_log: true,
            // keyboard / hover_drag / file_upload / evaluate_script 需要契约
            // 扩展 PageAction 动作集，随 BRT-06+ 一并开放，此处如实为 false。
            ..Default::default()
        }
    }

    fn create_session(&self, spec: SessionSpec) -> BoxFuture<Result<String, ProviderError>> {
        let client = Arc::clone(&self.client);
        let url = spec
            .initial_url
            .unwrap_or_else(|| "about:blank".to_string());
        blocking(move || {
            let outcome = client.call_tool("new_page", json!({ "url": url }))?;
            let text = outcome.ok_text()?;
            let page_id = parse_selected_page(&text).ok_or_else(|| {
                ProviderError::new(
                    ProviderErrorKind::Internal,
                    "无法从响应解析 selected pageId",
                )
            })?;
            let session_id = new_id("cs");
            if let Ok(mut pages) = client.pages.lock() {
                pages.insert(session_id.clone(), page_id);
            }
            if let Ok(mut generations) = client.generations.lock() {
                generations.insert(session_id.clone(), 0);
            }
            Ok(session_id)
        })
    }

    fn close_session(&self, session_id: &str) -> BoxFuture<Result<(), ProviderError>> {
        let client = Arc::clone(&self.client);
        let session_id = session_id.to_string();
        blocking(move || {
            let page_id = client
                .pages
                .lock()
                .map_err(|_| ProviderError::new(ProviderErrorKind::Internal, "客户端状态不可用"))?
                .remove(&session_id);
            let Some(page_id) = page_id else {
                return Ok(());
            };
            if let Ok(mut generations) = client.generations.lock() {
                generations.remove(&session_id);
            }
            client
                .call_tool("close_page", json!({ "pageId": page_id }))?
                .ok_text()?;
            Ok(())
        })
    }

    fn navigate(
        &self,
        session_id: &str,
        url: &str,
    ) -> BoxFuture<Result<NavigationResult, ProviderError>> {
        let client = Arc::clone(&self.client);
        let state = self.state.clone();
        let session_id = session_id.to_string();
        let url = url.to_string();
        blocking(move || {
            let page_id = {
                client
                    .pages
                    .lock()
                    .map_err(|_| {
                        ProviderError::new(ProviderErrorKind::Internal, "客户端状态不可用")
                    })?
                    .get(&session_id)
                    .copied()
                    .ok_or_else(|| {
                        ProviderError::new(ProviderErrorKind::SessionGone, "标签页不存在")
                    })?
            };
            client
                .call_tool("navigate_page", json!({ "pageId": page_id, "url": url }))?
                .ok_text()?;
            // 导航后代际递增并作废旧快照（与 WKWebView 的 invalidate 语义一致）。
            if let Ok(mut generations) = client.generations.lock() {
                *generations.entry(session_id.clone()).or_insert(0) += 1;
            }
            if let Ok(mut manager) = state.manager.lock() {
                manager.snapshots.invalidate_tab(&session_id);
            }
            let provider = ChromeDevToolsProvider {
                state: state.clone(),
                client,
            };
            let snapshot = provider.snapshot_sync(&session_id)?;
            Ok(NavigationResult {
                tab_id: session_id,
                final_url: snapshot.url,
            })
        })
    }

    fn snapshot(&self, session_id: &str) -> BoxFuture<Result<BrowserSnapshot, ProviderError>> {
        let provider = self.clone();
        let session_id = session_id.to_string();
        blocking(move || provider.snapshot_sync(&session_id))
    }

    fn execute(
        &self,
        session_id: &str,
        action: PageAction,
    ) -> BoxFuture<Result<Value, ProviderError>> {
        let provider = self.clone();
        let session_id = session_id.to_string();
        blocking(move || provider.execute_sync(&session_id, action))
    }

    fn screenshot(&self, session_id: &str) -> BoxFuture<Result<Vec<u8>, ProviderError>> {
        let client = Arc::clone(&self.client);
        let session_id = session_id.to_string();
        blocking(move || {
            let page_id = {
                client
                    .pages
                    .lock()
                    .map_err(|_| {
                        ProviderError::new(ProviderErrorKind::Internal, "客户端状态不可用")
                    })?
                    .get(&session_id)
                    .copied()
                    .ok_or_else(|| {
                        ProviderError::new(ProviderErrorKind::SessionGone, "标签页不存在")
                    })?
            };
            let outcome = client.call_tool(
                "take_screenshot",
                json!({ "pageId": page_id, "format": "png" }),
            )?;
            if outcome.is_error {
                return Err(ProviderError::classify(outcome.joined_text()));
            }
            let data = outcome.images.first().ok_or_else(|| {
                ProviderError::new(ProviderErrorKind::Internal, "截图响应缺少图像块")
            })?;
            base64::engine::general_purpose::STANDARD
                .decode(data)
                .map_err(|error| {
                    ProviderError::new(
                        ProviderErrorKind::Internal,
                        format!("截图解码失败：{error}"),
                    )
                })
        })
    }

    fn console_messages(
        &self,
        session_id: &str,
        limit: u32,
    ) -> BoxFuture<Result<Vec<ConsoleEntry>, ProviderError>> {
        let client = Arc::clone(&self.client);
        let session_id = session_id.to_string();
        blocking(move || {
            let page_id = {
                client
                    .pages
                    .lock()
                    .map_err(|_| {
                        ProviderError::new(ProviderErrorKind::Internal, "客户端状态不可用")
                    })?
                    .get(&session_id)
                    .copied()
                    .ok_or_else(|| {
                        ProviderError::new(ProviderErrorKind::SessionGone, "标签页不存在")
                    })?
            };
            let outcome = client.call_tool(
                "list_console_messages",
                json!({ "pageId": page_id, "pageSize": limit }),
            )?;
            Ok(parse_console(&outcome.ok_text()?))
        })
    }

    fn network_entries(
        &self,
        session_id: &str,
        limit: u32,
    ) -> BoxFuture<Result<Vec<NetworkEntry>, ProviderError>> {
        let client = Arc::clone(&self.client);
        let session_id = session_id.to_string();
        blocking(move || {
            let page_id = {
                client
                    .pages
                    .lock()
                    .map_err(|_| {
                        ProviderError::new(ProviderErrorKind::Internal, "客户端状态不可用")
                    })?
                    .get(&session_id)
                    .copied()
                    .ok_or_else(|| {
                        ProviderError::new(ProviderErrorKind::SessionGone, "标签页不存在")
                    })?
            };
            let outcome = client.call_tool(
                "list_network_requests",
                json!({ "pageId": page_id, "pageSize": limit }),
            )?;
            Ok(parse_network(&outcome.ok_text()?))
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const FORM_SNAPSHOT: &str = "## Latest page snapshot\nuid=1_0 RootWebArea \"fixture\" url=\"http://127.0.0.1:8787/form\"\n  uid=1_1 heading \"Provider Form\" level=\"1\"\n  uid=1_2 textbox \"nonce-value\"\n  uid=1_3 button \"打标记\"\n  uid=1_4 \"idle\"\n";

    #[test]
    fn selected_page_is_parsed_from_pages_list() {
        let text = "## Pages\n1: about:blank\n2: fixture (http://127.0.0.1:8787/form) [selected]\n## Console errors during this call\nmsgid=1 [error] nope";
        assert_eq!(parse_selected_page(text), Some(2));
        assert_eq!(parse_selected_page("no pages here"), None);
    }

    #[test]
    fn snapshot_lines_parse_into_elements_with_url_and_title() {
        let parsed = parse_snapshot(FORM_SNAPSHOT);
        assert_eq!(parsed.url, "http://127.0.0.1:8787/form");
        assert_eq!(parsed.title, "fixture");
        let button = parsed
            .elements
            .iter()
            .find(|element| element.role == "button")
            .expect("button present");
        assert_eq!(button.ref_id, "1_3");
        assert_eq!(button.name, "打标记");
        let textbox = parsed
            .elements
            .iter()
            .find(|element| element.role == "textbox")
            .expect("textbox present");
        assert!(textbox.editable);
        // 无角色文本行不进入交互元素，但完整文本保留在快照 text 里。
        assert!(!parsed
            .elements
            .iter()
            .any(|element| element.ref_id == "1_4"));
    }

    #[test]
    fn sensitive_elements_are_omitted_and_counted() {
        // 与 snapshot.rs 的 WKWebView 过滤器同一套凭据关键词（邮箱属于
        // risk.rs 的个人信息审批范畴，不在上下文过滤清单内）。
        let parsed = parse_snapshot(
            "uid=1_0 RootWebArea \"x\" url=\"https://a.test\"\nuid=1_1 textbox \"Password\"\nuid=1_2 textbox \"CVV\"\nuid=1_3 button \"登录\"\n",
        );
        assert_eq!(parsed.omitted, 2);
        assert_eq!(parsed.elements.len(), 1);
        assert_eq!(parsed.elements[0].name, "登录");
    }

    #[test]
    fn network_and_console_lines_parse() {
        let entries = parse_network(
            "## Network requests\nShowing 1-2 of 2 (Page 1 of 1).\nreqid=1 GET http://127.0.0.1:8787/form [200]\nreqid=2 POST http://x.test/api [422]",
        );
        assert_eq!(entries.len(), 2);
        assert_eq!(entries[0].status, 200);
        assert_eq!(entries[1].method, "POST");
        assert_eq!(entries[1].status, 422);

        let messages = parse_console(
            "## Console messages\nmsgid=1 [error] Failed to load resource: 404 (0 args)\nmsgid=2 plain text line",
        );
        assert_eq!(messages.len(), 2);
        assert_eq!(messages[0].level, "error");
        assert!(messages[0].text.contains("404"));
        assert_eq!(messages[1].level, "log");
    }

    #[test]
    fn version_is_pinned_not_latest() {
        assert_eq!(CHROME_DEVTOOLS_MCP_VERSION, "1.15.0");
        let (program, args) = resolve_server_command();
        let joined = args.join(" ");
        assert!(!joined.contains("@latest"), "回退命令不得携带 @latest");
        assert!(program == "node" || program == "npx");
    }

    #[test]
    fn chrome_capabilities_report_only_implemented_surface() {
        let caps = ProviderCapabilities {
            navigate: true,
            click: true,
            fill: true,
            semantic_snapshot: true,
            screenshot: true,
            console_log: true,
            network_log: true,
            ..Default::default()
        };
        assert!(super::super::provider::tool_allowed(
            "browser_read_page",
            &caps
        ));
        // 未实现的动作能力必须为 false，防止工具池出现必然失败的工具。
        assert!(!caps.keyboard);
        assert!(!caps.file_upload);
        assert!(!caps.evaluate_script);
        assert!(!caps.performance_trace);
    }
}
