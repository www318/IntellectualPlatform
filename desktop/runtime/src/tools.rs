//! 本地工具。
//!
//! 默认只有两个只读工具：`local_read_file` 与 `local_list_dir`。
//! `local_run_command` 是显式授权的受控命令执行：设备必须先在服务端获得该能力，
//! 且每次调用都要经过用户的工具审批；运行时负责工作目录、超时、输出上限和
//! 环境变量清理，审批本身不在这里做。
//!
//! 所有文件路径都必须经过 [`Workspace::resolve`]；命令的起始目录固定为工作区，
//! 但命令本身以用户的操作系统权限运行，这一点会在审批界面明确提示。

use std::fs;
use std::path::Path;
use std::process::Stdio;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use thiserror::Error;
use tokio::io::{AsyncRead, AsyncReadExt};
use tokio::process::Command;
use tokio::time::timeout;

use crate::computer_use;
use crate::workspace::{Workspace, WorkspaceError};

pub const LOCAL_READ_FILE: &str = "local_read_file";
pub const LOCAL_LIST_DIR: &str = "local_list_dir";
pub const LOCAL_RUN_COMMAND: &str = "local_run_command";

/// 命令文本的硬上限，避免把超大脚本塞进一帧。
const MAX_COMMAND_BYTES: usize = 8 * 1024;

/// 本运行时对服务端声明的能力。握手时只报这些，服务端还会与已授权能力取交集。
/// Computer Use 只在真正实现的平台上出现，避免把不可用的工具报给服务端。
pub fn capabilities() -> Vec<&'static str> {
    let mut names = vec![LOCAL_READ_FILE, LOCAL_LIST_DIR, LOCAL_RUN_COMMAND];
    names.extend(computer_use::capabilities());
    names
}

/// 单次调用的资源上限。取值比服务端 `IPX_TOOL_MAX_RESULT_BYTES` 小，避免
/// "读到了但发不出去"——超限的帧在服务端会被直接判错断开。
#[derive(Debug, Clone, Copy)]
pub struct Limits {
    pub max_bytes: u64,
    pub max_entries: usize,
    /// 命令 stdout / stderr 各自保留的字节数。
    pub max_output_bytes: usize,
    /// 单条命令允许运行的最长时间。
    pub max_command_ms: u64,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            max_bytes: 256 * 1024,
            max_entries: 200,
            max_output_bytes: 64 * 1024,
            max_command_ms: 25_000,
        }
    }
}

#[derive(Debug, Error)]
pub enum ToolError {
    #[error("tool '{0}' is not supported by this runtime")]
    UnsupportedTool(String),
    #[error("argument 'path' is required")]
    MissingPath,
    #[error("argument 'command' is required")]
    MissingCommand,
    #[error("command is longer than {MAX_COMMAND_BYTES} bytes")]
    CommandTooLong,
    #[error("'{0}' is a directory, not a file")]
    NotAFile(String),
    #[error("'{0}' is not a directory")]
    NotADirectory(String),
    #[error("'{path}' is {size} bytes, above the {limit} byte limit")]
    TooLarge { path: String, size: u64, limit: u64 },
    #[error("'{0}' is not valid utf-8 text")]
    NotText(String),
    #[error("argument is invalid: {0}")]
    InvalidArgument(String),
    #[error("computer use is not available on this platform")]
    UnsupportedPlatform,
    #[error("{0}")]
    Computer(String),
    #[error("could not run the command: {0}")]
    Command(String),
    #[error("tool task failed: {0}")]
    Internal(String),
    #[error(transparent)]
    Workspace(#[from] WorkspaceError),
    #[error("could not access '{path}': {source}")]
    Io {
        path: String,
        #[source]
        source: std::io::Error,
    },
}

pub fn execute(
    workspace: &Workspace,
    tool: &str,
    arguments: &Value,
    limits: &Limits,
) -> Result<Value, ToolError> {
    match tool {
        LOCAL_READ_FILE => read_file(workspace, arguments, limits),
        LOCAL_LIST_DIR => list_dir(workspace, arguments, limits),
        _ if computer_use::is_computer_tool(tool) => computer_use::execute(tool, arguments),
        other => Err(ToolError::UnsupportedTool(other.to_string())),
    }
}

/// 设备通道的统一入口：命令必须异步执行，其余文件工具仍走阻塞池。
pub async fn execute_async(
    workspace: &Workspace,
    tool: &str,
    arguments: &Value,
    limits: &Limits,
) -> Result<Value, ToolError> {
    if tool == LOCAL_RUN_COMMAND {
        return run_command(workspace, arguments, limits).await;
    }
    if computer_use::is_computer_tool(tool) {
        let tool = tool.to_string();
        let arguments = arguments.clone();
        return tokio::task::spawn_blocking(move || computer_use::execute(&tool, &arguments))
            .await
            .map_err(|error| ToolError::Internal(error.to_string()))?;
    }
    let workspace = workspace.clone();
    let tool = tool.to_string();
    let arguments = arguments.clone();
    let limits = *limits;
    tokio::task::spawn_blocking(move || execute(&workspace, &tool, &arguments, &limits))
        .await
        .map_err(|error| ToolError::Internal(error.to_string()))?
}

fn read_file(
    workspace: &Workspace,
    arguments: &Value,
    limits: &Limits,
) -> Result<Value, ToolError> {
    let requested = arguments
        .get("path")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|path| !path.is_empty())
        .ok_or(ToolError::MissingPath)?;
    let path = workspace.resolve(requested)?;

    let metadata = fs::metadata(&path).map_err(|source| io_error(&path, source))?;
    if !metadata.is_file() {
        return Err(ToolError::NotAFile(requested.to_string()));
    }
    if metadata.len() > limits.max_bytes {
        return Err(ToolError::TooLarge {
            path: requested.to_string(),
            size: metadata.len(),
            limit: limits.max_bytes,
        });
    }

    let bytes = fs::read(&path).map_err(|source| io_error(&path, source))?;
    // 读取期间文件可能被追加：以真正读到的长度为准再判一次。
    if bytes.len() as u64 > limits.max_bytes {
        return Err(ToolError::TooLarge {
            path: requested.to_string(),
            size: bytes.len() as u64,
            limit: limits.max_bytes,
        });
    }
    let content =
        String::from_utf8(bytes).map_err(|_| ToolError::NotText(requested.to_string()))?;
    Ok(json!({
        "path": workspace.display_path(&path),
        "bytes": content.len(),
        "content": content,
    }))
}

fn list_dir(workspace: &Workspace, arguments: &Value, limits: &Limits) -> Result<Value, ToolError> {
    let requested = arguments
        .get("path")
        .and_then(Value::as_str)
        .map(str::trim)
        .unwrap_or_default();
    let path = workspace.resolve(requested)?;

    let metadata = fs::metadata(&path).map_err(|source| io_error(&path, source))?;
    if !metadata.is_dir() {
        return Err(ToolError::NotADirectory(requested.to_string()));
    }

    let mut entries: Vec<(String, &'static str, Option<u64>)> = Vec::new();
    let reader = fs::read_dir(&path).map_err(|source| io_error(&path, source))?;
    for item in reader {
        // 单个条目读不到（权限、竞态删除）不该让整次调用失败。
        let Ok(item) = item else { continue };
        // file_type() 用的是 symlink_metadata：符号链接按链接本身报告，
        // 不会跟着它走到工作区外面去。
        let Ok(file_type) = item.file_type() else {
            continue;
        };
        let kind = if file_type.is_file() {
            "file"
        } else if file_type.is_dir() {
            "dir"
        } else if file_type.is_symlink() {
            "symlink"
        } else {
            "other"
        };
        let size = if file_type.is_file() {
            item.metadata().ok().map(|meta| meta.len())
        } else {
            None
        };
        entries.push((item.file_name().to_string_lossy().to_string(), kind, size));
    }

    entries.sort_by(|left, right| left.0.cmp(&right.0));
    let total = entries.len();
    let truncated = total > limits.max_entries;
    entries.truncate(limits.max_entries);

    let items: Vec<Value> = entries
        .iter()
        .map(|(name, kind, size)| json!({"name": name, "kind": kind, "size": size}))
        .collect();
    Ok(json!({
        "path": workspace.display_path(&path),
        "count": total,
        "truncated": truncated,
        "entries": items,
    }))
}

async fn run_command(
    workspace: &Workspace,
    arguments: &Value,
    limits: &Limits,
) -> Result<Value, ToolError> {
    let command = arguments
        .get("command")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|command| !command.is_empty())
        .ok_or(ToolError::MissingCommand)?;
    if command.len() > MAX_COMMAND_BYTES || command.contains('\0') {
        return Err(ToolError::CommandTooLong);
    }

    // 服务端的步骤超时通常比这里更短；运行时先到点，才能把结构化结果送回，
    // 而不是让整次调用被网关判定超时。
    let ceiling = limits.max_command_ms.max(1_000);
    let requested = arguments
        .get("timeout_ms")
        .and_then(Value::as_u64)
        .unwrap_or(ceiling);
    let timeout_ms = requested.clamp(1_000, ceiling);

    let cwd = workspace.root().to_path_buf();
    let mut process = if cfg!(windows) {
        let mut process = Command::new("cmd");
        process.arg("/C").arg(command);
        process
    } else {
        let mut process = Command::new("sh");
        process.arg("-c").arg(command);
        process
    };
    process
        .current_dir(&cwd)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        // 超时分支会主动 kill；kill_on_drop 再兜住任务被丢弃的情况。
        .kill_on_drop(true);
    sanitize_environment(&mut process);

    let started = Instant::now();
    let mut child = process
        .spawn()
        .map_err(|error| ToolError::Command(error.to_string()))?;
    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| ToolError::Command("stdout is unavailable".to_string()))?;
    let stderr = child
        .stderr
        .take()
        .ok_or_else(|| ToolError::Command("stderr is unavailable".to_string()))?;
    let cap = limits.max_output_bytes;
    let stdout_task = tokio::spawn(read_capped(stdout, cap));
    let stderr_task = tokio::spawn(read_capped(stderr, cap));

    let waited = timeout(Duration::from_millis(timeout_ms), child.wait()).await;
    let (status, timed_out) = match waited {
        Ok(Ok(status)) => (Some(status), false),
        Ok(Err(error)) => return Err(ToolError::Command(error.to_string())),
        Err(_) => {
            let _ = child.start_kill();
            let _ = child.wait().await;
            (None, true)
        }
    };

    let (stdout_bytes, stdout_truncated) = join_reader(stdout_task).await?;
    let (stderr_bytes, stderr_truncated) = join_reader(stderr_task).await?;
    let duration_ms = started.elapsed().as_millis() as u64;
    let display_cwd = workspace.display_path(workspace.root());
    Ok(json!({
        "command": command,
        "cwd": if display_cwd.is_empty() { ".".to_string() } else { display_cwd },
        "exit_code": status.and_then(|status| status.code()),
        "ok": status.map(|status| status.success()).unwrap_or(false),
        "timed_out": timed_out,
        "timeout_ms": timeout_ms,
        "duration_ms": duration_ms,
        "stdout": String::from_utf8_lossy(&stdout_bytes),
        "stderr": String::from_utf8_lossy(&stderr_bytes),
        "stdout_truncated": stdout_truncated,
        "stderr_truncated": stderr_truncated,
    }))
}

async fn read_capped<R>(mut reader: R, cap: usize) -> std::io::Result<(Vec<u8>, bool)>
where
    R: AsyncRead + Unpin,
{
    let mut kept = Vec::new();
    let mut buffer = [0u8; 8192];
    let mut truncated = false;
    loop {
        let read = reader.read(&mut buffer).await?;
        if read == 0 {
            break;
        }
        if kept.len() < cap {
            let take = (cap - kept.len()).min(read);
            kept.extend_from_slice(&buffer[..take]);
            if take < read {
                truncated = true;
            }
        } else {
            // 继续把管道读空，避免子进程因写满 stdout 而卡住。
            truncated = true;
        }
    }
    Ok((kept, truncated))
}

async fn join_reader(
    task: tokio::task::JoinHandle<std::io::Result<(Vec<u8>, bool)>>,
) -> Result<(Vec<u8>, bool), ToolError> {
    let outcome = task
        .await
        .map_err(|error| ToolError::Internal(error.to_string()))?;
    outcome.map_err(|error| ToolError::Command(error.to_string()))
}

/// 不把服务端/运行时的凭据带进用户命令。命令仍以用户权限运行，审批是主要闸门；
/// 这里只做最小化的环境隔离，避免无意中把设备令牌、模型密钥交给子进程。
fn sanitize_environment(process: &mut Command) {
    const MARKERS: [&str; 8] = [
        "TOKEN",
        "SECRET",
        "PASSWORD",
        "API_KEY",
        "PRIVATE_KEY",
        "CREDENTIAL",
        "AUTH",
        "SESSION",
    ];
    for (key, _) in std::env::vars() {
        let upper = key.to_ascii_uppercase();
        if upper.starts_with("IPX_") || MARKERS.iter().any(|marker| upper.contains(marker)) {
            process.env_remove(&key);
        }
    }
}

fn io_error(path: &Path, source: std::io::Error) -> ToolError {
    ToolError::Io {
        path: path.display().to_string(),
        source,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn setup() -> (tempfile::TempDir, Workspace) {
        let dir = tempfile::tempdir().unwrap();
        fs::create_dir(dir.path().join("sub")).unwrap();
        fs::write(dir.path().join("notes.md"), "# 周报\n完成度 80%").unwrap();
        fs::write(dir.path().join("sub/inner.txt"), "inner").unwrap();
        let workspace = Workspace::open(dir.path()).unwrap();
        (dir, workspace)
    }

    #[test]
    fn reads_a_text_file() {
        let (_dir, workspace) = setup();
        let result = execute(
            &workspace,
            LOCAL_READ_FILE,
            &json!({"path": "notes.md"}),
            &Limits::default(),
        )
        .unwrap();
        assert_eq!(result["path"], json!("notes.md"));
        assert_eq!(result["content"], json!("# 周报\n完成度 80%"));
        assert_eq!(result["bytes"], json!("# 周报\n完成度 80%".len()));
    }

    #[test]
    fn refuses_to_escape_the_workspace() {
        let (_dir, workspace) = setup();
        for path in ["../secret", "/etc/passwd"] {
            let error = execute(
                &workspace,
                LOCAL_READ_FILE,
                &json!({"path": path}),
                &Limits::default(),
            )
            .unwrap_err();
            assert!(
                matches!(error, ToolError::Workspace(_)),
                "{path} produced {error}"
            );
        }
    }

    #[test]
    fn requires_a_path_for_read() {
        let (_dir, workspace) = setup();
        assert!(matches!(
            execute(&workspace, LOCAL_READ_FILE, &json!({}), &Limits::default()).unwrap_err(),
            ToolError::MissingPath
        ));
    }

    #[test]
    fn reports_a_directory_as_not_a_file() {
        let (_dir, workspace) = setup();
        assert!(matches!(
            execute(
                &workspace,
                LOCAL_READ_FILE,
                &json!({"path": "sub"}),
                &Limits::default()
            )
            .unwrap_err(),
            ToolError::NotAFile(_)
        ));
    }

    #[test]
    fn enforces_the_byte_budget() {
        let (_dir, workspace) = setup();
        let limits = Limits {
            max_bytes: 4,
            ..Limits::default()
        };
        assert!(matches!(
            execute(
                &workspace,
                LOCAL_READ_FILE,
                &json!({"path": "notes.md"}),
                &limits
            )
            .unwrap_err(),
            ToolError::TooLarge { .. }
        ));
    }

    #[test]
    fn rejects_binary_content() {
        let (dir, workspace) = setup();
        fs::write(dir.path().join("blob.bin"), [0xff, 0xfe, 0x00, 0x01]).unwrap();
        assert!(matches!(
            execute(
                &workspace,
                LOCAL_READ_FILE,
                &json!({"path": "blob.bin"}),
                &Limits::default()
            )
            .unwrap_err(),
            ToolError::NotText(_)
        ));
    }

    #[test]
    fn lists_the_root_by_default() {
        let (_dir, workspace) = setup();
        let result = execute(&workspace, LOCAL_LIST_DIR, &json!({}), &Limits::default()).unwrap();
        assert_eq!(result["path"], json!(""));
        assert_eq!(result["count"], json!(2));
        assert_eq!(result["truncated"], json!(false));
        let entries = result["entries"].as_array().unwrap();
        assert_eq!(entries[0]["name"], json!("notes.md"));
        assert_eq!(entries[0]["kind"], json!("file"));
        assert_eq!(entries[0]["size"], json!("# 周报\n完成度 80%".len()));
        assert_eq!(entries[1]["name"], json!("sub"));
        assert_eq!(entries[1]["kind"], json!("dir"));
        assert_eq!(entries[1]["size"], Value::Null);
    }

    #[test]
    fn truncates_a_large_directory_and_says_so() {
        let (dir, workspace) = setup();
        for index in 0..10 {
            fs::write(dir.path().join(format!("f{index:02}.txt")), "x").unwrap();
        }
        let limits = Limits {
            max_entries: 3,
            ..Limits::default()
        };
        let result = execute(&workspace, LOCAL_LIST_DIR, &json!({}), &limits).unwrap();
        // 10 个新文件 + setup 里的 notes.md 与 sub
        assert_eq!(result["count"], json!(12));
        assert_eq!(result["truncated"], json!(true));
        assert_eq!(result["entries"].as_array().unwrap().len(), 3);
    }

    #[test]
    fn reports_a_file_when_asked_to_list_it() {
        let (_dir, workspace) = setup();
        assert!(matches!(
            execute(
                &workspace,
                LOCAL_LIST_DIR,
                &json!({"path": "notes.md"}),
                &Limits::default()
            )
            .unwrap_err(),
            ToolError::NotADirectory(_)
        ));
    }

    #[test]
    fn refuses_an_unknown_tool() {
        let (_dir, workspace) = setup();
        assert!(matches!(
            execute(
                &workspace,
                "local_write_file",
                &json!({}),
                &Limits::default()
            )
            .unwrap_err(),
            ToolError::UnsupportedTool(_)
        ));
    }

    #[test]
    fn declares_read_and_opt_in_command_capabilities() {
        let names = capabilities();
        assert_eq!(
            &names[..3],
            &[LOCAL_READ_FILE, LOCAL_LIST_DIR, LOCAL_RUN_COMMAND]
        );
        #[cfg(not(target_os = "macos"))]
        assert_eq!(names.len(), 3);
        #[cfg(target_os = "macos")]
        assert_eq!(names.len(), 10);
    }

    #[tokio::test]
    async fn requires_a_command() {
        let (_dir, workspace) = setup();
        assert!(matches!(
            execute_async(
                &workspace,
                LOCAL_RUN_COMMAND,
                &json!({}),
                &Limits::default()
            )
            .await
            .unwrap_err(),
            ToolError::MissingCommand
        ));
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn runs_a_command_in_the_workspace() {
        let (_dir, workspace) = setup();
        let result = execute_async(
            &workspace,
            LOCAL_RUN_COMMAND,
            &json!({"command": "printf hello"}),
            &Limits::default(),
        )
        .await
        .unwrap();
        assert_eq!(result["stdout"], json!("hello"));
        assert_eq!(result["exit_code"], json!(0));
        assert_eq!(result["ok"], json!(true));
        assert_eq!(result["timed_out"], json!(false));
        assert_eq!(result["cwd"], json!("."));
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn reports_a_non_zero_exit_code() {
        let (_dir, workspace) = setup();
        let result = execute_async(
            &workspace,
            LOCAL_RUN_COMMAND,
            &json!({"command": "exit 3"}),
            &Limits::default(),
        )
        .await
        .unwrap();
        assert_eq!(result["exit_code"], json!(3));
        assert_eq!(result["ok"], json!(false));
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn truncates_command_output() {
        let (_dir, workspace) = setup();
        let limits = Limits {
            max_output_bytes: 5,
            ..Limits::default()
        };
        let result = execute_async(
            &workspace,
            LOCAL_RUN_COMMAND,
            &json!({"command": "printf 0123456789"}),
            &limits,
        )
        .await
        .unwrap();
        assert_eq!(result["stdout"], json!("01234"));
        assert_eq!(result["stdout_truncated"], json!(true));
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn stops_a_command_at_the_deadline() {
        let (_dir, workspace) = setup();
        let result = execute_async(
            &workspace,
            LOCAL_RUN_COMMAND,
            &json!({"command": "sleep 2", "timeout_ms": 1000}),
            &Limits::default(),
        )
        .await
        .unwrap();
        assert_eq!(result["timed_out"], json!(true));
        assert_eq!(result["ok"], json!(false));
        assert_eq!(result["exit_code"], Value::Null);
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn does_not_pass_runtime_secrets_to_the_command() {
        let (_dir, workspace) = setup();
        std::env::set_var("IPX_TEST_SECRET", "hidden");
        let result = execute_async(
            &workspace,
            LOCAL_RUN_COMMAND,
            &json!({"command": "printf %s \"$IPX_TEST_SECRET\""}),
            &Limits::default(),
        )
        .await
        .unwrap();
        std::env::remove_var("IPX_TEST_SECRET");
        assert_eq!(result["stdout"], json!(""));
    }
}
