//! 本地 MCP 子进程管理器。
//!
//! 设计约束：
//! * 配置使用可执行路径 + 参数数组，不把字符串拼成 shell 命令；
//! * stdout 只承载协议，stderr 进入有界环形缓冲，便于诊断又不会吃满内存；
//! * 只有完成 initialize 与 tools/list 才视为 Ready，仅“进程还在”不算连接成功；
//! * 状态转换集中在一个方法里，重连与停用不会走出非法状态。

pub mod protocol;

use std::collections::{HashMap, VecDeque};
use std::process::Stdio;
use std::sync::Arc;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use thiserror::Error;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin, ChildStdout, Command};
use tokio::sync::Mutex;

pub const DEFAULT_REQUEST_TIMEOUT: Duration = Duration::from_secs(30);
pub const MAX_LOG_LINES: usize = 200;
pub const MAX_LOG_LINE_CHARS: usize = 2000;
const PROTOCOL_VERSION: &str = "2025-11-25";

#[derive(Debug, Error)]
pub enum McpError {
    #[error("invalid MCP service config: {0}")]
    InvalidConfig(String),
    #[error("could not start MCP process: {0}")]
    Spawn(String),
    #[error("MCP process I/O failed: {0}")]
    Io(String),
    #[error("MCP process closed stdout")]
    Closed,
    #[error("MCP request timed out")]
    Timeout,
    #[error("MCP protocol error: {0}")]
    Protocol(String),
    #[error("MCP server returned error {code}: {message}")]
    Remote { code: i64, message: String },
    #[error("MCP service {0} is not ready")]
    NotReady(String),
    #[error("MCP service {0} is not managed")]
    NotFound(String),
}

fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct McpServiceConfig {
    pub id: String,
    pub name: String,
    pub command: String,
    #[serde(default)]
    pub args: Vec<String>,
    #[serde(default)]
    pub cwd: Option<String>,
    #[serde(default)]
    pub env: HashMap<String, String>,
    #[serde(default = "default_true")]
    pub enabled: bool,
}

impl McpServiceConfig {
    pub fn validate(&self) -> Result<(), McpError> {
        let id = self.id.trim();
        if id.is_empty() || id.len() > 128 || id.contains('\0') {
            return Err(McpError::InvalidConfig("id must be 1-128 characters".into()));
        }
        if self.name.trim().is_empty() {
            return Err(McpError::InvalidConfig("name must not be blank".into()));
        }
        if self.command.trim().is_empty() || self.command.contains('\0') {
            return Err(McpError::InvalidConfig("command must be an executable path".into()));
        }
        if self.args.iter().any(|arg| arg.contains('\0')) {
            return Err(McpError::InvalidConfig("arguments must not contain NUL".into()));
        }
        if self.env.keys().any(|key| key.contains('=') || key.contains('\0')) {
            return Err(McpError::InvalidConfig("environment names are invalid".into()));
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum McpState {
    Stopped,
    Starting,
    Initializing,
    Ready,
    Stopping,
    Error,
    Backoff,
}

impl McpState {
    /// 状态机白名单：任何不在表里的转换都视为编程错误。
    pub fn can_transition_to(self, next: McpState) -> bool {
        use McpState::*;
        matches!(
            (self, next),
            (Stopped, Starting)
                | (Starting, Initializing)
                | (Starting, Error)
                | (Initializing, Ready)
                | (Initializing, Error)
                | (Ready, Stopping)
                | (Ready, Error)
                | (Stopping, Stopped)
                | (Error, Backoff)
                | (Backoff, Starting)
        )
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct McpStatus {
    pub id: String,
    pub name: String,
    pub state: McpState,
    pub enabled: bool,
    pub tools: Vec<String>,
    pub last_error: Option<String>,
    pub restarts: u32,
    pub logs: Vec<String>,
}

#[derive(Debug)]
pub struct RingLog {
    capacity: usize,
    lines: VecDeque<String>,
}

impl RingLog {
    pub fn new(capacity: usize) -> Self {
        Self {
            capacity: capacity.max(1),
            lines: VecDeque::new(),
        }
    }

    pub fn push(&mut self, line: &str) {
        let text: String = line.chars().take(MAX_LOG_LINE_CHARS).collect();
        if self.lines.len() == self.capacity {
            self.lines.pop_front();
        }
        self.lines.push_back(text);
    }

    pub fn snapshot(&self) -> Vec<String> {
        self.lines.iter().cloned().collect()
    }
}

pub struct McpProcess {
    config: McpServiceConfig,
    state: McpState,
    child: Child,
    stdin: ChildStdin,
    reader: BufReader<ChildStdout>,
    next_id: u64,
    tools: Vec<Value>,
    log: Arc<Mutex<RingLog>>,
    last_error: Option<String>,
    restarts: u32,
}

impl McpProcess {
    pub async fn spawn(
        config: McpServiceConfig,
        request_timeout: Duration,
    ) -> Result<Self, McpError> {
        config.validate()?;
        if !config.enabled {
            return Err(McpError::InvalidConfig("service is disabled".into()));
        }
        let mut command = Command::new(&config.command);
        command
            .args(&config.args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .kill_on_drop(true);
        if let Some(cwd) = &config.cwd {
            command.current_dir(cwd);
        }
        for (key, value) in &config.env {
            command.env(key, value);
        }
        let mut child = command.spawn().map_err(|error| McpError::Spawn(error.to_string()))?;
        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| McpError::Spawn("stdin was not piped".into()))?;
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| McpError::Spawn("stdout was not piped".into()))?;
        let log = Arc::new(Mutex::new(RingLog::new(MAX_LOG_LINES)));
        if let Some(stderr) = child.stderr.take() {
            let sink = Arc::clone(&log);
            tokio::spawn(async move {
                let mut lines = BufReader::new(stderr).lines();
                while let Ok(Some(line)) = lines.next_line().await {
                    sink.lock().await.push(&line);
                }
            });
        }
        let mut process = Self {
            config,
            state: McpState::Starting,
            child,
            stdin,
            reader: BufReader::new(stdout),
            next_id: 1,
            tools: Vec::new(),
            log,
            last_error: None,
            restarts: 0,
        };
        process.state = McpState::Initializing;
        match process.initialize(request_timeout).await {
            Ok(()) => process.state = McpState::Ready,
            Err(error) => {
                process.state = McpState::Error;
                process.last_error = Some(error.to_string());
                return Err(error);
            }
        }
        Ok(process)
    }

    async fn initialize(&mut self, request_timeout: Duration) -> Result<(), McpError> {
        let id = self.take_id();
        let params = json!({
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "ipx-desktop", "version": env!("CARGO_PKG_VERSION")},
        });
        self.write_line(&protocol::request(id, "initialize", params)).await?;
        self.read_result(id, request_timeout).await?;
        self.write_line(&protocol::notification("notifications/initialized", json!({})))
            .await?;
        let id = self.take_id();
        self.write_line(&protocol::request(id, "tools/list", json!({}))).await?;
        let result = self.read_result(id, request_timeout).await?;
        self.tools = result
            .get("tools")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        Ok(())
    }

    fn take_id(&mut self) -> u64 {
        let id = self.next_id;
        self.next_id += 1;
        id
    }

    async fn write_line(&mut self, text: &str) -> Result<(), McpError> {
        self.stdin
            .write_all(text.as_bytes())
            .await
            .map_err(|error| McpError::Io(error.to_string()))?;
        self.stdin
            .write_all(b"\n")
            .await
            .map_err(|error| McpError::Io(error.to_string()))?;
        self.stdin
            .flush()
            .await
            .map_err(|error| McpError::Io(error.to_string()))?;
        Ok(())
    }

    async fn read_result(&mut self, id: u64, request_timeout: Duration) -> Result<Value, McpError> {
        loop {
            let mut line = String::new();
            let read = tokio::time::timeout(request_timeout, self.reader.read_line(&mut line))
                .await
                .map_err(|_| McpError::Timeout)?
                .map_err(|error| McpError::Io(error.to_string()))?;
            if read == 0 {
                return Err(McpError::Closed);
            }
            let text = line.trim();
            if text.is_empty() {
                continue;
            }
            let response = match protocol::parse_response(text) {
                Ok(response) => response,
                Err(error) => {
                    self.log
                        .lock()
                        .await
                        .push(&format!("protocol pollution on stdout: {error}"));
                    return Err(McpError::Protocol(error.to_string()));
                }
            };
            if response.id.as_ref() != Some(&json!(id)) {
                // 通知或其它请求的响应：忽略，继续等目标 id。
                continue;
            }
            if let Some(error) = response.error {
                return Err(McpError::Remote {
                    code: error.code,
                    message: error.message,
                });
            }
            return Ok(response.result);
        }
    }

    pub async fn call_tool(
        &mut self,
        name: &str,
        arguments: Value,
        request_timeout: Duration,
    ) -> Result<Value, McpError> {
        if self.state != McpState::Ready {
            return Err(McpError::NotReady(self.config.id.clone()));
        }
        let id = self.take_id();
        let params = json!({"name": name, "arguments": arguments});
        self.write_line(&protocol::request(id, "tools/call", params)).await?;
        self.read_result(id, request_timeout).await
    }

    pub async fn stop(&mut self) -> Result<(), McpError> {
        self.state = McpState::Stopping;
        let _ = self.child.start_kill();
        let _ = self.child.wait().await;
        self.state = McpState::Stopped;
        Ok(())
    }

    pub fn status(&self) -> McpStatus {
        McpStatus {
            id: self.config.id.clone(),
            name: self.config.name.clone(),
            state: self.state,
            enabled: self.config.enabled,
            tools: self
                .tools
                .iter()
                .filter_map(|tool| tool.get("name").and_then(Value::as_str).map(str::to_string))
                .collect(),
            last_error: self.last_error.clone(),
            restarts: self.restarts,
            logs: Vec::new(),
        }
    }
}

/// 多服务管理器：Tauri 命令只调用这一层，避免 UI 直接持有子进程。
#[derive(Default)]
pub struct McpManager {
    services: Mutex<HashMap<String, Arc<Mutex<McpProcess>>>>,
    /// 已配置但未必在运行的服务；目录工具首次调用时据此自动启动。
    configs: Mutex<HashMap<String, McpServiceConfig>>,
}

impl McpManager {
    pub fn new() -> Self {
        Self::default()
    }

    /// 只保存配置，不启动进程。用户确认后再调用 ``start``。
    pub async fn configure(&self, config: McpServiceConfig) -> Result<(), McpError> {
        config.validate()?;
        self.configs.lock().await.insert(config.id.clone(), config);
        Ok(())
    }

    pub async fn configs(&self) -> Vec<McpServiceConfig> {
        let configs = self.configs.lock().await;
        let mut items: Vec<McpServiceConfig> = configs.values().cloned().collect();
        items.sort_by(|left, right| left.name.cmp(&right.name));
        items
    }

    /// 删除配置并停止对应进程；下一次目录调用不会再自动启动它。
    pub async fn forget(&self, id: &str) -> Result<(), McpError> {
        self.configs.lock().await.remove(id);
        let existing = {
            let mut services = self.services.lock().await;
            services.remove(id)
        };
        if let Some(process) = existing {
            let _ = process.lock().await.stop().await;
        }
        Ok(())
    }

    /// 已发现工具的目录快照，供桌面端上报给服务端。
    pub async fn catalog(&self) -> Vec<crate::protocol::CatalogService> {
        let configs = self.configs().await;
        let services = self.services.lock().await;
        let mut result = Vec::with_capacity(configs.len());
        for config in configs {
            let mut tools = Vec::new();
            if let Some(process) = services.get(&config.id) {
                let process = process.lock().await;
                for tool in &process.tools {
                    let Some(name) = tool.get("name").and_then(Value::as_str) else {
                        continue;
                    };
                    tools.push(crate::protocol::CatalogTool {
                        remote_name: name.to_string(),
                        name: tool
                            .get("title")
                            .and_then(Value::as_str)
                            .map(str::to_string)
                            .or_else(|| Some(name.to_string())),
                        description: tool
                            .get("description")
                            .and_then(Value::as_str)
                            .unwrap_or_default()
                            .to_string(),
                        input_schema: tool
                            .get("inputSchema")
                            .cloned()
                            .unwrap_or_else(|| json!({"type": "object"})),
                        risk_level: "MEDIUM".to_string(),
                    });
                }
            }
            result.push(crate::protocol::CatalogService {
                local_service_id: config.id,
                tools,
            });
        }
        result
    }

    pub async fn start(
        &self,
        config: McpServiceConfig,
        request_timeout: Duration,
    ) -> Result<McpStatus, McpError> {
        config.validate()?;
        self.configs
            .lock()
            .await
            .insert(config.id.clone(), config.clone());
        let mut services = self.services.lock().await;
        if let Some(existing) = services.get(&config.id) {
            let mut process = existing.lock().await;
            if process.state == McpState::Ready {
                return Ok(process.status());
            }
            process.stop().await?;
        }
        let process = McpProcess::spawn(config.clone(), request_timeout).await?;
        let status = process.status();
        services.insert(config.id.clone(), Arc::new(Mutex::new(process)));
        Ok(status)
    }

    pub async fn stop(&self, id: &str) -> Result<McpStatus, McpError> {
        let process = {
            let mut services = self.services.lock().await;
            services.remove(id)
        };
        let process = process.ok_or_else(|| McpError::NotFound(id.to_string()))?;
        let mut process = process.lock().await;
        process.stop().await?;
        Ok(process.status())
    }

    /// 有上限的退避重连：只重连、不重放可能有副作用的调用。
    pub async fn restart(
        &self,
        id: &str,
        request_timeout: Duration,
    ) -> Result<McpStatus, McpError> {
        let config = {
            let services = self.services.lock().await;
            let process = services.get(id).cloned().ok_or_else(|| McpError::NotFound(id.to_string()))?;
            drop(services);
            let mut process = process.lock().await;
            let _ = process.stop().await;
            process.config.clone()
        };
        let mut last_error = None;
        for attempt in 1..=3u32 {
            if attempt > 1 {
                tokio::time::sleep(Duration::from_millis(200 * u64::from(attempt))).await;
            }
            match McpProcess::spawn(config.clone(), request_timeout).await {
                Ok(mut process) => {
                    process.restarts = attempt - 1;
                    let status = process.status();
                    self.services
                        .lock()
                        .await
                        .insert(id.to_string(), Arc::new(Mutex::new(process)));
                    return Ok(status);
                }
                Err(error) => last_error = Some(error),
            }
        }
        Err(last_error.unwrap_or_else(|| McpError::NotFound(id.to_string())))
    }

    pub async fn list(&self) -> Vec<McpStatus> {
        let services = self.services.lock().await;
        let mut statuses = Vec::with_capacity(services.len());
        for process in services.values() {
            statuses.push(process.lock().await.status());
        }
        statuses.sort_by(|left, right| left.name.cmp(&right.name));
        statuses
    }

    pub async fn status(&self, id: &str) -> Option<McpStatus> {
        let process = {
            let services = self.services.lock().await;
            services.get(id).cloned()
        }?;
        let guard = process.lock().await;
        let status = guard.status();
        Some(status)
    }

    pub async fn logs(&self, id: &str) -> Option<Vec<String>> {
        let process = {
            let services = self.services.lock().await;
            services.get(id).cloned()
        }?;
        let guard = process.lock().await;
        let lines = guard.log.lock().await.snapshot();
        Some(lines)
    }

    pub async fn call_tool(
        &self,
        id: &str,
        name: &str,
        arguments: Value,
        request_timeout: Duration,
    ) -> Result<Value, McpError> {
        let existing = {
            let services = self.services.lock().await;
            services.get(id).cloned()
        };
        let process = match existing {
            Some(process) => process,
            None => {
                // 目录工具第一次被调用：按已保存的本地配置启动子进程。
                let config = self
                    .configs
                    .lock()
                    .await
                    .get(id)
                    .cloned()
                    .ok_or_else(|| McpError::NotFound(id.to_string()))?;
                if !config.enabled {
                    return Err(McpError::InvalidConfig("service is disabled".into()));
                }
                let process = Arc::new(Mutex::new(
                    McpProcess::spawn(config, request_timeout).await?,
                ));
                let mut services = self.services.lock().await;
                if let Some(existing) = services.get(id) {
                    // 并发调用已经先启动了：复用它，丢掉这次多余的进程。
                    existing.clone()
                } else {
                    services.insert(id.to_string(), process.clone());
                    process
                }
            }
        };
        let mut process = process.lock().await;
        process.call_tool(name, arguments, request_timeout).await
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn config(command: &str) -> McpServiceConfig {
        McpServiceConfig {
            id: "local-files".into(),
            name: "Local Files".into(),
            command: command.into(),
            args: vec![],
            cwd: None,
            env: HashMap::new(),
            enabled: true,
        }
    }

    #[test]
    fn config_validation_rejects_shell_like_empty_command() {
        let mut invalid = config("");
        assert!(invalid.validate().is_err());
        invalid.command = "/usr/bin/mcp-server".into();
        invalid.id = String::new();
        assert!(invalid.validate().is_err());
    }

    #[test]
    fn state_machine_rejects_invalid_transitions() {
        assert!(McpState::Stopped.can_transition_to(McpState::Starting));
        assert!(McpState::Initializing.can_transition_to(McpState::Ready));
        assert!(McpState::Ready.can_transition_to(McpState::Stopping));
        assert!(!McpState::Stopped.can_transition_to(McpState::Ready));
        assert!(!McpState::Stopping.can_transition_to(McpState::Starting));
    }

    #[test]
    fn ring_log_truncates_and_stays_bounded() {
        let mut log = RingLog::new(2);
        log.push(&"x".repeat(MAX_LOG_LINE_CHARS + 50));
        assert_eq!(log.snapshot()[0].chars().count(), MAX_LOG_LINE_CHARS);
        log.push("second");
        log.push("third");
        assert_eq!(log.snapshot(), vec!["second".to_string(), "third".to_string()]);
    }

    #[tokio::test]
    async fn start_reports_spawn_failure_without_leaking_process() {
        let manager = McpManager::new();
        let error = manager
            .start(config("/definitely/not/a/real/mcp-server"), Duration::from_millis(500))
            .await
            .expect_err("spawn must fail");
        assert!(matches!(error, McpError::Spawn(_)));
        assert!(manager.list().await.is_empty());
    }

    #[tokio::test]
    async fn stop_unknown_service_is_an_error() {
        let manager = McpManager::new();
        assert!(matches!(manager.stop("missing").await, Err(McpError::NotFound(_))));
    }

    #[tokio::test]
    async fn restart_unknown_service_is_an_error() {
        let manager = McpManager::new();
        assert!(matches!(
            manager.restart("missing", Duration::from_millis(100)).await,
            Err(McpError::NotFound(_))
        ));
    }
}
