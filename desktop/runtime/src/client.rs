//! 设备长连接。
//!
//! 一条连接的生命周期：连上去 → 握手 → 收 invoke / 发 result → 断了就退避重连。
//! 握手被服务端拒绝（令牌错、设备被吊销、没有授权能力）时不重连：那不是网络
//! 抖动，重试只会把同一个错误刷进日志。

use std::path::PathBuf;
use std::process::Command as StdCommand;
use std::time::{Duration, Instant};

use futures_util::{SinkExt, StreamExt};
use serde_json::Value;
use tokio::sync::{mpsc, oneshot, watch};
use tokio::time::{sleep, timeout};
use tokio_tungstenite::connect_async;
use tokio_tungstenite::tungstenite::Message;
use tracing::{debug, info, warn};

use crate::protocol::{self, FrameError, ServerFrame};
use crate::tools::{self, Limits};
use crate::workspace::Workspace;

/// 握手宽限时间，与服务端 `HELLO_TIMEOUT_SECONDS` 对齐。
pub const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(15);
/// 空闲时主动发心跳：既验证连接还活着，也让中间的代理不把连接判成空闲。
pub const PING_INTERVAL: Duration = Duration::from_secs(30);
/// 重连退避的上限。
const MAX_BACKOFF_SECONDS: u64 = 30;
/// 服务端下发的 invoke 截止时间上限；超长调用会阻塞心跳与关停。
const MAX_INVOKE_DEADLINE_MS: u64 = 300_000;

#[derive(Debug, Clone)]
pub struct DeviceConfig {
    /// `ws://host:8110/device/ws`（经 edge 时是 `wss://host/device/ws`）。
    pub gateway: String,
    pub tenant_id: String,
    pub device_id: String,
    pub token: String,
    pub workspace: PathBuf,
    pub capabilities: Vec<String>,
    pub platform: String,
    pub limits: Limits,
    /// Optional bridge to the active Tauri webview. Standalone runtime builds
    /// leave this unset, so they never advertise browser-control capabilities.
    pub browser_sender: Option<mpsc::UnboundedSender<BrowserRequest>>,
    /// 本地 MCP 目录：连接成功后按 revision 上报一次。
    pub catalog: Option<protocol::CatalogPayload>,
    /// 目录工具调用桥：运行时把 (service, remote) 发给桌面端 MCP 管理器。
    pub mcp_sender: Option<mpsc::UnboundedSender<McpRequest>>,
    /// 本次连接已上报的目录修订；设备侧据此拒绝过期路由。
    pub catalog_revision: u64,
}

pub struct BrowserRequest {
    pub tool: String,
    pub arguments: Value,
    pub response: oneshot::Sender<Result<Value, String>>,
}

pub struct McpRequest {
    pub local_service_id: String,
    pub remote_name: String,
    pub arguments: Value,
    pub revision: u64,
    pub response: oneshot::Sender<Result<Value, String>>,
}

/// 目录热发布请求：会话把 catalog 帧发出去后，用 response 回传服务端确认。
pub struct CatalogRequest {
    pub payload: protocol::CatalogPayload,
    pub response: oneshot::Sender<Result<CatalogAck, String>>,
}

/// 服务端对一次目录发布的确认，桌面端据此更新本地修订号。
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize)]
pub struct CatalogAck {
    pub revision: u64,
    pub added: Vec<String>,
    pub updated: Vec<String>,
    pub unchanged: Vec<String>,
    pub removed: Vec<String>,
}

impl DeviceConfig {
    pub fn new(
        gateway: impl Into<String>,
        tenant_id: impl Into<String>,
        device_id: impl Into<String>,
        token: impl Into<String>,
        workspace: impl Into<PathBuf>,
        capabilities: Vec<String>,
        platform: impl Into<String>,
    ) -> Self {
        Self {
            gateway: gateway.into(),
            tenant_id: tenant_id.into(),
            device_id: device_id.into(),
            token: token.into(),
            workspace: workspace.into(),
            capabilities,
            platform: platform.into(),
            limits: Limits::default(),
            browser_sender: None,
            catalog: None,
            mcp_sender: None,
            catalog_revision: 0,
        }
    }

    pub fn with_catalog(mut self, catalog: Option<protocol::CatalogPayload>) -> Self {
        self.catalog_revision = catalog.as_ref().map(|item| item.revision).unwrap_or(0);
        self.catalog = catalog;
        self
    }

    pub fn with_mcp_sender(mut self, sender: mpsc::UnboundedSender<McpRequest>) -> Self {
        self.mcp_sender = Some(sender);
        self
    }
}

/// 运行时对外报告的状态变化。桌面端界面直接消费这些事件。
#[derive(Debug, Clone)]
pub enum RuntimeEvent {
    Connecting {
        attempt: u32,
    },
    Online {
        capabilities: Vec<String>,
    },
    Rejected {
        reason: String,
    },
    Disconnected {
        attempt: u32,
        retry_in_secs: u64,
    },
    ToolCalled {
        tool: String,
        ok: bool,
        elapsed_ms: u64,
        error: Option<String>,
    },
    /// 一次成功的本地写入：桌面端据此展示差异预览与撤销入口。
    FileWritten {
        path: String,
        created: bool,
        bytes: u64,
        backup: Option<String>,
    },
    Failed {
        message: String,
    },
}

pub struct Runtime {
    shutdown: watch::Sender<bool>,
    task: tokio::task::JoinHandle<()>,
    catalog: mpsc::UnboundedSender<CatalogRequest>,
}

impl Runtime {
    /// 请求停止。连接会在下一个 select 分支退出，不会等满一次重连退避。
    pub fn stop(&self) {
        let _ = self.shutdown.send(true);
    }

    pub fn is_running(&self) -> bool {
        !self.task.is_finished()
    }

    /// 目录热发布通道；连接未建立时请求会排队到握手完成。
    pub fn catalog_sender(&self) -> mpsc::UnboundedSender<CatalogRequest> {
        self.catalog.clone()
    }

    /// 发布目录并等待服务端确认。运行时未连接或确认超时会返回错误。
    pub async fn publish_catalog(
        &self,
        payload: protocol::CatalogPayload,
    ) -> Result<CatalogAck, String> {
        publish_catalog(&self.catalog, payload).await
    }

    /// 等待后台任务真正结束（桌面端退出时用）。
    pub async fn join(self) {
        let _ = self.task.await;
    }
}

pub async fn publish_catalog(
    sender: &mpsc::UnboundedSender<CatalogRequest>,
    payload: protocol::CatalogPayload,
) -> Result<CatalogAck, String> {
    let (response, receiver) = oneshot::channel();
    sender
        .send(CatalogRequest { payload, response })
        .map_err(|_| "本地运行时尚未连接".to_string())?;
    tokio::time::timeout(Duration::from_secs(10), receiver)
        .await
        .map_err(|_| "等待服务端确认目录超时".to_string())?
        .map_err(|_| "本地运行时已断开".to_string())?
}

pub fn spawn_runtime(config: DeviceConfig, events: mpsc::UnboundedSender<RuntimeEvent>) -> Runtime {
    // tokio-tungstenite 的 rustls 特性不带 CryptoProvider；桌面端与 CLI 都从这里启动，
    // 在这里装一次 ring，避免第一次 wss 握手时 panic。
    let _ = rustls::crypto::ring::default_provider().install_default();
    let (shutdown, receiver) = watch::channel(false);
    let (catalog, catalog_receiver) = mpsc::unbounded_channel();
    let task = tokio::spawn(run(config, events, receiver, catalog_receiver));
    Runtime {
        shutdown,
        task,
        catalog,
    }
}

enum Session {
    Rejected(String),
    Closed {
        message: String,
        /// 这一轮握手成功过：退避要重置到 1 秒，而不是接着上次的倍数涨。
        was_online: bool,
    },
    Stopped,
}

fn closed_before_online(message: impl Into<String>) -> Session {
    Session::Closed {
        message: message.into(),
        was_online: false,
    }
}

fn closed_after_online(message: impl Into<String>) -> Session {
    Session::Closed {
        message: message.into(),
        was_online: true,
    }
}

async fn run(
    config: DeviceConfig,
    events: mpsc::UnboundedSender<RuntimeEvent>,
    mut shutdown: watch::Receiver<bool>,
    mut catalog: mpsc::UnboundedReceiver<CatalogRequest>,
) {
    let workspace = match Workspace::open(&config.workspace) {
        Ok(workspace) => workspace,
        Err(error) => {
            emit(
                &events,
                RuntimeEvent::Failed {
                    message: format!("workspace: {error}"),
                },
            );
            return;
        }
    };

    // 已成功发布的目录要跨重连保留：否则重连会拿旧 revision 再报一次，被服务端判为过期。
    let mut published = config.catalog.clone();
    let mut catalog_revision = config.catalog_revision;

    let mut attempt: u32 = 0;
    loop {
        if *shutdown.borrow() {
            break;
        }
        attempt += 1;
        emit(
            &events,
            RuntimeEvent::Connecting {
                attempt: attempt.max(1),
            },
        );

        match session(
            &config,
            &workspace,
            &events,
            &mut shutdown,
            &mut catalog,
            &mut published,
            &mut catalog_revision,
        )
        .await
        {
            Session::Stopped => break,
            Session::Rejected(reason) => {
                // 令牌错 / 设备被吊销 / 没有授权能力：重连也不会变好。
                warn!(%reason, "the gateway rejected this device");
                emit(&events, RuntimeEvent::Rejected { reason });
                break;
            }
            Session::Closed {
                message,
                was_online,
            } => {
                if was_online {
                    attempt = 0;
                }
                debug!(%message, "device session ended");
            }
        }

        // 连接断开意味着排队中的桌面动作已经失去发起它的那次运行：取消排队项，
        // 避免重连后把旧点击补投到用户面前的另一个界面。正在执行的那一条不受影响。
        crate::computer_use::cancel_pending();

        if *shutdown.borrow() {
            break;
        }
        let delay = Duration::from_secs(backoff_seconds(attempt.max(1)));
        emit(
            &events,
            RuntimeEvent::Disconnected {
                attempt: attempt.max(1),
                retry_in_secs: delay.as_secs(),
            },
        );
        tokio::select! {
            _ = sleep(delay) => {}
            _ = shutdown.changed() => break,
        }
    }
    info!("local runtime stopped");
}

async fn session(
    config: &DeviceConfig,
    workspace: &Workspace,
    events: &mpsc::UnboundedSender<RuntimeEvent>,
    shutdown: &mut watch::Receiver<bool>,
    catalog: &mut mpsc::UnboundedReceiver<CatalogRequest>,
    published: &mut Option<protocol::CatalogPayload>,
    confirmed_revision: &mut u64,
) -> Session {
    let mut ws = tokio::select! {
        outcome = connect_async(&config.gateway) => match outcome {
            Ok((stream, _)) => stream,
            Err(error) => return closed_before_online(format!("connect failed: {error}")),
        },
        _ = shutdown.changed() => return Session::Stopped,
    };

    let hello = protocol::hello(
        &config.tenant_id,
        &config.device_id,
        &config.token,
        &config.workspace.display().to_string(),
        &config.platform,
        &config.capabilities,
    );
    if let Err(error) = ws.send(Message::Text(hello.to_string())).await {
        return closed_before_online(format!("send hello failed: {error}"));
    }

    match handshake(&mut ws, config, events, shutdown).await {
        Handshake::Accepted => {}
        Handshake::Rejected(reason) => return Session::Rejected(reason),
        Handshake::Closed(message) => return closed_before_online(message),
        Handshake::Stopped => return Session::Stopped,
    }

    if let Some(initial) = published.as_ref() {
        if let Err(error) = ws
            .send(Message::Text(protocol::catalog(initial).to_string()))
            .await
        {
            return closed_after_online(format!("send catalog failed: {error}"));
        }
    }

    // 本地修订只在服务端确认后更新：被拒的目录不会把本地路由推到服务端不认识的状态。
    let mut catalog_revision = *confirmed_revision;
    let mut pending_catalog: Option<(oneshot::Sender<Result<CatalogAck, String>>, protocol::CatalogPayload)> =
        None;
    let mut catalog_open = true;

    let mut ping = tokio::time::interval(PING_INTERVAL);
    ping.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    ping.tick().await; // interval 的第一次 tick 是立即返回的，先消费掉

    loop {
        tokio::select! {
            _ = shutdown.changed() => return Session::Stopped,
            request = catalog.recv(), if catalog_open => {
                match request {
                    Some(request) => {
                        // 新发布覆盖旧的等待者：旧调用方不应一直挂到超时。
                        if let Some((previous, _)) = pending_catalog.take() {
                            let _ = previous.send(Err("目录发布被新的请求覆盖".to_string()));
                        }
                        let payload = request.payload;
                        if let Err(error) = ws
                            .send(Message::Text(protocol::catalog(&payload).to_string()))
                            .await
                        {
                            let _ = request.response.send(Err(format!("发送目录失败: {error}")));
                            return closed_after_online(format!("send catalog failed: {error}"));
                        }
                        pending_catalog = Some((request.response, payload));
                    }
                    None => catalog_open = false,
                }
            }
            _ = ping.tick() => {
                if let Err(error) = ws.send(Message::Text(protocol::ping().to_string())).await {
                    return closed_after_online(format!("ping failed: {error}"));
                }
            }
            incoming = ws.next() => {
                let message = match incoming {
                    Some(Ok(message)) => message,
                    Some(Err(error)) => return closed_after_online(format!("websocket error: {error}")),
                    None => return closed_after_online("connection closed"),
                };
                match message {
                    Message::Text(text) => {
                        let frame = match ServerFrame::parse(text.as_str()) {
                            Ok(frame) => frame,
                            // 单帧坏掉不该断连接：丢掉它，等下一个。
                            Err(FrameError::TooLarge) => {
                                warn!("dropping an oversized frame");
                                continue;
                            }
                            Err(error) => {
                                warn!(%error, "dropping an unreadable frame");
                                continue;
                            }
                        };
                        match frame {
                            ServerFrame::Invoke { request_id, tool, arguments, deadline_ms, route, execution_context } => {
                                let budget = Duration::from_millis(
                                    deadline_ms.unwrap_or(30_000).clamp(1_000, MAX_INVOKE_DEADLINE_MS),
                                );
                                let (outcome, elapsed_ms) =
                                    handle_invoke(
                                        workspace, &tool, &arguments, &config.limits,
                                        config.browser_sender.as_ref(), config,
                                        route.as_ref(), execution_context.as_ref(), catalog_revision, budget,
                                    ).await;
                                let frame = match &outcome {
                                    Ok(value) => {
                                        if tool == tools::LOCAL_WRITE_FILE {
                                            emit(events, RuntimeEvent::FileWritten {
                                                path: value.get("path").and_then(Value::as_str)
                                                    .unwrap_or_default().to_string(),
                                                created: value.get("created").and_then(Value::as_bool)
                                                    .unwrap_or(false),
                                                bytes: value.get("bytes").and_then(Value::as_u64)
                                                    .unwrap_or(0),
                                                backup: value.get("backup").and_then(Value::as_str)
                                                    .map(str::to_string),
                                            });
                                        }
                                        emit(events, RuntimeEvent::ToolCalled {
                                            tool: tool.clone(), ok: true, elapsed_ms, error: None,
                                        });
                                        protocol::result_ok(&request_id, value, elapsed_ms)
                                    }
                                    Err(message) => {
                                        emit(events, RuntimeEvent::ToolCalled {
                                            tool: tool.clone(), ok: false, elapsed_ms,
                                            error: Some(message.clone()),
                                        });
                                        protocol::result_error(&request_id, message, elapsed_ms)
                                    }
                                };
                                if let Err(error) = ws.send(Message::Text(frame.to_string())).await {
                                    return closed_after_online(format!("send result failed: {error}"));
                                }
                            }
                            ServerFrame::Ping => {
                                if let Err(error) = ws.send(Message::Text(protocol::pong().to_string())).await {
                                    return closed_after_online(format!("send pong failed: {error}"));
                                }
                            }
                            ServerFrame::Pong => {}
                            ServerFrame::CatalogOk {
                                revision: acked, added, updated, unchanged, removed,
                            } => {
                                info!(
                                    revision = acked,
                                    added = added.len(),
                                    updated = updated.len(),
                                    removed = removed.len(),
                                    "local MCP catalog published"
                                );
                                catalog_revision = acked;
                                *confirmed_revision = acked;
                                if let Some((pending, payload)) = pending_catalog.take() {
                                    // 重连后要重报的是最近一次被接受的目录，而不是启动时的旧目录。
                                    *published = Some(payload);
                                    let _ = pending.send(Ok(CatalogAck {
                                        revision: acked,
                                        added,
                                        updated,
                                        unchanged,
                                        removed,
                                    }));
                                }
                            }
                            ServerFrame::CatalogRejected { code, reason } => {
                                warn!(%code, %reason, "local MCP catalog rejected");
                                if let Some((pending, _)) = pending_catalog.take() {
                                    let _ = pending.send(Err(format!("{code}: {reason}")));
                                }
                            }
                            ServerFrame::HelloOk { .. } => debug!("ignoring a duplicate hello_ok"),
                            ServerFrame::HelloRejected { reason } => {
                                return closed_after_online(format!("rejected mid-session: {reason}"))
                            }
                            ServerFrame::Unknown(kind) => debug!(%kind, "ignoring an unknown frame"),
                        }
                    }
                    Message::Ping(payload) => {
                        if let Err(error) = ws.send(Message::Pong(payload)).await {
                            return closed_after_online(format!("send pong failed: {error}"));
                        }
                    }
                    Message::Close(_) => return closed_after_online("server closed the connection"),
                    _ => {}
                }
            }
        }
    }
}

enum Handshake {
    Accepted,
    Rejected(String),
    Closed(String),
    Stopped,
}

async fn handshake(
    ws: &mut tokio_tungstenite::WebSocketStream<
        tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>,
    >,
    config: &DeviceConfig,
    events: &mpsc::UnboundedSender<RuntimeEvent>,
    shutdown: &mut watch::Receiver<bool>,
) -> Handshake {
    let outcome = tokio::select! {
        outcome = timeout(HANDSHAKE_TIMEOUT, ws.next()) => outcome,
        _ = shutdown.changed() => return Handshake::Stopped,
    };

    match outcome {
        Err(_) => Handshake::Closed("handshake timed out".to_string()),
        Ok(None) => Handshake::Closed("connection closed during handshake".to_string()),
        Ok(Some(Err(error))) => Handshake::Closed(format!("websocket error: {error}")),
        Ok(Some(Ok(Message::Text(text)))) => match ServerFrame::parse(text.as_str()) {
            Ok(ServerFrame::HelloOk { capabilities, .. }) => {
                // 服务端回的是"实际授权"的交集；它为空说明这次握手没有意义。
                let granted = if capabilities.is_empty() {
                    config.capabilities.clone()
                } else {
                    capabilities
                };
                info!(?granted, "device channel online");
                emit(
                    events,
                    RuntimeEvent::Online {
                        capabilities: granted,
                    },
                );
                Handshake::Accepted
            }
            Ok(ServerFrame::HelloRejected { reason }) => Handshake::Rejected(reason),
            Ok(other) => Handshake::Closed(format!("unexpected handshake frame: {other:?}")),
            Err(error) => Handshake::Closed(format!("bad handshake frame: {error}")),
        },
        Ok(Some(Ok(_))) => Handshake::Closed("handshake expected a text frame".to_string()),
    }
}

async fn handle_invoke(
    workspace: &Workspace,
    tool: &str,
    arguments: &Value,
    limits: &Limits,
    browser_sender: Option<&mpsc::UnboundedSender<BrowserRequest>>,
    config: &DeviceConfig,
    route: Option<&protocol::InvokeRoute>,
    execution_context: Option<&Value>,
    catalog_revision: u64,
    budget: Duration,
) -> (Result<Value, String>, u64) {
    let started = Instant::now();
    let outcome = if let Some(route) = route {
        invoke_catalog_tool(route, arguments, config, catalog_revision, budget).await
    } else if tool.starts_with("browser_") {
        match browser_sender {
            Some(sender) => {
                let (response, receiver) = oneshot::channel();
                match sender.send(BrowserRequest {
                    tool: tool.to_string(),
                    arguments: arguments.clone(),
                    response,
                }) {
                    Ok(()) => tokio::time::timeout(Duration::from_secs(30), receiver)
                        .await
                        .map_err(|_| "browser 操作超时".to_string())
                        .and_then(|result| result.map_err(|_| "浏览器面板已关闭".to_string()))
                        .and_then(|result| result),
                    Err(_) => Err("浏览器操作桥接不可用；请重启 Pegasus 桌面端".to_string()),
                }
            }
            None => Err("此设备运行时未连接桌面浏览器面板".to_string()),
        }
    } else {
        // 文件 IO 走阻塞池；受控命令由 `execute_async` 异步等待超时。
        let invocation_workspace = match execution_context {
            Some(context) => match validate_execution_context(config, context) {
                Ok(root) => root,
                Err(error) => return (
                    Err(format!("files_scope_denied: {error}")),
                    started.elapsed().as_millis() as u64,
                ),
            },
            None => workspace.clone(),
        };
        let scope = execution_context.and_then(|context| context.get("files_scope"));
        tools::execute_async_scoped(&invocation_workspace, tool, arguments, limits, scope)
            .await
            .map_err(|error| error.to_string())
    };
    let elapsed_ms = started.elapsed().as_millis() as u64;
    (outcome, elapsed_ms)
}

/// Worktree context originates from a tenant-validated server row and arrives
/// over this device's authenticated gateway session. Revalidate the path and
/// Git registration on every invocation before using it as a file root.
fn validate_execution_context(config: &DeviceConfig, context: &Value) -> Result<Workspace, String> {
    let device_id = context.get("device_id").and_then(Value::as_str).unwrap_or_default();
    if device_id != config.device_id {
        return Err("worktree device identity mismatch".into());
    }
    let path = context.get("path").and_then(Value::as_str).ok_or("worktree path missing")?;
    let git_root = context.get("git_root").and_then(Value::as_str).ok_or("Git root missing")?;
    let expected_branch = context.get("branch").and_then(Value::as_str).ok_or("worktree branch missing")?;
    let expected_commit = context.get("base_commit").and_then(Value::as_str).ok_or("worktree base commit missing")?;
    let expected_identity = context.get("repository_identity").and_then(Value::as_str).ok_or("repository identity missing")?;
    let worktree = Workspace::open(path).map_err(|_| "worktree path is not an accessible directory")?;
    let canonical_root = std::fs::canonicalize(git_root).map_err(|_| "configured Git root is unavailable")?;
    let git_text = |at: &str, args: &[&str]| -> Result<String, String> {
        let output = StdCommand::new("git").arg("-C").arg(at).args(args).output()
            .map_err(|_| "Git validation could not start")?;
        if !output.status.success() { return Err("Git Worktree validation failed".into()); }
        Ok(String::from_utf8_lossy(&output.stdout).trim().to_string())
    };
    let top = git_text(path, &["rev-parse", "--show-toplevel"])?;
    let canonical_top = std::fs::canonicalize(top).map_err(|_| "Git Worktree root is unavailable")?;
    if canonical_top != worktree.root() { return Err("Git Worktree root changed".into()); }
    let common = git_text(path, &["rev-parse", "--path-format=absolute", "--git-common-dir"])?;
    let expected_common = git_text(git_root, &["rev-parse", "--path-format=absolute", "--git-common-dir"])?;
    let common = std::fs::canonicalize(common).map_err(|_| "Git common directory is unavailable")?;
    let expected_common = std::fs::canonicalize(expected_common).map_err(|_| "configured Git common directory is unavailable")?;
    if common != expected_common {
        return Err("worktree does not belong to the bound Repository".into());
    }
    let branch = git_text(path, &["branch", "--show-current"])?;
    let head = git_text(path, &["rev-parse", "HEAD"])?;
    if branch != expected_branch || !head.eq_ignore_ascii_case(expected_commit) {
        return Err("Worktree branch or base commit changed".into());
    }
    let remote = git_text(git_root, &["config", "--get", "remote.origin.url"]).ok();
    if let Some(remote) = remote {
        let identity = repository_identity(&remote).ok_or("repository remote is invalid")?;
        if identity != expected_identity { return Err("repository identity changed".into()); }
    } else {
        let expected_local = local_repository_identity(&canonical_root);
        if expected_identity != expected_local {
            return Err("device-local repository identity changed".into());
        }
    }
    Ok(worktree)
}

fn local_repository_identity(root: &std::path::Path) -> String {
    // FNV-1a is an identity checksum, not a security primitive. The device
    // binding is authenticated separately; local repositories are explicitly
    // device-local and never inferred across machines.
    let mut hash = 0xcbf29ce484222325u64;
    for byte in root.to_string_lossy().as_bytes() {
        hash ^= u64::from(*byte);
        hash = hash.wrapping_mul(0x100000001b3);
    }
    format!("local:{hash:016x}")
}

fn repository_identity(remote: &str) -> Option<String> {
    let remote = remote.trim();
    let (host, path) = if let Some((_, rest)) = remote.split_once("://") {
        let authority = rest.split('/').next()?;
        let host = authority.rsplit('@').next()?.to_lowercase();
        let path = rest.get(authority.len()..)?.trim_start_matches('/');
        (host, path)
    } else {
        let (authority, path) = remote.rsplit_once(':')?;
        (authority.rsplit('@').next()?.to_lowercase(), path)
    };
    let path = path.split(['?', '#']).next()?.trim_matches('/').trim_end_matches(".git");
    if host.is_empty() || path.is_empty() { None } else { Some(format!("{host}/{path}")) }
}

/// 目录工具：先校验路由属于本机且 revision 未过期，再交给本地 MCP 管理器。
async fn invoke_catalog_tool(
    route: &protocol::InvokeRoute,
    arguments: &Value,
    config: &DeviceConfig,
    catalog_revision: u64,
    budget: Duration,
) -> Result<Value, String> {
    if route.device_id != config.device_id {
        return Err("目录路由指向了另一台设备".to_string());
    }
    if catalog_revision == 0 {
        return Err("本地 MCP 目录尚未发布，无法执行目录工具".to_string());
    }
    if route.revision != catalog_revision {
        return Err(format!(
            "目录修订不一致：本地 {catalog_revision}，服务端 {}；请重新发布目录后再试",
            route.revision
        ));
    }
    let sender = config
        .mcp_sender
        .as_ref()
        .ok_or_else(|| "本地 MCP 管理器未连接".to_string())?;
    let (response, receiver) = oneshot::channel();
    sender
        .send(McpRequest {
            local_service_id: route.local_service_id.clone(),
            remote_name: route.remote_name.clone(),
            arguments: arguments.clone(),
            revision: route.revision,
            response,
        })
        .map_err(|_| "本地 MCP 管理器已退出".to_string())?;
    tokio::time::timeout(budget, receiver)
        .await
        .map_err(|_| "本地 MCP 调用超时".to_string())?
        .map_err(|_| "本地 MCP 调用被取消".to_string())?
}

fn backoff_seconds(attempt: u32) -> u64 {
    let exponent = attempt.saturating_sub(1).min(5);
    (1u64 << exponent).min(MAX_BACKOFF_SECONDS)
}

fn emit(events: &mpsc::UnboundedSender<RuntimeEvent>, event: RuntimeEvent) {
    let _ = events.send(event);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backs_off_exponentially_up_to_the_cap() {
        assert_eq!(backoff_seconds(1), 1);
        assert_eq!(backoff_seconds(2), 2);
        assert_eq!(backoff_seconds(3), 4);
        assert_eq!(backoff_seconds(5), 16);
        assert_eq!(backoff_seconds(9), 30);
    }

    #[test]
    fn validates_a_bound_local_git_worktree_and_device_identity() {
        use std::fs;

        let temp = tempfile::tempdir().unwrap();
        let root = temp.path().join("repo");
        fs::create_dir(&root).unwrap();
        let git = |at: &std::path::Path, args: &[&str]| {
            let output = StdCommand::new("git").arg("-C").arg(at).args(args).output().unwrap();
            assert!(output.status.success(), "git {:?}: {}", args, String::from_utf8_lossy(&output.stderr));
            String::from_utf8_lossy(&output.stdout).trim().to_string()
        };
        let init = StdCommand::new("git").arg("init").arg(&root).output().unwrap();
        assert!(init.status.success());
        git(&root, &["checkout", "-b", "main"]);
        git(&root, &["config", "user.email", "ipx-test@example.test"]);
        git(&root, &["config", "user.name", "IPX Test"]);
        fs::write(root.join("README.md"), "base").unwrap();
        git(&root, &["add", "README.md"]);
        git(&root, &["commit", "-m", "base"]);
        let worktree_path = temp.path().join("repo-task");
        let path_arg = worktree_path.to_string_lossy().to_string();
        git(&root, &["worktree", "add", "-b", "task/one", &path_arg]);
        let commit = git(&worktree_path, &["rev-parse", "HEAD"]);
        let canonical_root = root.canonicalize().unwrap();
        let context = serde_json::json!({
            "device_id":"device-1", "path":worktree_path,
            "git_root":root, "branch":"task/one", "base_commit":commit,
            "repository_identity":local_repository_identity(&canonical_root),
            "files_scope":{"allowed_paths":["README.md"],"denied_paths":[],
                "read_permissions":true,"write_permissions":true,"delete_permissions":false}
        });
        let config = DeviceConfig::new(
            "ws://example.test/device/ws", "tenant", "device-1", "token", &root,
            vec![], "test",
        );
        let workspace = validate_execution_context(&config, &context).unwrap();
        assert_eq!(workspace.root(), worktree_path.canonicalize().unwrap());

        let other_device = DeviceConfig::new(
            "ws://example.test/device/ws", "tenant", "device-2", "token", &root,
            vec![], "test",
        );
        assert!(validate_execution_context(&other_device, &context).is_err());
    }

    fn catalog_route(revision: u64) -> protocol::InvokeRoute {
        protocol::InvokeRoute {
            device_id: "device-1".into(),
            local_service_id: "files".into(),
            remote_name: "read_file".into(),
            revision,
            schema_digest: "digest".into(),
        }
    }

    #[tokio::test]
    async fn catalog_invoke_delegates_to_the_mcp_bridge() {
        let (sender, mut receiver) = mpsc::unbounded_channel();
        let mut config = DeviceConfig::new(
            "ws://example.test/device/ws", "tenant", "device-1", "token", "/tmp", vec![], "macos",
        );
        config.mcp_sender = Some(sender);
        config.catalog_revision = 2;
        let worker = tokio::spawn(async move {
            let request = receiver.recv().await.unwrap();
            assert_eq!(request.local_service_id, "files");
            assert_eq!(request.remote_name, "read_file");
            assert_eq!(request.revision, 2);
            let _ = request.response.send(Ok(serde_json::json!({"ok": true})));
        });
        let result = invoke_catalog_tool(&catalog_route(2), &serde_json::json!({"path": "/tmp/a"}), &config, 2, Duration::from_secs(5)).await;
        worker.await.unwrap();
        assert_eq!(result.unwrap(), serde_json::json!({"ok": true}));
    }

    #[tokio::test]
    async fn publish_catalog_reports_a_closed_runtime() {
        let (sender, receiver) = mpsc::unbounded_channel();
        drop(receiver);
        let error = publish_catalog(
            &sender,
            protocol::CatalogPayload {
                revision: 1,
                services: vec![],
            },
        )
        .await
        .unwrap_err();
        assert!(error.contains("尚未连接"));
    }

    #[tokio::test]
    async fn catalog_invoke_rejects_stale_revision_and_wrong_device() {
        let config = DeviceConfig::new(
            "ws://example.test/device/ws", "tenant", "device-1", "token", "/tmp", vec![], "macos",
        );
        let mut current = config;
        current.catalog_revision = 2;
        let stale = invoke_catalog_tool(&catalog_route(1), &serde_json::json!({}), &current, 2, Duration::from_secs(5)).await;
        assert!(stale.unwrap_err().contains("修订"));

        let mut other_route = catalog_route(2);
        other_route.device_id = "device-2".into();
        let wrong = invoke_catalog_tool(&other_route, &serde_json::json!({}), &current, 2, Duration::from_secs(5)).await;
        assert!(wrong.unwrap_err().contains("另一台设备"));
    }
}
