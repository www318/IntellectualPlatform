//! 设备长连接。
//!
//! 一条连接的生命周期：连上去 → 握手 → 收 invoke / 发 result → 断了就退避重连。
//! 握手被服务端拒绝（令牌错、设备被吊销、没有授权能力）时不重连：那不是网络
//! 抖动，重试只会把同一个错误刷进日志。

use std::path::PathBuf;
use std::time::{Duration, Instant};

use futures_util::{SinkExt, StreamExt};
use serde_json::Value;
use tokio::sync::{mpsc, watch};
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
        }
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
}

impl Runtime {
    /// 请求停止。连接会在下一个 select 分支退出，不会等满一次重连退避。
    pub fn stop(&self) {
        let _ = self.shutdown.send(true);
    }

    pub fn is_running(&self) -> bool {
        !self.task.is_finished()
    }

    /// 等待后台任务真正结束（桌面端退出时用）。
    pub async fn join(self) {
        let _ = self.task.await;
    }
}

pub fn spawn_runtime(config: DeviceConfig, events: mpsc::UnboundedSender<RuntimeEvent>) -> Runtime {
    // tokio-tungstenite 的 rustls 特性不带 CryptoProvider；桌面端与 CLI 都从这里启动，
    // 在这里装一次 ring，避免第一次 wss 握手时 panic。
    let _ = rustls::crypto::ring::default_provider().install_default();
    let (shutdown, receiver) = watch::channel(false);
    let task = tokio::spawn(run(config, events, receiver));
    Runtime { shutdown, task }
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

        match session(&config, &workspace, &events, &mut shutdown).await {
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

    let mut ping = tokio::time::interval(PING_INTERVAL);
    ping.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    ping.tick().await; // interval 的第一次 tick 是立即返回的，先消费掉

    loop {
        tokio::select! {
            _ = shutdown.changed() => return Session::Stopped,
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
                            ServerFrame::Invoke { request_id, tool, arguments, .. } => {
                                let (outcome, elapsed_ms) =
                                    handle_invoke(workspace, &tool, &arguments, &config.limits).await;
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
) -> (Result<Value, String>, u64) {
    let started = Instant::now();
    // 文件 IO 走阻塞池；受控命令由 `execute_async` 异步等待超时。
    let outcome = tools::execute_async(workspace, tool, arguments, limits).await;
    let elapsed_ms = started.elapsed().as_millis() as u64;
    let result = outcome.map_err(|error| error.to_string());
    (result, elapsed_ms)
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
}
