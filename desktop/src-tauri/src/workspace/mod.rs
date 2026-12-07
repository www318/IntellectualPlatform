//! 本地工作空间（只服务于桌面界面的显式操作）。
//!
//! 授权模型与设备通道严格分离：
//!
//! * 用户在界面上明确打开一个目录后，该目录被 `canonicalize` 成唯一根；
//! * 所有路径都相对于根，拒绝绝对路径、`..` 与 NUL；
//! * 已存在的路径解析真实路径后必须仍在根内；新文件只校验已存在的父目录；
//! * 服务端 Agent 的设备通道仍然只有只读工具，不调用这里的任何写能力；
//! * 写文件与 Git 提交会追加到应用数据目录的 `workspace-audit.jsonl`。
//!
//! 这里的命令由用户的直接操作触发（点击保存、点击提交），不承接服务端请求。

use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Component, Path, PathBuf};
use std::process::Command;
use std::time::{SystemTime, UNIX_EPOCH};

use base64::engine::general_purpose::STANDARD as BASE64;
use base64::Engine as _;
use serde::Serialize;
use serde_json::json;
use tauri::{AppHandle, Manager, State};
use thiserror::Error;
use tokio::sync::Mutex;

use ipx_local_runtime::{Workspace, WorkspaceError};

mod change_digest;
mod files;
mod git_history;
mod git_local;
mod git_status;
mod git_sync;
#[cfg(test)]
mod tests;

pub(crate) use change_digest::*;
pub(crate) use files::*;
pub(crate) use git_history::*;
pub(crate) use git_local::*;
pub(crate) use git_status::*;
pub(crate) use git_sync::*;

const MAX_READ_BYTES: u64 = 2 * 1024 * 1024;
const MAX_WRITE_BYTES: usize = 5 * 1024 * 1024;
const MAX_ATTACHMENT_BYTES: usize = 20 * 1024 * 1024;
const MAX_ATTACHMENT_TEXT_CHARS: usize = 60_000;
const MAX_ATTACHMENT_PREVIEW_BYTES: usize = 6 * 1024 * 1024;
const MAX_SEARCH_RESULTS: usize = 80;
const SKIP_DIRS: [&str; 8] = [
    ".git",
    "node_modules",
    "target",
    "dist",
    ".next",
    ".venv",
    "__pycache__",
    "build",
];
#[derive(Default)]
pub struct WorkspaceState {
    current: Mutex<Option<Workspace>>,
}
impl WorkspaceState {
    pub async fn current_workspace(&self) -> Option<Workspace> {
        self.current.lock().await.clone()
    }
}
#[derive(Debug, Error)]
pub enum FsError {
    #[error(transparent)]
    Workspace(#[from] WorkspaceError),
    #[error("'{0}' must be a relative path inside the workspace")]
    NotRelative(String),
    #[error("'{0}' already exists")]
    AlreadyExists(String),
    #[error("'{0}' is a directory")]
    IsDirectory(String),
    #[error("'{0}' is not a regular file")]
    NotAFile(String),
    #[error("'{0}' is the workspace root")]
    IsRoot(String),
    #[error("'{0}' is still staged; unstage it before discarding")]
    StillStaged(String),
    #[error("'{0}' is not a valid kind (file or dir)")]
    InvalidKind(String),
    #[error("'{0}' is not a directory")]
    NotADirectory(String),
    #[error("'{path}' is {size} bytes, above the {limit} byte limit")]
    TooLarge { path: String, size: u64, limit: u64 },
    #[error("git is not available for this workspace")]
    NotGitRepository,
    #[error("nothing to commit")]
    NothingToCommit,
    #[error("nothing to stash")]
    NothingToStash,
    #[error("git failed: {0}")]
    Git(String),
    #[error("could not open the link: {0}")]
    OpenLink(String),
    #[error("could not reveal the path: {0}")]
    Reveal(String),
    #[error("could not access '{path}': {source}")]
    Io {
        path: String,
        #[source]
        source: std::io::Error,
    },
}
#[derive(Debug, Serialize)]
pub struct WorkspaceInfo {
    pub root: String,
    pub name: String,
    pub git: Option<GitInfo>,
}
#[derive(Debug, Serialize)]
pub struct GitInfo {
    pub branch: String,
    pub repo_root: String,
}
#[derive(Debug, Serialize)]
pub struct Entry {
    pub name: String,
    pub path: String,
    pub kind: String,
    pub size: Option<u64>,
}
#[derive(Debug, Serialize)]
pub struct FileContent {
    pub path: String,
    pub bytes: u64,
    pub content: Option<String>,
    pub binary: bool,
    /// 二进制图片的 data URL；非图片或过大时为 None。
    pub preview: Option<String>,
}
/// 聊天附件导入结果：文件已经复制进工作区，文本/OCR 内容已准备好。
#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ChatAttachmentImport {
    pub name: String,
    /// 相对工作区的路径，供消息附件记录与后续读取使用。
    pub path: String,
    pub size: u64,
    /// `text` 或 `image`。
    pub kind: String,
    pub media_type: String,
    pub text: Option<String>,
    pub truncated: bool,
    /// 图片的 data URL 预览；文本或无法预览时为空。
    pub preview: Option<String>,
    /// 图片 OCR 失败时的原因；成功或非图片时为空。
    pub ocr_error: Option<String>,
}
#[derive(Debug, Serialize)]
pub struct SearchHit {
    pub path: String,
    pub name: String,
    pub kind: String,
}
#[derive(Debug, Serialize, Clone)]
pub struct GitFile {
    pub path: String,
    pub status: String,
    pub staged: bool,
    pub from: Option<String>,
    /// 索引区状态码（porcelain XY 的 X），未跟踪时是 `?`。
    pub index: String,
    /// 工作区状态码（porcelain XY 的 Y）。
    pub worktree: String,
    pub unstaged: bool,
    pub untracked: bool,
    pub conflicted: bool,
}
#[derive(Debug, Serialize)]
pub struct GitStatus {
    pub branch: String,
    pub upstream: Option<String>,
    pub ahead: u32,
    pub behind: u32,
    pub files: Vec<GitFile>,
    pub conflicts: Vec<String>,
    pub merging: bool,
    pub rebasing: bool,
    pub clean: bool,
}
#[derive(Debug, Serialize)]
pub struct GitBranch {
    pub name: String,
    pub current: bool,
    pub upstream: Option<String>,
}
#[derive(Debug, Serialize)]
pub struct GitRemote {
    pub name: String,
    pub url: String,
}
#[derive(Debug, Serialize, Clone)]
pub struct GitCommit {
    pub hash: String,
    pub short: String,
    pub author: String,
    pub email: String,
    pub date: String,
    pub subject: String,
    pub refs: Vec<String>,
    /// 父提交的完整哈希；提交图用它连线。
    pub parents: Vec<String>,
}
#[derive(Debug, Serialize)]
pub struct GitTag {
    pub name: String,
    pub target: String,
    pub subject: String,
}
#[derive(Debug, Serialize)]
pub struct GitCommitSuggestion {
    pub message: String,
    pub staged: usize,
}
#[derive(Debug, Serialize)]
pub struct GitPullRequest {
    pub provider: String,
    pub remote: String,
    pub url: Option<String>,
    pub base: String,
    pub head: String,
    pub ahead: Vec<GitCommit>,
    pub behind: u32,
    /// 当前分支是否已经推送到远端且没有未推送提交。
    pub pushed: bool,
}
#[derive(Debug, Serialize)]
pub struct GitBlameLine {
    pub line: u32,
    pub hash: String,
    pub short: String,
    pub author: String,
    /// 作者时间（Unix 秒），由界面格式化。
    pub time: i64,
    pub content: String,
}
#[derive(Debug, Serialize)]
pub struct GitBlame {
    pub path: String,
    pub lines: Vec<GitBlameLine>,
    pub truncated: bool,
}
#[derive(Debug, Serialize)]
pub struct GitCommitFile {
    pub path: String,
    pub status: String,
    pub from: Option<String>,
    pub added: u64,
    pub removed: u64,
    pub binary: bool,
}
#[derive(Debug, Serialize)]
pub struct GitCommitDetail {
    pub commit: GitCommit,
    pub files: Vec<GitCommitFile>,
}
#[derive(Debug, Serialize)]
pub struct GitDiff {
    pub path: String,
    pub status: String,
    pub original: String,
    pub modified: String,
    pub binary: bool,
    /// 原始 / 当前版本的字节数；对应版本不存在（新增、删除）时为 null。
    pub original_size: Option<u64>,
    pub modified_size: Option<u64>,
    /// 可预览图片的 data URL；非图片或超过预览上限时为 null。
    pub original_preview: Option<String>,
    pub modified_preview: Option<String>,
}
#[derive(Debug, Serialize)]
pub struct GitStash {
    pub index: usize,
    pub reference: String,
    pub message: String,
}
#[derive(Debug, Serialize)]
pub struct CheckoutPreview {
    pub branch: String,
    pub conflicts: Vec<String>,
    pub untracked: Vec<String>,
    /// 目标分支已在另一个 Worktree 中检出时，记录该 Worktree 路径。
    pub worktree: Option<String>,
}
#[derive(Debug, Serialize)]
pub struct GitWorktree {
    pub path: String,
    pub branch: String,
    pub head: String,
    pub locked: bool,
    /// Git 主工作树：`git worktree list` 的第一项，不由当前打开目录推断。
    pub is_main: bool,
    /// 当前打开的工作区根目录就是这个工作树。
    pub is_current: bool,
    /// detached HEAD（没有关联分支）。
    pub detached: bool,
    /// 分支带 IPX 创建标记（`branch.<name>.ipxManaged=true`），可安全清理。
    pub managed: bool,
}

/// 安全删除本地分支的结果：目录移除与分支删除分开报告，便于重试。
#[derive(Debug, Serialize)]
pub struct BranchCleanup {
    pub branch: String,
    pub removed: bool,
    /// 未删除时的可读原因（未合并、被其他工作树占用、来源不可验证等）。
    pub reason: Option<String>,
}
#[derive(Debug, Serialize)]
pub struct GitCheckpoint {
    pub id: String,
    pub commit: String,
    pub message: String,
    pub created_at: String,
}
fn git(workspace: &Workspace, args: &[&str]) -> Result<std::process::Output, FsError> {
    git_in(workspace.root(), args)
}
/// 在指定目录里运行 git；工作树不在工作区根下时（例如检查未提交改动）用它。
fn git_in(path: &Path, args: &[&str]) -> Result<std::process::Output, FsError> {
    Command::new("git")
        .arg("-C")
        .arg(path)
        .args(args)
        .env("GIT_TERMINAL_PROMPT", "0")
        .output()
        .map_err(|error| FsError::Git(format!("could not run git: {error}")))
}
fn git_branch(workspace: &Workspace) -> Option<String> {
    let output = git(workspace, &["rev-parse", "--abbrev-ref", "HEAD"]).ok()?;
    let mut name = String::from_utf8_lossy(&output.stdout).trim().to_string();
    if !output.status.success() || name.is_empty() || name == "HEAD" {
        let fallback = git(workspace, &["symbolic-ref", "--short", "HEAD"]).ok()?;
        name = String::from_utf8_lossy(&fallback.stdout).trim().to_string();
        if !fallback.status.success() || name.is_empty() {
            return None;
        }
    }
    Some(name)
}
fn git_info(workspace: &Workspace) -> Option<GitInfo> {
    let output = git(workspace, &["rev-parse", "--show-toplevel"]).ok()?;
    if !output.status.success() {
        return None;
    }
    let repo_root = PathBuf::from(String::from_utf8_lossy(&output.stdout).trim())
        .canonicalize()
        .ok()?;
    // 只把"打开的目录就是仓库根目录"当成 Git 工作区：否则 status 里的路径
    // 相对仓库根，而文件树相对工作区，两套路径会悄悄错位。
    if repo_root != workspace.root() {
        return None;
    }
    Some(GitInfo {
        branch: git_branch(workspace).unwrap_or_else(|| "—".to_string()),
        repo_root: repo_root.display().to_string(),
    })
}
fn git_failure_message(output: &std::process::Output) -> String {
    let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
    if !stderr.is_empty() {
        stderr
    } else {
        String::from_utf8_lossy(&output.stdout).trim().to_string()
    }
}
/// 审计日志目录：优先应用数据目录；某些受限启动环境（沙盒化的父进程）
/// 不允许写 `~/Library/Application Support`，此时回退到系统日志目录。
fn audit_directory(app: &AppHandle) -> Option<PathBuf> {
    [
        app.path().app_data_dir().ok(),
        app.path().app_log_dir().ok(),
    ]
    .into_iter()
    .flatten()
    .find(|directory| fs::create_dir_all(directory).is_ok())
}
pub(crate) fn audit(app: &AppHandle, action: &str, payload: serde_json::Value) {
    let Some(directory) = audit_directory(app) else {
        eprintln!("workspace audit: no writable audit directory");
        return;
    };
    let path = directory.join("workspace-audit.jsonl");
    let mut file = match OpenOptions::new().create(true).append(true).open(&path) {
        Ok(file) => file,
        Err(error) => {
            eprintln!("workspace audit: cannot open {}: {error}", path.display());
            return;
        }
    };
    #[cfg(debug_assertions)]
    eprintln!("workspace audit: {action} -> {}", path.display());
    let timestamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_millis())
        .unwrap_or_default();
    let line = json!({
        "ts": timestamp,
        "action": action,
        "detail": payload,
    });
    let _ = writeln!(file, "{line}");
}
async fn current(state: &State<'_, WorkspaceState>) -> Result<Workspace, String> {
    state
        .current
        .lock()
        .await
        .clone()
        .ok_or_else(|| "还没有打开工作区".to_string())
}
async fn blocking<T, F>(task: F) -> Result<T, String>
where
    T: Send + 'static,
    F: FnOnce() -> Result<T, FsError> + Send + 'static,
{
    tokio::task::spawn_blocking(task)
        .await
        .map_err(|error| format!("workspace task failed: {error}"))?
        .map_err(|error| error.to_string())
}
/// 与 `blocking` 相同，但任务本身直接返回可读错误，用于不经过 `FsError` 的附件导入。
async fn blocking_message<T, F>(task: F) -> Result<T, String>
where
    T: Send + 'static,
    F: FnOnce() -> Result<T, String> + Send + 'static,
{
    tokio::task::spawn_blocking(task)
        .await
        .map_err(|error| format!("workspace task failed: {error}"))?
}
#[derive(Debug, Serialize)]
pub struct RepositoryInspection {
    /// 用户选择的目录（已 canonicalize）。
    pub local_path: String,
    /// Git 仓库根目录；用户可以选择仓库里的子目录。
    pub git_root: String,
    pub repository_url: Option<String>,
    /// 跨设备仓库身份：有远端时用规范化 URL，纯本地仓库用路径哈希。
    pub repository_identity: String,
    pub default_branch: String,
    pub current_branch: String,
    pub clean: bool,
}

/// 返回不含 userinfo 的展示 URL 和 transport-neutral identity（host/path）。
/// HTTPS、ssh://git@host/path 与 git@host:path 会得到同一仓库身份。
fn normalise_repository_url(url: &str) -> Option<(String, String)> {
    let value = url.trim();
    let (scheme, authority, path) = if let Some((scheme, rest)) = value.split_once("://") {
        let (authority, path) = rest.split_once('/')?;
        (scheme.to_ascii_lowercase(), authority, path)
    } else {
        let (authority, path) = value.rsplit_once(':')?;
        ("ssh".to_string(), authority, path)
    };
    if !matches!(scheme.as_str(), "https" | "http" | "ssh" | "git") {
        return None;
    }
    let host = authority.rsplit('@').next()?.trim().to_ascii_lowercase();
    let path = path
        .split(['?', '#'])
        .next()?
        .trim_matches('/')
        .strip_suffix(".git")
        .unwrap_or(path.split(['?', '#']).next()?.trim_matches('/'));
    if host.is_empty() || path.is_empty() {
        return None;
    }
    let identity = format!("{host}/{path}");
    Some((format!("{scheme}://{identity}"), identity))
}

/// 纯本地仓库没有可跨设备共享的 URL；用路径哈希代替，避免把绝对路径发给服务端。
fn local_repository_identity(root: &Path) -> String {
    // FNV-1a 是有意选择的稳定非安全摘要：设备路径身份不承担认证或完整性校验。
    let mut hash = 0xcbf29ce484222325_u64;
    for byte in root.to_string_lossy().as_bytes() {
        hash ^= u64::from(*byte);
        hash = hash.wrapping_mul(0x100000001b3);
    }
    format!("local:{hash:016x}")
}

#[tauri::command]
pub async fn project_repository_inspect(path: String) -> Result<RepositoryInspection, String> {
    blocking(move || {
        let workspace = Workspace::open(&path)?;
        let status = git_status(&workspace)?.ok_or(FsError::NotGitRepository)?;
        let top = git(&workspace, &["rev-parse", "--show-toplevel"])?;
        if !top.status.success() {
            return Err(FsError::NotGitRepository);
        }
        let top_display = String::from_utf8_lossy(&top.stdout).trim().to_string();
        let git_root = PathBuf::from(&top_display)
            .canonicalize()
            .unwrap_or_else(|_| PathBuf::from(&top_display));
        let remotes = git_remotes(&workspace)?;
        let origin = remotes
            .iter()
            .find(|remote| remote.name == "origin")
            .or_else(|| remotes.first());
        let (repository_url, repository_identity) = origin
            .and_then(|remote| normalise_repository_url(&remote.url))
            .map(|(url, identity)| (Some(url), identity))
            .unwrap_or_else(|| (None, local_repository_identity(&git_root)));
        let default_branch = git(
            &workspace,
            &["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"],
        )
        .ok()
        .filter(|output| output.status.success())
        .map(|output| String::from_utf8_lossy(&output.stdout).trim().to_string())
        .and_then(|name| name.strip_prefix("origin/").map(str::to_string))
        .filter(|name| !name.is_empty())
        .unwrap_or_else(|| status.branch.clone());
        Ok(RepositoryInspection {
            local_path: workspace.root().display().to_string(),
            git_root: git_root.display().to_string(),
            repository_url,
            repository_identity,
            default_branch,
            current_branch: status.branch,
            clean: status.clean,
        })
    })
    .await
}

#[tauri::command]
pub async fn workspace_open(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    terminals: State<'_, crate::terminal::TerminalState>,
    path: String,
) -> Result<WorkspaceInfo, String> {
    let requested = path.clone();
    let (workspace, info) = blocking(move || {
        let workspace = Workspace::open(&requested)?;
        let info = workspace_info(&workspace);
        Ok((workspace, info))
    })
    .await?;
    terminals.close_all().await;
    *state.current.lock().await = Some(workspace);
    audit(&app, "workspace.open", json!({ "path": path }));
    Ok(info)
}
#[tauri::command]
pub async fn workspace_close(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    terminals: State<'_, crate::terminal::TerminalState>,
) -> Result<(), String> {
    terminals.close_all().await;
    let previous = state.current.lock().await.take();
    if let Some(workspace) = previous {
        audit(
            &app,
            "workspace.close",
            json!({ "path": workspace.root().display().to_string() }),
        );
    }
    Ok(())
}
#[tauri::command]
pub async fn workspace_search(
    state: State<'_, WorkspaceState>,
    query: String,
) -> Result<Vec<SearchHit>, String> {
    let workspace = current(&state).await?;
    blocking(move || Ok(search(&workspace, &query))).await
}
