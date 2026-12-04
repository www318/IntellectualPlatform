//! 本地终端：PTY + Tauri 事件流。
//!
//! 会话只能开在当前打开的工作区目录内。终端输入由界面直接写入 PTY，
//! 不经过设备通道，也不允许服务端 Agent 调用。

use std::collections::{HashMap, VecDeque};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex as StdMutex};

use base64::engine::general_purpose::STANDARD as BASE64;
use base64::Engine;
use portable_pty::{native_pty_system, Child, CommandBuilder, MasterPty, PtySize};
use serde::Serialize;
use serde_json::json;
use tauri::{AppHandle, Emitter, State};
use tokio::sync::Mutex;

use crate::workspace::WorkspaceState;
use ipx_local_runtime::Workspace;

const MAX_WRITE_BYTES: usize = 64 * 1024;
const MAX_ID_LEN: usize = 64;
const MAX_SCROLLBACK_BYTES: usize = 512 * 1024;
/// 一次 IPC 事件最多携带的输出；仅在 PTY 有积压时才合并多块。
const MAX_OUTPUT_BATCH_BYTES: usize = 64 * 1024;

fn emit_output(app: &AppHandle, id: &str, sequence: u64, bytes: &[u8]) -> bool {
    app.emit(
        "terminal-output",
        json!({ "id": id, "sequence": sequence, "data": BASE64.encode(bytes) }),
    )
    .is_ok()
}

#[derive(Default)]
pub struct TerminalState {
    sessions: Mutex<HashMap<String, Session>>,
}

struct Session {
    master: Box<dyn MasterPty + Send>,
    writer: StdMutex<Box<dyn Write + Send>>,
    child: StdMutex<Box<dyn Child + Send + Sync>>,
    shell: String,
    cwd: String,
    output: Arc<StdMutex<OutputBuffer>>,
    sequence: Arc<AtomicU64>,
    alive: Arc<AtomicBool>,
    agent_run_id: Option<String>,
}

#[derive(Default)]
struct OutputBuffer {
    chunks: VecDeque<(u64, Vec<u8>)>,
    bytes: usize,
}

impl OutputBuffer {
    fn push(&mut self, sequence: u64, bytes: &[u8]) {
        self.chunks.push_back((sequence, bytes.to_vec()));
        self.bytes += bytes.len();
        while self.bytes > MAX_SCROLLBACK_BYTES && self.chunks.len() > 1 {
            if let Some((_, removed)) = self.chunks.pop_front() {
                self.bytes = self.bytes.saturating_sub(removed.len());
            }
        }
    }
}

#[derive(Debug, Serialize)]
pub struct TerminalInfo {
    pub shell: String,
    pub cwd: String,
}

#[derive(Debug, Serialize)]
pub struct TerminalSessionInfo {
    pub id: String,
    pub shell: String,
    pub cwd: String,
    pub alive: bool,
    pub sequence: u64,
    pub output: Vec<String>,
    pub agent_run_id: Option<String>,
}

fn valid_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= MAX_ID_LEN
        && id.chars().all(|character| {
            character.is_ascii_alphanumeric() || character == '-' || character == '_'
        })
}

fn shell_program() -> String {
    if let Ok(shell) = std::env::var("SHELL") {
        if Path::new(&shell).exists() {
            return shell;
        }
    }
    if cfg!(windows) {
        "powershell.exe".to_string()
    } else {
        "/bin/sh".to_string()
    }
}

fn resolve_cwd(workspace: &Workspace, cwd: &str) -> Result<PathBuf, String> {
    let directory = if cwd.trim().is_empty() {
        workspace.root().to_path_buf()
    } else {
        workspace.resolve(cwd).map_err(|error| error.to_string())?
    };
    if !directory.is_dir() {
        return Err("终端工作目录不是文件夹".to_string());
    }
    Ok(directory)
}

/// `npm run tauri dev` 会把 npm 配置注入进程环境（如 npm_config_prefix），
/// 终端继承后 nvm 之类的 shell 初始化会报错，启动 shell 前统一清除。
fn is_npm_injected(key: &str) -> bool {
    key.starts_with("npm_config_")
        || key.starts_with("npm_lifecycle_")
        || key.starts_with("npm_package_")
}

fn spawn_session(
    app: AppHandle,
    id: String,
    directory: PathBuf,
    rows: u16,
    cols: u16,
) -> Result<(Session, String), String> {
    let pair = native_pty_system()
        .openpty(PtySize {
            rows: rows.clamp(2, 300),
            cols: cols.clamp(2, 500),
            pixel_width: 0,
            pixel_height: 0,
        })
        .map_err(|error| format!("无法创建 PTY：{error}"))?;

    let shell = shell_program();
    let mut command = CommandBuilder::new(&shell);
    command.cwd(&directory);
    command.env("TERM", "xterm-256color");
    command.env("COLORTERM", "truecolor");
    command.env("TERM_PROGRAM", "Pegasus");
    // 子进程继承当前用户环境，但不让 git 之类在终端里等待交互输入凭据。
    command.env("GIT_TERMINAL_PROMPT", "0");
    // 清除 `npm run tauri dev` 注入的变量，避免污染用户 shell 环境。
    for (key, _) in std::env::vars() {
        if is_npm_injected(&key) {
            command.env_remove(&key);
        }
    }

    let child = pair
        .slave
        .spawn_command(command)
        .map_err(|error| format!("无法启动 {shell}：{error}"))?;
    drop(pair.slave);

    let mut reader = pair
        .master
        .try_clone_reader()
        .map_err(|error| format!("无法读取终端输出：{error}"))?;
    let writer = pair
        .master
        .take_writer()
        .map_err(|error| format!("无法写入终端：{error}"))?;

    let output_app = app.clone();
    let output_id = id.clone();
    let output_buffer = Arc::new(StdMutex::new(OutputBuffer::default()));
    let output_sequence = Arc::new(AtomicU64::new(0));
    let alive = Arc::new(AtomicBool::new(true));
    let thread_buffer = Arc::clone(&output_buffer);
    let thread_sequence = Arc::clone(&output_sequence);
    let thread_alive = Arc::clone(&alive);
    std::thread::spawn(move || {
        let mut buffer = [0u8; 8192];
        let mut batch: Vec<u8> = Vec::with_capacity(MAX_OUTPUT_BATCH_BYTES);
        let mut batch_sequence = 0u64;
        loop {
            match reader.read(&mut buffer) {
                Ok(0) => {
                    if !batch.is_empty() {
                        let _ = emit_output(&output_app, &output_id, batch_sequence, &batch);
                    }
                    break;
                }
                Ok(read) => {
                    let sequence = if let Ok(mut output) = thread_buffer.lock() {
                        let sequence = thread_sequence.fetch_add(1, Ordering::Relaxed) + 1;
                        output.push(sequence, &buffer[..read]);
                        sequence
                    } else {
                        thread_sequence.fetch_add(1, Ordering::Relaxed) + 1
                    };
                    batch.extend_from_slice(&buffer[..read]);
                    batch_sequence = sequence;
                    // A short read means the backlog is drained: emit immediately
                    // so interactive output is never delayed waiting for more.
                    if read < buffer.len() || batch.len() >= MAX_OUTPUT_BATCH_BYTES {
                        if !emit_output(&output_app, &output_id, batch_sequence, &batch) {
                            break;
                        }
                        batch.clear();
                    }
                }
                Err(_) => {
                    if !batch.is_empty() {
                        let _ = emit_output(&output_app, &output_id, batch_sequence, &batch);
                    }
                    break;
                }
            }
        }
        thread_alive.store(false, Ordering::Relaxed);
        let _ = output_app.emit("terminal-exit", json!({ "id": output_id, "code": null }));
    });

    let cwd = directory.display().to_string();
    Ok((
        Session {
            master: pair.master,
            writer: StdMutex::new(writer),
            child: StdMutex::new(child),
            shell: shell.clone(),
            cwd: cwd.clone(),
            output: output_buffer,
            sequence: output_sequence,
            alive,
            agent_run_id: None,
        },
        cwd,
    ))
}

impl TerminalState {
    pub async fn close_all(&self) {
        let mut sessions = self.sessions.lock().await;
        for (_, session) in sessions.drain() {
            if let Ok(mut child) = session.child.lock() {
                let _ = child.kill();
            }
        }
    }
}

#[tauri::command]
pub async fn terminal_start(
    app: AppHandle,
    state: State<'_, TerminalState>,
    workspace_state: State<'_, WorkspaceState>,
    id: String,
    cwd: String,
    rows: u16,
    cols: u16,
) -> Result<TerminalInfo, String> {
    if !valid_id(&id) {
        return Err("终端会话 ID 不合法".to_string());
    }
    if state.sessions.lock().await.contains_key(&id) {
        return Err("终端会话已存在".to_string());
    }
    let workspace = workspace_state
        .current_workspace()
        .await
        .ok_or_else(|| "还没有打开工作区".to_string())?;
    let directory = resolve_cwd(&workspace, &cwd)?;

    let session_id = id.clone();
    let session_app = app.clone();
    let (session, directory) = tokio::task::spawn_blocking(move || {
        spawn_session(session_app, session_id, directory, rows, cols)
    })
    .await
    .map_err(|error| format!("终端启动任务失败：{error}"))??;

    let info = TerminalInfo {
        shell: shell_program(),
        cwd: directory,
    };
    crate::workspace::audit(
        &app,
        "terminal.start",
        json!({ "id": &id, "shell": &info.shell, "cwd": &info.cwd }),
    );
    state.sessions.lock().await.insert(id, session);
    Ok(info)
}

#[tauri::command]
pub async fn terminal_list(
    state: State<'_, TerminalState>,
) -> Result<Vec<TerminalSessionInfo>, String> {
    let sessions = state.sessions.lock().await;
    sessions
        .iter()
        .map(|(id, session)| {
            let output = session
                .output
                .lock()
                .map_err(|_| "终端输出缓冲不可用".to_string())?;
            Ok(TerminalSessionInfo {
                id: id.clone(),
                shell: session.shell.clone(),
                cwd: session.cwd.clone(),
                alive: session.alive.load(Ordering::Relaxed),
                sequence: session.sequence.load(Ordering::Relaxed),
                output: output
                    .chunks
                    .iter()
                    .map(|(_, bytes)| BASE64.encode(bytes))
                    .collect(),
                agent_run_id: session.agent_run_id.clone(),
            })
        })
        .collect()
}

#[tauri::command]
pub async fn terminal_bind_run(
    app: AppHandle,
    state: State<'_, TerminalState>,
    id: String,
    agent_run_id: Option<String>,
) -> Result<(), String> {
    let mut sessions = state.sessions.lock().await;
    let session = sessions
        .get_mut(&id)
        .ok_or_else(|| "终端会话不存在".to_string())?;
    if let Some(run_id) = agent_run_id.as_deref() {
        if run_id.trim().is_empty()
            || run_id.len() > 128
            || !run_id
                .chars()
                .all(|ch| ch.is_ascii_alphanumeric() || ch == '-' || ch == '_')
        {
            return Err("Agent Run ID 格式不合法".to_string());
        }
    }
    session.agent_run_id = agent_run_id.clone();
    crate::workspace::audit(
        &app,
        "terminal.bind_run",
        json!({ "id": id, "agent_run_id": agent_run_id }),
    );
    Ok(())
}

#[tauri::command]
pub async fn terminal_write(
    state: State<'_, TerminalState>,
    id: String,
    data: String,
) -> Result<(), String> {
    if data.len() > MAX_WRITE_BYTES {
        return Err("终端输入过长".to_string());
    }
    let sessions = state.sessions.lock().await;
    let session = sessions
        .get(&id)
        .ok_or_else(|| "终端会话不存在".to_string())?;
    let mut writer = session
        .writer
        .lock()
        .map_err(|_| "终端写入锁不可用".to_string())?;
    writer
        .write_all(data.as_bytes())
        .map_err(|error| format!("终端写入失败：{error}"))?;
    writer
        .flush()
        .map_err(|error| format!("终端刷新失败：{error}"))
}

#[tauri::command]
pub async fn terminal_resize(
    state: State<'_, TerminalState>,
    id: String,
    rows: u16,
    cols: u16,
) -> Result<(), String> {
    let sessions = state.sessions.lock().await;
    let session = sessions
        .get(&id)
        .ok_or_else(|| "终端会话不存在".to_string())?;
    session
        .master
        .resize(PtySize {
            rows: rows.clamp(2, 300),
            cols: cols.clamp(2, 500),
            pixel_width: 0,
            pixel_height: 0,
        })
        .map_err(|error| format!("终端缩放失败：{error}"))
}

#[tauri::command]
pub async fn terminal_stop(
    app: AppHandle,
    state: State<'_, TerminalState>,
    id: String,
) -> Result<(), String> {
    let mut sessions = state.sessions.lock().await;
    if let Some(session) = sessions.remove(&id) {
        if let Ok(mut child) = session.child.lock() {
            let _ = child.kill();
        }
        crate::workspace::audit(&app, "terminal.stop", json!({ "id": id }));
    }
    Ok(())
}

#[tauri::command]
pub async fn terminal_stop_all(
    app: AppHandle,
    state: State<'_, TerminalState>,
) -> Result<(), String> {
    let count = state.sessions.lock().await.len();
    state.close_all().await;
    if count > 0 {
        crate::workspace::audit(&app, "terminal.stop_all", json!({ "sessions": count }));
    }
    Ok(())
}

/// 读取系统剪贴板文本，供终端「粘贴」按钮使用。
/// WKWebView 内的 navigator.clipboard.readText 在应用里会被拒绝，
/// 因此按平台调用原生命令。
#[tauri::command]
pub async fn terminal_clipboard_read() -> Result<String, String> {
    let output = if cfg!(target_os = "macos") {
        std::process::Command::new("pbpaste").output()
    } else if cfg!(target_os = "windows") {
        std::process::Command::new("powershell")
            .args(["-NoProfile", "-Command", "Get-Clipboard -Raw"])
            .output()
    } else {
        std::process::Command::new("sh")
            .arg("-c")
            .arg("wl-paste -n 2>/dev/null || xclip -selection clipboard -o 2>/dev/null")
            .output()
    }
    .map_err(|error| format!("读取剪贴板失败：{error}"))?;
    if !output.status.success() {
        return Err(format!("读取剪贴板失败，退出码 {}", output.status));
    }
    Ok(String::from_utf8_lossy(&output.stdout).into_owned())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn terminal_ids_are_restricted_to_safe_characters() {
        assert!(valid_id("3f2c1f8a-95d4-4e2a-9c0e-2d6f5c1b7a44"));
        assert!(valid_id("session_1"));
        assert!(!valid_id(""));
        assert!(!valid_id("../escape"));
        assert!(!valid_id("a/b"));
        assert!(!valid_id(&"x".repeat(MAX_ID_LEN + 1)));
    }

    #[test]
    fn terminal_cwd_must_stay_inside_the_workspace() {
        let directory = tempfile::tempdir().unwrap();
        std::fs::create_dir(directory.path().join("src")).unwrap();
        let workspace = Workspace::open(directory.path()).unwrap();
        assert!(resolve_cwd(&workspace, "").is_ok());
        assert!(resolve_cwd(&workspace, "src").is_ok());
        assert!(resolve_cwd(&workspace, "..").is_err());
        assert!(resolve_cwd(&workspace, "/tmp").is_err());
    }

    #[test]
    fn terminal_does_not_inherit_npm_run_environment() {
        assert!(is_npm_injected("npm_config_prefix"));
        assert!(is_npm_injected("npm_lifecycle_event"));
        assert!(is_npm_injected("npm_package_name"));
        assert!(!is_npm_injected("PATH"));
        assert!(!is_npm_injected("NVM_DIR"));
    }

    #[test]
    fn pty_runs_a_shell_and_returns_output() {
        let pair = native_pty_system()
            .openpty(PtySize {
                rows: 24,
                cols: 80,
                pixel_width: 0,
                pixel_height: 0,
            })
            .unwrap();
        let mut command = CommandBuilder::new("/bin/sh");
        command.arg("-c");
        command.arg("printf ipx-pty-ok");
        let mut child = pair.slave.spawn_command(command).unwrap();
        drop(pair.slave);

        let mut reader = pair.master.try_clone_reader().unwrap();
        let mut output = Vec::new();
        let mut buffer = [0u8; 1024];
        loop {
            match reader.read(&mut buffer) {
                Ok(0) => break,
                Ok(read) => output.extend_from_slice(&buffer[..read]),
                Err(_) => break,
            }
        }
        let _ = child.wait();
        assert!(String::from_utf8_lossy(&output).contains("ipx-pty-ok"));
    }
}
