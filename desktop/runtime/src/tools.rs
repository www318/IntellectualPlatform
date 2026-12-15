//! 本地工具。
//!
//! 默认只有两个只读工具：`local_read_file` 与 `local_list_dir`。
//! `local_run_command` 是显式授权的受控命令执行：设备必须先在服务端获得该能力，
//! 且每次调用都要经过用户的工具审批；运行时负责工作目录、超时、输出上限和
//! 环境变量清理，审批本身不在这里做。
//!
//! 所有文件路径都必须经过 [`Workspace::resolve`]；命令的起始目录固定为工作区。
//! macOS 上命令还会被放进 Seatbelt 沙箱（见 [`crate::sandbox`]）：写操作只允许
//! 落在工作区与临时目录，其它平台仍以用户的操作系统权限运行，审批界面会提示。

use std::collections::BTreeMap;
use std::fs;
use std::path::Path;
use std::process::Stdio;
use std::time::{Duration, Instant, UNIX_EPOCH};

use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use thiserror::Error;
use tokio::io::{AsyncRead, AsyncReadExt};
use tokio::process::Command;
use tokio::time::timeout;

use crate::computer_use;
use crate::sandbox;
use crate::workspace::{Workspace, WorkspaceError};

pub const LOCAL_READ_FILE: &str = "local_read_file";
pub const LOCAL_LIST_DIR: &str = "local_list_dir";
pub const LOCAL_WRITE_FILE: &str = "local_write_file";
pub const LOCAL_APPLY_PATCH: &str = "local_apply_patch";
pub const LOCAL_RUN_COMMAND: &str = "local_run_command";
pub const LOCAL_SEARCH_FILES: &str = "local_search_files";
/// E2E-05d：受控交付专用 git 工具。只在服务端校验过的 Worktree 上下文里可用，
/// 参数一律走 git 参数数组，不经过 shell。
pub const LOCAL_GIT_COMMIT: &str = "local_git_commit";
pub const LOCAL_GIT_MERGE: &str = "local_git_merge";
/// E2E-05e：交付失败恢复与清理。删除与备份还原同样只在 Worktree 上下文可用。
pub const LOCAL_DELETE_FILE: &str = "local_delete_file";
pub const LOCAL_RESTORE_BACKUP: &str = "local_restore_backup";
pub const LOCAL_GIT_CLEANUP: &str = "local_git_cleanup";

/// 命令文本的硬上限，避免把超大脚本塞进一帧。
const MAX_COMMAND_BYTES: usize = 8 * 1024;

/// 文件名搜索的边界：深度、访问条目、返回条数都要有上限。
const MAX_SEARCH_DEPTH: usize = 12;
const MAX_SEARCH_VISITS: usize = 5_000;
const MAX_SEARCH_RESULTS: usize = 100;
/// 依赖/构建目录里的文件对“找项目文件”没有价值，直接跳过。
const SKIP_SEARCH_DIRS: &[&str] = &[
    ".git", ".hg", ".svn", "node_modules", "target", "dist", "build", ".next", ".nuxt",
    ".output", "__pycache__", ".venv", "venv", ".idea", ".cache", "vendor",
];

/// 本运行时对服务端声明的能力。握手时只报这些，服务端还会与已授权能力取交集。
/// Computer Use 只在真正实现的平台上出现，避免把不可用的工具报给服务端。
pub fn capabilities() -> Vec<&'static str> {
    let mut names = vec![
        LOCAL_READ_FILE,
        LOCAL_LIST_DIR,
        LOCAL_SEARCH_FILES,
        LOCAL_WRITE_FILE,
        LOCAL_APPLY_PATCH,
        LOCAL_RUN_COMMAND,
        LOCAL_GIT_COMMIT,
        LOCAL_GIT_MERGE,
        LOCAL_DELETE_FILE,
        LOCAL_RESTORE_BACKUP,
        LOCAL_GIT_CLEANUP,
    ];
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
    #[error("argument 'content' is required")]
    MissingContent,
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
    /// 补丁匹配失败。设备通道把错误序列化成字符串交给模型，所以这里在消息里
    /// 保留机器可读的 `patch_rejected:` 前缀与失败代码，供服务端识别并短路。
    #[error("{0}")]
    Patch(String),
    #[error("computer use is not available on this platform")]
    UnsupportedPlatform,
    /// 桌面动作失败。设备通道只把错误序列化成字符串，所以消息保留机器可读前缀：
    /// `stale_target:`（快照已失效，必须重新观察）、`ambiguous_target:`（目标不唯一）。
    #[error("{0}")]
    Computer(String),
    /// 回滚前发现文件在 Agent 写入后又被改动过。桌面端会单独展示三方差异，
    /// 设备工具调用则把冲突作为错误交还给 Agent，绝不能静默覆盖用户内容。
    #[error("{0}")]
    Conflict(String),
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
    execute_scoped(workspace, tool, arguments, limits, None)
}

pub fn execute_scoped(
    workspace: &Workspace,
    tool: &str,
    arguments: &Value,
    limits: &Limits,
    scope: Option<&Value>,
) -> Result<Value, ToolError> {
    if let Some(scope) = scope {
        if computer_use::is_computer_tool(tool) {
            return Err(ToolError::Internal(
                "files_scope_denied: computer-use tools are disabled for scoped Worktree runs".into(),
            ));
        }
        if tool == LOCAL_RUN_COMMAND {
            return Err(ToolError::Internal(
                "files_scope_denied: Shell commands are disabled for scoped Worktree runs".into(),
            ));
        }
        let operation = match tool {
            LOCAL_READ_FILE => Some("read"),
            LOCAL_LIST_DIR | LOCAL_SEARCH_FILES => Some("list"),
            LOCAL_WRITE_FILE | LOCAL_APPLY_PATCH | LOCAL_RESTORE_BACKUP => Some("write"),
            LOCAL_DELETE_FILE => Some("delete"),
            _ => None,
        };
        if let Some(operation) = operation {
            let requested = arguments.get("path").and_then(Value::as_str).unwrap_or(".");
            let normalized = crate::files_scope::authorize(scope, requested, operation)
                .map_err(|reason| ToolError::Internal(format!(
                    "files_scope_denied: {requested}: {reason}"
                )))?;
            let mut output = match tool {
                LOCAL_READ_FILE => read_file(workspace, arguments, limits),
                LOCAL_LIST_DIR => list_dir(workspace, arguments, limits),
                LOCAL_SEARCH_FILES => search_files(workspace, arguments, limits),
                LOCAL_WRITE_FILE => write_file(workspace, arguments, limits),
                LOCAL_APPLY_PATCH => apply_patch(workspace, arguments, limits),
                LOCAL_RESTORE_BACKUP => restore_backup(workspace, arguments),
                LOCAL_DELETE_FILE => delete_file(workspace, arguments, limits),
                _ => unreachable!(),
            }.map_err(|error| match error {
                ToolError::Workspace(WorkspaceError::Outside(path)
                    | WorkspaceError::NotRelative(path)) => ToolError::Internal(format!(
                        "files_scope_denied: {path}: path resolves outside the bound Worktree"
                    )),
                other => other,
            })?;
            if tool == LOCAL_LIST_DIR {
                if let Some(entries) = output.get("entries").and_then(Value::as_array).cloned() {
                    let visible: Vec<Value> = entries.into_iter().filter(|entry| {
                        let name = entry.get("name").and_then(Value::as_str).unwrap_or_default();
                        let candidate = if normalized == "." { name.to_string() }
                            else { format!("{normalized}/{name}") };
                        let is_dir = entry.get("kind").and_then(Value::as_str) == Some("dir");
                        crate::files_scope::authorize(scope, &candidate, if is_dir { "list" } else { "read" }).is_ok()
                    }).collect();
                    output["entries"] = Value::Array(visible);
                }
            } else if tool == LOCAL_SEARCH_FILES {
                if let Some(results) = output.get("results").and_then(Value::as_array).cloned() {
                    let visible: Vec<Value> = results.into_iter().filter(|entry| {
                        entry.get("path").and_then(Value::as_str)
                            .is_some_and(|path| crate::files_scope::authorize(scope, path, "read").is_ok())
                    }).collect();
                    output["results"] = Value::Array(visible);
                }
            }
            return Ok(output);
        }
    }
    match tool {
        LOCAL_READ_FILE => read_file(workspace, arguments, limits),
        LOCAL_LIST_DIR => list_dir(workspace, arguments, limits),
        LOCAL_SEARCH_FILES => search_files(workspace, arguments, limits),
        LOCAL_WRITE_FILE => write_file(workspace, arguments, limits),
        LOCAL_APPLY_PATCH => apply_patch(workspace, arguments, limits),
        LOCAL_RESTORE_BACKUP => restore_backup(workspace, arguments),
        LOCAL_DELETE_FILE => delete_file(workspace, arguments, limits),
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
    execute_async_scoped(workspace, tool, arguments, limits, None).await
}

pub async fn execute_async_scoped(
    workspace: &Workspace,
    tool: &str,
    arguments: &Value,
    limits: &Limits,
    context: Option<&Value>,
) -> Result<Value, ToolError> {
    let scope = context.and_then(|value| value.get("files_scope"));
    if matches!(tool, LOCAL_GIT_COMMIT | LOCAL_GIT_MERGE | LOCAL_GIT_CLEANUP) {
        // 交付 git 工具只在服务端校验过的 Worktree 上下文里可用；无上下文的
        // 普通设备调用一律拒绝，避免变成任意外壳。
        let context = match context {
            Some(value) => value.clone(),
            None => {
                return Err(ToolError::Internal(
                    "files_scope_denied: git delivery tools require a validated Worktree context"
                        .into(),
                ))
            }
        };
        let owned_tool = tool.to_string();
        let owned_arguments = arguments.clone();
        let owned_workspace = workspace.clone();
        return tokio::task::spawn_blocking(move || match owned_tool.as_str() {
            LOCAL_GIT_COMMIT => git_commit(&owned_workspace, &context, &owned_arguments),
            LOCAL_GIT_MERGE => git_merge(&context, &owned_arguments),
            _ => git_cleanup(&context, &owned_arguments),
        })
        .await
        .map_err(|error| ToolError::Internal(error.to_string()))?;
    }
    if tool == LOCAL_RUN_COMMAND {
        if scope.is_some() {
            return Err(ToolError::Internal(
                "files_scope_denied: Shell commands are disabled for scoped Worktree runs".into(),
            ));
        }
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
    let scope = scope.cloned();
    tokio::task::spawn_blocking(move || execute_scoped(&workspace, &tool, &arguments, &limits, scope.as_ref()))
        .await
        .map_err(|error| ToolError::Internal(error.to_string()))?
}

/// 校验服务端传来的 commit id：必须是 40 位十六进制，避免被当成任意 rev 语法。
fn normalized_commit_id(value: &Value, field: &str) -> Result<String, ToolError> {
    let raw = value
        .get(field)
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|text| !text.is_empty())
        .ok_or_else(|| ToolError::InvalidArgument(format!("{field} is required")))?;
    let lowered = raw.to_ascii_lowercase();
    if lowered.len() != 40 || !lowered.chars().all(|c| c.is_ascii_hexdigit()) {
        return Err(ToolError::InvalidArgument(format!(
            "{field} must be a 40-hex commit id"
        )));
    }
    Ok(lowered)
}

/// 提交说明约束：非空、不以 `-` 开头（避免被当成 flag）、长度有限。
fn normalized_message(value: &Value) -> Result<String, ToolError> {
    let raw = value
        .get("message")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|text| !text.is_empty())
        .ok_or_else(|| ToolError::InvalidArgument("message is required".into()))?;
    if raw.starts_with('-') || raw.len() > 2000 {
        return Err(ToolError::InvalidArgument("message is invalid".into()));
    }
    Ok(raw.to_string())
}

/// 分支名约束：与 Worktree 绑定时的规则一致，拒绝 `..`、`.git`、`HEAD` 与 flag。
fn normalized_branch(value: &Value, field: &str) -> Result<String, ToolError> {
    let raw = value
        .get(field)
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|text| !text.is_empty())
        .ok_or_else(|| ToolError::InvalidArgument(format!("{field} is required")))?;
    if raw == "HEAD"
        || raw.starts_with('-')
        || raw.len() > 200
        || raw.split('/').any(|part| part == ".." || part == ".git")
        || !raw
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-' | '/'))
    {
        return Err(ToolError::InvalidArgument(format!("{field} is invalid")));
    }
    Ok(raw.to_string())
}

fn run_git(dir: &std::path::Path, args: &[&str]) -> Result<String, ToolError> {
    let output = std::process::Command::new("git")
        .current_dir(dir)
        .args(args)
        .output()
        .map_err(|_| ToolError::Internal("git could not start".into()))?;
    if !output.status.success() {
        return Err(ToolError::Internal(format!(
            "git {} failed: {}",
            args.first().copied().unwrap_or("?"),
            String::from_utf8_lossy(&output.stderr).trim()
        )));
    }
    Ok(String::from_utf8_lossy(&output.stdout).trim().to_string())
}

/// E2E-05d：把交付 Apply 写入的文件提交为一个 commit。
///
/// 服务端只允许提交 Apply 计划里的路径；这里再逐路径过一次 files_scope 写检查，
/// 并拒绝 `.git`。`expected_head` 必须等于当前 HEAD，防止提交到别人推进过的
/// 分支上。已有暂存内容会被拒绝，避免把无关改动混进交付提交。
fn git_commit(
    workspace: &Workspace,
    context: &Value,
    arguments: &Value,
) -> Result<Value, ToolError> {
    let scope = context
        .get("files_scope")
        .ok_or_else(|| ToolError::Internal("worktree context has no files_scope".into()))?;
    let message = normalized_message(arguments)?;
    let expected_head = normalized_commit_id(arguments, "expected_head")?;
    let paths = arguments
        .get("paths")
        .and_then(Value::as_array)
        .ok_or_else(|| ToolError::InvalidArgument("paths must be an array".into()))?;
    if paths.is_empty() || paths.len() > 200 {
        return Err(ToolError::InvalidArgument(
            "paths must contain 1..200 entries".into(),
        ));
    }
    let mut normalized_paths: Vec<String> = Vec::with_capacity(paths.len());
    for value in paths {
        let requested = value
            .as_str()
            .map(str::trim)
            .filter(|text| !text.is_empty())
            .ok_or_else(|| {
                ToolError::InvalidArgument("paths entries must be non-empty strings".into())
            })?;
        let normalized = crate::files_scope::authorize(scope, requested, "write").map_err(
            |reason| {
                ToolError::Internal(format!("files_scope_denied: {requested}: {reason}"))
            },
        )?;
        if normalized.split('/').any(|part| part == ".git") {
            return Err(ToolError::InvalidArgument(format!(
                "{requested}: .git paths are not allowed"
            )));
        }
        normalized_paths.push(normalized);
    }

    let parent = run_git(workspace.root(), &["rev-parse", "HEAD"])?;
    if !parent.eq_ignore_ascii_case(&expected_head) {
        return Err(ToolError::Internal(format!(
            "worktree HEAD changed: expected {expected_head}, got {parent}"
        )));
    }
    let staged = run_git(workspace.root(), &["diff", "--cached", "--name-only"])?;
    if !staged.is_empty() {
        return Err(ToolError::Internal(
            "pre-existing staged changes; refusing to mix them into a delivery commit".into(),
        ));
    }
    let mut add_args: Vec<&str> = vec!["add", "--"];
    add_args.extend(normalized_paths.iter().map(String::as_str));
    run_git(workspace.root(), &add_args)?;
    run_git(workspace.root(), &["commit", "-m", &message])?;
    let head = run_git(workspace.root(), &["rev-parse", "HEAD"])?;
    let branch = run_git(workspace.root(), &["rev-parse", "--abbrev-ref", "HEAD"])?;
    Ok(json!({
        "commit": head,
        "parent": parent,
        "branch": branch,
        "files": normalized_paths.len(),
        "message": message,
    }))
}

/// E2E-05d：把 Worktree 分支合并回主 checkout（git_root）。
///
/// 目标 checkout 必须干净（无已跟踪文件改动）且当前分支等于服务端指定的
/// target_branch；Worktree 分支 HEAD 必须等于服务端记录的 commit id。合并
/// 冲突时立即 `git merge --abort` 恢复干净状态，把 stderr 返回给服务端留痕。
fn git_merge(context: &Value, arguments: &Value) -> Result<Value, ToolError> {
    let git_root = context
        .get("git_root")
        .and_then(Value::as_str)
        .filter(|text| !text.is_empty())
        .ok_or_else(|| ToolError::Internal("worktree context has no git_root".into()))?;
    let branch = context
        .get("branch")
        .and_then(Value::as_str)
        .filter(|text| !text.is_empty())
        .ok_or_else(|| ToolError::Internal("worktree context has no branch".into()))?;
    let target_branch = normalized_branch(arguments, "target_branch")?;
    let expected_head = normalized_commit_id(arguments, "expected_head")?;
    let message = normalized_message(arguments)?;
    let root = std::path::PathBuf::from(git_root);
    if !root.is_dir() {
        return Err(ToolError::Internal(
            "configured git root is unavailable".into(),
        ));
    }

    let dirty = run_git(&root, &["status", "--porcelain", "--untracked-files=no"])?;
    if !dirty.is_empty() {
        return Err(ToolError::Internal(
            "target checkout has uncommitted changes; merge refused".into(),
        ));
    }
    let current = run_git(&root, &["rev-parse", "--abbrev-ref", "HEAD"])?;
    if current != target_branch {
        return Err(ToolError::Internal(format!(
            "target checkout is on '{current}', not '{target_branch}'"
        )));
    }
    let verify_ref = format!("{branch}^{{commit}}");
    let branch_head = run_git(&root, &["rev-parse", "--verify", &verify_ref])?;
    if !branch_head.eq_ignore_ascii_case(&expected_head) {
        return Err(ToolError::Internal(format!(
            "worktree branch head changed: expected {expected_head}, got {branch_head}"
        )));
    }
    let output = std::process::Command::new("git")
        .current_dir(&root)
        .args(["merge", "--no-ff", branch, "-m", &message])
        .output()
        .map_err(|_| ToolError::Internal("git could not start".into()))?;
    if !output.status.success() {
        // 合并失败必须立刻恢复干净 checkout，不能把冲突状态留在用户工作区。
        let _ = std::process::Command::new("git")
            .current_dir(&root)
            .args(["merge", "--abort"])
            .output();
        return Err(ToolError::Internal(format!(
            "merge failed: {}",
            String::from_utf8_lossy(&output.stderr).trim()
        )));
    }
    let head = run_git(&root, &["rev-parse", "HEAD"])?;
    Ok(json!({
        "head": head,
        "targetBranch": target_branch,
        "branch": branch,
        "mergedCommit": branch_head,
        "message": message,
    }))
}

/// E2E-05e：把一份备份还原到目标文件（撤销一次受控 Apply 的修改）。
/// 权限已在 `execute_scoped` 里按 `write` 校验；备份 token 由 `backup_path`
/// 限定为单一文件名，不能读取其他路径。
fn restore_backup(workspace: &Workspace, arguments: &Value) -> Result<Value, ToolError> {
    let target = arguments
        .get("path")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|text| !text.is_empty())
        .ok_or(ToolError::MissingPath)?;
    let token = arguments
        .get("backup")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|text| !text.is_empty())
        .ok_or_else(|| ToolError::InvalidArgument("backup is required".into()))?;
    revert_file(workspace, token, target)
}

/// E2E-05e：删除受控 Apply 新增的文件。删除前尽量留一份备份，
/// 让误删仍可通过 backup token 还原。
fn delete_file(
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
    let bytes = metadata.len();
    let backup = backup_existing(workspace, &path, requested, limits)?;
    fs::remove_file(&path).map_err(|source| io_error(&path, source))?;
    remember_backup_after(workspace, backup.as_ref(), &path, None);
    let backup = backup.map(|(token, _)| token);
    Ok(json!({
        "path": workspace.display_path(&path),
        "bytes": bytes,
        "backup": backup,
        "deleted": true,
    }))
}

/// E2E-05e：移除一个已交付的 Worktree 目录，并尝试安全删除其分支。
///
/// 只允许移除在主仓库注册过、且不等于主 checkout 自身的 worktree；分支用
/// `git branch -d`（未合并会失败），失败不视为整体失败，而是返回原因，
/// 避免为了“清理干净”而丢数据。
fn git_cleanup(context: &Value, arguments: &Value) -> Result<Value, ToolError> {
    let git_root = context
        .get("git_root")
        .and_then(Value::as_str)
        .filter(|text| !text.is_empty())
        .ok_or_else(|| ToolError::Internal("worktree context has no git_root".into()))?;
    let path = context
        .get("path")
        .and_then(Value::as_str)
        .filter(|text| !text.is_empty())
        .ok_or_else(|| ToolError::Internal("worktree context has no path".into()))?;
    let branch = context
        .get("branch")
        .and_then(Value::as_str)
        .filter(|text| !text.is_empty())
        .ok_or_else(|| ToolError::Internal("worktree context has no branch".into()))?;
    let expected_branch = normalized_branch(arguments, "expected_branch")?;
    if expected_branch != branch {
        return Err(ToolError::Internal(format!(
            "worktree branch changed: expected {expected_branch}, got {branch}"
        )));
    }
    let root = std::path::PathBuf::from(git_root);
    if !root.is_dir() {
        return Err(ToolError::Internal(
            "configured git root is unavailable".into(),
        ));
    }
    let target = std::fs::canonicalize(path).unwrap_or_else(|_| std::path::PathBuf::from(path));
    let canonical_root = std::fs::canonicalize(&root).unwrap_or_else(|_| root.clone());
    if target == canonical_root {
        return Err(ToolError::Internal(
            "refusing to remove the main checkout".into(),
        ));
    }
    let listed = run_git(&root, &["worktree", "list", "--porcelain"])?;
    let registered = listed.lines().any(|line| {
        line.strip_prefix("worktree ")
            .map(|item| {
                std::fs::canonicalize(item)
                    .map(|resolved| resolved == target)
                    .unwrap_or(false)
            })
            .unwrap_or(false)
    });
    if !registered {
        return Err(ToolError::Internal(
            "worktree is not registered in the repository".into(),
        ));
    }
    run_git(&root, &["worktree", "remove", "--force", path])?;
    let mut branch_removed = false;
    let mut branch_error = String::new();
    match run_git(&root, &["branch", "-d", branch]) {
        Ok(_) => branch_removed = true,
        Err(error) => branch_error = error.to_string(),
    }
    Ok(json!({
        "removed": !target.exists(),
        "path": path,
        "branch": branch,
        "branchRemoved": branch_removed,
        "branchError": branch_error,
    }))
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

/// 按文件名递归搜索工作区。只匹配名称，不读取文件内容；依赖/构建目录跳过，
/// 深度、访问条目与返回条数都有上限。
fn search_files(
    workspace: &Workspace,
    arguments: &Value,
    limits: &Limits,
) -> Result<Value, ToolError> {
    let query = arguments
        .get("query")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .ok_or_else(|| ToolError::InvalidArgument("argument 'query' is required".to_string()))?;
    if query.len() > 200 {
        return Err(ToolError::InvalidArgument(
            "query is longer than 200 bytes".to_string(),
        ));
    }
    let requested = arguments
        .get("path")
        .and_then(Value::as_str)
        .map(str::trim)
        .unwrap_or_default();
    let root = workspace.resolve(requested)?;
    let metadata = fs::metadata(&root).map_err(|source| io_error(&root, source))?;
    if !metadata.is_dir() {
        return Err(ToolError::NotADirectory(requested.to_string()));
    }
    let max_results = arguments
        .get("max_results")
        .and_then(Value::as_u64)
        .unwrap_or(30)
        .clamp(1, MAX_SEARCH_RESULTS as u64) as usize;
    let max_results = max_results.min(limits.max_entries.max(1));
    let needle = query.to_lowercase();
    let mut results: Vec<Value> = Vec::new();
    let mut visited = 0usize;
    let mut truncated = false;
    walk_files(
        workspace,
        &root,
        &needle,
        0,
        &mut visited,
        &mut results,
        max_results,
        &mut truncated,
    );
    Ok(json!({
        "query": query,
        "path": workspace.display_path(&root),
        "count": results.len(),
        "truncated": truncated,
        "results": results,
    }))
}

#[allow(clippy::too_many_arguments)]
fn walk_files(
    workspace: &Workspace,
    directory: &Path,
    needle: &str,
    depth: usize,
    visited: &mut usize,
    results: &mut Vec<Value>,
    max_results: usize,
    truncated: &mut bool,
) {
    if results.len() >= max_results {
        *truncated = true;
        return;
    }
    let Ok(reader) = fs::read_dir(directory) else {
        return;
    };
    let mut items = reader.filter_map(Result::ok).collect::<Vec<_>>();
    items.sort_by_key(|item| item.file_name());
    for item in items {
        if results.len() >= max_results || *visited >= MAX_SEARCH_VISITS {
            *truncated = true;
            return;
        }
        *visited += 1;
        let name = item.file_name().to_string_lossy().to_string();
        let Ok(file_type) = item.file_type() else {
            continue;
        };
        // 不跟随符号链接：搜索不能越出工作区。
        if file_type.is_symlink() {
            continue;
        }
        if file_type.is_dir() {
            if depth >= MAX_SEARCH_DEPTH || SKIP_SEARCH_DIRS.contains(&name.as_str()) {
                continue;
            }
            walk_files(
                workspace,
                &item.path(),
                needle,
                depth + 1,
                visited,
                results,
                max_results,
                truncated,
            );
        } else if file_type.is_file() && name.to_lowercase().contains(needle) {
            results.push(json!({
                "path": workspace.display_path(&item.path()),
                "name": name,
                "bytes": item.metadata().ok().map(|meta| meta.len()),
            }));
        }
    }
}

/// 写入（或覆盖）工作区内的一个文本文件。
///
/// `Workspace::resolve` 要求目标已经存在，而新建文件允许不存在：这里改为
/// 解析父目录（必须真实存在且在工作区内），再拼上文件名。写入走同目录临时
/// 文件 + rename，避免写到一半的半个文件被编辑器或 git 看到。
///
/// 覆盖已有文件前会把它备份到操作系统临时目录（不污染用户仓库），返回值里的
/// `backup` 是恢复凭证，桌面端据此展示差异并支持撤销。
fn write_file(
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
    let content = arguments
        .get("content")
        .and_then(Value::as_str)
        .ok_or(ToolError::MissingContent)?;
    let size = content.len() as u64;
    if size > limits.max_bytes {
        return Err(ToolError::TooLarge {
            path: requested.to_string(),
            size,
            limit: limits.max_bytes,
        });
    }

    let path = resolve_target(workspace, requested)?;
    let created = !path.exists();
    let backup = write_with_backup(workspace, &path, requested, content.as_bytes(), limits)?;

    let mut payload = json!({
        "path": workspace.display_path(&path),
        "bytes": size,
        "created": created,
        "backup": backup,
    });
    let candidates = detect_verification_commands(workspace.root());
    if !candidates.is_empty() {
        payload["verification_candidates"] = Value::Array(candidates);
    }
    Ok(payload)
}

/// 设备侧唯一写入口：先备份、再原子写入。
///
/// `local_write_file` 与 `local_apply_patch` 都走这里，保证撤销依据来自同一层；
/// shell 的写操作无法在调用点拦截，由 `run_command` 的前后快照检测兜底。
fn write_with_backup(
    workspace: &Workspace,
    path: &Path,
    requested: &str,
    bytes: &[u8],
    limits: &Limits,
) -> Result<Option<String>, ToolError> {
    let backup = backup_existing(workspace, path, requested, limits)?;
    write_atomically(path, bytes)?;
    remember_backup_after(workspace, backup.as_ref(), path, Some(bytes));
    Ok(backup.map(|(token, _)| token))
}

/// 按工作区根目录的构建文件探测可用的验证命令。
///
/// 探测只读根目录里的少量文件，不遍历项目；返回的命令由服务端在下一轮规划时
/// 提示给模型，模型仍需自己决定跑哪一条（无测试工作区不会被硬性要求）。
fn detect_verification_commands(root: &Path) -> Vec<Value> {
    let mut commands = Vec::new();
    if let Ok(text) = fs::read_to_string(root.join("package.json")) {
        if let Ok(value) = serde_json::from_str::<Value>(&text) {
            if let Some(scripts) = value.get("scripts").and_then(Value::as_object) {
                for (task, command) in [
                    ("test", "npm test"),
                    ("lint", "npm run lint"),
                    ("typecheck", "npm run typecheck"),
                ] {
                    if scripts.contains_key(task) {
                        commands.push(json!({
                            "command": command,
                            "source": "package.json",
                            "task": task,
                        }));
                    }
                }
            }
        }
    }
    if ["pyproject.toml", "pytest.ini", "setup.cfg"]
        .iter()
        .any(|name| root.join(name).exists())
    {
        commands.push(json!({"command": "pytest -q", "source": "python", "task": "test"}));
    }
    if root.join("Cargo.toml").exists() {
        commands.push(json!({"command": "cargo test --quiet", "source": "Cargo.toml", "task": "test"}));
    }
    if root.join("go.mod").exists() {
        commands.push(json!({"command": "go test ./...", "source": "go.mod", "task": "test"}));
    }
    commands.truncate(4);
    commands
}

/// 一次补丁编辑：把文件里的 `old` 换成 `new`。
struct PatchEdit {
    old: String,
    new: String,
    replace_all: bool,
}

struct AppliedEdit {
    old_text: String,
    new_text: String,
    start_line: usize,
}

enum PatchFailure {
    Ambiguous { matches: usize, lines: Vec<usize> },
    NoMatch { candidates: Vec<(usize, f64, String)>, head: String },
}

impl PatchFailure {
    fn render(&self, path: &str, edit_number: usize, content: &str) -> String {
        const HINT: &str = "提示：old 未匹配。请先调用 local_read_file 读取当前内容，确认要替换的原文，再重新构造 patch。不要重复提交相同 patch。";
        match self {
            PatchFailure::Ambiguous { matches, lines } => {
                let numbers = lines
                    .iter()
                    .take(10)
                    .map(|line| line.to_string())
                    .collect::<Vec<_>>()
                    .join(", ");
                format!(
                    "patch_rejected: AMBIGUOUS_MATCH\npath: {path}\nedit: {edit_number}\nmatches: {matches}\nlines: {numbers}\nhint: old 在文件中出现多次。请提供更长的唯一上下文，或显式设置 replace_all=true。"
                )
            }
            PatchFailure::NoMatch { candidates, head } => {
                let mut nearest = String::new();
                for (line, score, text) in candidates {
                    nearest.push_str(&format!("\n  line {line} similarity {score:.2}: {text}"));
                }
                if nearest.is_empty() {
                    nearest.push_str("\n  (no line above 0.35 similarity)");
                }
                format!(
                    "patch_rejected: NO_MATCH\npath: {path}\nedit: {edit_number}\n{HINT}\nnearest:{nearest}\nfile_head (first 200 lines):\n{head}\nfile_bytes: {}",
                    content.len()
                )
            }
        }
    }
}

/// 补丁式编辑：有序应用多条 `old -> new`，全成或全不成。
///
/// 匹配顺序：唯一精确匹配 → 多次精确匹配（按 replace_all 决定）→ 行级空白/
/// 空行归一化匹配。归一化只吸收缩进与空行差异，不做语义猜测；仍不命中就失败，
/// 让模型重新读取文件，而不是让它反复猜同一段原文。
fn apply_patch(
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
    let edits = parse_patch_edits(arguments)?;
    let path = resolve_target(workspace, requested)?;
    if !path.exists() {
        return Err(ToolError::Patch(format!(
            "patch_rejected: MISSING_FILE\npath: {requested}\nhint: 目标文件不存在。新建文件请使用 local_write_file；补丁只修改已有文件。"
        )));
    }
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
    if bytes.len() as u64 > limits.max_bytes {
        return Err(ToolError::TooLarge {
            path: requested.to_string(),
            size: bytes.len() as u64,
            limit: limits.max_bytes,
        });
    }
    let content = String::from_utf8(bytes).map_err(|_| ToolError::NotText(requested.to_string()))?;

    if let Some(expected) = arguments.get("expected_sha256").and_then(Value::as_str) {
        let expected = expected.trim();
        let actual = sha256_hex(content.as_bytes());
        if !expected.eq_ignore_ascii_case(&actual) {
            return Err(ToolError::Patch(format!(
                "patch_rejected: EXPECTED_SHA256_MISMATCH\npath: {requested}\nexpected: {expected}\nactual: {actual}\nhint: 文件已被修改。请先调用 local_read_file 读取当前内容，再基于最新内容重新构造 patch。"
            )));
        }
    }

    let mut current = content.clone();
    let mut applied: Vec<AppliedEdit> = Vec::with_capacity(edits.len());
    for (index, edit) in edits.iter().enumerate() {
        match apply_one(&current, edit) {
            Ok((next, detail)) => {
                current = next;
                applied.push(detail);
            }
            Err(failure) => {
                return Err(ToolError::Patch(failure.render(requested, index + 1, &current)));
            }
        }
    }
    if current == content {
        return Err(ToolError::Patch(format!(
            "patch_rejected: NO_CHANGE\npath: {requested}\nhint: old 与 new 相同，文件未修改。"
        )));
    }
    if current.len() as u64 > limits.max_bytes {
        return Err(ToolError::TooLarge {
            path: requested.to_string(),
            size: current.len() as u64,
            limit: limits.max_bytes,
        });
    }

    // 备份粒度是"一次 patch 调用一个条目"，与 local_write_file 共用同一层。
    let backup = write_with_backup(workspace, &path, requested, current.as_bytes(), limits)?;

    let (added, removed) = changed_line_count(&applied);
    let hunks: Vec<Value> = applied
        .iter()
        .map(|item| {
            json!({
                "start_line": item.start_line,
                "before": item.old_text,
                "after": item.new_text,
            })
        })
        .collect();
    let mut payload = json!({
        "path": workspace.display_path(&path),
        "bytes": current.len(),
        "bytes_before": content.len(),
        "bytes_after": current.len(),
        "created": false,
        "applied": applied.len(),
        "backup": backup.clone(),
        "backup_id": backup,
        "diff_summary": {
            "added_lines": added,
            "removed_lines": removed,
            "hunks": hunks,
        },
    });
    let candidates = detect_verification_commands(workspace.root());
    if !candidates.is_empty() {
        payload["verification_candidates"] = Value::Array(candidates);
    }
    Ok(payload)
}

fn parse_patch_edits(arguments: &Value) -> Result<Vec<PatchEdit>, ToolError> {
    let items = arguments
        .get("edits")
        .and_then(Value::as_array)
        .ok_or_else(|| ToolError::InvalidArgument("argument 'edits' is required".to_string()))?;
    if items.is_empty() {
        return Err(ToolError::InvalidArgument(
            "argument 'edits' must not be empty".to_string(),
        ));
    }
    let mut edits = Vec::with_capacity(items.len());
    for (index, item) in items.iter().enumerate() {
        let old = item
            .get("old")
            .and_then(Value::as_str)
            .ok_or_else(|| ToolError::InvalidArgument(format!("edits[{index}].old is required")))?;
        let new = item
            .get("new")
            .and_then(Value::as_str)
            .ok_or_else(|| ToolError::InvalidArgument(format!("edits[{index}].new is required")))?;
        if old.is_empty() {
            return Err(ToolError::InvalidArgument(format!(
                "edits[{index}].old must not be empty"
            )));
        }
        let replace_all = item
            .get("replace_all")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        edits.push(PatchEdit {
            old: old.to_string(),
            new: new.to_string(),
            replace_all,
        });
    }
    Ok(edits)
}

fn apply_one(content: &str, edit: &PatchEdit) -> Result<(String, AppliedEdit), PatchFailure> {
    let positions: Vec<usize> = content
        .match_indices(edit.old.as_str())
        .map(|(index, _)| index)
        .collect();
    if positions.len() == 1 {
        let index = positions[0];
        let mut next = String::with_capacity(content.len() + edit.new.len());
        next.push_str(&content[..index]);
        next.push_str(&edit.new);
        next.push_str(&content[index + edit.old.len()..]);
        return Ok((
            next,
            AppliedEdit {
                old_text: truncate_text(&edit.old, 4_000),
                new_text: truncate_text(&edit.new, 4_000),
                start_line: line_number(content, index),
            },
        ));
    }
    if positions.len() > 1 {
        if edit.replace_all {
            let next = content.replace(edit.old.as_str(), edit.new.as_str());
            return Ok((
                next,
                AppliedEdit {
                    old_text: truncate_text(&edit.old, 4_000),
                    new_text: truncate_text(&edit.new, 4_000),
                    start_line: line_number(content, positions[0]),
                },
            ));
        }
        return Err(PatchFailure::Ambiguous {
            matches: positions.len(),
            lines: positions
                .iter()
                .map(|index| line_number(content, *index))
                .collect(),
        });
    }
    apply_normalized(content, edit)
}

/// 行级空白归一化：忽略行首尾空白与空行差异，按行序列定位。命中后按原始
/// 行号区间整体替换，文件其余部分（含 CRLF 风格与末尾换行）保持原样。
fn apply_normalized(content: &str, edit: &PatchEdit) -> Result<(String, AppliedEdit), PatchFailure> {
    let old_lines = normalized_lines(&edit.old);
    if old_lines.is_empty() {
        return Err(no_match_failure(content, edit));
    }
    let content_lines = normalized_lines(content);
    let mut starts = Vec::new();
    if content_lines.len() >= old_lines.len() {
        for start in 0..=content_lines.len() - old_lines.len() {
            let matched = content_lines[start..start + old_lines.len()]
                .iter()
                .zip(old_lines.iter())
                .all(|((_, left), (_, right))| left == right);
            if matched {
                starts.push(start);
            }
        }
    }
    if starts.len() > 1 {
        return Err(PatchFailure::Ambiguous {
            matches: starts.len(),
            lines: starts.iter().map(|start| content_lines[*start].0 + 1).collect(),
        });
    }
    let Some(start) = starts.first().copied() else {
        return Err(no_match_failure(content, edit));
    };
    let first_line = content_lines[start].0;
    let last_line = content_lines[start + old_lines.len() - 1].0;
    let newline = if content.contains("\r\n") { "\r\n" } else { "\n" };
    let ends_with_newline = content.ends_with('\n');
    let mut rebuilt: Vec<String> = content
        .lines()
        .enumerate()
        .filter(|(index, _)| *index < first_line || *index > last_line)
        .map(|(_, line)| line.to_string())
        .collect();
    for (offset, line) in edit.new.lines().enumerate() {
        rebuilt.insert(first_line + offset, line.to_string());
    }
    let mut next = rebuilt.join(newline);
    if ends_with_newline {
        next.push_str(newline);
    }
    let old_text = content
        .lines()
        .enumerate()
        .filter(|(index, _)| *index >= first_line && *index <= last_line)
        .map(|(_, line)| line.to_string())
        .collect::<Vec<_>>()
        .join("\n");
    Ok((
        next,
        AppliedEdit {
            old_text: truncate_text(&old_text, 4_000),
            new_text: truncate_text(&edit.new, 4_000),
            start_line: first_line + 1,
        },
    ))
}

fn no_match_failure(content: &str, edit: &PatchEdit) -> PatchFailure {
    let needle = edit
        .old
        .lines()
        .map(str::trim)
        .find(|line| !line.is_empty())
        .unwrap_or("");
    let mut candidates: Vec<(usize, f64, String)> = content
        .lines()
        .enumerate()
        .map(|(index, line)| {
            let trimmed = line.trim();
            (
                index + 1,
                similarity(needle, trimmed),
                truncated(trimmed, 120),
            )
        })
        .filter(|(_, score, _)| *score >= 0.35)
        .collect();
    candidates.sort_by(|left, right| {
        right
            .1
            .partial_cmp(&left.1)
            .unwrap_or(std::cmp::Ordering::Equal)
    });
    candidates.truncate(3);
    let head = content.lines().take(200).collect::<Vec<_>>().join("\n");
    PatchFailure::NoMatch {
        candidates,
        head: truncate_text(&head, 12_000),
    }
}

fn normalized_lines(text: &str) -> Vec<(usize, String)> {
    text.lines()
        .enumerate()
        .filter_map(|(index, line)| {
            let trimmed = line.trim();
            if trimmed.is_empty() {
                None
            } else {
                Some((index, trimmed.to_string()))
            }
        })
        .collect()
}

fn line_number(content: &str, index: usize) -> usize {
    content[..index.min(content.len())]
        .bytes()
        .filter(|byte| *byte == b'\n')
        .count()
        + 1
}

fn changed_line_count(applied: &[AppliedEdit]) -> (usize, usize) {
    let mut added = 0;
    let mut removed = 0;
    for item in applied {
        removed += item.old_text.lines().count().max(1);
        added += item.new_text.lines().count();
    }
    (added, removed)
}

fn truncate_text(text: &str, limit: usize) -> String {
    if text.chars().count() <= limit {
        return text.to_string();
    }
    let cut: String = text.chars().take(limit).collect();
    format!("{cut}…")
}

fn truncated(text: &str, limit: usize) -> String {
    if text.chars().count() <= limit {
        return text.to_string();
    }
    text.chars().take(limit).collect()
}

fn similarity(left: &str, right: &str) -> f64 {
    let left: Vec<char> = left.chars().take(400).collect();
    let right: Vec<char> = right.chars().take(400).collect();
    let longest = left.len().max(right.len());
    if longest == 0 {
        return 1.0;
    }
    1.0 - levenshtein(&left, &right) as f64 / longest as f64
}

fn levenshtein(left: &[char], right: &[char]) -> usize {
    let mut previous: Vec<usize> = (0..=right.len()).collect();
    let mut current = vec![0usize; right.len() + 1];
    for (row, left_char) in left.iter().enumerate() {
        current[0] = row + 1;
        for (column, right_char) in right.iter().enumerate() {
            let cost = usize::from(left_char != right_char);
            current[column + 1] = (previous[column + 1] + 1)
                .min(current[column] + 1)
                .min(previous[column] + cost);
        }
        std::mem::swap(&mut previous, &mut current);
    }
    previous[right.len()]
}

fn sha256_hex(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    digest.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// 把设备收到的相对路径解析成"允许写入"的目标路径。
///
/// 目标可以尚不存在，但父目录必须存在、且解析后仍在工作区内；文件名不能是
/// `..` 或空值。这样 `a/../../x`、绝对路径和指向工作区外的符号链接都会被拒绝。
fn resolve_target(workspace: &Workspace, requested: &str) -> Result<std::path::PathBuf, ToolError> {
    let relative = Path::new(requested);
    let parent_requested = relative
        .parent()
        .map(|path| path.to_string_lossy().to_string())
        .unwrap_or_default();
    let parent = workspace.resolve(&parent_requested)?;
    let name = relative
        .file_name()
        .filter(|name| !name.is_empty())
        .ok_or(ToolError::MissingPath)?;
    let path = parent.join(name);
    if let Ok(metadata) = fs::metadata(&path) {
        if metadata.is_dir() {
            return Err(ToolError::NotAFile(requested.to_string()));
        }
    }
    Ok(path)
}

/// 同目录临时文件 + rename：进程中途退出也不会留下被截断的目标文件。
fn write_atomically(path: &Path, bytes: &[u8]) -> Result<(), ToolError> {
    let parent = path.parent().ok_or(ToolError::MissingPath)?;
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|value| value.as_nanos())
        .unwrap_or_default();
    let temporary = parent.join(format!(".ipx-write-{}-{stamp}.tmp", std::process::id()));
    if let Err(source) = fs::write(&temporary, bytes) {
        let _ = fs::remove_file(&temporary);
        return Err(io_error(&temporary, source));
    }
    if let Err(source) = fs::rename(&temporary, path) {
        let _ = fs::remove_file(&temporary);
        return Err(io_error(path, source));
    }
    Ok(())
}

/// 文件历史目录：按工作区根路径分桶，放在系统临时目录，不进入用户的仓库。
pub fn history_dir(workspace: &Workspace) -> std::path::PathBuf {
    use std::collections::hash_map::DefaultHasher;
    use std::hash::{Hash, Hasher};

    let mut hasher = DefaultHasher::new();
    workspace.root().hash(&mut hasher);
    std::env::temp_dir()
        .join("ipx-file-history")
        .join(format!("{:016x}", hasher.finish()))
}

/// 覆盖前备份旧内容；二进制或超大文件不备份（无法安全回滚时明确返回 None）。
fn backup_existing(
    workspace: &Workspace,
    path: &Path,
    requested: &str,
    limits: &Limits,
) -> Result<Option<(String, String)>, ToolError> {
    let metadata = match fs::metadata(path) {
        Ok(metadata) => metadata,
        Err(source) if source.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(source) => return Err(io_error(path, source)),
    };
    if !metadata.is_file() || metadata.len() > limits.max_bytes {
        return Ok(None);
    }
    let bytes = fs::read(path).map_err(|source| io_error(path, source))?;
    if std::str::from_utf8(&bytes).is_err() {
        return Ok(None);
    }

    let directory = history_dir(workspace);
    fs::create_dir_all(&directory).map_err(|source| io_error(&directory, source))?;
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|value| value.as_millis())
        .unwrap_or_default();
    let base = Path::new(requested)
        .file_name()
        .map(|name| name.to_string_lossy().to_string())
        .unwrap_or_else(|| "file".to_string());
    // 同毫秒写入同名文件时也不能覆盖上一轮的恢复点。
    use std::io::Write;
    for sequence in 0..1000 {
        let token = format!("{stamp}-{sequence:03}-{base}.bak");
        let backup = directory.join(&token);
        let mut file = match fs::File::create_new(&backup) {
            Ok(file) => file,
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(io_error(&backup, error)),
        };
        file.write_all(&bytes).map_err(|source| io_error(&backup, source))?;
        prune_history(&directory);
        return Ok(Some((token, sha256_hex(&bytes))));
    }
    Err(ToolError::InvalidArgument("无法分配独立备份，已停止写入".into()))
}

/// 每个工作区只保留最近 50 份历史，避免临时目录无限增长。
fn prune_history(directory: &Path) {
    let Ok(reader) = fs::read_dir(directory) else { return };
    let mut names: Vec<String> = reader
        .filter_map(Result::ok)
        .map(|entry| entry.file_name().to_string_lossy().to_string())
        .filter(|name| name.ends_with(".bak"))
        .collect();
    if names.len() <= 50 {
        return;
    }
    names.sort();
    for name in &names[..names.len() - 50] {
        let _ = fs::remove_file(directory.join(name));
        let _ = fs::remove_file(directory.join(format!("{name}.expectation.json")));
    }
}

/// 备份的“写入后状态”。只在本次进程真正写成功后写入；旧版本留下的备份没有
/// 这份元数据，只能查看差异，禁止无校验覆盖。
///
/// 内容放在 history_dir 下、由已校验的备份 token 派生，不进入用户仓库。
/// 保存写入后的文本是为了在冲突时给界面展示三方差异，而不是只给一句报错。
fn remember_backup_after(
    workspace: &Workspace,
    snapshot: Option<&(String, String)>,
    path: &Path,
    after: Option<&[u8]>,
) {
    let Some((token, before_sha)) = snapshot else { return };
    let Ok(backup) = backup_path(workspace, token) else { return };
    let mut name = backup.file_name().unwrap_or_default().to_os_string();
    name.push(".expectation.json");
    let expectation = backup.with_file_name(name);
    let target = workspace.display_path(path);
    let value = match after {
        Some(bytes) => json!({
            "version": 2,
            "before_sha256": before_sha,
            "target": target,
            "after_present": true,
            "after_sha256": sha256_hex(bytes),
            "after_text": String::from_utf8_lossy(bytes),
        }),
        None => json!({
            "version": 2,
            "before_sha256": before_sha,
            "target": target,
            "after_present": false,
            "after_sha256": Value::Null,
            "after_text": Value::Null,
        }),
    };
    if let Err(error) = fs::write(&expectation, serde_json::to_vec(&value).unwrap_or_default()) {
        // 写入已经成功，这里失败不能反过来让写操作报错；但必须留下痕迹。
        eprintln!(
            "warning: could not record the post-write state for backup {token}: {error}"
        );
    }
}

fn read_backup_expectation(
    workspace: &Workspace,
    token: &str,
) -> Result<Option<Value>, ToolError> {
    let backup = backup_path(workspace, token)?;
    let mut name = backup.file_name().unwrap_or_default().to_os_string();
    name.push(".expectation.json");
    let expectation = backup.with_file_name(name);
    let bytes = match fs::read(&expectation) {
        Ok(bytes) => bytes,
        Err(source) if source.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(source) => return Err(io_error(&expectation, source)),
    };
    serde_json::from_slice(&bytes)
        .map(Some)
        .map_err(|error| ToolError::InvalidArgument(format!("backup expectation is invalid: {error}")))
}

/// 备份凭证只允许是一个文件名：拒绝子目录与 `..`，防止读到别的路径。
fn backup_path(workspace: &Workspace, token: &str) -> Result<std::path::PathBuf, ToolError> {
    let token = token.trim();
    if token.is_empty()
        || token.contains('/')
        || token.contains('\\')
        || token == ".."
        || token == "."
    {
        return Err(ToolError::InvalidArgument("backup token is invalid".to_string()));
    }
    Ok(history_dir(workspace).join(token))
}

/// 读取一份历史备份，供桌面端渲染修改前后的差异。
pub fn read_backup(workspace: &Workspace, token: &str) -> Result<Value, ToolError> {
    let path = backup_path(workspace, token)?;
    let bytes = fs::read(&path).map_err(|source| io_error(&path, source))?;
    let text = String::from_utf8(bytes).map_err(|_| ToolError::NotText(token.to_string()))?;
    Ok(json!({"path": token, "content": text, "bytes": text.len()}))
}

/// 用一份备份恢复目标文件（撤销一次 Agent 写入）。
///
/// 如果备份记录了“Agent 写入后”的状态，而目标文件现在又不是那个状态，说明
/// 有人在那之后继续编辑过它：拒绝覆盖并返回冲突详情。设备工具调用需要把冲突
/// 当成错误交给 Agent；桌面端用 [`revert_file_checked`] 拿到结构化结果并展示
/// 三方差异。没有写后状态时保留备份供手动恢复。
pub fn revert_file(workspace: &Workspace, token: &str, target: &str) -> Result<Value, ToolError> {
    let outcome = revert_file_checked(workspace, token, target)?;
    if outcome.get("status").and_then(Value::as_str) == Some("conflict") {
        return Err(ToolError::Conflict(
            outcome
                .get("message")
                .and_then(Value::as_str)
                .unwrap_or("文件在 Agent 写入后已被改动，回滚已取消")
                .to_string(),
        ));
    }
    Ok(outcome)
}

/// 桌面端撤销入口：冲突不算异常，而是返回可展示的 `status: "conflict"`。
/// 返回字段只在冲突时包含 `before`（写入前备份）、`agent`（Agent 写入后）和
/// `current`（当前手工版本）；`null` 表示该状态下文件不存在。
pub fn revert_file_checked(
    workspace: &Workspace,
    token: &str,
    target: &str,
) -> Result<Value, ToolError> {
    let backup = backup_path(workspace, token)?;
    let bytes = fs::read(&backup).map_err(|source| io_error(&backup, source))?;
    let path = resolve_target(workspace, target)?;
    let display_path = workspace.display_path(&path);

    {
        let expectation = read_backup_expectation(workspace, token)?.ok_or_else(|| {
            ToolError::InvalidArgument("缺少写后校验记录，已停止撤销。请查看备份并手动合并。".into())
        })?;
        match expectation["version"].as_u64() {
            Some(1) => {} // 已生成的 v1 备份只有写后摘要。
            Some(2) if expectation["before_sha256"] == sha256_hex(&bytes) => {}
            _ => return Err(ToolError::InvalidArgument("备份版本未知或内容校验失败，已停止撤销".into())),
        }
        let expected_target = expectation
            .get("target")
            .and_then(Value::as_str)
            .unwrap_or_default();
        if expected_target != display_path {
            return Err(ToolError::InvalidArgument(format!(
                "这份备份属于 {expected_target}，不能用来回滚 {display_path}"
            )));
        }
        let current = match fs::read(&path) {
            Ok(bytes) => Some(bytes),
            Err(source) if source.kind() == std::io::ErrorKind::NotFound => None,
            Err(source) => return Err(io_error(&path, source)),
        };
        let after_present = expectation
            .get("after_present")
            .and_then(Value::as_bool)
            .ok_or_else(|| ToolError::InvalidArgument("备份缺少写后状态，已停止撤销".into()))?;
        let expected_sha = expectation
            .get("after_sha256")
            .and_then(Value::as_str)
            .unwrap_or_default();
        let valid_state = if after_present {
            expectation["after_text"]
                .as_str()
                .is_some_and(|text| sha256_hex(text.as_bytes()) == expected_sha)
        } else {
            expectation.get("after_text") == Some(&Value::Null)
                && expectation.get("after_sha256") == Some(&Value::Null)
        };
        if !valid_state {
            return Err(ToolError::InvalidArgument(
                "备份写后内容与校验记录不一致，已停止撤销".into(),
            ));
        }
        let unchanged = match current.as_deref() {
            Some(bytes) => after_present && sha256_hex(bytes) == expected_sha,
            None => !after_present,
        };
        if !unchanged {
            return Ok(json!({
                "status": "conflict",
                "conflict": true,
                "reverted": false,
                "path": display_path,
                "message": "文件在 Agent 写入后又被改动过。为保留手工修改，本次没有覆盖当前文件；请查看三方差异后再处理。",
                "before": String::from_utf8_lossy(&bytes),
                "agent": expectation.get("after_text").cloned().unwrap_or(Value::Null),
                "current": current
                    .as_deref()
                    .map(|bytes| Value::String(String::from_utf8_lossy(bytes).to_string()))
                    .unwrap_or(Value::Null),
            }));
        }
    }

    write_atomically(&path, &bytes)?;
    Ok(json!({
        "status": "reverted",
        "conflict": false,
        "path": workspace.display_path(&path),
        "bytes": bytes.len(),
        "reverted": true,
    }))
}

/// 单次命令最多上报的变更文件数，避免一条命令把变更清单撑爆。
const MAX_GIT_CHANGE_ENTRIES: usize = 50;
/// 非 Git 工作区快照最多记录的条目数；只读元数据，成本可控。
const MAX_SNAPSHOT_ENTRIES: usize = 4_000;

/// 无 Git 时的轻量快照：path -> (mtime 纳秒, 字节数)。不读文件内容，
/// 所以无法为命令写入生成备份——只能诚实地标记 undo_basis=none。
type WorkspaceSnapshot = BTreeMap<String, (u128, u64)>;

fn workspace_snapshot(root: &Path) -> WorkspaceSnapshot {
    let mut entries = WorkspaceSnapshot::new();
    let mut visited = 0usize;
    snapshot_walk(root, root, 0, &mut visited, &mut entries);
    entries
}

fn snapshot_walk(
    root: &Path,
    directory: &Path,
    depth: usize,
    visited: &mut usize,
    out: &mut WorkspaceSnapshot,
) {
    if depth > MAX_SEARCH_DEPTH || *visited >= MAX_SNAPSHOT_ENTRIES {
        return;
    }
    let Ok(reader) = fs::read_dir(directory) else { return };
    for entry in reader.flatten() {
        if *visited >= MAX_SNAPSHOT_ENTRIES {
            return;
        }
        // file_type() 基于 symlink_metadata：符号链接按链接本身处理，不跟随。
        let Ok(file_type) = entry.file_type() else { continue };
        let name = entry.file_name().to_string_lossy().to_string();
        if file_type.is_dir() {
            if SKIP_SEARCH_DIRS.contains(&name.as_str()) {
                continue;
            }
            snapshot_walk(root, &entry.path(), depth + 1, visited, out);
        } else if file_type.is_file() {
            let Ok(metadata) = entry.metadata() else { continue };
            let entry_path = entry.path();
            let Ok(relative) = entry_path.strip_prefix(root) else { continue };
            let mtime = metadata
                .modified()
                .ok()
                .and_then(|value| value.duration_since(UNIX_EPOCH).ok())
                .map(|value| value.as_nanos())
                .unwrap_or(0);
            out.insert(
                relative.to_string_lossy().to_string(),
                (mtime, metadata.len()),
            );
            *visited += 1;
        }
    }
}

fn workspace_changes_since(
    before: &WorkspaceSnapshot,
    after: &WorkspaceSnapshot,
) -> Vec<Value> {
    let mut changes = Vec::new();
    for (path, entry) in after {
        if before.get(path) == Some(entry) {
            continue;
        }
        let created = !before.contains_key(path);
        changes.push(json!({
            "path": path,
            "status": if created { "created" } else { "modified" },
            "created": created,
            "undo_basis": "none",
        }));
        if changes.len() >= MAX_GIT_CHANGE_ENTRIES {
            return changes;
        }
    }
    for path in before.keys() {
        if after.contains_key(path) {
            continue;
        }
        changes.push(json!({
            "path": path,
            "status": "deleted",
            "created": false,
            "undo_basis": "none",
        }));
        if changes.len() >= MAX_GIT_CHANGE_ENTRIES {
            break;
        }
    }
    changes
}

/// 路径 -> (归一化状态, 修改时间纳秒, 字节数)。
/// 只比状态码会漏掉“文件本来就有未暂存改动、命令又改了内容”的情况，
/// 所以同时记录大小与 mtime。
type GitSnapshot = BTreeMap<String, (String, u128, u64)>;

/// 命令执行前后的 git 工作区快照。非 Git 仓库或 git 不可用时返回 None。
fn git_snapshot(workspace: &Workspace) -> Option<GitSnapshot> {
    // status 的路径相对仓库根；先取工作区相对仓库根的前缀，输出统一成
    // 工作区相对路径，顺便丢掉工作区之外的仓库改动。
    let prefix_output = std::process::Command::new("git")
        .arg("-C")
        .arg(workspace.root())
        .args(["rev-parse", "--show-prefix"])
        .output()
        .ok()?;
    if !prefix_output.status.success() {
        return None;
    }
    let prefix = String::from_utf8_lossy(&prefix_output.stdout)
        .trim()
        .trim_end_matches('/')
        .to_string();
    let output = std::process::Command::new("git")
        .arg("-C")
        .arg(workspace.root())
        // -z：路径不做 C 风格转义，中文/空格文件名也能原样对应到磁盘。
        .args(["status", "--porcelain", "-z", "--untracked-files=all"])
        .output()
        .ok()?;
    if !output.status.success() {
        return None;
    }
    let mut entries = BTreeMap::new();
    let mut fields = output.stdout.split(|byte| *byte == 0);
    while let Some(field) = fields.next() {
        if entries.len() >= MAX_GIT_CHANGE_ENTRIES {
            break;
        }
        if field.len() < 4 {
            continue;
        }
        let code = String::from_utf8_lossy(&field[..2]).trim().to_string();
        let raw = String::from_utf8_lossy(&field[3..]).to_string();
        // 重命名/复制在 -z 里后面还跟着旧路径字段，必须先消费掉。
        if code.starts_with('R') || code.starts_with('C') {
            let _ = fields.next();
        }
        let path = if prefix.is_empty() {
            raw
        } else {
            match raw.strip_prefix(&format!("{prefix}/")) {
                Some(stripped) => stripped.to_string(),
                None => continue,
            }
        };
        if path.is_empty() {
            continue;
        }
        let meta = fs::metadata(workspace.root().join(&path)).ok();
        let mtime = meta
            .as_ref()
            .and_then(|item| item.modified().ok())
            .and_then(|value| value.duration_since(UNIX_EPOCH).ok())
            .map(|value| value.as_nanos())
            .unwrap_or(0);
        let bytes = meta.map(|item| item.len()).unwrap_or(0);
        entries.insert(path, (normalize_git_status(&code), mtime, bytes));
    }
    Some(entries)
}

fn normalize_git_status(code: &str) -> String {
    let mut chars = code.chars();
    let index = chars.next().unwrap_or(' ');
    let worktree = chars.next().unwrap_or(' ');
    let picked = if index != ' ' && index != '?' { index } else { worktree };
    match picked {
        '?' => "untracked",
        'A' => "added",
        'D' => "deleted",
        'R' => "renamed",
        'C' => "copied",
        'U' => "conflicted",
        _ => "modified",
    }
    .to_string()
}

/// 命令前不存在的变更（状态、大小或 mtime 变化）才归给这次命令。
fn git_changes_since(before: &GitSnapshot, after: &GitSnapshot) -> Vec<Value> {
    after
        .iter()
        .filter(|(path, entry)| before.get(*path) != Some(entry))
        .take(MAX_GIT_CHANGE_ENTRIES)
        .map(|(path, (status, _, _))| {
            json!({
                "path": path,
                "status": status,
                "created": status == "untracked" || status == "added",
                // Git 仓库里可用 checkout/clean 恢复，撤销依据明确为 git。
                "undo_basis": "git",
            })
        })
        .collect()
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

    // 命令可能通过 shell 写文件（不走 local_write_file），执行前后各拍一次
    // 快照：Git 仓库用 status+mtime，非 Git 工作区用 path+mtime+size。
    let git_before = git_snapshot(workspace);
    let files_before = if git_before.is_none() {
        Some(workspace_snapshot(workspace.root()))
    } else {
        None
    };

    let cwd = workspace.root().to_path_buf();
    // 批准之后仍然要有内核级边界：沙箱只放开工作区与临时目录的写权限。
    let mut process = if cfg!(windows) {
        sandbox::wrap("cmd", &["/C", command], workspace.root())
    } else {
        sandbox::wrap("sh", &["-c", command], workspace.root())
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
    let mut result = json!({
        "command": command,
        "cwd": if display_cwd.is_empty() { ".".to_string() } else { display_cwd },
        // 让调用方（以及审批记录）能看到这次执行到底受没受内核约束。
        "sandbox": sandbox::kind(),
        "exit_code": status.and_then(|status| status.code()),
        "ok": status.map(|status| status.success()).unwrap_or(false),
        "timed_out": timed_out,
        "timeout_ms": timeout_ms,
        "duration_ms": duration_ms,
        "stdout": String::from_utf8_lossy(&stdout_bytes),
        "stderr": String::from_utf8_lossy(&stderr_bytes),
        "stdout_truncated": stdout_truncated,
        "stderr_truncated": stderr_truncated,
    });
    if let Some(before) = git_before {
        if let Some(after) = git_snapshot(workspace) {
            let changes = git_changes_since(&before, &after);
            if !changes.is_empty() {
                result["git_changes"] = Value::Array(changes);
            }
        }
    } else if let Some(before) = files_before {
        // 没有 Git 就没有恢复依据：如实上报 undo_basis=none，由界面禁用撤销。
        let changes = workspace_changes_since(&before, &workspace_snapshot(workspace.root()));
        if !changes.is_empty() {
            result["workspace_changes"] = Value::Array(changes);
        }
    }
    Ok(result)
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
    fn scoped_execution_denies_out_of_scope_writes_and_shell() {
        let (_dir, workspace) = setup();
        let scope = json!({
            "allowed_paths": ["src/**"], "denied_paths": [],
            "read_permissions": true, "write_permissions": true,
            "delete_permissions": false
        });
        let denied = execute_scoped(
            &workspace, LOCAL_WRITE_FILE, &json!({"path":"notes.md","content":"changed"}),
            &Limits::default(), Some(&scope),
        ).unwrap_err();
        assert!(denied.to_string().contains("files_scope_denied"));
        let shell = execute_scoped(
            &workspace, LOCAL_RUN_COMMAND, &json!({"command":"touch notes.md"}),
            &Limits::default(), Some(&scope),
        ).unwrap_err();
        assert!(shell.to_string().contains("files_scope_denied"));
        assert_eq!(fs::read_to_string(workspace.root().join("notes.md")).unwrap(), "# 周报\n完成度 80%");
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
    fn writes_a_new_file_inside_the_workspace() {
        let (dir, workspace) = setup();
        let result = execute(
            &workspace,
            LOCAL_WRITE_FILE,
            &json!({"path": "src/new.py", "content": "print('hi')\n"}),
            &Limits::default(),
        );
        // 父目录不存在：拒绝而不是擅自建目录。
        assert!(matches!(result.unwrap_err(), ToolError::Workspace(_)));

        fs::create_dir(dir.path().join("src")).unwrap();
        let created = execute(
            &workspace,
            LOCAL_WRITE_FILE,
            &json!({"path": "src/new.py", "content": "print('hi')\n"}),
            &Limits::default(),
        )
        .unwrap();
        assert_eq!(created["created"], json!(true));
        assert_eq!(created["bytes"], json!(12));
        assert_eq!(
            fs::read_to_string(dir.path().join("src/new.py")).unwrap(),
            "print('hi')\n"
        );
    }

    #[test]
    fn overwrites_an_existing_file_without_leaving_temp_files() {
        let (dir, workspace) = setup();
        let result = execute(
            &workspace,
            LOCAL_WRITE_FILE,
            &json!({"path": "notes.md", "content": "rewritten"}),
            &Limits::default(),
        )
        .unwrap();
        assert_eq!(result["created"], json!(false));
        assert_eq!(fs::read_to_string(dir.path().join("notes.md")).unwrap(), "rewritten");
        let leftovers: Vec<_> = fs::read_dir(dir.path())
            .unwrap()
            .filter_map(Result::ok)
            .filter(|entry| entry.file_name().to_string_lossy().starts_with(".ipx-write-"))
            .collect();
        assert!(leftovers.is_empty(), "temporary files were left behind");
    }

    #[test]
    fn keeps_a_backup_and_allows_reverting_overwrites() {
        let (dir, workspace) = setup();
        let result = execute(
            &workspace,
            LOCAL_WRITE_FILE,
            &json!({"path": "notes.md", "content": "agent version"}),
            &Limits::default(),
        )
        .unwrap();
        let token = result["backup"].as_str().expect("overwrite should produce a backup");
        let backup = read_backup(&workspace, token).unwrap();
        assert_eq!(backup["content"], json!("# 周报\n完成度 80%"));

        revert_file(&workspace, token, "notes.md").unwrap();
        assert_eq!(
            fs::read_to_string(dir.path().join("notes.md")).unwrap(),
            "# 周报\n完成度 80%"
        );
    }

    #[test]
    fn reverting_refuses_to_overwrite_edits_made_after_the_agent_write() {
        let (dir, workspace) = setup();
        let result = execute(
            &workspace,
            LOCAL_WRITE_FILE,
            &json!({"path": "notes.md", "content": "agent version"}),
            &Limits::default(),
        )
        .unwrap();
        let token = result["backup"].as_str().expect("overwrite should produce a backup");
        std::fs::write(dir.path().join("notes.md"), "hand edited after agent").unwrap();

        let outcome = revert_file_checked(&workspace, token, "notes.md").unwrap();
        assert_eq!(outcome["status"], json!("conflict"));
        assert_eq!(outcome["conflict"], json!(true));
        assert_eq!(outcome["reverted"], json!(false));
        assert_eq!(outcome["before"], json!("# 周报\n完成度 80%"));
        assert_eq!(outcome["agent"], json!("agent version"));
        assert_eq!(outcome["current"], json!("hand edited after agent"));
        assert_eq!(
            fs::read_to_string(dir.path().join("notes.md")).unwrap(),
            "hand edited after agent"
        );

        // 设备工具调用走 revert_file：冲突必须是错误，不能被当成回滚成功。
        let error = revert_file(&workspace, token, "notes.md").unwrap_err();
        assert!(matches!(error, ToolError::Conflict(_)), "{error}");
        assert_eq!(
            fs::read_to_string(dir.path().join("notes.md")).unwrap(),
            "hand edited after agent"
        );
    }

    #[test]
    fn restoring_a_deleted_file_refuses_when_it_was_recreated_by_hand() {
        let (dir, workspace) = setup();
        std::fs::write(dir.path().join("manual.md"), "before delete").unwrap();
        let removed = execute(
            &workspace,
            LOCAL_DELETE_FILE,
            &json!({"path": "manual.md"}),
            &Limits::default(),
        )
        .unwrap();
        let token = removed["backup"].as_str().expect("delete should produce a backup");
        std::fs::write(dir.path().join("manual.md"), "recreated by hand").unwrap();

        let outcome = revert_file_checked(&workspace, token, "manual.md").unwrap();
        assert_eq!(outcome["status"], json!("conflict"));
        assert_eq!(outcome["agent"], Value::Null);
        assert_eq!(outcome["current"], json!("recreated by hand"));
        assert_eq!(
            fs::read_to_string(dir.path().join("manual.md")).unwrap(),
            "recreated by hand"
        );
    }

    #[test]
    fn a_backup_token_cannot_be_applied_to_a_different_target() {
        let (_dir, workspace) = setup();
        let result = execute(
            &workspace,
            LOCAL_WRITE_FILE,
            &json!({"path": "notes.md", "content": "agent version"}),
            &Limits::default(),
        )
        .unwrap();
        let token = result["backup"].as_str().unwrap();
        let error = revert_file_checked(&workspace, token, "other.md").unwrap_err();
        assert!(matches!(error, ToolError::InvalidArgument(_)), "{error}");
        assert!(error.to_string().contains("不能用来回滚"));
    }

    #[test]
    fn a_new_file_has_no_backup_to_revert() {
        let (dir, workspace) = setup();
        let result = execute(
            &workspace,
            LOCAL_WRITE_FILE,
            &json!({"path": "fresh.md", "content": "new"}),
            &Limits::default(),
        )
        .unwrap();
        assert_eq!(result["backup"], Value::Null);
        assert!(dir.path().join("fresh.md").exists());
    }

    #[test]
    fn refuses_to_write_outside_the_workspace() {
        let (_dir, workspace) = setup();
        for path in ["../escape.txt", "/tmp/escape.txt"] {
            let error = execute(
                &workspace,
                LOCAL_WRITE_FILE,
                &json!({"path": path, "content": "x"}),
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
    fn enforces_the_byte_budget_for_writes() {
        let (_dir, workspace) = setup();
        let limits = Limits { max_bytes: 4, ..Limits::default() };
        assert!(matches!(
            execute(
                &workspace,
                LOCAL_WRITE_FILE,
                &json!({"path": "notes.md", "content": "12345"}),
                &limits
            )
            .unwrap_err(),
            ToolError::TooLarge { .. }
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
    fn patches_an_exact_match_and_reports_the_diff() {
        let (dir, workspace) = setup();
        let result = execute(
            &workspace,
            LOCAL_APPLY_PATCH,
            &json!({
                "path": "notes.md",
                "edits": [{"old": "完成度 80%", "new": "完成度 95%"}]
            }),
            &Limits::default(),
        )
        .unwrap();
        assert_eq!(result["applied"], json!(1));
        assert_eq!(result["bytes_before"], json!("# 周报\n完成度 80%".len()));
        assert_eq!(result["bytes_after"], json!("# 周报\n完成度 95%".len()));
        assert_eq!(result["diff_summary"]["hunks"][0]["start_line"], json!(2));
        assert_eq!(
            fs::read_to_string(dir.path().join("notes.md")).unwrap(),
            "# 周报\n完成度 95%"
        );

        // 撤销依据与 local_write_file 共用同一份备份。
        let token = result["backup"].as_str().unwrap();
        revert_file(&workspace, token, "notes.md").unwrap();
        assert_eq!(
            fs::read_to_string(dir.path().join("notes.md")).unwrap(),
            "# 周报\n完成度 80%"
        );
    }

    #[test]
    fn refuses_an_ambiguous_match_without_replace_all() {
        let (dir, workspace) = setup();
        fs::write(dir.path().join("dup.txt"), "x\nx\n").unwrap();
        let arguments = json!({
            "path": "dup.txt",
            "edits": [{"old": "x", "new": "y"}]
        });
        let error = execute(&workspace, LOCAL_APPLY_PATCH, &arguments, &Limits::default())
            .unwrap_err();
        assert!(error.to_string().contains("AMBIGUOUS_MATCH"), "{error}");
        assert_eq!(fs::read_to_string(dir.path().join("dup.txt")).unwrap(), "x\nx\n");

        let result = execute(
            &workspace,
            LOCAL_APPLY_PATCH,
            &json!({"path": "dup.txt", "edits": [{"old": "x", "new": "y", "replace_all": true}]}),
            &Limits::default(),
        )
        .unwrap();
        assert_eq!(result["applied"], json!(1));
        assert_eq!(fs::read_to_string(dir.path().join("dup.txt")).unwrap(), "y\ny\n");
    }

    #[test]
    fn matches_through_indentation_and_blank_line_differences() {
        let (dir, workspace) = setup();
        fs::write(dir.path().join("code.py"), "def f():\n    return 1\n").unwrap();
        let result = execute(
            &workspace,
            LOCAL_APPLY_PATCH,
            &json!({
                "path": "code.py",
                "edits": [{"old": "def f():\n\n  return 1", "new": "def f():\n    return 2"}]
            }),
            &Limits::default(),
        )
        .unwrap();
        assert_eq!(result["applied"], json!(1));
        assert_eq!(
            fs::read_to_string(dir.path().join("code.py")).unwrap(),
            "def f():\n    return 2\n"
        );
    }

    #[test]
    fn reports_no_match_with_nearest_lines_and_file_head() {
        let (_dir, workspace) = setup();
        let error = execute(
            &workspace,
            LOCAL_APPLY_PATCH,
            &json!({
                "path": "notes.md",
                "edits": [{"old": "完全不存在的原文", "new": "x"}]
            }),
            &Limits::default(),
        )
        .unwrap_err();
        let message = error.to_string();
        assert!(message.contains("NO_MATCH"), "{message}");
        assert!(message.contains("local_read_file"), "{message}");
        assert!(message.contains("file_head"), "{message}");
    }

    #[test]
    fn applies_no_edit_when_a_later_edit_fails() {
        let (dir, workspace) = setup();
        let error = execute(
            &workspace,
            LOCAL_APPLY_PATCH,
            &json!({
                "path": "notes.md",
                "edits": [
                    {"old": "完成度 80%", "new": "完成度 95%"},
                    {"old": "不存在", "new": "x"}
                ]
            }),
            &Limits::default(),
        )
        .unwrap_err();
        assert!(error.to_string().contains("NO_MATCH"), "{error}");
        assert_eq!(
            fs::read_to_string(dir.path().join("notes.md")).unwrap(),
            "# 周报\n完成度 80%"
        );
    }

    #[test]
    fn rejects_a_stale_expected_sha256() {
        let (dir, workspace) = setup();
        let error = execute(
            &workspace,
            LOCAL_APPLY_PATCH,
            &json!({
                "path": "notes.md",
                "expected_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
                "edits": [{"old": "完成度 80%", "new": "完成度 95%"}]
            }),
            &Limits::default(),
        )
        .unwrap_err();
        assert!(error.to_string().contains("EXPECTED_SHA256_MISMATCH"), "{error}");
        assert_eq!(
            fs::read_to_string(dir.path().join("notes.md")).unwrap(),
            "# 周报\n完成度 80%"
        );
    }

    #[test]
    fn refuses_to_patch_a_missing_file() {
        let (_dir, workspace) = setup();
        let error = execute(
            &workspace,
            LOCAL_APPLY_PATCH,
            &json!({"path": "missing.txt", "edits": [{"old": "a", "new": "b"}]}),
            &Limits::default(),
        )
        .unwrap_err();
        assert!(error.to_string().contains("MISSING_FILE"), "{error}");
    }

    #[test]
    fn preserves_crlf_line_endings() {
        let (dir, workspace) = setup();
        fs::write(dir.path().join("win.txt"), "a\r\nb\r\n").unwrap();
        execute(
            &workspace,
            LOCAL_APPLY_PATCH,
            &json!({"path": "win.txt", "edits": [{"old": "b", "new": "c"}]}),
            &Limits::default(),
        )
        .unwrap();
        assert_eq!(
            fs::read_to_string(dir.path().join("win.txt")).unwrap(),
            "a\r\nc\r\n"
        );
    }

    #[test]
    fn detects_verification_commands_from_root_manifests() {
        let (dir, workspace) = setup();
        fs::write(
            dir.path().join("package.json"),
            r#"{"scripts":{"test":"vitest","lint":"eslint ."}}"#,
        )
        .unwrap();
        let result = execute(
            &workspace,
            LOCAL_WRITE_FILE,
            &json!({"path": "a.txt", "content": "x"}),
            &Limits::default(),
        )
        .unwrap();
        let commands: Vec<&str> = result["verification_candidates"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|item| item["command"].as_str())
            .collect();
        assert!(commands.contains(&"npm test"), "{commands:?}");
        assert!(commands.contains(&"npm run lint"), "{commands:?}");
        assert!(!commands.contains(&"npm run typecheck"), "{commands:?}");
    }

    #[test]
    fn refuses_an_unknown_tool() {
        let (_dir, workspace) = setup();
        assert!(matches!(
            execute(
                &workspace,
                "local_chmod_file",
                &json!({}),
                &Limits::default()
            )
            .unwrap_err(),
            ToolError::UnsupportedTool(_)
        ));
    }

    #[test]
    fn declares_read_write_and_opt_in_command_capabilities() {
        let names = capabilities();
        assert_eq!(
            &names[..11],
            &[
                LOCAL_READ_FILE,
                LOCAL_LIST_DIR,
                LOCAL_SEARCH_FILES,
                LOCAL_WRITE_FILE,
                LOCAL_APPLY_PATCH,
                LOCAL_RUN_COMMAND,
                LOCAL_GIT_COMMIT,
                LOCAL_GIT_MERGE,
                LOCAL_DELETE_FILE,
                LOCAL_RESTORE_BACKUP,
                LOCAL_GIT_CLEANUP,
            ]
        );
        #[cfg(not(target_os = "macos"))]
        assert_eq!(names.len(), 11);
        #[cfg(target_os = "macos")]
        assert_eq!(names.len(), 18);
    }

    #[test]
    fn git_tools_require_a_worktree_context() {
        let (_dir, workspace) = setup();
        let error = tokio::runtime::Runtime::new()
            .expect("runtime")
            .block_on(execute_async_scoped(
                &workspace,
                LOCAL_GIT_COMMIT,
                &json!({"message": "x", "expected_head": &"0".repeat(40), "paths": ["a.txt"]}),
                &Limits::default(),
                None,
            ))
            .unwrap_err();
        assert!(error.to_string().contains("require a validated Worktree context"));
    }

    #[test]
    fn delete_requires_the_delete_permission() {
        let (_dir, workspace) = setup();
        let scope = json!({
            "allowed_paths": ["**"],
            "denied_paths": [],
            "read_permissions": true,
            "write_permissions": true,
            "delete_permissions": false,
        });
        std::fs::write(workspace.root().join("note.txt"), "hello").expect("write");
        let error = execute_scoped(
            &workspace,
            LOCAL_DELETE_FILE,
            &json!({"path": "note.txt"}),
            &Limits::default(),
            Some(&scope),
        )
        .unwrap_err();
        assert!(error.to_string().contains("delete permission is not granted"));
        assert!(workspace.root().join("note.txt").exists());
    }

    #[test]
    fn delete_keeps_a_backup_that_can_be_restored() {
        let (_dir, workspace) = setup();
        let scope = json!({
            "allowed_paths": ["**"],
            "denied_paths": [],
            "read_permissions": true,
            "write_permissions": true,
            "delete_permissions": true,
        });
        std::fs::write(workspace.root().join("note.txt"), "hello").expect("write");
        let removed = execute_scoped(
            &workspace,
            LOCAL_DELETE_FILE,
            &json!({"path": "note.txt"}),
            &Limits::default(),
            Some(&scope),
        )
        .expect("delete");
        assert_eq!(removed["deleted"], json!(true));
        assert!(!workspace.root().join("note.txt").exists());
        let token = removed["backup"].as_str().expect("backup token");
        execute_scoped(
            &workspace,
            LOCAL_RESTORE_BACKUP,
            &json!({"path": "note.txt", "backup": token}),
            &Limits::default(),
            Some(&scope),
        )
        .expect("restore");
        assert_eq!(
            std::fs::read_to_string(workspace.root().join("note.txt")).expect("read"),
            "hello"
        );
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

    #[cfg(target_os = "macos")]
    #[tokio::test]
    async fn command_cannot_write_outside_the_workspace() {
        let (dir, workspace) = setup();
        // 逃逸目标不能放在临时目录里：沙箱允许写 TMPDIR，测不出边界。
        let outside = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join(format!("ipx-sandbox-escape-{}.txt", std::process::id()));
        let _ = fs::remove_file(&outside);
        let command = format!(
            "printf ok > inside.txt; printf no > '{}'",
            outside.display()
        );

        let result = execute_async(
            &workspace,
            LOCAL_RUN_COMMAND,
            &json!({ "command": command }),
            &Limits::default(),
        )
        .await
        .unwrap();

        assert_eq!(result["sandbox"], json!("seatbelt"));
        assert!(dir.path().join("inside.txt").exists(), "工作区内写入应成功");
        assert!(!outside.exists(), "工作区外写入应被内核拒绝");
        let _ = fs::remove_file(&outside);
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

    #[test]
    fn searches_file_names_recursively_and_skips_dependency_dirs() {
        let (dir, workspace) = setup();
        fs::create_dir_all(dir.path().join("src/components")).unwrap();
        fs::write(dir.path().join("src/components/ReportCard.tsx"), "x").unwrap();
        fs::create_dir_all(dir.path().join("node_modules/pkg")).unwrap();
        fs::write(dir.path().join("node_modules/pkg/report.js"), "x").unwrap();
        let result = execute(
            &workspace,
            LOCAL_SEARCH_FILES,
            &json!({"query": "report"}),
            &Limits::default(),
        )
        .unwrap();
        let paths: Vec<String> = result["results"]
            .as_array()
            .unwrap()
            .iter()
            .map(|item| item["path"].as_str().unwrap_or_default().to_string())
            .collect();
        assert!(paths.iter().any(|path| path == "src/components/ReportCard.tsx"));
        assert!(!paths.iter().any(|path| path.starts_with("node_modules/")));
    }

    #[test]
    fn search_respects_scope_and_result_limit() {
        let (dir, workspace) = setup();
        fs::create_dir_all(dir.path().join("docs")).unwrap();
        fs::write(dir.path().join("docs/a.md"), "").unwrap();
        fs::write(dir.path().join("docs/b.md"), "").unwrap();
        fs::write(dir.path().join("root.md"), "").unwrap();
        let result = execute(
            &workspace,
            LOCAL_SEARCH_FILES,
            &json!({"query": ".md", "path": "docs", "max_results": 1}),
            &Limits::default(),
        )
        .unwrap();
        assert_eq!(result["count"], json!(1));
        assert_eq!(result["results"][0]["path"], json!("docs/a.md"));
    }

    #[cfg(unix)]
    #[test]
    fn search_does_not_follow_symlinks_outside_the_workspace() {
        let (dir, workspace) = setup();
        let outside = tempfile::tempdir().unwrap();
        fs::write(outside.path().join("secret-report.md"), "secret").unwrap();
        std::os::unix::fs::symlink(outside.path(), dir.path().join("linked")).unwrap();
        let result = execute(
            &workspace,
            LOCAL_SEARCH_FILES,
            &json!({"query": "secret"}),
            &Limits::default(),
        )
        .unwrap();
        assert_eq!(result["count"], json!(0));
    }

    #[test]
    fn normalizes_git_status_codes() {
        assert_eq!(normalize_git_status("??"), "untracked");
        assert_eq!(normalize_git_status(" M"), "modified");
        assert_eq!(normalize_git_status("M "), "modified");
        assert_eq!(normalize_git_status("A "), "added");
        assert_eq!(normalize_git_status("R "), "renamed");
    }

    #[test]
    fn only_new_or_changed_paths_belong_to_the_command() {
        let before = BTreeMap::from([("a.ts".to_string(), ("modified".to_string(), 1, 10))]);
        let after = BTreeMap::from([
            ("a.ts".to_string(), ("modified".to_string(), 1, 10)),
            ("b.ts".to_string(), ("untracked".to_string(), 2, 20)),
        ]);
        let changes = git_changes_since(&before, &after);
        assert_eq!(changes.len(), 1);
        assert_eq!(changes[0]["path"], json!("b.ts"));
        assert_eq!(changes[0]["created"], json!(true));

        // 状态没变但内容被命令改写（大小或 mtime 变化）也要算进来。
        let rewritten = BTreeMap::from([("a.ts".to_string(), ("modified".to_string(), 1, 12))]);
        let changes = git_changes_since(&before, &rewritten);
        assert_eq!(changes.len(), 1);
        assert_eq!(changes[0]["path"], json!("a.ts"));
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn reports_shell_writes_without_git_as_unrecoverable() {
        let (_dir, workspace) = setup();
        let result = execute_async(
            &workspace,
            LOCAL_RUN_COMMAND,
            &json!({"command": "printf hi > made.txt"}),
            &Limits::default(),
        )
        .await
        .unwrap();
        let changes = result["workspace_changes"].as_array().unwrap();
        assert_eq!(changes.len(), 1, "{changes:?}");
        assert_eq!(changes[0]["path"], json!("made.txt"));
        assert_eq!(changes[0]["created"], json!(true));
        assert_eq!(changes[0]["undo_basis"], json!("none"));
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn reports_files_created_by_a_command() {
        let (dir, workspace) = setup();
        let git = |args: &[&str]| {
            std::process::Command::new("git")
                .arg("-C")
                .arg(dir.path())
                .args(args)
                .env("GIT_AUTHOR_NAME", "test")
                .env("GIT_AUTHOR_EMAIL", "test@example.com")
                .env("GIT_COMMITTER_NAME", "test")
                .env("GIT_COMMITTER_EMAIL", "test@example.com")
                .status()
                .expect("git runs")
        };
        assert!(git(&["init", "-q"]).success());
        assert!(git(&["add", "."]).success());
        assert!(git(&["commit", "-qm", "init"]).success());

        let result = execute_async(
            &workspace,
            LOCAL_RUN_COMMAND,
            &json!({"command": "printf hi > added.txt && printf '报告' > '报告.md'"}),
            &Limits::default(),
        )
        .await
        .unwrap();
        let changes = result["git_changes"].as_array().cloned().unwrap_or_default();
        let added = changes
            .iter()
            .find(|item| item["path"] == json!("added.txt"))
            .cloned()
            .expect("new file is reported");
        assert_eq!(added["created"], json!(true));
        // -z 解析保证中文文件名不会被 C 风格转义破坏。
        assert!(
            changes.iter().any(|item| item["path"] == json!("报告.md")),
            "changes={changes:?}",
        );
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn reports_workspace_relative_paths_inside_a_larger_repository() {
        let base = tempfile::tempdir().unwrap();
        let repo = base.path().join("repo");
        let sub = repo.join("sub");
        fs::create_dir_all(&sub).unwrap();
        fs::write(repo.join("root.txt"), "root").unwrap();
        fs::write(sub.join("app.ts"), "export {}".to_string()).unwrap();
        let git = |args: &[&str]| {
            std::process::Command::new("git")
                .arg("-C")
                .arg(&repo)
                .args(args)
                .env("GIT_AUTHOR_NAME", "test")
                .env("GIT_AUTHOR_EMAIL", "test@example.com")
                .env("GIT_COMMITTER_NAME", "test")
                .env("GIT_COMMITTER_EMAIL", "test@example.com")
                .status()
                .expect("git runs")
        };
        assert!(git(&["init", "-q"]).success());
        assert!(git(&["add", "."]).success());
        assert!(git(&["commit", "-qm", "init"]).success());
        fs::write(repo.join("root.txt"), "changed outside").unwrap();

        let workspace = Workspace::open(&sub).unwrap();
        let result = execute_async(
            &workspace,
            LOCAL_RUN_COMMAND,
            &json!({"command": "printf '// touched' >> app.ts"}),
            &Limits::default(),
        )
        .await
        .unwrap();
        let changes = result["git_changes"].as_array().cloned().unwrap_or_default();
        assert_eq!(changes.len(), 1, "changes={changes:?}");
        assert_eq!(changes[0]["path"], json!("app.ts"));
    }
}
