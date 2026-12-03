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
}

#[derive(Debug, Serialize)]
pub struct GitWorktree {
    pub path: String,
    pub branch: String,
    pub head: String,
    pub locked: bool,
}

#[derive(Debug, Serialize)]
pub struct GitCheckpoint {
    pub id: String,
    pub commit: String,
    pub message: String,
    pub created_at: String,
}

fn io_error(path: &Path, source: std::io::Error) -> FsError {
    FsError::Io {
        path: path.display().to_string(),
        source,
    }
}

fn relative(requested: &str) -> Result<PathBuf, FsError> {
    let requested = requested.trim();
    if requested.contains('\0') {
        return Err(FsError::NotRelative(requested.to_string()));
    }
    let path = Path::new(requested);
    if path.is_absolute() {
        return Err(FsError::NotRelative(requested.to_string()));
    }
    for component in path.components() {
        match component {
            Component::Normal(_) | Component::CurDir => {}
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => {
                return Err(FsError::NotRelative(requested.to_string()));
            }
        }
    }
    Ok(path.to_path_buf())
}

/// 解析要写入或新建的路径。已存在的目标仍要走 `Workspace::resolve`，
/// 这样符号链接逃逸不会被写入动作绕过；新目标只信任已解析的父目录。
fn resolve_for_write(workspace: &Workspace, requested: &str) -> Result<PathBuf, FsError> {
    let relative = relative(requested)?;
    let file_name = relative
        .file_name()
        .ok_or_else(|| FsError::NotRelative(requested.to_string()))?;
    let parent_rel = relative.parent().unwrap_or_else(|| Path::new(""));
    let parent_raw = parent_rel
        .components()
        .map(|component| component.as_os_str().to_string_lossy().to_string())
        .collect::<Vec<_>>()
        .join("/");
    let parent = workspace.resolve(&parent_raw)?;
    if !parent.is_dir() {
        return Err(FsError::NotADirectory(parent_raw));
    }

    let candidate = parent.join(file_name);
    match fs::symlink_metadata(&candidate) {
        Ok(metadata) => {
            if metadata.file_type().is_symlink() {
                // 悬空链接也能在这里被拦住：它的目标可能在工作区外。
                let real = candidate
                    .canonicalize()
                    .map_err(|_| FsError::NotRelative(requested.to_string()))?;
                if !real.starts_with(workspace.root()) {
                    return Err(FsError::Workspace(WorkspaceError::Outside(
                        requested.to_string(),
                    )));
                }
                return Ok(real);
            }
            Ok(candidate)
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(candidate),
        Err(error) => Err(io_error(&candidate, error)),
    }
}

pub fn workspace_info(workspace: &Workspace) -> WorkspaceInfo {
    WorkspaceInfo {
        root: workspace.root().display().to_string(),
        name: workspace
            .root()
            .file_name()
            .map(|name| name.to_string_lossy().to_string())
            .unwrap_or_else(|| workspace.root().display().to_string()),
        git: git_info(workspace),
    }
}

pub fn list_entries(workspace: &Workspace, path: &str) -> Result<Vec<Entry>, FsError> {
    let directory = workspace.resolve(path)?;
    if !directory.is_dir() {
        return Err(FsError::NotADirectory(path.to_string()));
    }
    let mut entries = Vec::new();
    for item in fs::read_dir(&directory).map_err(|error| io_error(&directory, error))? {
        let Ok(item) = item else { continue };
        let name = item.file_name().to_string_lossy().to_string();
        if name == ".git" || name == ".DS_Store" {
            continue;
        }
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
            item.metadata().ok().map(|metadata| metadata.len())
        } else {
            None
        };
        entries.push(Entry {
            name: name.clone(),
            path: join_requested(path, &name),
            kind: kind.to_string(),
            size,
        });
    }
    entries.sort_by(|left, right| {
        let left_dir = left.kind == "dir";
        let right_dir = right.kind == "dir";
        right_dir
            .cmp(&left_dir)
            .then_with(|| left.name.to_lowercase().cmp(&right.name.to_lowercase()))
    });
    Ok(entries)
}

fn join_requested(parent: &str, name: &str) -> String {
    if parent.trim().is_empty() {
        name.to_string()
    } else {
        format!("{}/{}", parent.trim_end_matches('/'), name)
    }
}

pub fn read_file(workspace: &Workspace, path: &str) -> Result<FileContent, FsError> {
    let file = workspace.resolve(path)?;
    let metadata = fs::metadata(&file).map_err(|error| io_error(&file, error))?;
    if !metadata.is_file() {
        return Err(FsError::IsDirectory(path.to_string()));
    }
    if metadata.len() > MAX_READ_BYTES {
        return Err(FsError::TooLarge {
            path: path.to_string(),
            size: metadata.len(),
            limit: MAX_READ_BYTES,
        });
    }
    let bytes = fs::read(&file).map_err(|error| io_error(&file, error))?;
    let binary = bytes.contains(&0) || std::str::from_utf8(&bytes).is_err();
    Ok(FileContent {
        path: workspace.display_path(&file),
        bytes: bytes.len() as u64,
        content: if binary {
            None
        } else {
            Some(String::from_utf8_lossy(&bytes).to_string())
        },
        preview: if binary {
            image_preview(path, &bytes)
        } else {
            None
        },
        binary,
    })
}

pub fn write_file(workspace: &Workspace, path: &str, content: &str) -> Result<(), FsError> {
    if content.len() > MAX_WRITE_BYTES {
        return Err(FsError::TooLarge {
            path: path.to_string(),
            size: content.len() as u64,
            limit: MAX_WRITE_BYTES as u64,
        });
    }
    let target = resolve_for_write(workspace, path)?;
    if let Ok(metadata) = fs::symlink_metadata(&target) {
        if metadata.is_dir() {
            return Err(FsError::IsDirectory(path.to_string()));
        }
        if !metadata.is_file() {
            return Err(FsError::NotAFile(path.to_string()));
        }
    }
    fs::write(&target, content.as_bytes()).map_err(|error| io_error(&target, error))
}

pub fn create_path(workspace: &Workspace, path: &str, kind: &str) -> Result<(), FsError> {
    if kind != "file" && kind != "dir" {
        return Err(FsError::InvalidKind(kind.to_string()));
    }
    let target = resolve_for_write(workspace, path)?;
    if fs::symlink_metadata(&target).is_ok() {
        return Err(FsError::AlreadyExists(path.to_string()));
    }
    if kind == "dir" {
        fs::create_dir(&target).map_err(|error| io_error(&target, error))
    } else {
        fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&target)
            .map_err(|error| io_error(&target, error))
            .map(|_| ())
    }
}

pub fn rename_path(workspace: &Workspace, from: &str, to: &str) -> Result<(), FsError> {
    if from.trim().is_empty() {
        return Err(FsError::IsRoot(from.to_string()));
    }
    let source = workspace.resolve(from)?;
    if source == workspace.root() {
        return Err(FsError::IsRoot(from.to_string()));
    }
    if fs::symlink_metadata(&source).is_err() {
        return Err(FsError::Io {
            path: from.to_string(),
            source: std::io::Error::from(std::io::ErrorKind::NotFound),
        });
    }
    let target = resolve_for_write(workspace, to)?;
    if fs::symlink_metadata(&target).is_ok() {
        return Err(FsError::AlreadyExists(to.to_string()));
    }
    fs::rename(&source, &target).map_err(|error| io_error(&source, error))
}

pub fn delete_path(workspace: &Workspace, path: &str) -> Result<(), FsError> {
    if path.trim().is_empty() {
        return Err(FsError::IsRoot(path.to_string()));
    }
    let target = workspace.resolve(path)?;
    if target == workspace.root() {
        return Err(FsError::IsRoot(path.to_string()));
    }
    let metadata = fs::symlink_metadata(&target).map_err(|error| io_error(&target, error))?;
    if metadata.is_dir() {
        fs::remove_dir_all(&target).map_err(|error| io_error(&target, error))
    } else {
        fs::remove_file(&target).map_err(|error| io_error(&target, error))
    }
}

pub fn search(workspace: &Workspace, query: &str) -> Vec<SearchHit> {
    let needle = query.trim().to_lowercase();
    if needle.is_empty() {
        return Vec::new();
    }
    let mut hits = Vec::new();
    walk_search(workspace, workspace.root(), &needle, 0, &mut hits);
    hits
}

fn walk_search(
    workspace: &Workspace,
    directory: &Path,
    needle: &str,
    depth: usize,
    hits: &mut Vec<SearchHit>,
) {
    if depth > 12 || hits.len() >= MAX_SEARCH_RESULTS {
        return;
    }
    let Ok(reader) = fs::read_dir(directory) else {
        return;
    };
    let mut items = reader.filter_map(Result::ok).collect::<Vec<_>>();
    items.sort_by_key(|item| item.file_name());
    for item in items {
        if hits.len() >= MAX_SEARCH_RESULTS {
            return;
        }
        let name = item.file_name().to_string_lossy().to_string();
        if name == ".DS_Store" {
            continue;
        }
        let Ok(file_type) = item.file_type() else {
            continue;
        };
        let relative = workspace.display_path(&item.path());
        if file_type.is_dir() {
            if SKIP_DIRS.contains(&name.as_str()) {
                continue;
            }
            if relative.to_lowercase().contains(needle) || name.to_lowercase().contains(needle) {
                hits.push(SearchHit {
                    path: relative.clone(),
                    name: name.clone(),
                    kind: "dir".to_string(),
                });
            }
            walk_search(workspace, &item.path(), needle, depth + 1, hits);
        } else if name.to_lowercase().contains(needle) || relative.to_lowercase().contains(needle) {
            let kind = if file_type.is_symlink() {
                "symlink"
            } else if file_type.is_file() {
                "file"
            } else {
                "other"
            };
            hits.push(SearchHit {
                path: relative,
                name,
                kind: kind.to_string(),
            });
        }
    }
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

fn status_label(index: char, worktree: char) -> &'static str {
    if index == '?' {
        return "untracked";
    }
    if matches!(index, 'U') || matches!(worktree, 'U') {
        return "conflicted";
    }
    if (index == 'A' && worktree == 'A') || (index == 'D' && worktree == 'D') {
        return "conflicted";
    }
    if index == 'D' || worktree == 'D' {
        return "deleted";
    }
    if index == 'R' || worktree == 'R' {
        return "renamed";
    }
    if index == 'C' || worktree == 'C' {
        return "copied";
    }
    if index == 'A' {
        return "added";
    }
    if index == 'M' || worktree == 'M' {
        return "modified";
    }
    "changed"
}

fn explicit_code(code: char) -> String {
    if code == ' ' {
        String::new()
    } else {
        code.to_string()
    }
}

fn is_conflict(index: char, worktree: char) -> bool {
    matches!(index, 'U')
        || matches!(worktree, 'U')
        || (index == 'A' && worktree == 'A')
        || (index == 'D' && worktree == 'D')
}

fn parse_status_output(bytes: &[u8]) -> Vec<GitFile> {
    let mut tokens = bytes
        .split(|byte| *byte == 0)
        .filter(|token| !token.is_empty());
    let mut files = Vec::new();
    while let Some(token) = tokens.next() {
        if token.len() < 4 {
            continue;
        }
        let index = token[0] as char;
        let worktree = token[1] as char;
        let path = String::from_utf8_lossy(&token[3..]).to_string();
        let mut from = None;
        if matches!(index, 'R' | 'C') || matches!(worktree, 'R' | 'C') {
            if let Some(original) = tokens.next() {
                from = Some(String::from_utf8_lossy(original).to_string());
            }
        }
        let conflicted = is_conflict(index, worktree);
        let untracked = index == '?';
        files.push(GitFile {
            path,
            status: status_label(index, worktree).to_string(),
            staged: index != ' ' && index != '?',
            from,
            index: explicit_code(index),
            worktree: explicit_code(worktree),
            unstaged: worktree != ' ' && !untracked,
            untracked,
            conflicted,
        });
    }
    files
}

/// 当前分支的 upstream 与领先/落后提交数。没有 upstream 时返回空。
fn git_tracking(workspace: &Workspace) -> (Option<String>, u32, u32) {
    let upstream = git(
        workspace,
        &[
            "rev-parse",
            "--abbrev-ref",
            "--symbolic-full-name",
            "@{upstream}",
        ],
    );
    let Ok(upstream) = upstream else {
        return (None, 0, 0);
    };
    if !upstream.status.success() {
        return (None, 0, 0);
    }
    let name = String::from_utf8_lossy(&upstream.stdout).trim().to_string();
    if name.is_empty() {
        return (None, 0, 0);
    }
    let counts = git(
        workspace,
        &["rev-list", "--left-right", "--count", "HEAD...@{upstream}"],
    );
    let (ahead, behind) = match counts {
        Ok(output) if output.status.success() => {
            let text = String::from_utf8_lossy(&output.stdout);
            let mut parts = text.split_whitespace();
            let behind = parts
                .next()
                .and_then(|value| value.parse::<u32>().ok())
                .unwrap_or(0);
            let ahead = parts
                .next()
                .and_then(|value| value.parse::<u32>().ok())
                .unwrap_or(0);
            (ahead, behind)
        }
        _ => (0, 0),
    };
    (Some(name), ahead, behind)
}

/// rebase 过程中 Git 会创建 `rebase-merge` 或 `rebase-apply` 目录；
/// 用 `--git-path` 让 worktree 也能拿到正确位置。
fn rebase_in_progress(workspace: &Workspace) -> bool {
    for name in ["rebase-merge", "rebase-apply"] {
        let Ok(output) = git(workspace, &["rev-parse", "--git-path", name]) else {
            continue;
        };
        if !output.status.success() {
            continue;
        }
        let raw = String::from_utf8_lossy(&output.stdout).trim().to_string();
        if raw.is_empty() {
            continue;
        }
        let path = PathBuf::from(&raw);
        let path = if path.is_absolute() {
            path
        } else {
            workspace.root().join(path)
        };
        if path.exists() {
            return true;
        }
    }
    false
}

pub fn git_status(workspace: &Workspace) -> Result<Option<GitStatus>, FsError> {
    let Some(info) = git_info(workspace) else {
        return Ok(None);
    };
    let output = git(
        workspace,
        &["status", "--porcelain=v1", "-z", "--untracked-files=all"],
    )?;
    if !output.status.success() {
        return Err(FsError::Git(
            String::from_utf8_lossy(&output.stderr).trim().to_string(),
        ));
    }
    let files = parse_status_output(&output.stdout);
    let conflicts = files
        .iter()
        .filter(|file| file.conflicted)
        .map(|file| file.path.clone())
        .collect::<Vec<_>>();
    let (upstream, ahead, behind) = git_tracking(workspace);
    let merging = git(
        workspace,
        &["rev-parse", "--verify", "--quiet", "MERGE_HEAD"],
    )
    .map(|output| output.status.success())
    .unwrap_or(false);
    Ok(Some(GitStatus {
        branch: info.branch,
        upstream,
        ahead,
        behind,
        conflicts,
        merging,
        rebasing: rebase_in_progress(workspace),
        clean: files.is_empty(),
        files,
    }))
}

/// 读取某个 revision 下的文件字节。`revision` 形如 `HEAD:path`、`:path`。
/// 路径不存在（新增文件、根提交）时返回 `None` 而不是错误。
fn git_blob(workspace: &Workspace, revision: &str) -> Option<Vec<u8>> {
    let output = git(workspace, &["show", revision]).ok()?;
    if !output.status.success() {
        return None;
    }
    Some(output.stdout)
}

/// 二进制文件里可以直接在 Diff 视图预览的图片格式。
fn image_mime(path: &str) -> Option<&'static str> {
    let extension = path.rsplit('.').next()?.to_ascii_lowercase();
    match extension.as_str() {
        "png" => Some("image/png"),
        "jpg" | "jpeg" => Some("image/jpeg"),
        "gif" => Some("image/gif"),
        "webp" => Some("image/webp"),
        "bmp" => Some("image/bmp"),
        "ico" => Some("image/x-icon"),
        "avif" => Some("image/avif"),
        _ => None,
    }
}

fn image_preview(path: &str, bytes: &[u8]) -> Option<String> {
    let mime = image_mime(path)?;
    if bytes.len() as u64 > MAX_READ_BYTES {
        return None;
    }
    Some(format!("data:{mime};base64,{}", BASE64.encode(bytes)))
}

/// Diff 单侧的内容：文本、字节数与可选的图片预览。
#[derive(Default)]
struct BlobInfo {
    text: String,
    binary: bool,
    size: Option<u64>,
    preview: Option<String>,
}

fn inspect_blob(path: &str, bytes: Option<Vec<u8>>) -> BlobInfo {
    let Some(bytes) = bytes else {
        return BlobInfo::default();
    };
    let binary = bytes.contains(&0) || std::str::from_utf8(&bytes).is_err();
    BlobInfo {
        text: if binary {
            String::new()
        } else {
            String::from_utf8_lossy(&bytes).to_string()
        },
        binary,
        size: Some(bytes.len() as u64),
        preview: if binary {
            image_preview(path, &bytes)
        } else {
            None
        },
    }
}

fn inspect_working_tree(workspace: &Workspace, path: &str) -> BlobInfo {
    let Ok(file) = workspace.resolve(path) else {
        return BlobInfo::default();
    };
    let Ok(metadata) = fs::metadata(&file) else {
        return BlobInfo::default();
    };
    if !metadata.is_file() {
        return BlobInfo::default();
    }
    let size = metadata.len();
    if size > MAX_READ_BYTES {
        return BlobInfo {
            size: Some(size),
            ..BlobInfo::default()
        };
    }
    inspect_blob(path, fs::read(&file).ok())
}

fn revision_of_head(workspace: &Workspace) -> Option<String> {
    let output = git(workspace, &["rev-parse", "--verify", "--quiet", "HEAD"]).ok()?;
    if !output.status.success() {
        return None;
    }
    let hash = String::from_utf8_lossy(&output.stdout).trim().to_string();
    if hash.is_empty() {
        None
    } else {
        Some(hash)
    }
}

/// `mode`：
/// * `head`（默认）—— HEAD 与工作区比较，用于整体变更审阅；
/// * `worktree` —— 索引区与工作区比较，对应「未暂存」；
/// * `staged` —— HEAD 与索引区比较，对应「已暂存」；
/// * `commit` —— 提交的父版本与提交比较，需要 `commit` 参数。
pub fn git_diff(
    workspace: &Workspace,
    path: &str,
    mode: &str,
    commit: Option<&str>,
) -> Result<GitDiff, FsError> {
    relative(path)?;
    if path.trim().is_empty() {
        return Err(FsError::NotRelative(path.to_string()));
    }
    match mode {
        "commit" => {
            let commit =
                commit.ok_or_else(|| FsError::Git("commit hash is required".to_string()))?;
            return git_commit_diff(workspace, commit, path);
        }
        "worktree" | "staged" | "head" => {}
        other => return Err(FsError::Git(format!("unknown diff mode '{other}'"))),
    }
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let file = status
        .files
        .iter()
        .find(|file| file.path == path)
        .cloned()
        .ok_or_else(|| FsError::Git(format!("'{path}' has no uncommitted changes")))?;

    let original = match mode {
        "head" => {
            if file.untracked {
                BlobInfo::default()
            } else {
                let from = file.from.as_deref().unwrap_or(&file.path);
                inspect_blob(from, git_blob(workspace, &format!("HEAD:{from}")))
            }
        }
        "staged" => {
            let from = file.from.as_deref().unwrap_or(&file.path);
            if file.status == "added" || revision_of_head(workspace).is_none() {
                BlobInfo::default()
            } else {
                inspect_blob(from, git_blob(workspace, &format!("HEAD:{from}")))
            }
        }
        _ => {
            // worktree：未跟踪文件没有索引版本。
            if file.untracked {
                BlobInfo::default()
            } else {
                inspect_blob(path, git_blob(workspace, &format!(":{path}")))
            }
        }
    };

    let modified = match mode {
        "staged" => inspect_blob(path, git_blob(workspace, &format!(":{path}"))),
        _ => {
            if file.status == "deleted" {
                BlobInfo::default()
            } else {
                inspect_working_tree(workspace, path)
            }
        }
    };

    Ok(GitDiff {
        path: file.path.clone(),
        status: file.status.clone(),
        binary: original.binary || modified.binary,
        original_size: original.size,
        modified_size: modified.size,
        original_preview: original.preview,
        modified_preview: modified.preview,
        original: original.text,
        modified: modified.text,
    })
}

pub fn git_commit(workspace: &Workspace, message: &str) -> Result<GitStatus, FsError> {
    let message = message.trim();
    if message.is_empty() {
        return Err(FsError::Git("commit message is required".to_string()));
    }
    if message.len() > 500 || message.contains('\0') {
        return Err(FsError::Git("commit message is invalid".to_string()));
    }
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    if !status.conflicts.is_empty() {
        return Err(FsError::Git(
            "resolve merge conflicts before committing".to_string(),
        ));
    }
    if status.rebasing {
        return Err(FsError::Git(
            "rebase is in progress; continue or abort it first".to_string(),
        ));
    }
    // 只提交已暂存的内容：Git 面板的语义是索引区决定这次提交，
    // 不能像早期实现那样顺手 `git add -A` 把未暂存修改一起带走。
    // 合并提交例外：冲突全部按 ours 解决后索引与 HEAD 相同，仍然需要收尾提交。
    let merging = git(
        workspace,
        &["rev-parse", "--verify", "--quiet", "MERGE_HEAD"],
    )?
    .status
    .success();
    if !merging && !status.files.iter().any(|file| file.staged) {
        return Err(FsError::NothingToCommit);
    }
    let commit = git(workspace, &["commit", "-m", message])?;
    if !commit.status.success() {
        return Err(FsError::Git(
            String::from_utf8_lossy(&commit.stderr).trim().to_string(),
        ));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

/// 只允许操作 Git 变更列表里已有的路径，避免命令把任意工作区路径塞进索引。
fn require_git_change<'a>(status: &'a GitStatus, path: &str) -> Result<&'a GitFile, FsError> {
    status
        .files
        .iter()
        .find(|file| file.path == path || file.from.as_deref() == Some(path))
        .ok_or_else(|| FsError::Git(format!("'{path}' has no uncommitted changes")))
}

pub fn git_stage(workspace: &Workspace, path: &str) -> Result<GitStatus, FsError> {
    relative(path)?;
    if path.trim().is_empty() {
        return Err(FsError::NotRelative(path.to_string()));
    }
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    require_git_change(&status, path)?;
    let add = git(workspace, &["add", "-A", "--", path])?;
    if !add.status.success() {
        return Err(FsError::Git(
            String::from_utf8_lossy(&add.stderr).trim().to_string(),
        ));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

pub fn git_unstage(workspace: &Workspace, path: &str) -> Result<GitStatus, FsError> {
    relative(path)?;
    if path.trim().is_empty() {
        return Err(FsError::NotRelative(path.to_string()));
    }
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let file = require_git_change(&status, path)?.clone();
    if !file.staged {
        return Err(FsError::Git(format!("'{path}' is not staged")));
    }
    // 重命名的暂存包含「删除旧路径 + 新增新路径」，必须一起回退。
    let mut targets = vec![path.to_string()];
    if let Some(from) = file.from.as_deref() {
        targets.push(from.to_string());
    }
    // `git restore --staged` 需要 Git 2.23；旧版本退回 reset。
    let restore_args = {
        let mut args = vec!["restore", "--staged", "--"];
        args.extend(targets.iter().map(String::as_str));
        git(workspace, &args)?
    };
    let output = if restore_args.status.success() {
        restore_args
    } else {
        let mut args = if revision_of_head(workspace).is_some() {
            vec!["reset", "-q", "HEAD", "--"]
        } else {
            // 还没有首个提交时索引区没有 HEAD 可回退，只能把文件移出索引。
            vec!["rm", "--cached", "-r", "--quiet", "--"]
        };
        args.extend(targets.iter().map(String::as_str));
        git(workspace, &args)?
    };
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

pub fn git_stage_all(workspace: &Workspace) -> Result<GitStatus, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let output = git(workspace, &["add", "-A"])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

pub fn git_unstage_all(workspace: &Workspace) -> Result<GitStatus, FsError> {
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    if !status.files.iter().any(|file| file.staged) {
        return Ok(status);
    }
    let output = if revision_of_head(workspace).is_some() {
        git(workspace, &["reset", "-q", "HEAD"])?
    } else {
        git(workspace, &["rm", "--cached", "-r", "--quiet", "."])?
    };
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

pub fn git_discard(workspace: &Workspace, path: &str) -> Result<GitStatus, FsError> {
    relative(path)?;
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let file = require_git_change(&status, path)?.clone();
    // 只有「已暂存且没有工作区改动」才拒绝丢弃，避免误删索引区内容；
    // MM 文件可以丢弃工作区部分，索引区保持不动。
    if file.staged && !file.unstaged && !file.untracked {
        return Err(FsError::StillStaged(path.to_string()));
    }
    if file.status == "untracked" {
        let target = resolve_for_write(workspace, path)?;
        let metadata = fs::symlink_metadata(&target).map_err(|error| io_error(&target, error))?;
        if metadata.is_dir() {
            fs::remove_dir_all(&target).map_err(|error| io_error(&target, error))?;
        } else {
            fs::remove_file(&target).map_err(|error| io_error(&target, error))?;
        }
    } else {
        let checkout = git(workspace, &["checkout", "--", path])?;
        if !checkout.status.success() {
            return Err(FsError::Git(
                String::from_utf8_lossy(&checkout.stderr).trim().to_string(),
            ));
        }
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

fn parse_branch_list(bytes: &[u8]) -> Vec<GitBranch> {
    String::from_utf8_lossy(bytes)
        .lines()
        .filter_map(|line| {
            let mut parts = line.split('\0');
            let name = parts.next()?.trim().to_string();
            if name.is_empty() {
                return None;
            }
            let current = parts.next().map(str::trim).unwrap_or("") == "*";
            let upstream = parts
                .next()
                .map(str::trim)
                .filter(|value| !value.is_empty())
                .map(str::to_string);
            Some(GitBranch {
                name,
                current,
                upstream,
            })
        })
        .collect()
}

pub fn git_branches(workspace: &Workspace) -> Result<Vec<GitBranch>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let output = git(
        workspace,
        &[
            "for-each-ref",
            "--format=%(refname:short)%00%(HEAD)%00%(upstream:short)",
            "refs/heads",
        ],
    )?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    let mut branches = parse_branch_list(&output.stdout);
    branches.sort_by(|left, right| {
        right
            .current
            .cmp(&left.current)
            .then_with(|| left.name.to_lowercase().cmp(&right.name.to_lowercase()))
    });
    Ok(branches)
}

fn valid_branch_name(workspace: &Workspace, branch: &str) -> Result<String, FsError> {
    let branch = checked_branch(branch)?;
    let check = git(workspace, &["check-ref-format", "--branch", branch])?;
    if !check.status.success() {
        return Err(FsError::Git(format!("branch name '{branch}' is invalid")));
    }
    Ok(branch.to_string())
}

pub fn git_branch_create(
    workspace: &Workspace,
    branch: &str,
    checkout: bool,
) -> Result<Vec<GitBranch>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let branch = valid_branch_name(workspace, branch)?;
    let exists = git(
        workspace,
        &[
            "show-ref",
            "--verify",
            "--quiet",
            &format!("refs/heads/{branch}"),
        ],
    )?;
    if exists.status.success() {
        return Err(FsError::Git(format!("branch {branch} already exists")));
    }
    let output = if checkout {
        git(workspace, &["checkout", "-b", &branch, "--"])?
    } else {
        git(workspace, &["branch", &branch])?
    };
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_branches(workspace)
}

pub fn git_branch_delete(
    workspace: &Workspace,
    branch: &str,
    force: bool,
) -> Result<Vec<GitBranch>, FsError> {
    let branch = valid_branch_name(workspace, branch)?;
    let branches = git_branches(workspace)?;
    if branches
        .iter()
        .any(|item| item.current && item.name == branch)
    {
        return Err(FsError::Git("cannot delete the current branch".to_string()));
    }
    if !branches.iter().any(|item| item.name == branch) {
        return Err(FsError::Git(format!("branch {branch} does not exist")));
    }
    let output = git(
        workspace,
        &["branch", if force { "-D" } else { "-d" }, &branch],
    )?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_branches(workspace)
}

pub fn git_checkout(workspace: &Workspace, branch: &str) -> Result<GitStatus, FsError> {
    let branch = checked_branch(branch)?;
    // 末尾的 `--` 把参数固定在"分支"位置，避免同名文件被当成路径恢复。
    let output = git(workspace, &["checkout", branch, "--"])?;
    if !output.status.success() {
        return Err(FsError::Git(
            String::from_utf8_lossy(&output.stderr).trim().to_string(),
        ));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

fn checked_branch(branch: &str) -> Result<&str, FsError> {
    let branch = branch.trim();
    if branch.is_empty() || branch.len() > 200 || branch.contains('\0') || branch.starts_with('-') {
        return Err(FsError::Git("branch name is invalid".to_string()));
    }
    Ok(branch)
}

fn git_name_list(workspace: &Workspace, args: &[&str]) -> Result<Vec<String>, FsError> {
    let output = git(workspace, args)?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    Ok(String::from_utf8_lossy(&output.stdout)
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .map(str::to_string)
        .collect())
}

/// 切换分支前的安全检查：找出本地改动与目标分支重叠的文件，
/// 以及会被目标分支覆盖的未跟踪文件。不修改工作区。
pub fn git_checkout_preview(
    workspace: &Workspace,
    branch: &str,
) -> Result<CheckoutPreview, FsError> {
    let branch = checked_branch(branch)?;
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let verify = git(
        workspace,
        &[
            "rev-parse",
            "--verify",
            "--quiet",
            &format!("refs/heads/{branch}"),
        ],
    )?;
    if !verify.status.success() {
        return Err(FsError::Git(format!("branch {branch} does not exist")));
    }
    if status.clean {
        return Ok(CheckoutPreview {
            branch: branch.to_string(),
            conflicts: vec![],
            untracked: vec![],
        });
    }

    let local = git_name_list(workspace, &["diff", "--name-only", "HEAD"]).unwrap_or_default();
    let target =
        git_name_list(workspace, &["diff", "--name-only", "HEAD", branch]).unwrap_or_default();
    let target_set: std::collections::HashSet<&str> = target.iter().map(String::as_str).collect();
    // 本地内容如果已经等于目标分支版本，Git 允许直接切换，不算冲突。
    let conflicts = local
        .into_iter()
        .filter(|path| target_set.contains(path.as_str()))
        .filter(|path| {
            !matches!(
                git(workspace, &["diff", "--quiet", branch, "--", path]),
                Ok(output) if output.status.success()
            )
        })
        .collect::<Vec<String>>();

    let untracked = status
        .files
        .iter()
        .filter(|file| file.status == "untracked")
        .map(|file| file.path.clone())
        .collect::<Vec<String>>();
    let untracked = if untracked.is_empty() {
        vec![]
    } else {
        let tree =
            git_name_list(workspace, &["ls-tree", "-r", "--name-only", branch]).unwrap_or_default();
        let tree_set: std::collections::HashSet<&str> = tree.iter().map(String::as_str).collect();
        untracked
            .into_iter()
            .filter(|path| tree_set.contains(path.as_str()))
            .collect()
    };

    Ok(CheckoutPreview {
        branch: branch.to_string(),
        conflicts,
        untracked,
    })
}

fn parse_tag_list(bytes: &[u8]) -> Vec<GitTag> {
    let mut tags = String::from_utf8_lossy(bytes)
        .lines()
        .filter_map(|line| {
            let mut parts = line.split('\0');
            let name = parts.next()?.trim().to_string();
            if name.is_empty() {
                return None;
            }
            Some(GitTag {
                name,
                target: parts.next().unwrap_or("").to_string(),
                subject: parts.next().unwrap_or("").to_string(),
            })
        })
        .collect::<Vec<_>>();
    tags.sort_by(|left, right| left.name.cmp(&right.name));
    tags
}

pub fn git_tags(workspace: &Workspace) -> Result<Vec<GitTag>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let output = git(
        workspace,
        &[
            "for-each-ref",
            "--format=%(refname:short)%00%(objectname:short)%00%(subject)",
            "refs/tags",
        ],
    )?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    Ok(parse_tag_list(&output.stdout))
}

fn checked_tag_name(workspace: &Workspace, name: &str) -> Result<String, FsError> {
    let name = name.trim();
    if name.is_empty() || name.len() > 200 || name.contains('\0') || name.starts_with('-') {
        return Err(FsError::Git("tag name is invalid".to_string()));
    }
    let check = git(
        workspace,
        &["check-ref-format", &format!("refs/tags/{name}")],
    )?;
    if !check.status.success() {
        return Err(FsError::Git(format!("tag name '{name}' is invalid")));
    }
    Ok(name.to_string())
}

pub fn git_tag_create(
    workspace: &Workspace,
    name: &str,
    message: &str,
    hash: Option<&str>,
) -> Result<Vec<GitTag>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let name = checked_tag_name(workspace, name)?;
    let exists = git(
        workspace,
        &[
            "show-ref",
            "--verify",
            "--quiet",
            &format!("refs/tags/{name}"),
        ],
    )?;
    if exists.status.success() {
        return Err(FsError::Git(format!("tag {name} already exists")));
    }
    let message = message.trim();
    if message.len() > 500 || message.contains('\0') {
        return Err(FsError::Git("tag message is invalid".to_string()));
    }
    let target = match hash {
        Some(hash) => {
            let hash = checked_commit_hash(hash)?;
            let verify = git(
                workspace,
                &[
                    "rev-parse",
                    "--verify",
                    "--quiet",
                    &format!("{hash}^{{commit}}"),
                ],
            )?;
            if !verify.status.success() {
                return Err(FsError::Git(format!("commit {hash} not found")));
            }
            hash
        }
        None => revision_of_head(workspace)
            .ok_or_else(|| FsError::Git("there is no commit to tag".to_string()))?,
    };
    let output = if message.is_empty() {
        git(workspace, &["tag", &name, &target])?
    } else {
        git(workspace, &["tag", "-a", &name, "-m", message, &target])?
    };
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_tags(workspace)
}

pub fn git_tag_delete(workspace: &Workspace, name: &str) -> Result<Vec<GitTag>, FsError> {
    let name = checked_tag_name(workspace, name)?;
    if !git_tags(workspace)?.iter().any(|tag| tag.name == name) {
        return Err(FsError::Git(format!("tag {name} does not exist")));
    }
    let output = git(workspace, &["tag", "-d", &name])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_tags(workspace)
}

fn is_doc_path(path: &str) -> bool {
    let lowered = path.to_ascii_lowercase();
    lowered.starts_with("docs/")
        || lowered.ends_with(".md")
        || lowered.ends_with(".mdx")
        || lowered.ends_with(".rst")
        || lowered.ends_with(".txt")
}

fn is_test_path(path: &str) -> bool {
    let lowered = path.to_ascii_lowercase();
    lowered.contains("test") || lowered.contains("spec") || lowered.contains("__tests__")
}

fn is_config_path(path: &str) -> bool {
    let lowered = path.to_ascii_lowercase();
    if lowered.starts_with(".github/") || lowered.starts_with("docker") {
        return true;
    }
    let name = lowered.rsplit('/').next().unwrap_or("");
    matches!(
        name,
        "package.json"
            | "package-lock.json"
            | "pnpm-lock.yaml"
            | "yarn.lock"
            | "cargo.toml"
            | "cargo.lock"
            | "pyproject.toml"
            | "requirements.txt"
            | "go.mod"
            | "go.sum"
            | "makefile"
            | ".gitignore"
            | ".dockerignore"
    )
}

/// 只有当全部暂存文件位于同一个顶层目录时，才把它作为 Conventional Commit 的 scope。
fn commit_scope(paths: &[&str]) -> Option<String> {
    let mut scope: Option<&str> = None;
    for path in paths {
        if !path.contains('/') {
            return None;
        }
        let segment = path.split('/').next().unwrap_or("");
        if segment.is_empty() {
            return None;
        }
        match scope {
            None => scope = Some(segment),
            Some(current) if current == segment => {}
            _ => return None,
        }
    }
    let cleaned: String = scope?
        .chars()
        .filter(|value| value.is_ascii_alphanumeric() || matches!(value, '-' | '_' | '.'))
        .take(20)
        .collect::<String>()
        .to_ascii_lowercase();
    if cleaned.is_empty() {
        None
    } else {
        Some(cleaned)
    }
}

/// 按 Conventional Commits 规则，从已暂存文件生成一条可编辑的提交说明。
pub fn git_suggest_commit(workspace: &Workspace) -> Result<GitCommitSuggestion, FsError> {
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    if !status.conflicts.is_empty() {
        return Err(FsError::Git(
            "resolve conflicts before suggesting a commit".to_string(),
        ));
    }
    let staged = status
        .files
        .iter()
        .filter(|file| file.staged)
        .collect::<Vec<_>>();
    if staged.is_empty() {
        return Err(FsError::NothingToCommit);
    }
    let paths = staged.iter().map(|file| file.path.as_str()).collect::<Vec<_>>();
    let added = staged
        .iter()
        .any(|file| file.index == "A" || file.status == "added");
    let deleted = staged.iter().any(|file| file.status == "deleted");
    let all_docs = paths.iter().all(|path| is_doc_path(path));
    let all_tests = paths.iter().all(|path| is_test_path(path));
    let all_config = paths.iter().all(|path| is_config_path(path));
    let kind = if all_docs {
        "docs"
    } else if all_tests {
        "test"
    } else if all_config {
        "chore"
    } else if added {
        "feat"
    } else if deleted {
        "refactor"
    } else {
        "fix"
    };
    let scope = commit_scope(&paths);
    let subject = if paths.len() == 1 {
        let name = paths[0].rsplit('/').next().unwrap_or(paths[0]);
        if deleted {
            format!("删除 {name}")
        } else {
            format!("更新 {name}")
        }
    } else if deleted && !added {
        format!("删除 {} 个文件", paths.len())
    } else {
        format!("更新 {} 个文件", paths.len())
    };
    let message = format!(
        "{kind}{}: {subject}",
        scope.map(|value| format!("({value})")).unwrap_or_default()
    );
    Ok(GitCommitSuggestion {
        message,
        staged: staged.len(),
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

fn checked_commit_hash(hash: &str) -> Result<String, FsError> {
    let hash = hash.trim();
    if hash.len() < 4
        || hash.len() > 40
        || !hash
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
    {
        return Err(FsError::Git("commit hash is invalid".to_string()));
    }
    Ok(hash.to_string())
}

fn parse_refs(raw: &str) -> Vec<String> {
    raw.split(',')
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(str::to_string)
        .collect()
}

fn parse_log(bytes: &[u8]) -> Vec<GitCommit> {
    String::from_utf8_lossy(bytes)
        .lines()
        .filter_map(|line| {
            let mut parts = line.split('\0');
            let hash = parts.next()?.trim().to_string();
            if hash.is_empty() {
                return None;
            }
            Some(GitCommit {
                hash,
                short: parts.next().unwrap_or("").to_string(),
                author: parts.next().unwrap_or("").to_string(),
                email: parts.next().unwrap_or("").to_string(),
                date: parts.next().unwrap_or("").to_string(),
                subject: parts.next().unwrap_or("").to_string(),
                refs: parse_refs(parts.next().unwrap_or("")),
                parents: parts
                    .next()
                    .unwrap_or("")
                    .split_whitespace()
                    .map(str::to_string)
                    .collect(),
            })
        })
        .collect()
}

/// 提交列表与详情共用的字段顺序：哈希、短哈希、作者、邮箱、时间、标题、refs、父提交。
const LOG_FORMAT: &str = "--format=%H%x00%h%x00%an%x00%ae%x00%aI%x00%s%x00%D%x00%P";

pub fn git_log(workspace: &Workspace, limit: usize) -> Result<Vec<GitCommit>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let limit = limit.clamp(1, 200);
    let output = git(
        workspace,
        &["log", &format!("--max-count={limit}"), LOG_FORMAT],
    )?;
    if !output.status.success() {
        // 空仓库（还没有首个提交）不是错误，返回空历史。
        if revision_of_head(workspace).is_none() {
            return Ok(Vec::new());
        }
        return Err(FsError::Git(git_failure_message(&output)));
    }
    Ok(parse_log(&output.stdout))
}

/// 单个文件的历史（跟随重命名）。未跟踪文件没有历史，返回空。
pub fn git_file_history(
    workspace: &Workspace,
    path: &str,
    limit: usize,
) -> Result<Vec<GitCommit>, FsError> {
    relative(path)?;
    if path.trim().is_empty() {
        return Err(FsError::NotRelative(path.to_string()));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let limit = limit.clamp(1, 200);
    let output = git(
        workspace,
        &[
            "log",
            &format!("--max-count={limit}"),
            LOG_FORMAT,
            "--follow",
            "--",
            path,
        ],
    )?;
    if !output.status.success() {
        return Ok(Vec::new());
    }
    Ok(parse_log(&output.stdout))
}

const MAX_BLAME_LINES: usize = 4000;

/// 解析 `git blame --line-porcelain`：缺省行只有头部，元数据按提交分块出现。
fn parse_blame(bytes: &[u8]) -> (Vec<GitBlameLine>, bool) {
    let mut lines = Vec::new();
    let mut hash = String::new();
    let mut author = String::new();
    let mut time = 0i64;
    let mut truncated = false;
    for line in String::from_utf8_lossy(bytes).lines() {
        if let Some(content) = line.strip_prefix('\t') {
            if lines.len() >= MAX_BLAME_LINES {
                truncated = true;
                break;
            }
            lines.push(GitBlameLine {
                line: lines.len() as u32 + 1,
                short: hash.chars().take(8).collect(),
                hash: hash.clone(),
                author: author.clone(),
                time,
                content: content.to_string(),
            });
            continue;
        }
        let raw = line.as_bytes();
        if raw.len() > 40 && raw[40] == b' ' && raw[..40].iter().all(u8::is_ascii_hexdigit) {
            hash = String::from_utf8_lossy(&raw[..40]).to_string();
            continue;
        }
        if let Some(value) = line.strip_prefix("author ") {
            author = value.to_string();
            continue;
        }
        if let Some(value) = line.strip_prefix("author-time ") {
            time = value.trim().parse::<i64>().unwrap_or(0);
        }
    }
    (lines, truncated)
}

pub fn git_blame(workspace: &Workspace, path: &str) -> Result<GitBlame, FsError> {
    relative(path)?;
    if path.trim().is_empty() {
        return Err(FsError::NotRelative(path.to_string()));
    }
    let resolved = workspace.resolve(path)?;
    if !resolved.is_file() {
        return Err(FsError::NotAFile(path.to_string()));
    }
    let output = git(workspace, &["blame", "--line-porcelain", "--", path])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    let (lines, truncated) = parse_blame(&output.stdout);
    Ok(GitBlame {
        path: path.to_string(),
        lines,
        truncated,
    })
}

fn parse_name_status(text: &str) -> Vec<(String, String, Option<String>)> {
    let mut result = Vec::new();
    for line in text.lines() {
        let mut parts = line.split('\t');
        let Some(status) = parts.next() else { continue };
        let label = match status.chars().next().unwrap_or('M') {
            'A' => "added",
            'D' => "deleted",
            'R' => "renamed",
            'C' => "copied",
            'T' => "changed",
            _ => "modified",
        };
        let renamed = status.starts_with('R') || status.starts_with('C');
        let from = if renamed {
            parts.next().map(str::to_string)
        } else {
            None
        };
        let path = parts.next();
        if let Some(path) = path {
            if !path.is_empty() {
                result.push((path.to_string(), label.to_string(), from));
            }
        }
    }
    result
}

fn parse_numstat(bytes: &[u8]) -> std::collections::HashMap<String, (u64, u64, bool)> {
    let mut result = std::collections::HashMap::new();
    let mut tokens = bytes
        .split(|byte| *byte == 0)
        .filter(|token| !token.is_empty())
        .map(|token| String::from_utf8_lossy(token).to_string());
    while let Some(token) = tokens.next() {
        let mut parts = token.splitn(3, '\t');
        let added = parts.next().unwrap_or("-");
        let removed = parts.next().unwrap_or("-");
        let Some(path) = parts.next() else { continue };
        let binary = added == "-" || removed == "-";
        let stats = (
            added.parse::<u64>().unwrap_or(0),
            removed.parse::<u64>().unwrap_or(0),
            binary,
        );
        if path.is_empty() {
            // 重命名：<added>\t<removed>\t\0<old>\0<new>\0
            let _old = tokens.next();
            if let Some(new_path) = tokens.next() {
                result.insert(new_path, stats);
            }
        } else {
            result.insert(path.to_string(), stats);
        }
    }
    result
}

pub fn git_commit_detail(workspace: &Workspace, hash: &str) -> Result<GitCommitDetail, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let hash = checked_commit_hash(hash)?;
    let info = git(workspace, &["show", "-s", LOG_FORMAT, &hash])?;
    if !info.status.success() {
        return Err(FsError::Git(git_failure_message(&info)));
    }
    let commit = parse_log(&info.stdout)
        .into_iter()
        .next()
        .ok_or_else(|| FsError::Git(format!("commit {hash} not found")))?;

    // 合并提交要和第一父提交比较；diff-tree 默认对合并提交不输出内容。
    let parents = git(workspace, &["rev-list", "--parents", "-n", "1", &hash])?;
    let parent = if parents.status.success() {
        String::from_utf8_lossy(&parents.stdout)
            .split_whitespace()
            .nth(1)
            .map(str::to_string)
    } else {
        None
    };
    let statuses = match parent.as_deref() {
        Some(parent) => git(workspace, &["diff", "--name-status", parent, &hash])?,
        None => git(
            workspace,
            &[
                "diff-tree",
                "--no-commit-id",
                "--root",
                "-r",
                "--name-status",
                &hash,
            ],
        )?,
    };
    let numstat = match parent.as_deref() {
        Some(parent) => git(workspace, &["diff", "--numstat", "-z", parent, &hash])?,
        None => git(
            workspace,
            &[
                "diff-tree",
                "--no-commit-id",
                "--root",
                "-r",
                "-z",
                "--numstat",
                &hash,
            ],
        )?,
    };
    if !statuses.status.success() || !numstat.status.success() {
        return Err(FsError::Git(git_failure_message(
            if !statuses.status.success() {
                &statuses
            } else {
                &numstat
            },
        )));
    }
    let stats = parse_numstat(&numstat.stdout);
    let files = parse_name_status(&String::from_utf8_lossy(&statuses.stdout))
        .into_iter()
        .map(|(path, status, from)| {
            let (added, removed, binary) = stats.get(&path).copied().unwrap_or((0, 0, false));
            GitCommitFile {
                path,
                status,
                from,
                added,
                removed,
                binary,
            }
        })
        .collect();
    Ok(GitCommitDetail { commit, files })
}

pub fn git_commit_diff(workspace: &Workspace, hash: &str, path: &str) -> Result<GitDiff, FsError> {
    relative(path)?;
    if path.trim().is_empty() {
        return Err(FsError::NotRelative(path.to_string()));
    }
    let hash = checked_commit_hash(hash)?;
    let verify = git(
        workspace,
        &[
            "rev-parse",
            "--verify",
            "--quiet",
            &format!("{hash}^{{commit}}"),
        ],
    )?;
    if !verify.status.success() {
        return Err(FsError::Git(format!("commit {hash} not found")));
    }
    let detail = git_commit_detail(workspace, &hash)?;
    let file = detail
        .files
        .iter()
        .find(|file| file.path == path)
        .ok_or_else(|| FsError::Git(format!("'{path}' is not changed by this commit")))?;
    let original_path = file.from.as_deref().unwrap_or(path);
    let original = inspect_blob(
        original_path,
        git_blob(workspace, &format!("{hash}^:{original_path}")),
    );
    let modified = inspect_blob(path, git_blob(workspace, &format!("{hash}:{path}")));
    Ok(GitDiff {
        path: path.to_string(),
        status: file.status.clone(),
        binary: original.binary || modified.binary || file.binary,
        original_size: original.size,
        modified_size: modified.size,
        original_preview: original.preview,
        modified_preview: modified.preview,
        original: original.text,
        modified: modified.text,
    })
}

pub fn git_remotes(workspace: &Workspace) -> Result<Vec<GitRemote>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let output = git(workspace, &["remote", "-v"])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    let mut seen = std::collections::HashSet::new();
    let mut remotes = Vec::new();
    for line in String::from_utf8_lossy(&output.stdout).lines() {
        let mut parts = line.split_whitespace();
        let Some(name) = parts.next() else { continue };
        let Some(url) = parts.next() else { continue };
        if parts.next() != Some("(fetch)") {
            continue;
        }
        if !seen.insert(name.to_string()) {
            continue;
        }
        remotes.push(GitRemote {
            name: name.to_string(),
            url: url.to_string(),
        });
    }
    Ok(remotes)
}

fn checked_remote_name(name: &str) -> Result<String, FsError> {
    let name = name.trim();
    if name.is_empty()
        || name.len() > 100
        || name.contains('\0')
        || name.starts_with('-')
        || !name
            .chars()
            .all(|value| value.is_ascii_alphanumeric() || matches!(value, '.' | '_' | '-'))
    {
        return Err(FsError::Git("remote name is invalid".to_string()));
    }
    Ok(name.to_string())
}

/// 只允许网络型远端地址：拒绝本地路径与 file://，避免 fetch 读到工作区外的仓库。
fn checked_remote_url(url: &str) -> Result<String, FsError> {
    let url = url.trim();
    if url.is_empty() || url.len() > 500 || url.contains('\0') || url.starts_with('-') {
        return Err(FsError::Git("remote url is invalid".to_string()));
    }
    let lowered = url.to_ascii_lowercase();
    let allowed = lowered.starts_with("https://")
        || lowered.starts_with("http://")
        || lowered.starts_with("ssh://")
        || lowered.starts_with("git://")
        || (lowered.starts_with("git@") && url.contains(':'));
    if !allowed {
        return Err(FsError::Git(
            "remote url must use http(s), ssh or git".to_string(),
        ));
    }
    Ok(url.to_string())
}

pub fn git_remote_add(
    workspace: &Workspace,
    name: &str,
    url: &str,
) -> Result<Vec<GitRemote>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let name = checked_remote_name(name)?;
    let url = checked_remote_url(url)?;
    if git_remotes(workspace)?.iter().any(|remote| remote.name == name) {
        return Err(FsError::Git(format!("remote {name} already exists")));
    }
    let output = git(workspace, &["remote", "add", &name, &url])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_remotes(workspace)
}

pub fn git_remote_remove(workspace: &Workspace, name: &str) -> Result<Vec<GitRemote>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let name = checked_remote_name(name)?;
    if !git_remotes(workspace)?.iter().any(|remote| remote.name == name) {
        return Err(FsError::Git(format!("remote {name} does not exist")));
    }
    let output = git(workspace, &["remote", "remove", &name])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_remotes(workspace)
}

/// 把 https / ssh / scp 形式的远端地址拆成 (host, owner/repo)。
fn parse_remote_url(url: &str) -> Option<(String, String)> {
    let raw = url.trim().trim_end_matches('/');
    let raw = raw.strip_suffix(".git").unwrap_or(raw);
    let (host, path) = if let Some((_, rest)) = raw.split_once("://") {
        let rest = rest.split_once('@').map(|(_, value)| value).unwrap_or(rest);
        match rest.split_once('/') {
            Some((host, path)) => (host, path),
            None => return None,
        }
    } else {
        let (authority, path) = raw.split_once(':')?;
        let host = authority
            .rsplit_once('@')
            .map(|(_, value)| value)
            .unwrap_or(authority);
        (host, path)
    };
    let host = host.trim().to_ascii_lowercase();
    let path = path.trim_matches('/').to_string();
    if host.is_empty() || path.is_empty() {
        return None;
    }
    Some((host, path))
}

fn provider_for(host: &str) -> &'static str {
    if host.contains("github") {
        "github"
    } else if host.contains("gitlab") {
        "gitlab"
    } else if host.contains("bitbucket") {
        "bitbucket"
    } else if host.contains("gitea") || host.contains("codeberg") {
        "gitea"
    } else {
        "unknown"
    }
}

fn pull_request_url(
    host: &str,
    path: &str,
    provider: &str,
    base: &str,
    head: &str,
) -> Option<String> {
    let repository = format!("https://{host}/{path}");
    match provider {
        "github" | "gitea" => Some(format!(
            "{repository}/compare/{base}...{head}?expand=1"
        )),
        "gitlab" => Some(format!(
            "{repository}/-/merge_requests/new?merge_request%5Bsource_branch%5D={head}&merge_request%5Btarget_branch%5D={base}"
        )),
        "bitbucket" => Some(format!(
            "{repository}/pull-requests/new?source={head}&t={base}"
        )),
        _ => None,
    }
}

fn git_revision_exists(workspace: &Workspace, revision: &str) -> bool {
    matches!(
        git(
            workspace,
            &[
                "rev-parse",
                "--verify",
                "--quiet",
                &format!("{revision}^{{commit}}"),
            ],
        ),
        Ok(output) if output.status.success()
    )
}

/// 找出 PR 的默认目标分支：远端 HEAD → 本地 main/master → 远端 main/master。
fn detect_base_branch(workspace: &Workspace, remote: &str) -> Option<(String, String)> {
    if let Ok(output) = git(
        workspace,
        &[
            "symbolic-ref",
            "--quiet",
            "--short",
            &format!("refs/remotes/{remote}/HEAD"),
        ],
    ) {
        if output.status.success() {
            let head = String::from_utf8_lossy(&output.stdout).trim().to_string();
            if let Some(short) = head.strip_prefix(&format!("{remote}/")) {
                if !short.is_empty() {
                    return Some((short.to_string(), head));
                }
            }
        }
    }
    for candidate in ["main", "master"] {
        if git_revision_exists(workspace, &format!("refs/heads/{candidate}")) {
            return Some((candidate.to_string(), candidate.to_string()));
        }
        let tracking = format!("{remote}/{candidate}");
        if git_revision_exists(workspace, &format!("refs/remotes/{tracking}")) {
            return Some((candidate.to_string(), tracking));
        }
    }
    None
}

pub fn git_pr_preview(
    workspace: &Workspace,
    base: Option<&str>,
) -> Result<GitPullRequest, FsError> {
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let head = status.branch.clone();
    if head.is_empty() || head == "—" || head == "HEAD" {
        return Err(FsError::Git(
            "checkout a branch before creating a pull request".to_string(),
        ));
    }
    let remotes = git_remotes(workspace)?;
    let remote = remotes
        .iter()
        .find(|item| item.name == "origin")
        .or_else(|| remotes.first())
        .ok_or_else(|| FsError::Git("no remote is configured".to_string()))?;
    let (base_name, base_ref) = match base.map(str::trim).filter(|value| !value.is_empty()) {
        Some(base) => {
            if base.len() > 200 || base.contains('\0') || base.starts_with('-') {
                return Err(FsError::Git("base branch is invalid".to_string()));
            }
            if !git_revision_exists(workspace, base) {
                return Err(FsError::Git(format!("base branch {base} does not exist")));
            }
            (base.to_string(), base.to_string())
        }
        None => detect_base_branch(workspace, &remote.name).ok_or_else(|| {
            FsError::Git("cannot determine the base branch; pick one explicitly".to_string())
        })?,
    };
    if base_ref == head {
        return Err(FsError::Git(
            "base branch is the current branch".to_string(),
        ));
    }
    let ahead_output = git(
        workspace,
        &[
            "log",
            "--max-count=50",
            LOG_FORMAT,
            &format!("{base_ref}..HEAD"),
        ],
    )?;
    let ahead = if ahead_output.status.success() {
        parse_log(&ahead_output.stdout)
    } else {
        Vec::new()
    };
    let behind = git(
        workspace,
        &["rev-list", "--count", &format!("HEAD..{base_ref}")],
    )
    .ok()
    .filter(|output| output.status.success())
    .and_then(|output| {
        String::from_utf8_lossy(&output.stdout)
            .trim()
            .parse::<u32>()
            .ok()
    })
    .unwrap_or(0);
    let remote_branch = format!("refs/remotes/{}/{}", remote.name, head);
    let pushed = match git(
        workspace,
        &["rev-parse", "--verify", "--quiet", &remote_branch],
    ) {
        Ok(output) if output.status.success() => {
            let hash = String::from_utf8_lossy(&output.stdout).trim().to_string();
            git(
                workspace,
                &["rev-list", "--count", &format!("{hash}..HEAD")],
            )
            .ok()
            .filter(|count| count.status.success())
            .map(|count| String::from_utf8_lossy(&count.stdout).trim() == "0")
            .unwrap_or(false)
        }
        _ => false,
    };
    let parsed = parse_remote_url(&remote.url);
    let provider = parsed
        .as_ref()
        .map(|(host, _)| provider_for(host).to_string())
        .unwrap_or_else(|| "unknown".to_string());
    let url = parsed
        .as_ref()
        .and_then(|(host, path)| pull_request_url(host, path, &provider, &base_name, &head));
    Ok(GitPullRequest {
        provider,
        remote: remote.name.clone(),
        url,
        base: base_name,
        head,
        ahead,
        behind,
        pushed,
    })
}

fn checked_external_url(url: &str) -> Result<String, FsError> {
    let url = url.trim();
    if url.is_empty() || url.len() > 2000 || url.contains('\0') || url.starts_with('-') {
        return Err(FsError::Git("link is invalid".to_string()));
    }
    let lowered = url.to_ascii_lowercase();
    if !lowered.starts_with("https://") && !lowered.starts_with("http://") {
        return Err(FsError::Git(
            "only http(s) links can be opened externally".to_string(),
        ));
    }
    Ok(url.to_string())
}

/// 用系统默认浏览器打开链接；只接受 http(s)，不使用 shell 拼接。
pub fn open_external(url: &str) -> Result<(), FsError> {
    let url = checked_external_url(url)?;
    #[cfg(target_os = "macos")]
    let mut command = {
        let mut command = Command::new("open");
        command.arg(&url);
        command
    };
    #[cfg(target_os = "windows")]
    let mut command = {
        let mut command = Command::new("cmd");
        command.args(["/C", "start", "", &url]);
        command
    };
    #[cfg(all(unix, not(target_os = "macos")))]
    let mut command = {
        let mut command = Command::new("xdg-open");
        command.arg(&url);
        command
    };
    command
        .spawn()
        .map_err(|error| FsError::OpenLink(error.to_string()))?;
    Ok(())
}

/// 网络类 Git 操作需要硬超时：远端不可达时不能把界面卡住。
/// 超时后杀掉子进程，返回可读的错误，而不是让它继续挂在后台。
fn git_network(
    workspace: &Workspace,
    args: &[&str],
    timeout_secs: u64,
) -> Result<std::process::Output, FsError> {
    use std::io::Read;
    use std::process::Stdio;
    use std::time::{Duration, Instant};

    let mut child = Command::new("git")
        .arg("-C")
        .arg(workspace.root())
        .args(args)
        .env("GIT_TERMINAL_PROMPT", "0")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|error| FsError::Git(format!("could not run git: {error}")))?;
    let stdout_pipe = child.stdout.take();
    let stderr_pipe = child.stderr.take();
    let stdout_reader = std::thread::spawn(move || {
        let mut buffer = Vec::new();
        if let Some(mut pipe) = stdout_pipe {
            let _ = pipe.read_to_end(&mut buffer);
        }
        buffer
    });
    let stderr_reader = std::thread::spawn(move || {
        let mut buffer = Vec::new();
        if let Some(mut pipe) = stderr_pipe {
            let _ = pipe.read_to_end(&mut buffer);
        }
        buffer
    });
    let deadline = Instant::now() + Duration::from_secs(timeout_secs.max(1));
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                return Ok(std::process::Output {
                    status,
                    stdout: stdout_reader.join().unwrap_or_default(),
                    stderr: stderr_reader.join().unwrap_or_default(),
                });
            }
            Ok(None) => {
                if Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    let _ = stdout_reader.join();
                    let _ = stderr_reader.join();
                    return Err(FsError::Git(format!(
                        "git {} timed out after {timeout_secs}s",
                        args.join(" ")
                    )));
                }
                std::thread::sleep(Duration::from_millis(50));
            }
            Err(error) => {
                let _ = child.kill();
                let _ = stdout_reader.join();
                let _ = stderr_reader.join();
                return Err(FsError::Git(format!("git process failed: {error}")));
            }
        }
    }
}

pub fn git_fetch(workspace: &Workspace) -> Result<GitStatus, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let remotes = git_remotes(workspace)?;
    if remotes.is_empty() {
        return Err(FsError::Git("no remote is configured".to_string()));
    }
    let output = git_network(workspace, &["fetch", "--prune", &remotes[0].name], 120)?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

pub fn git_pull(workspace: &Workspace) -> Result<GitStatus, FsError> {
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    if !status.conflicts.is_empty() {
        return Err(FsError::Git(
            "resolve the current merge before pulling".to_string(),
        ));
    }
    let output = if status.upstream.is_some() {
        git_network(workspace, &["pull", "--ff-only"], 180)?
    } else {
        let remotes = git_remotes(workspace)?;
        let Some(remote) = remotes
            .iter()
            .find(|item| item.name == "origin")
            .or_else(|| remotes.first())
        else {
            return Err(FsError::Git("no remote is configured".to_string()));
        };
        let branch = status.branch.clone();
        git_network(
            workspace,
            &["pull", "--ff-only", &remote.name, &branch],
            180,
        )?
    };
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

pub fn git_push(workspace: &Workspace) -> Result<GitStatus, FsError> {
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let output = if status.upstream.is_some() {
        git_network(workspace, &["push"], 180)?
    } else {
        let remotes = git_remotes(workspace)?;
        let Some(remote) = remotes
            .iter()
            .find(|item| item.name == "origin")
            .or_else(|| remotes.first())
        else {
            return Err(FsError::Git("no remote is configured".to_string()));
        };
        let branch = status.branch.clone();
        git_network(workspace, &["push", "-u", &remote.name, &branch], 180)?
    };
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

pub fn git_merge(workspace: &Workspace, branch: &str) -> Result<GitStatus, FsError> {
    let branch = valid_branch_name(workspace, branch)?;
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    if status.branch == branch {
        return Err(FsError::Git(
            "cannot merge the current branch into itself".to_string(),
        ));
    }
    let output = git(workspace, &["merge", "--no-edit", &branch])?;
    let next = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    if output.status.success() {
        return Ok(next);
    }
    // 冲突不是命令错误：把冲突文件交给界面处理，其他失败照常报错。
    if !next.conflicts.is_empty() {
        return Ok(next);
    }
    Err(FsError::Git(git_failure_message(&output)))
}

pub fn git_merge_abort(workspace: &Workspace) -> Result<GitStatus, FsError> {
    let output = git(workspace, &["merge", "--abort"])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

/// 把当前分支变基到 `onto`。冲突不是命令错误：返回带冲突的状态交给界面处理。
pub fn git_rebase(workspace: &Workspace, onto: &str) -> Result<GitStatus, FsError> {
    let onto = valid_branch_name(workspace, onto)?;
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    if status.branch == onto {
        return Err(FsError::Git(
            "cannot rebase the current branch onto itself".to_string(),
        ));
    }
    if status.merging || status.rebasing {
        return Err(FsError::Git(
            "finish the current merge or rebase first".to_string(),
        ));
    }
    if !status.clean {
        return Err(FsError::Git(
            "commit or stash changes before rebasing".to_string(),
        ));
    }
    let output = git(workspace, &["rebase", &onto])?;
    let next = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    if output.status.success() {
        return Ok(next);
    }
    if !next.conflicts.is_empty() {
        return Ok(next);
    }
    Err(FsError::Git(git_failure_message(&output)))
}

pub fn git_rebase_continue(workspace: &Workspace) -> Result<GitStatus, FsError> {
    if !rebase_in_progress(workspace) {
        return Err(FsError::Git("no rebase is in progress".to_string()));
    }
    // 非交互式：不打开编辑器，直接接受已有提交信息。
    let output = git(
        workspace,
        &["-c", "core.editor=true", "rebase", "--continue"],
    )?;
    let next = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    if output.status.success() {
        return Ok(next);
    }
    if !next.conflicts.is_empty() {
        return Ok(next);
    }
    Err(FsError::Git(git_failure_message(&output)))
}

pub fn git_rebase_abort(workspace: &Workspace) -> Result<GitStatus, FsError> {
    let output = git(workspace, &["rebase", "--abort"])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

pub fn git_resolve_conflict(
    workspace: &Workspace,
    path: &str,
    side: &str,
) -> Result<GitStatus, FsError> {
    relative(path)?;
    if path.trim().is_empty() {
        return Err(FsError::NotRelative(path.to_string()));
    }
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let file = require_git_change(&status, path)?;
    if !file.conflicted {
        return Err(FsError::Git(format!("'{path}' is not conflicted")));
    }
    if side == "ours" || side == "theirs" {
        let output = git(workspace, &["checkout", &format!("--{side}"), "--", path])?;
        if !output.status.success() {
            return Err(FsError::Git(git_failure_message(&output)));
        }
    } else if side != "mark" {
        return Err(FsError::Git(
            "conflict side must be ours, theirs or mark".to_string(),
        ));
    }
    let add = git(workspace, &["add", "--", path])?;
    if !add.status.success() {
        return Err(FsError::Git(git_failure_message(&add)));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

pub fn git_reset(workspace: &Workspace, hash: &str) -> Result<GitStatus, FsError> {
    let hash = checked_commit_hash(hash)?;
    let verify = git(
        workspace,
        &[
            "rev-parse",
            "--verify",
            "--quiet",
            &format!("{hash}^{{commit}}"),
        ],
    )?;
    if !verify.status.success() {
        return Err(FsError::Git(format!("commit {hash} not found")));
    }
    let output = git(workspace, &["reset", "--hard", &hash])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

fn parse_stash_list(bytes: &[u8]) -> Vec<GitStash> {
    String::from_utf8_lossy(bytes)
        .lines()
        .filter_map(|line| {
            let (reference, message) = line.split_once('\0')?;
            let index = reference
                .strip_prefix("stash@{")?
                .strip_suffix('}')?
                .parse::<usize>()
                .ok()?;
            Some(GitStash {
                index,
                reference: reference.to_string(),
                message: message.to_string(),
            })
        })
        .collect()
}

fn stash_reference(index: usize) -> String {
    format!("stash@{{{index}}}")
}

pub fn git_stash_list(workspace: &Workspace) -> Result<Vec<GitStash>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let output = git(workspace, &["stash", "list", "--format=%gd%x00%gs"])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    Ok(parse_stash_list(&output.stdout))
}

fn require_stash(workspace: &Workspace, index: usize) -> Result<String, FsError> {
    if !git_stash_list(workspace)?
        .iter()
        .any(|stash| stash.index == index)
    {
        return Err(FsError::Git(format!(
            "{} does not exist",
            stash_reference(index)
        )));
    }
    Ok(stash_reference(index))
}

/// 暂存当前全部未提交变更（含未跟踪文件），索引恢复到干净状态。
pub fn git_stash_push(workspace: &Workspace, message: &str) -> Result<GitStatus, FsError> {
    let message = message.trim();
    if message.len() > 500 || message.contains('\0') {
        return Err(FsError::Git("stash message is invalid".to_string()));
    }
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    if status.clean {
        return Err(FsError::NothingToStash);
    }
    let mut args = vec!["stash", "push", "-u"];
    if !message.is_empty() {
        args.push("-m");
        args.push(message);
    }
    let output = git(workspace, &args)?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

pub fn git_stash_pop(workspace: &Workspace, index: usize) -> Result<GitStatus, FsError> {
    let reference = require_stash(workspace, index)?;
    let output = git(workspace, &["stash", "pop", &reference])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

pub fn git_stash_drop(workspace: &Workspace, index: usize) -> Result<Vec<GitStash>, FsError> {
    let reference = require_stash(workspace, index)?;
    let output = git(workspace, &["stash", "drop", &reference])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_stash_list(workspace)
}

/// 返回 stash 的 unified diff 文本。旧版 Git 不支持 --include-untracked 时自动回退。
pub fn git_stash_show(workspace: &Workspace, index: usize) -> Result<String, FsError> {
    let reference = require_stash(workspace, index)?;
    let mut output = git(
        workspace,
        &[
            "stash",
            "show",
            "-p",
            "--no-color",
            "--include-untracked",
            &reference,
        ],
    )?;
    if !output.status.success() {
        output = git(
            workspace,
            &["stash", "show", "-p", "--no-color", &reference],
        )?;
        if !output.status.success() {
            return Err(FsError::Git(git_failure_message(&output)));
        }
    }
    if output.stdout.len() as u64 > MAX_READ_BYTES {
        return Err(FsError::TooLarge {
            path: reference,
            size: output.stdout.len() as u64,
            limit: MAX_READ_BYTES,
        });
    }
    Ok(String::from_utf8_lossy(&output.stdout).to_string())
}

fn parse_worktree_list(bytes: &[u8]) -> Vec<GitWorktree> {
    let mut result = Vec::new();
    let mut current: Option<GitWorktree> = None;
    for line in String::from_utf8_lossy(bytes).lines() {
        if line.trim().is_empty() {
            if let Some(item) = current.take() {
                result.push(item);
            }
            continue;
        }
        if let Some(value) = line.strip_prefix("worktree ") {
            if let Some(item) = current.take() {
                result.push(item);
            }
            current = Some(GitWorktree {
                path: value.to_string(),
                branch: "(detached)".to_string(),
                head: String::new(),
                locked: false,
            });
            continue;
        }
        if let Some(item) = current.as_mut() {
            if let Some(value) = line.strip_prefix("HEAD ") {
                item.head = value.to_string();
            } else if let Some(value) = line.strip_prefix("branch ") {
                item.branch = value
                    .strip_prefix("refs/heads/")
                    .unwrap_or(value)
                    .to_string();
            } else if line == "locked" || line.starts_with("locked ") {
                item.locked = true;
            }
        }
    }
    if let Some(item) = current.take() {
        result.push(item);
    }
    result
}

pub fn git_worktree_list(workspace: &Workspace) -> Result<Vec<GitWorktree>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let output = git(workspace, &["worktree", "list", "--porcelain"])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    Ok(parse_worktree_list(&output.stdout))
}

/// Worktree 目标路径必须留在仓库父目录内，且不能落在仓库自身。
/// 这是比“任意绝对路径”更强的限制：一个被恶意编辑的按钮参数无法把
/// checkout 写到用户主目录之外。
fn checked_worktree_path(workspace: &Workspace, path: &str) -> Result<PathBuf, FsError> {
    let raw = path.trim();
    if raw.is_empty() || raw.contains('\0') {
        return Err(FsError::Git("worktree path is invalid".to_string()));
    }
    let requested = PathBuf::from(raw);
    if !requested.is_absolute() {
        return Err(FsError::Git("worktree path must be absolute".to_string()));
    }
    if requested
        .components()
        .any(|component| matches!(component, Component::ParentDir))
    {
        return Err(FsError::Git(
            "worktree path must not contain '..'".to_string(),
        ));
    }
    let repo = workspace.root();
    let parent = repo
        .parent()
        .ok_or_else(|| FsError::Git("repository has no parent directory".to_string()))?;
    let requested_parent = requested
        .parent()
        .ok_or_else(|| FsError::Git("worktree path has no parent directory".to_string()))?;
    let canonical_parent = requested_parent
        .canonicalize()
        .map_err(|error| io_error(requested_parent, error))?;
    if !canonical_parent.starts_with(parent) {
        return Err(FsError::Git(
            "worktree path must stay inside the repository's parent directory".to_string(),
        ));
    }
    let name = requested
        .file_name()
        .ok_or_else(|| FsError::Git("worktree path has no name".to_string()))?;
    let target = canonical_parent.join(name);
    if target == repo || target.starts_with(repo) {
        return Err(FsError::Git(
            "worktree path must be outside the repository".to_string(),
        ));
    }
    Ok(target)
}

pub fn git_worktree_create(
    workspace: &Workspace,
    path: &str,
    branch: &str,
) -> Result<Vec<GitWorktree>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let branch = checked_branch(branch)?;
    let target = checked_worktree_path(workspace, path)?;
    let verify = git(
        workspace,
        &[
            "show-ref",
            "--verify",
            "--quiet",
            &format!("refs/heads/{branch}"),
        ],
    )?;
    if verify.status.success() {
        return Err(FsError::Git(format!("branch {branch} already exists")));
    }
    let target_text = target.display().to_string();
    let output = git(workspace, &["worktree", "add", "-b", branch, &target_text])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_worktree_list(workspace)
}

fn same_path(left: &Path, right: &Path) -> bool {
    let canonical = |path: &Path| fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    canonical(left) == canonical(right)
}

pub fn git_worktree_remove(
    workspace: &Workspace,
    path: &str,
    force: bool,
) -> Result<Vec<GitWorktree>, FsError> {
    let worktrees = git_worktree_list(workspace)?;
    let requested = PathBuf::from(path.trim());
    if requested.as_os_str().is_empty() {
        return Err(FsError::Git("worktree path is invalid".to_string()));
    }
    let entry = worktrees
        .iter()
        .find(|worktree| same_path(Path::new(&worktree.path), &requested))
        .ok_or_else(|| FsError::Git("worktree is not registered".to_string()))?;
    if let Some(main) = worktrees.first() {
        if same_path(Path::new(&main.path), &requested) {
            return Err(FsError::Git("cannot remove the main worktree".to_string()));
        }
    }
    // 非强制移除前先给出可读的拒绝原因：UI 不提供 --force，避免误删工作内容。
    if !force {
        if entry.locked {
            return Err(FsError::Git("worktree is locked".to_string()));
        }
        let status = git_in(Path::new(&entry.path), &["status", "--porcelain"])?;
        if !status.status.success() {
            return Err(FsError::Git(git_failure_message(&status)));
        }
        if !String::from_utf8_lossy(&status.stdout).trim().is_empty() {
            return Err(FsError::Git(
                "worktree has uncommitted changes".to_string(),
            ));
        }
    }
    let mut args = vec!["worktree", "remove"];
    if force {
        args.push("--force");
    }
    args.push(&entry.path);
    let output = git(workspace, &args)?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_worktree_list(workspace)
}

fn checkpoint_id() -> String {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or_default();
    format!("{nanos:x}")
}

fn checked_checkpoint_id(id: &str) -> Result<&str, FsError> {
    let id = id.trim();
    if id.len() < 6
        || id.len() > 32
        || !id
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
    {
        return Err(FsError::Git("checkpoint id is invalid".to_string()));
    }
    Ok(id)
}

/// 用隐藏 ref 保存当前全部改动（含未跟踪文件），随后把索引恢复到 HEAD。
/// 工作区文件不会被改动，用户可以继续编辑。
pub fn checkpoint_create(workspace: &Workspace, message: &str) -> Result<GitCheckpoint, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let message = message.trim();
    if message.contains('\0') {
        return Err(FsError::Git("checkpoint message is invalid".to_string()));
    }
    let subject: String = message.chars().take(200).collect();
    let subject = if subject.is_empty() {
        "checkpoint".to_string()
    } else {
        subject
    };

    let add = git(workspace, &["add", "-A"])?;
    if !add.status.success() {
        return Err(FsError::Git(git_failure_message(&add)));
    }
    let tree_output = git(workspace, &["write-tree"])?;
    if !tree_output.status.success() {
        return Err(FsError::Git(git_failure_message(&tree_output)));
    }
    let tree = String::from_utf8_lossy(&tree_output.stdout)
        .trim()
        .to_string();
    let has_head = git(workspace, &["rev-parse", "--verify", "--quiet", "HEAD"])?
        .status
        .success();

    let mut args = vec![
        "-c",
        "user.name=IPX Checkpoint",
        "-c",
        "user.email=checkpoint@ipx.local",
        "commit-tree",
        tree.as_str(),
        "-m",
        subject.as_str(),
    ];
    if has_head {
        args.push("-p");
        args.push("HEAD");
    }
    let commit_output = git(workspace, &args)?;
    if !commit_output.status.success() {
        return Err(FsError::Git(git_failure_message(&commit_output)));
    }
    let commit = String::from_utf8_lossy(&commit_output.stdout)
        .trim()
        .to_string();
    let id = checkpoint_id();
    let reference = format!("refs/ipx/checkpoints/{id}");
    let update = git(workspace, &["update-ref", &reference, &commit])?;
    if !update.status.success() {
        return Err(FsError::Git(git_failure_message(&update)));
    }

    // 恢复索引：checkpoint 不应把用户的暂存状态永久改变。
    let reset = if has_head {
        git(workspace, &["reset", "-q"])?
    } else {
        git(workspace, &["read-tree", "--empty"])?
    };
    if !reset.status.success() {
        return Err(FsError::Git(git_failure_message(&reset)));
    }

    let show = git(workspace, &["show", "-s", "--format=%cI", &commit])?;
    let created_at = if show.status.success() {
        String::from_utf8_lossy(&show.stdout).trim().to_string()
    } else {
        String::new()
    };
    Ok(GitCheckpoint {
        id,
        commit,
        message: subject,
        created_at,
    })
}

fn parse_checkpoint_list(bytes: &[u8]) -> Vec<GitCheckpoint> {
    String::from_utf8_lossy(bytes)
        .lines()
        .filter_map(|line| {
            let mut parts = line.splitn(4, '\0');
            let reference = parts.next()?;
            let commit = parts.next()?.to_string();
            let created_at = parts.next()?.to_string();
            let message = parts.next().unwrap_or("").to_string();
            let id = reference.strip_prefix("refs/ipx/checkpoints/")?.to_string();
            if id.is_empty() {
                return None;
            }
            Some(GitCheckpoint {
                id,
                commit,
                message,
                created_at,
            })
        })
        .collect()
}

pub fn checkpoint_list(workspace: &Workspace) -> Result<Vec<GitCheckpoint>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let output = git(
        workspace,
        &[
            "for-each-ref",
            "--sort=-creatordate",
            "--format=%(refname)%00%(objectname)%00%(creatordate:iso-strict)%00%(subject)",
            "refs/ipx/checkpoints",
        ],
    )?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    Ok(parse_checkpoint_list(&output.stdout))
}

pub fn checkpoint_restore(workspace: &Workspace, id: &str) -> Result<GitStatus, FsError> {
    let id = checked_checkpoint_id(id)?;
    let reference = format!("refs/ipx/checkpoints/{id}");
    let verify = git(workspace, &["rev-parse", "--verify", "--quiet", &reference])?;
    if !verify.status.success() {
        return Err(FsError::Git(format!("checkpoint {id} does not exist")));
    }
    let output = git(workspace, &["read-tree", "--reset", "-u", &reference])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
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
pub async fn workspace_list(
    state: State<'_, WorkspaceState>,
    path: String,
) -> Result<Vec<Entry>, String> {
    let workspace = current(&state).await?;
    blocking(move || list_entries(&workspace, &path)).await
}

#[tauri::command]
pub async fn workspace_read(
    state: State<'_, WorkspaceState>,
    path: String,
) -> Result<FileContent, String> {
    let workspace = current(&state).await?;
    blocking(move || read_file(&workspace, &path)).await
}

#[tauri::command]
pub async fn workspace_write(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    path: String,
    content: String,
) -> Result<(), String> {
    let workspace = current(&state).await?;
    let audit_path = path.clone();
    let bytes = content.len();
    blocking(move || write_file(&workspace, &path, &content)).await?;
    audit(
        &app,
        "workspace.write",
        json!({ "path": audit_path, "bytes": bytes }),
    );
    Ok(())
}

#[tauri::command]
pub async fn workspace_create(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    path: String,
    kind: String,
) -> Result<(), String> {
    let workspace = current(&state).await?;
    let audit_path = path.clone();
    let audit_kind = kind.clone();
    blocking(move || create_path(&workspace, &path, &kind)).await?;
    audit(
        &app,
        "workspace.create",
        json!({ "path": audit_path, "kind": audit_kind }),
    );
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

#[tauri::command]
pub async fn workspace_git_status(
    state: State<'_, WorkspaceState>,
) -> Result<Option<GitStatus>, String> {
    let workspace = current(&state).await?;
    blocking(move || git_status(&workspace)).await
}

#[tauri::command]
pub async fn workspace_git_diff(
    state: State<'_, WorkspaceState>,
    path: String,
    mode: Option<String>,
    commit: Option<String>,
) -> Result<GitDiff, String> {
    let workspace = current(&state).await?;
    blocking(move || {
        git_diff(
            &workspace,
            &path,
            mode.as_deref().unwrap_or("head"),
            commit.as_deref(),
        )
    })
    .await
}

#[tauri::command]
pub async fn workspace_git_commit(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    message: String,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let audit_message = message.chars().take(80).collect::<String>();
    let status = blocking(move || git_commit(&workspace, &message)).await?;
    audit(
        &app,
        "workspace.commit",
        json!({ "message": audit_message, "files": status.files.len() }),
    );
    Ok(status)
}

#[tauri::command]
pub async fn workspace_rename(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    from: String,
    to: String,
) -> Result<(), String> {
    let workspace = current(&state).await?;
    let audit_to = to.clone();
    let audit_from = from.clone();
    blocking(move || rename_path(&workspace, &from, &to)).await?;
    audit(
        &app,
        "workspace.rename",
        json!({ "from": audit_from, "to": audit_to }),
    );
    Ok(())
}

#[tauri::command]
pub async fn workspace_delete(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    path: String,
) -> Result<(), String> {
    let workspace = current(&state).await?;
    let audit_path = path.clone();
    blocking(move || delete_path(&workspace, &path)).await?;
    audit(&app, "workspace.delete", json!({ "path": audit_path }));
    Ok(())
}

#[tauri::command]
pub async fn workspace_git_stage(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    path: String,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let audit_path = path.clone();
    let status = blocking(move || git_stage(&workspace, &path)).await?;
    audit(&app, "workspace.git_stage", json!({ "path": audit_path }));
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_discard(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    path: String,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let audit_path = path.clone();
    let status = blocking(move || git_discard(&workspace, &path)).await?;
    audit(&app, "workspace.git_discard", json!({ "path": audit_path }));
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_branches(
    state: State<'_, WorkspaceState>,
) -> Result<Vec<GitBranch>, String> {
    let workspace = current(&state).await?;
    blocking(move || git_branches(&workspace)).await
}

#[tauri::command]
pub async fn workspace_git_checkout_preview(
    state: State<'_, WorkspaceState>,
    branch: String,
) -> Result<CheckoutPreview, String> {
    let workspace = current(&state).await?;
    blocking(move || git_checkout_preview(&workspace, &branch)).await
}

#[tauri::command]
pub async fn workspace_git_checkout(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    branch: String,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let audit_branch = branch.clone();
    let status = blocking(move || git_checkout(&workspace, &branch)).await?;
    audit(
        &app,
        "workspace.git_checkout",
        json!({ "branch": audit_branch }),
    );
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_stash_list(
    state: State<'_, WorkspaceState>,
) -> Result<Vec<GitStash>, String> {
    let workspace = current(&state).await?;
    blocking(move || git_stash_list(&workspace)).await
}

#[tauri::command]
pub async fn workspace_git_stash_push(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    message: String,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let audit_message = message.chars().take(80).collect::<String>();
    let status = blocking(move || git_stash_push(&workspace, &message)).await?;
    audit(
        &app,
        "workspace.git_stash_push",
        json!({ "message": audit_message, "files": status.files.len() }),
    );
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_stash_pop(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    index: usize,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let status = blocking(move || git_stash_pop(&workspace, index)).await?;
    audit(&app, "workspace.git_stash_pop", json!({ "index": index }));
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_stash_drop(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    index: usize,
) -> Result<Vec<GitStash>, String> {
    let workspace = current(&state).await?;
    let stashes = blocking(move || git_stash_drop(&workspace, index)).await?;
    audit(&app, "workspace.git_stash_drop", json!({ "index": index }));
    Ok(stashes)
}

#[tauri::command]
pub async fn workspace_git_stash_show(
    state: State<'_, WorkspaceState>,
    index: usize,
) -> Result<String, String> {
    let workspace = current(&state).await?;
    blocking(move || git_stash_show(&workspace, index)).await
}

#[tauri::command]
pub async fn workspace_git_worktree_list(
    state: State<'_, WorkspaceState>,
) -> Result<Vec<GitWorktree>, String> {
    let workspace = current(&state).await?;
    blocking(move || git_worktree_list(&workspace)).await
}

#[tauri::command]
pub async fn workspace_git_worktree_create(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    path: String,
    branch: String,
) -> Result<Vec<GitWorktree>, String> {
    let workspace = current(&state).await?;
    let audit_path = path.clone();
    let audit_branch = branch.clone();
    let worktrees = blocking(move || git_worktree_create(&workspace, &path, &branch)).await?;
    audit(
        &app,
        "workspace.git_worktree_create",
        json!({ "path": audit_path, "branch": audit_branch }),
    );
    Ok(worktrees)
}

#[tauri::command]
pub async fn workspace_git_worktree_remove(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    path: String,
    force: bool,
) -> Result<Vec<GitWorktree>, String> {
    let workspace = current(&state).await?;
    let audit_path = path.clone();
    let worktrees = blocking(move || git_worktree_remove(&workspace, &path, force)).await?;
    audit(
        &app,
        "workspace.git_worktree_remove",
        json!({ "path": audit_path, "force": force }),
    );
    Ok(worktrees)
}

#[tauri::command]
pub async fn workspace_git_checkpoint_create(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    message: String,
) -> Result<GitCheckpoint, String> {
    let workspace = current(&state).await?;
    let audit_message = message.chars().take(80).collect::<String>();
    let checkpoint = blocking(move || checkpoint_create(&workspace, &message)).await?;
    audit(
        &app,
        "workspace.git_checkpoint_create",
        json!({ "id": checkpoint.id, "message": audit_message }),
    );
    Ok(checkpoint)
}

#[tauri::command]
pub async fn workspace_git_checkpoint_list(
    state: State<'_, WorkspaceState>,
) -> Result<Vec<GitCheckpoint>, String> {
    let workspace = current(&state).await?;
    blocking(move || checkpoint_list(&workspace)).await
}

#[tauri::command]
pub async fn workspace_git_checkpoint_restore(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    id: String,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let audit_id = id.clone();
    let status = blocking(move || checkpoint_restore(&workspace, &id)).await?;
    audit(
        &app,
        "workspace.git_checkpoint_restore",
        json!({ "id": audit_id }),
    );
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_unstage(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    path: String,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let audit_path = path.clone();
    let status = blocking(move || git_unstage(&workspace, &path)).await?;
    audit(&app, "workspace.git_unstage", json!({ "path": audit_path }));
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_stage_all(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let status = blocking(move || git_stage_all(&workspace)).await?;
    audit(
        &app,
        "workspace.git_stage_all",
        json!({ "files": status.files.len() }),
    );
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_unstage_all(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let status = blocking(move || git_unstage_all(&workspace)).await?;
    audit(
        &app,
        "workspace.git_unstage_all",
        json!({ "files": status.files.len() }),
    );
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_branch_create(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    branch: String,
    checkout: bool,
) -> Result<Vec<GitBranch>, String> {
    let workspace = current(&state).await?;
    let audit_branch = branch.clone();
    let branches = blocking(move || git_branch_create(&workspace, &branch, checkout)).await?;
    audit(
        &app,
        "workspace.git_branch_create",
        json!({ "branch": audit_branch, "checkout": checkout }),
    );
    Ok(branches)
}

#[tauri::command]
pub async fn workspace_git_branch_delete(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    branch: String,
    force: bool,
) -> Result<Vec<GitBranch>, String> {
    let workspace = current(&state).await?;
    let audit_branch = branch.clone();
    let branches = blocking(move || git_branch_delete(&workspace, &branch, force)).await?;
    audit(
        &app,
        "workspace.git_branch_delete",
        json!({ "branch": audit_branch, "force": force }),
    );
    Ok(branches)
}

#[tauri::command]
pub async fn workspace_git_tags(state: State<'_, WorkspaceState>) -> Result<Vec<GitTag>, String> {
    let workspace = current(&state).await?;
    blocking(move || git_tags(&workspace)).await
}

#[tauri::command]
pub async fn workspace_git_tag_create(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    name: String,
    message: String,
    hash: Option<String>,
) -> Result<Vec<GitTag>, String> {
    let workspace = current(&state).await?;
    let audit_name = name.clone();
    let audit_hash = hash.clone();
    let tags =
        blocking(move || git_tag_create(&workspace, &name, &message, hash.as_deref())).await?;
    audit(
        &app,
        "workspace.git_tag_create",
        json!({ "name": audit_name, "hash": audit_hash }),
    );
    Ok(tags)
}

#[tauri::command]
pub async fn workspace_git_tag_delete(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    name: String,
) -> Result<Vec<GitTag>, String> {
    let workspace = current(&state).await?;
    let audit_name = name.clone();
    let tags = blocking(move || git_tag_delete(&workspace, &name)).await?;
    audit(
        &app,
        "workspace.git_tag_delete",
        json!({ "name": audit_name }),
    );
    Ok(tags)
}

#[tauri::command]
pub async fn workspace_git_suggest_commit(
    state: State<'_, WorkspaceState>,
) -> Result<GitCommitSuggestion, String> {
    let workspace = current(&state).await?;
    blocking(move || git_suggest_commit(&workspace)).await
}

#[tauri::command]
pub async fn workspace_git_file_history(
    state: State<'_, WorkspaceState>,
    path: String,
    limit: Option<usize>,
) -> Result<Vec<GitCommit>, String> {
    let workspace = current(&state).await?;
    blocking(move || git_file_history(&workspace, &path, limit.unwrap_or(30))).await
}

#[tauri::command]
pub async fn workspace_git_blame(
    state: State<'_, WorkspaceState>,
    path: String,
) -> Result<GitBlame, String> {
    let workspace = current(&state).await?;
    blocking(move || git_blame(&workspace, &path)).await
}

#[tauri::command]
pub async fn workspace_git_log(
    state: State<'_, WorkspaceState>,
    limit: Option<usize>,
) -> Result<Vec<GitCommit>, String> {
    let workspace = current(&state).await?;
    blocking(move || git_log(&workspace, limit.unwrap_or(30))).await
}

#[tauri::command]
pub async fn workspace_git_commit_detail(
    state: State<'_, WorkspaceState>,
    hash: String,
) -> Result<GitCommitDetail, String> {
    let workspace = current(&state).await?;
    blocking(move || git_commit_detail(&workspace, &hash)).await
}

#[tauri::command]
pub async fn workspace_git_commit_diff(
    state: State<'_, WorkspaceState>,
    hash: String,
    path: String,
) -> Result<GitDiff, String> {
    let workspace = current(&state).await?;
    blocking(move || git_commit_diff(&workspace, &hash, &path)).await
}

#[tauri::command]
pub async fn workspace_git_reset(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    hash: String,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let audit_hash = hash.clone();
    let status = blocking(move || git_reset(&workspace, &hash)).await?;
    audit(&app, "workspace.git_reset", json!({ "hash": audit_hash }));
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_remotes(
    state: State<'_, WorkspaceState>,
) -> Result<Vec<GitRemote>, String> {
    let workspace = current(&state).await?;
    blocking(move || git_remotes(&workspace)).await
}

#[tauri::command]
pub async fn workspace_git_remote_add(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    name: String,
    url: String,
) -> Result<Vec<GitRemote>, String> {
    let workspace = current(&state).await?;
    let audit_name = name.clone();
    let audit_url = url.clone();
    let remotes = blocking(move || git_remote_add(&workspace, &name, &url)).await?;
    audit(
        &app,
        "workspace.git_remote_add",
        json!({ "name": audit_name, "url": audit_url }),
    );
    Ok(remotes)
}

#[tauri::command]
pub async fn workspace_git_remote_remove(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    name: String,
) -> Result<Vec<GitRemote>, String> {
    let workspace = current(&state).await?;
    let audit_name = name.clone();
    let remotes = blocking(move || git_remote_remove(&workspace, &name)).await?;
    audit(
        &app,
        "workspace.git_remote_remove",
        json!({ "name": audit_name }),
    );
    Ok(remotes)
}

/// 把用户选择的本地文件（或剪贴板字节）复制进工作区附件目录，并准备好模型可读内容。
#[tauri::command]
pub async fn workspace_import_attachment(
    state: State<'_, WorkspaceState>,
    source_path: Option<String>,
    file_name: Option<String>,
    data_base64: Option<String>,
) -> Result<ChatAttachmentImport, String> {
    let workspace = current(&state).await?;
    blocking_message(move || -> Result<ChatAttachmentImport, String> {
        let (name, payload) = if let Some(source) = source_path {
            let path = PathBuf::from(&source);
            let name = file_name.unwrap_or_else(|| {
                path.file_name()
                    .map(|value| value.to_string_lossy().to_string())
                    .unwrap_or_else(|| "附件".to_string())
            });
            let payload = fs::read(&path).map_err(|error| {
                format!("读取附件失败：{}（{error}）", path.display())
            })?;
            (name, payload)
        } else if let Some(data) = data_base64 {
            let payload = BASE64
                .decode(data)
                .map_err(|error| format!("附件数据无效：{error}"))?;
            (file_name.unwrap_or_else(|| "粘贴的附件".to_string()), payload)
        } else {
            return Err("没有提供附件来源".to_string());
        };
        import_chat_attachment(&workspace, &name, payload)
    })
    .await
}

fn import_chat_attachment(
    workspace: &Workspace,
    raw_name: &str,
    payload: Vec<u8>,
) -> Result<ChatAttachmentImport, String> {
    if payload.is_empty() {
        return Err("附件内容为空".to_string());
    }
    if payload.len() > MAX_ATTACHMENT_BYTES {
        return Err(format!(
            "附件超过 {} MB 限制",
            MAX_ATTACHMENT_BYTES / (1024 * 1024)
        ));
    }
    let name = sanitize_attachment_name(raw_name);
    let (kind, media_type) = attachment_type(&name);
    let ipx_dir = workspace.root().join(".ipx");
    fs::create_dir_all(&ipx_dir).map_err(|error| format!("创建附件目录失败：{error}"))?;
    // 附件属于本地临时数据，不应污染工作区 Git 状态。
    let ignore = ipx_dir.join(".gitignore");
    if !ignore.exists() {
        let _ = fs::write(&ignore, "*\n!.gitignore\n");
    }
    let uploads = ipx_dir.join("chat-uploads");
    fs::create_dir_all(&uploads).map_err(|error| format!("创建附件目录失败：{error}"))?;
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|value| value.as_millis())
        .unwrap_or_default();
    let unique = rand::random::<u16>();
    let stored_name = format!("{stamp}-{unique:04x}-{name}");
    let destination = uploads.join(&stored_name);
    fs::write(&destination, &payload).map_err(|error| format!("保存附件失败：{error}"))?;

    let mut text = None;
    let mut truncated = false;
    let mut ocr_error = None;
    if kind == "image" {
        match ocr_image(&destination) {
            Ok(recognized) => {
                let trimmed = recognized.trim().to_string();
                if !trimmed.is_empty() {
                    let (content, cut) = truncate_chars(&trimmed, MAX_ATTACHMENT_TEXT_CHARS);
                    text = Some(content);
                    truncated = cut;
                }
            }
            Err(error) => ocr_error = Some(error),
        }
    } else {
        match String::from_utf8(payload.clone()) {
            Ok(content) if !content.contains('\0') => {
                let (content, cut) = truncate_chars(&content, MAX_ATTACHMENT_TEXT_CHARS);
                text = Some(content);
                truncated = cut;
            }
            _ => {
                return Err(format!(
                    "「{name}」不是 UTF-8 文本，也不是支持的图片格式（PNG/JPG/WebP/GIF/HEIC 等）"
                ));
            }
        }
    }

    let preview = if kind == "image" && payload.len() <= MAX_ATTACHMENT_PREVIEW_BYTES
        && matches!(media_type, "image/png" | "image/jpeg" | "image/webp" | "image/gif")
    {
        Some(format!("data:{media_type};base64,{}", BASE64.encode(&payload)))
    } else {
        None
    };

    Ok(ChatAttachmentImport {
        name,
        path: format!(".ipx/chat-uploads/{stored_name}"),
        size: payload.len() as u64,
        kind: kind.to_string(),
        media_type: media_type.to_string(),
        text,
        truncated,
        preview,
        ocr_error,
    })
}

fn sanitize_attachment_name(raw: &str) -> String {
    let base = raw
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or(raw)
        .trim()
        .trim_start_matches('.');
    let cleaned: String = base
        .chars()
        .map(|value| {
            if value.is_control() || matches!(value, '<' | '>' | ':' | '"' | '|' | '?' | '*') {
                '_'
            } else {
                value
            }
        })
        .take(80)
        .collect();
    if cleaned.is_empty() {
        "附件".to_string()
    } else {
        cleaned
    }
}

fn attachment_type(name: &str) -> (&'static str, &'static str) {
    let extension = name
        .rsplit('.')
        .next()
        .unwrap_or("")
        .to_ascii_lowercase();
    match extension.as_str() {
        "png" => ("image", "image/png"),
        "jpg" | "jpeg" => ("image", "image/jpeg"),
        "webp" => ("image", "image/webp"),
        "gif" => ("image", "image/gif"),
        "bmp" => ("image", "image/bmp"),
        "tif" | "tiff" => ("image", "image/tiff"),
        "heic" | "heif" => ("image", "image/heic"),
        "avif" => ("image", "image/avif"),
        "ico" => ("image", "image/x-icon"),
        _ => ("text", "text/plain"),
    }
}

fn truncate_chars(text: &str, limit: usize) -> (String, bool) {
    if text.chars().count() <= limit {
        (text.to_string(), false)
    } else {
        (text.chars().take(limit).collect(), true)
    }
}

/// 使用 macOS Vision 做本地 OCR：文本只在本机提取，不依赖外部服务。
#[cfg(target_os = "macos")]
fn ocr_image(path: &Path) -> Result<String, String> {
    use objc2::rc::autoreleasepool;
    use objc2::runtime::AnyObject;
    use objc2::AllocAnyThread;
    use objc2_foundation::{NSArray, NSDictionary, NSString, NSURL};
    use objc2_vision::{
        VNImageRequestHandler, VNRecognizeTextRequest, VNRequest, VNRequestTextRecognitionLevel,
    };

    autoreleasepool(|_| {
        let url = NSURL::fileURLWithPath(&NSString::from_str(&path.to_string_lossy()));
        let options = NSDictionary::<NSString, AnyObject>::new();
        let handler = unsafe {
            VNImageRequestHandler::initWithURL_options(
                VNImageRequestHandler::alloc(),
                &url,
                &options,
            )
        };
        let request = VNRecognizeTextRequest::new();
        let languages = NSArray::from_retained_slice(&[
            NSString::from_str("zh-Hans"),
            NSString::from_str("zh-Hant"),
            NSString::from_str("en-US"),
        ]);
        request.setRecognitionLanguages(&languages);
        request.setRecognitionLevel(VNRequestTextRecognitionLevel::Accurate);
        request.setUsesLanguageCorrection(true);
        request.setAutomaticallyDetectsLanguage(true);
        let super_request: objc2::rc::Retained<VNRequest> =
            request.clone().into_super().into_super();
        let requests = NSArray::from_retained_slice(&[super_request]);
        handler
            .performRequests_error(&requests)
            .map_err(|error| error.localizedDescription().to_string())?;
        let mut lines = Vec::new();
        if let Some(results) = request.results() {
            for observation in results.iter() {
                if let Some(candidate) = observation.topCandidates(1).firstObject() {
                    lines.push(candidate.string().to_string());
                }
            }
        }
        Ok(lines.join("\n"))
    })
}

#[cfg(not(target_os = "macos"))]
fn ocr_image(_path: &Path) -> Result<String, String> {
    Err("当前平台暂不支持本地图片 OCR".to_string())
}

/// 用系统文件管理器定位工作区内的文件或目录。
pub fn reveal_path(path: &Path) -> Result<(), FsError> {
    #[cfg(target_os = "macos")]
    let mut command = {
        let mut command = Command::new("open");
        command.arg("-R").arg(path);
        command
    };
    #[cfg(target_os = "windows")]
    let mut command = {
        let mut command = Command::new("explorer");
        command.arg("/select,").arg(path);
        command
    };
    #[cfg(all(unix, not(target_os = "macos")))]
    let mut command = {
        // Linux 文件管理器没有统一的“选中”参数，退化为打开所在目录。
        let target = if path.is_dir() {
            path
        } else {
            path.parent().unwrap_or(path)
        };
        let mut command = Command::new("xdg-open");
        command.arg(target);
        command
    };
    command
        .spawn()
        .map_err(|error| FsError::Reveal(error.to_string()))?;
    Ok(())
}

#[tauri::command]
pub async fn workspace_open_external(url: String) -> Result<(), String> {
    blocking(move || open_external(&url)).await
}

#[tauri::command]
pub async fn workspace_reveal(
    state: State<'_, WorkspaceState>,
    path: String,
) -> Result<(), String> {
    let workspace = current(&state).await?;
    blocking(move || {
        let target = workspace.resolve(&path)?;
        reveal_path(&target)
    })
    .await
}

#[tauri::command]
pub async fn workspace_git_pr_preview(
    state: State<'_, WorkspaceState>,
    base: Option<String>,
) -> Result<GitPullRequest, String> {
    let workspace = current(&state).await?;
    blocking(move || git_pr_preview(&workspace, base.as_deref())).await
}

#[tauri::command]
pub async fn workspace_git_fetch(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let status = blocking(move || git_fetch(&workspace)).await?;
    audit(
        &app,
        "workspace.git_fetch",
        json!({ "branch": status.branch }),
    );
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_pull(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let status = blocking(move || git_pull(&workspace)).await?;
    audit(
        &app,
        "workspace.git_pull",
        json!({ "branch": status.branch }),
    );
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_push(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let status = blocking(move || git_push(&workspace)).await?;
    audit(
        &app,
        "workspace.git_push",
        json!({ "branch": status.branch }),
    );
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_merge(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    branch: String,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let audit_branch = branch.clone();
    let status = blocking(move || git_merge(&workspace, &branch)).await?;
    audit(
        &app,
        "workspace.git_merge",
        json!({ "branch": audit_branch, "conflicts": status.conflicts.len() }),
    );
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_merge_abort(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let status = blocking(move || git_merge_abort(&workspace)).await?;
    audit(&app, "workspace.git_merge_abort", json!({}));
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_rebase(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    onto: String,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let audit_onto = onto.clone();
    let status = blocking(move || git_rebase(&workspace, &onto)).await?;
    audit(
        &app,
        "workspace.git_rebase",
        json!({ "onto": audit_onto, "conflicts": status.conflicts.len() }),
    );
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_rebase_continue(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let status = blocking(move || git_rebase_continue(&workspace)).await?;
    audit(
        &app,
        "workspace.git_rebase_continue",
        json!({ "conflicts": status.conflicts.len() }),
    );
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_rebase_abort(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let status = blocking(move || git_rebase_abort(&workspace)).await?;
    audit(&app, "workspace.git_rebase_abort", json!({}));
    Ok(status)
}

#[tauri::command]
pub async fn workspace_git_resolve_conflict(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    path: String,
    side: String,
) -> Result<GitStatus, String> {
    let workspace = current(&state).await?;
    let audit_path = path.clone();
    let audit_side = side.clone();
    let status = blocking(move || git_resolve_conflict(&workspace, &path, &side)).await?;
    audit(
        &app,
        "workspace.git_resolve_conflict",
        json!({ "path": audit_path, "side": audit_side }),
    );
    Ok(status)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn setup() -> (tempfile::TempDir, Workspace) {
        let dir = tempfile::tempdir().unwrap();
        fs::create_dir(dir.path().join("docs")).unwrap();
        fs::write(dir.path().join("readme.md"), "# hello").unwrap();
        fs::write(dir.path().join("docs/guide.md"), "guide").unwrap();
        let workspace = Workspace::open(dir.path()).unwrap();
        (dir, workspace)
    }

    fn init_repo(dir: &Path) {
        let run = |args: &[&str]| {
            let output = Command::new("git")
                .arg("-C")
                .arg(dir)
                .args(args)
                .env("GIT_TERMINAL_PROMPT", "0")
                .output()
                .unwrap();
            assert!(
                output.status.success(),
                "git {args:?} failed: {}",
                String::from_utf8_lossy(&output.stderr)
            );
        };
        run(&["init", "-q", "-b", "main"]);
        run(&["config", "user.email", "desktop@example.test"]);
        run(&["config", "user.name", "Desktop Test"]);
        run(&["add", "-A"]);
        run(&["commit", "-qm", "initial"]);
    }

    #[test]
    fn refuses_to_escape_the_workspace_on_write() {
        let (dir, workspace) = setup();
        for path in ["../outside.txt", "/tmp/outside.txt"] {
            assert!(resolve_for_write(&workspace, path).is_err(), "{path}");
        }
        fs::create_dir(dir.path().join("escape")).unwrap();
        let outside = tempfile::tempdir().unwrap();
        #[cfg(unix)]
        {
            std::os::unix::fs::symlink(outside.path(), dir.path().join("escape/link")).unwrap();
            assert!(resolve_for_write(&workspace, "escape/link/new.txt").is_err());
        }
    }

    #[test]
    fn writes_and_reads_inside_the_workspace() {
        let (_dir, workspace) = setup();
        write_file(&workspace, "docs/new.md", "fresh").unwrap();
        let content = read_file(&workspace, "docs/new.md").unwrap();
        assert_eq!(content.content.as_deref(), Some("fresh"));
        assert_eq!(content.bytes, 5);
    }

    #[test]
    fn creates_files_and_directories() {
        let (_dir, workspace) = setup();
        create_path(&workspace, "notes", "dir").unwrap();
        create_path(&workspace, "notes/today.md", "file").unwrap();
        assert!(create_path(&workspace, "notes/today.md", "file").is_err());
        assert!(create_path(&workspace, "..", "dir").is_err());
    }

    #[test]
    fn lists_directories_first_and_hides_git() {
        let (dir, workspace) = setup();
        fs::create_dir(dir.path().join(".git")).unwrap();
        let entries = list_entries(&workspace, "").unwrap();
        assert_eq!(entries[0].name, "docs");
        assert_eq!(entries[0].kind, "dir");
        assert!(entries.iter().all(|entry| entry.name != ".git"));
        assert!(entries.iter().any(|entry| entry.name == "readme.md"));
    }

    #[test]
    fn searches_by_name_and_skips_noise_directories() {
        let (dir, workspace) = setup();
        fs::create_dir(dir.path().join("node_modules")).unwrap();
        fs::write(dir.path().join("node_modules/guide.md"), "ignored").unwrap();
        let hits = search(&workspace, "guide");
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].path, "docs/guide.md");
    }

    #[test]
    fn renames_and_deletes_within_the_workspace() {
        let (dir, workspace) = setup();
        rename_path(&workspace, "readme.md", "docs/readme.md").unwrap();
        assert!(!dir.path().join("readme.md").exists());
        assert!(dir.path().join("docs/readme.md").exists());
        assert!(rename_path(&workspace, "", "renamed").is_err());
        assert!(rename_path(&workspace, "docs/readme.md", "docs/guide.md").is_err());

        delete_path(&workspace, "docs/readme.md").unwrap();
        assert!(!dir.path().join("docs/readme.md").exists());
        assert!(delete_path(&workspace, "").is_err());
        assert!(delete_path(&workspace, "../outside").is_err());
    }

    #[test]
    fn git_stage_discard_and_branch_round_trip() {
        let (dir, _) = setup();
        let run = |args: &[&str]| {
            Command::new("git")
                .arg("-C")
                .arg(dir.path())
                .args(args)
                .env("GIT_TERMINAL_PROMPT", "0")
                .output()
                .unwrap()
        };
        assert!(run(&["init", "-q", "-b", "main"]).status.success());
        assert!(run(&["config", "user.email", "desktop@example.test"])
            .status
            .success());
        assert!(run(&["config", "user.name", "Desktop Test"])
            .status
            .success());
        assert!(run(&["add", "-A"]).status.success());
        assert!(run(&["commit", "-qm", "initial"]).status.success());
        assert!(run(&["checkout", "-qb", "feature"]).status.success());

        let workspace = Workspace::open(dir.path()).unwrap();

        // 修改后丢弃：内容回到 HEAD。
        fs::write(dir.path().join("readme.md"), "# changed").unwrap();
        let status = git_status(&workspace).unwrap().unwrap();
        assert_eq!(status.files.len(), 1);
        assert!(!status.files[0].staged);
        assert!(git_discard(&workspace, "readme.md").unwrap().clean);
        assert_eq!(
            fs::read_to_string(dir.path().join("readme.md")).unwrap(),
            "# hello"
        );

        // 未跟踪文件丢弃：文件被删除。
        fs::write(dir.path().join("draft.md"), "draft").unwrap();
        assert!(git_discard(&workspace, "draft.md").unwrap().clean);
        assert!(!dir.path().join("draft.md").exists());

        // 已暂存的修改拒绝丢弃。
        fs::write(dir.path().join("readme.md"), "# staged").unwrap();
        let status = git_stage(&workspace, "readme.md").unwrap();
        let file = status
            .files
            .iter()
            .find(|file| file.path == "readme.md")
            .unwrap();
        assert!(file.staged);
        assert!(matches!(
            git_discard(&workspace, "readme.md"),
            Err(FsError::StillStaged(_))
        ));

        // 分支列表与切换。
        let branches = git_branches(&workspace).unwrap();
        let names = branches
            .iter()
            .map(|branch| branch.name.as_str())
            .collect::<Vec<_>>();
        assert!(names.contains(&"feature"));
        assert!(names.contains(&"main"));
        assert!(branches
            .iter()
            .any(|branch| branch.current && branch.name == "feature"));
        assert_eq!(git_checkout(&workspace, "main").unwrap().branch, "main");
        assert!(git_checkout(&workspace, "-x").is_err());
    }

    #[test]
    fn checkout_preview_flags_conflicting_and_untracked_files() {
        let (dir, _) = setup();
        let run = |args: &[&str]| {
            Command::new("git")
                .arg("-C")
                .arg(dir.path())
                .args(args)
                .env("GIT_TERMINAL_PROMPT", "0")
                .output()
                .unwrap()
        };
        assert!(run(&["init", "-q", "-b", "main"]).status.success());
        assert!(run(&["config", "user.email", "desktop@example.test"])
            .status
            .success());
        assert!(run(&["config", "user.name", "Desktop Test"])
            .status
            .success());
        assert!(run(&["add", "-A"]).status.success());
        assert!(run(&["commit", "-qm", "initial"]).status.success());
        assert!(run(&["checkout", "-q", "-b", "feature"]).status.success());
        fs::write(dir.path().join("readme.md"), "# feature").unwrap();
        fs::write(dir.path().join("draft.md"), "feature draft").unwrap();
        assert!(run(&["add", "-A"]).status.success());
        assert!(run(&["commit", "-qm", "feature"]).status.success());
        assert!(run(&["checkout", "-q", "main"]).status.success());

        let workspace = Workspace::open(dir.path()).unwrap();
        fs::write(dir.path().join("readme.md"), "# local").unwrap();
        fs::write(dir.path().join("docs/guide.md"), "# local guide").unwrap();
        let preview = git_checkout_preview(&workspace, "feature").unwrap();
        assert_eq!(preview.conflicts, vec!["readme.md".to_string()]);
        assert!(preview.untracked.is_empty());

        fs::write(dir.path().join("draft.md"), "local draft").unwrap();
        let preview = git_checkout_preview(&workspace, "feature").unwrap();
        assert_eq!(preview.untracked, vec!["draft.md".to_string()]);
        assert!(git_checkout_preview(&workspace, "missing").is_err());
    }

    #[test]
    fn git_stash_round_trip_includes_untracked_files() {
        let (dir, _) = setup();
        let run = |args: &[&str]| {
            Command::new("git")
                .arg("-C")
                .arg(dir.path())
                .args(args)
                .env("GIT_TERMINAL_PROMPT", "0")
                .output()
                .unwrap()
        };
        assert!(run(&["init", "-q", "-b", "main"]).status.success());
        assert!(run(&["config", "user.email", "desktop@example.test"])
            .status
            .success());
        assert!(run(&["config", "user.name", "Desktop Test"])
            .status
            .success());
        assert!(run(&["add", "-A"]).status.success());
        assert!(run(&["commit", "-qm", "initial"]).status.success());

        let workspace = Workspace::open(dir.path()).unwrap();
        fs::write(dir.path().join("readme.md"), "# stashed").unwrap();
        fs::write(dir.path().join("draft.md"), "draft").unwrap();

        let status = git_stash_push(&workspace, "desktop stash").unwrap();
        assert!(status.clean);
        let stashes = git_stash_list(&workspace).unwrap();
        assert_eq!(stashes.len(), 1);
        assert_eq!(stashes[0].index, 0);
        assert!(stashes[0].message.contains("desktop stash"));

        let patch = git_stash_show(&workspace, 0).unwrap();
        assert!(patch.contains("readme.md"));

        let restored = git_stash_pop(&workspace, 0).unwrap();
        assert_eq!(restored.files.len(), 2);
        assert_eq!(
            fs::read_to_string(dir.path().join("readme.md")).unwrap(),
            "# stashed"
        );
        assert!(dir.path().join("draft.md").exists());
        assert!(git_stash_list(&workspace).unwrap().is_empty());
        assert!(git_stash_pop(&workspace, 0).is_err());

        git_stash_push(&workspace, "to drop").unwrap();
        let remaining = git_stash_drop(&workspace, 0).unwrap();
        assert!(remaining.is_empty());
    }

    #[test]
    fn parses_stash_list_and_rejects_malformed_entries() {
        let stashes = parse_stash_list(
            b"stash@{0}\0On main: desktop stash\nstash@{1}\0WIP on feature\nnot-a-stash\0ignored\n",
        );
        assert_eq!(stashes.len(), 2);
        assert_eq!(stashes[0].index, 0);
        assert_eq!(stashes[0].message, "On main: desktop stash");
        assert_eq!(stashes[1].reference, "stash@{1}");
    }

    #[test]
    fn parses_porcelain_status_including_untracked_and_renames() {
        let files =
            parse_status_output(b" M src/app.ts\0?? docs/new.md\0R  src/renamed.ts\0src/old.ts\0");
        assert_eq!(files.len(), 3);
        assert_eq!(files[0].path, "src/app.ts");
        assert_eq!(files[0].status, "modified");
        assert!(!files[0].staged);
        assert_eq!(files[1].status, "untracked");
        assert_eq!(files[2].status, "renamed");
        assert_eq!(files[2].from.as_deref(), Some("src/old.ts"));
    }

    #[test]
    fn reads_binary_files_without_text() {
        let (dir, workspace) = setup();
        fs::write(dir.path().join("blob.bin"), [0xff, 0xfe, 0x00, 0x01]).unwrap();
        let content = read_file(&workspace, "blob.bin").unwrap();
        assert!(content.binary);
        assert!(content.content.is_none());
        assert!(content.preview.is_none());
    }

    #[test]
    fn read_file_previews_images_but_not_other_binaries() {
        let (dir, workspace) = setup();
        let png = [0x89u8, b'P', b'N', b'G', 0x0d, 0x0a, 0x1a, 0x0a, 0x00];
        fs::write(dir.path().join("icon.png"), png).unwrap();
        let image = read_file(&workspace, "icon.png").unwrap();
        assert!(image.binary);
        assert_eq!(image.bytes, png.len() as u64);
        assert!(image
            .preview
            .as_deref()
            .is_some_and(|preview| preview.starts_with("data:image/png;base64,")));

        fs::write(dir.path().join("bundle.zip"), [0x50, 0x4b, 0x03, 0x04, 0x00]).unwrap();
        let archive = read_file(&workspace, "bundle.zip").unwrap();
        assert!(archive.binary);
        assert!(archive.preview.is_none());
    }

    #[test]
    fn previews_images_but_not_other_binary_files() {
        let (dir, workspace) = setup();
        let png = [0x89u8, b'P', b'N', b'G', 0x0d, 0x0a, 0x1a, 0x0a, 0x00];
        fs::write(dir.path().join("icon.png"), png).unwrap();
        let image = inspect_working_tree(&workspace, "icon.png");
        assert!(image.binary);
        assert_eq!(image.size, Some(png.len() as u64));
        assert!(image
            .preview
            .as_deref()
            .is_some_and(|preview| preview.starts_with("data:image/png;base64,")));

        let archive = inspect_blob("bundle.zip", Some(vec![0x50, 0x4b, 0x03, 0x04, 0x00]));
        assert!(archive.binary);
        assert_eq!(archive.size, Some(5));
        assert!(archive.preview.is_none());
        assert!(inspect_blob("readme.md", None).size.is_none());
    }

    #[test]
    fn git_requires_an_existing_repository_root() {
        let (_dir, workspace) = setup();
        assert!(git_status(&workspace).unwrap().is_none());
        assert!(matches!(
            git_commit(&workspace, "test"),
            Err(FsError::NotGitRepository)
        ));
    }

    #[test]
    fn git_status_diff_and_commit_round_trip() {
        let (dir, _) = setup();
        let run = |args: &[&str]| {
            Command::new("git")
                .arg("-C")
                .arg(dir.path())
                .args(args)
                .env("GIT_TERMINAL_PROMPT", "0")
                .output()
                .unwrap()
        };
        assert!(run(&["init", "-q"]).status.success());
        assert!(run(&["config", "user.email", "desktop@example.test"])
            .status
            .success());
        assert!(run(&["config", "user.name", "Desktop Test"])
            .status
            .success());
        assert!(run(&["add", "-A"]).status.success());
        assert!(run(&["commit", "-qm", "initial"]).status.success());

        let workspace = Workspace::open(dir.path()).unwrap();
        let info = workspace_info(&workspace);
        assert!(info.git.is_some());

        fs::write(dir.path().join("readme.md"), "# changed").unwrap();
        let status = git_status(&workspace).unwrap().unwrap();
        assert!(!status.clean);
        assert!(status
            .files
            .iter()
            .any(|file| file.path == "readme.md" && file.status == "modified"));

        let diff = git_diff(&workspace, "readme.md", "head", None).unwrap();
        assert_eq!(diff.original, "# hello");
        assert_eq!(diff.modified, "# changed");

        // 提交只带走索引区：未暂存的修改必须被拒绝。
        assert!(matches!(
            git_commit(&workspace, "update readme"),
            Err(FsError::NothingToCommit)
        ));
        git_stage(&workspace, "readme.md").unwrap();
        let committed = git_commit(&workspace, "update readme").unwrap();
        assert!(committed.clean);
        assert!(git_diff(&workspace, "readme.md", "head", None)
            .unwrap_err()
            .to_string()
            .contains("no uncommitted changes"));
    }

    #[test]
    fn worktree_create_list_and_remove_round_trip() {
        let parent = tempfile::tempdir().unwrap();
        let repo = parent.path().join("repo");
        fs::create_dir(&repo).unwrap();
        fs::write(repo.join("readme.md"), "# hello").unwrap();
        init_repo(&repo);
        let workspace = Workspace::open(&repo).unwrap();

        let sibling = parent.path().join("repo-feature");
        let created =
            git_worktree_create(&workspace, sibling.to_string_lossy().as_ref(), "feature").unwrap();
        assert_eq!(created.len(), 2);
        assert!(created.iter().any(|worktree| {
            worktree.branch == "feature"
                && same_path(Path::new(&worktree.path), &sibling)
                && worktree.locked == false
        }));

        // 分支已存在时拒绝，不会覆盖已有分支。
        let other = parent.path().join("repo-other");
        assert!(
            git_worktree_create(&workspace, other.to_string_lossy().as_ref(), "feature").is_err()
        );
        // 仓库内部与仓库父目录之外都拒绝。
        assert!(git_worktree_create(
            &workspace,
            repo.join("nested").to_string_lossy().as_ref(),
            "nested",
        )
        .is_err());
        let outside =
            std::env::temp_dir().join(format!("ipx-worktree-outside-{}", std::process::id()));
        assert!(
            git_worktree_create(&workspace, outside.to_string_lossy().as_ref(), "escape",).is_err()
        );
        assert!(
            git_worktree_create(&workspace, sibling.to_string_lossy().as_ref(), "-bad",).is_err()
        );

        // 非强制移除会拒绝有未提交改动或已锁定的工作树。
        fs::write(sibling.join("dirty.txt"), "dirty").unwrap();
        let dirty = git_worktree_remove(&workspace, sibling.to_string_lossy().as_ref(), false)
            .unwrap_err()
            .to_string();
        assert!(dirty.contains("uncommitted changes"));
        fs::remove_file(sibling.join("dirty.txt")).unwrap();

        let lock = Command::new("git")
            .arg("-C")
            .arg(&repo)
            .args(["worktree", "lock", sibling.to_string_lossy().as_ref()])
            .output()
            .unwrap();
        assert!(lock.status.success());
        let locked = git_worktree_remove(&workspace, sibling.to_string_lossy().as_ref(), false)
            .unwrap_err()
            .to_string();
        assert!(locked.contains("locked"));
        let unlock = Command::new("git")
            .arg("-C")
            .arg(&repo)
            .args(["worktree", "unlock", sibling.to_string_lossy().as_ref()])
            .output()
            .unwrap();
        assert!(unlock.status.success());

        let remaining =
            git_worktree_remove(&workspace, sibling.to_string_lossy().as_ref(), false).unwrap();
        assert_eq!(remaining.len(), 1);
        // 主工作树不能删除。
        assert!(git_worktree_remove(
            &workspace,
            workspace.root().to_string_lossy().as_ref(),
            true,
        )
        .is_err());
    }

    #[test]
    fn checkpoint_create_list_and_restore_round_trip() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("readme.md"), "# hello").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();

        fs::write(dir.path().join("readme.md"), "# changed").unwrap();
        fs::write(dir.path().join("draft.md"), "draft").unwrap();
        let checkpoint = checkpoint_create(&workspace, "before the fix").unwrap();
        assert_eq!(checkpoint.message, "before the fix");
        assert!(checkpoint.commit.len() >= 7);

        // 索引恢复，但工作区内容原样保留（含未跟踪文件）。
        assert_eq!(
            fs::read_to_string(dir.path().join("readme.md")).unwrap(),
            "# changed"
        );
        assert!(dir.path().join("draft.md").exists());
        let status = git_status(&workspace).unwrap().unwrap();
        assert!(status
            .files
            .iter()
            .any(|file| file.path == "readme.md" && file.status == "modified"));
        assert!(status
            .files
            .iter()
            .any(|file| file.path == "draft.md" && file.status == "untracked"));

        let listed = checkpoint_list(&workspace).unwrap();
        assert_eq!(listed.len(), 1);
        assert_eq!(listed[0].id, checkpoint.id);
        assert_eq!(listed[0].message, "before the fix");

        // 破坏已跟踪文件后恢复；未跟踪文件保留。
        fs::write(dir.path().join("readme.md"), "# broken").unwrap();
        fs::remove_file(dir.path().join("readme.md")).unwrap();
        checkpoint_restore(&workspace, &checkpoint.id).unwrap();
        assert_eq!(
            fs::read_to_string(dir.path().join("readme.md")).unwrap(),
            "# changed"
        );
        assert!(dir.path().join("draft.md").exists());
        assert!(checkpoint_restore(&workspace, "zzzzzz").is_err());
    }

    #[test]
    fn stages_and_unstages_files_and_all() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("readme.md"), "# hello").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();

        fs::write(dir.path().join("readme.md"), "# changed").unwrap();
        fs::write(dir.path().join("draft.md"), "draft").unwrap();
        let status = git_stage(&workspace, "readme.md").unwrap();
        assert!(status
            .files
            .iter()
            .any(|file| file.path == "readme.md" && file.staged && file.index == "M"));
        assert!(status
            .files
            .iter()
            .any(|file| file.path == "draft.md" && file.untracked && !file.staged));

        let status = git_unstage(&workspace, "readme.md").unwrap();
        assert!(status
            .files
            .iter()
            .any(|file| file.path == "readme.md" && !file.staged && file.unstaged));
        assert!(git_unstage(&workspace, "readme.md").is_err());

        let status = git_stage_all(&workspace).unwrap();
        assert!(status.files.iter().all(|file| file.staged));
        let status = git_unstage_all(&workspace).unwrap();
        assert!(status.files.iter().all(|file| !file.staged));
        assert!(status
            .files
            .iter()
            .any(|file| file.path == "draft.md" && file.untracked));
    }

    #[test]
    fn diff_modes_separate_index_and_worktree() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("readme.md"), "# hello").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();

        fs::write(dir.path().join("readme.md"), "# staged").unwrap();
        git_stage(&workspace, "readme.md").unwrap();
        fs::write(dir.path().join("readme.md"), "# worktree").unwrap();

        let head = git_diff(&workspace, "readme.md", "head", None).unwrap();
        assert_eq!(head.original, "# hello");
        assert_eq!(head.modified, "# worktree");

        let staged = git_diff(&workspace, "readme.md", "staged", None).unwrap();
        assert_eq!(staged.original, "# hello");
        assert_eq!(staged.modified, "# staged");

        let worktree = git_diff(&workspace, "readme.md", "worktree", None).unwrap();
        assert_eq!(worktree.original, "# staged");
        assert_eq!(worktree.modified, "# worktree");
        assert!(git_diff(&workspace, "readme.md", "unknown", None).is_err());
    }

    #[test]
    fn branch_create_and_delete_round_trip() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("readme.md"), "# hello").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();

        let branches = git_branch_create(&workspace, "feature", true).unwrap();
        assert!(branches
            .iter()
            .any(|branch| branch.name == "feature" && branch.current));
        assert!(git_branch_create(&workspace, "feature", false).is_err());
        assert!(git_branch_create(&workspace, "-bad", false).is_err());
        assert!(git_branch_delete(&workspace, "feature", false).is_err());

        git_checkout(&workspace, "main").unwrap();
        let branches = git_branch_delete(&workspace, "feature", false).unwrap();
        assert!(branches.iter().all(|branch| branch.name != "feature"));
    }

    #[test]
    fn commit_history_detail_and_diff_round_trip() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("readme.md"), "# hello").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();

        fs::write(dir.path().join("readme.md"), "# changed").unwrap();
        fs::write(dir.path().join("notes.md"), "new file").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "second commit").unwrap();

        let log = git_log(&workspace, 10).unwrap();
        assert_eq!(log.len(), 2);
        assert_eq!(log[0].subject, "second commit");
        assert_eq!(log[1].subject, "initial");

        let detail = git_commit_detail(&workspace, &log[0].hash).unwrap();
        assert_eq!(detail.commit.subject, "second commit");
        assert!(detail
            .files
            .iter()
            .any(|file| file.path == "readme.md" && file.status == "modified" && file.added > 0));
        assert!(detail
            .files
            .iter()
            .any(|file| file.path == "notes.md" && file.status == "added"));

        let diff = git_commit_diff(&workspace, &log[0].hash, "readme.md").unwrap();
        assert_eq!(diff.original, "# hello");
        assert_eq!(diff.modified, "# changed");

        // 根提交没有父版本，原内容为空。
        let root = git_commit_detail(&workspace, &log[1].hash).unwrap();
        assert!(root.files.iter().any(|file| file.path == "readme.md"));
        let root_diff = git_commit_diff(&workspace, &log[1].hash, "readme.md").unwrap();
        assert!(root_diff.original.is_empty());
        assert_eq!(root_diff.modified, "# hello");
        assert!(git_commit_detail(&workspace, "zzzz").is_err());
    }

    #[test]
    fn commit_detail_handles_rename_delete_and_binary() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("old-name.txt"), "same text\n").unwrap();
        fs::write(dir.path().join("removed.txt"), "remove me\n").unwrap();
        fs::write(dir.path().join("asset.bin"), b"old\0binary").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();

        fs::rename(dir.path().join("old-name.txt"), dir.path().join("new-name.txt")).unwrap();
        fs::remove_file(dir.path().join("removed.txt")).unwrap();
        fs::write(dir.path().join("asset.bin"), b"new\0binary payload").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "rename delete binary").unwrap();
        let commit = git_log(&workspace, 1).unwrap().remove(0);
        let detail = git_commit_detail(&workspace, &commit.hash).unwrap();

        let renamed = detail.files.iter().find(|file| file.path == "new-name.txt").unwrap();
        assert_eq!(renamed.from.as_deref(), Some("old-name.txt"));
        assert_eq!(renamed.status, "renamed");
        let renamed_diff = git_commit_diff(&workspace, &commit.hash, "new-name.txt").unwrap();
        assert_eq!(renamed_diff.original, "same text\n");
        assert_eq!(renamed_diff.modified, "same text\n");

        let deleted = detail.files.iter().find(|file| file.path == "removed.txt").unwrap();
        assert_eq!(deleted.status, "deleted");
        let deleted_diff = git_commit_diff(&workspace, &commit.hash, "removed.txt").unwrap();
        assert_eq!(deleted_diff.original, "remove me\n");
        assert!(deleted_diff.modified.is_empty());
        assert_eq!(deleted_diff.modified_size, None);

        let binary = detail.files.iter().find(|file| file.path == "asset.bin").unwrap();
        assert!(binary.binary);
        let binary_diff = git_commit_diff(&workspace, &commit.hash, "asset.bin").unwrap();
        assert!(binary_diff.binary);
        assert!(binary_diff.original_size.is_some() || binary_diff.modified_size.is_some());
    }

    #[test]
    fn merge_conflicts_can_be_resolved_or_aborted() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("readme.md"), "# hello").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();

        git_branch_create(&workspace, "feature", true).unwrap();
        fs::write(dir.path().join("readme.md"), "# feature").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "feature side").unwrap();
        git_checkout(&workspace, "main").unwrap();
        fs::write(dir.path().join("readme.md"), "# main").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "main side").unwrap();

        let status = git_merge(&workspace, "feature").unwrap();
        assert!(status.merging);
        assert_eq!(status.conflicts, vec!["readme.md".to_string()]);
        assert!(matches!(
            git_commit(&workspace, "merge"),
            Err(FsError::Git(_))
        ));

        let status = git_resolve_conflict(&workspace, "readme.md", "ours").unwrap();
        assert!(status.conflicts.is_empty());
        // ours 版本与当前 HEAD 相同，索引区没有差异，但合并仍可收尾提交。
        assert_eq!(
            fs::read_to_string(dir.path().join("readme.md")).unwrap(),
            "# main"
        );
        git_commit(&workspace, "merge feature").unwrap();
        let log = git_log(&workspace, 1).unwrap();
        let detail = git_commit_detail(&workspace, &log[0].hash).unwrap();
        assert_eq!(detail.commit.subject, "merge feature");
    }

    #[test]
    fn merge_can_be_aborted() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("readme.md"), "# hello").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();

        git_branch_create(&workspace, "feature", true).unwrap();
        fs::write(dir.path().join("readme.md"), "# feature").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "feature side").unwrap();
        git_checkout(&workspace, "main").unwrap();
        fs::write(dir.path().join("readme.md"), "# main").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "main side").unwrap();

        let status = git_merge(&workspace, "feature").unwrap();
        assert!(status.merging);
        assert_eq!(status.conflicts, vec!["readme.md".to_string()]);
        let status = git_merge_abort(&workspace).unwrap();
        assert!(status.conflicts.is_empty());
        assert_eq!(
            fs::read_to_string(dir.path().join("readme.md")).unwrap(),
            "# main"
        );
    }

    #[test]
    fn reset_hard_moves_back_to_a_commit() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("readme.md"), "# hello").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();
        let first = git_log(&workspace, 1).unwrap()[0].hash.clone();

        fs::write(dir.path().join("readme.md"), "# changed").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "second").unwrap();

        let status = git_reset(&workspace, &first).unwrap();
        assert!(status.clean);
        assert_eq!(
            fs::read_to_string(dir.path().join("readme.md")).unwrap(),
            "# hello"
        );
        assert!(git_reset(&workspace, "zzzz").is_err());
    }

    #[test]
    fn commit_graph_tags_and_file_history_round_trip() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("readme.md"), "line one\n").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();

        let first = git_log(&workspace, 1).unwrap()[0].hash.clone();
        assert!(git_log(&workspace, 1).unwrap()[0].parents.is_empty());

        fs::write(dir.path().join("readme.md"), "line one\nline two\n").unwrap();
        fs::create_dir_all(dir.path().join("docs")).unwrap();
        fs::write(dir.path().join("docs/other.md"), "other\n").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "second").unwrap();
        let second = git_log(&workspace, 1).unwrap()[0].hash.clone();

        let log = git_log(&workspace, 10).unwrap();
        assert_eq!(log.len(), 2);
        assert_eq!(log[0].hash, second);
        assert_eq!(log[0].parents, vec![first.clone()]);

        // Tag：轻量 + 附注，重复与非法名称都拒绝。
        assert!(git_tags(&workspace).unwrap().is_empty());
        let tags = git_tag_create(&workspace, "v1", "", None).unwrap();
        assert_eq!(tags.len(), 1);
        assert_eq!(tags[0].name, "v1");
        assert_eq!(tags[0].target.len(), 7);
        let tags = git_tag_create(&workspace, "v2", "release two", Some(&second)).unwrap();
        assert!(tags
            .iter()
            .any(|tag| tag.name == "v2" && tag.subject == "release two"));
        assert!(git_tag_create(&workspace, "v1", "", None).is_err());
        assert!(git_tag_create(&workspace, "-bad", "", None).is_err());
        assert!(git_tag_create(&workspace, "bad name", "", None).is_err());
        let tags = git_tag_delete(&workspace, "v1").unwrap();
        assert!(tags.iter().all(|tag| tag.name != "v1"));
        assert!(git_tag_delete(&workspace, "missing").is_err());

        // 单文件历史只包含触碰该文件的提交；未跟踪文件没有历史。
        let history = git_file_history(&workspace, "readme.md", 20).unwrap();
        assert_eq!(history.len(), 2);
        let other = git_file_history(&workspace, "docs/other.md", 20).unwrap();
        assert_eq!(other.len(), 1);
        assert_eq!(other[0].subject, "second");
        assert!(git_file_history(&workspace, "missing.md", 20)
            .unwrap()
            .is_empty());
    }

    #[test]
    fn git_blame_and_rebase_round_trip() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("readme.md"), "line one\nline two\n").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();
        let first = git_log(&workspace, 1).unwrap()[0].hash.clone();

        fs::write(dir.path().join("readme.md"), "line one\nline two changed\n").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "second").unwrap();
        let second = git_log(&workspace, 1).unwrap()[0].hash.clone();

        let blame = git_blame(&workspace, "readme.md").unwrap();
        assert!(!blame.truncated);
        assert_eq!(blame.lines.len(), 2);
        assert_eq!(blame.lines[0].line, 1);
        assert_eq!(blame.lines[0].hash, first);
        assert_eq!(blame.lines[1].hash, second);
        assert_eq!(blame.lines[1].content, "line two changed");
        assert_eq!(blame.lines[0].author, "Desktop Test");
        assert!(blame.lines.iter().all(|line| line.time > 0));
        assert!(git_blame(&workspace, "missing.md").is_err());

        // feature 落后于 main 时变基：历史重排且工作区干净。
        git_branch_create(&workspace, "feature", true).unwrap();
        fs::write(dir.path().join("feature.md"), "feature\n").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "feature work").unwrap();
        git_checkout(&workspace, "main").unwrap();
        fs::write(dir.path().join("main.md"), "main\n").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "main work").unwrap();
        git_checkout(&workspace, "feature").unwrap();

        let status = git_rebase(&workspace, "main").unwrap();
        assert!(!status.rebasing);
        assert!(status.clean);
        let log = git_log(&workspace, 10).unwrap();
        assert_eq!(log[0].subject, "feature work");
        assert_eq!(log[1].subject, "main work");

        assert!(git_rebase(&workspace, "feature").is_err());
        assert!(git_rebase(&workspace, "-x").is_err());
        assert!(git_rebase_continue(&workspace).is_err());
    }

    #[test]
    fn rebase_conflicts_can_be_aborted_or_continued() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("readme.md"), "# hello\n").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();

        git_branch_create(&workspace, "feature", true).unwrap();
        fs::write(dir.path().join("readme.md"), "# feature\n").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "feature side").unwrap();
        git_checkout(&workspace, "main").unwrap();
        fs::write(dir.path().join("readme.md"), "# main\n").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "main side").unwrap();
        git_checkout(&workspace, "feature").unwrap();

        let status = git_rebase(&workspace, "main").unwrap();
        assert!(status.rebasing);
        assert_eq!(status.conflicts, vec!["readme.md".to_string()]);
        let status = git_rebase_abort(&workspace).unwrap();
        assert!(!status.rebasing);
        assert!(status.conflicts.is_empty());
        assert_eq!(
            fs::read_to_string(dir.path().join("readme.md")).unwrap(),
            "# feature\n"
        );

        // 解决冲突后继续，rebase 收尾。
        let status = git_rebase(&workspace, "main").unwrap();
        assert!(status.rebasing);
        git_resolve_conflict(&workspace, "readme.md", "theirs").unwrap();
        let status = git_rebase_continue(&workspace).unwrap();
        assert!(!status.rebasing);
        assert!(status.clean);
        assert_eq!(
            fs::read_to_string(dir.path().join("readme.md")).unwrap(),
            "# feature\n"
        );
    }

    #[test]
    fn commit_suggestion_follows_conventional_commits() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("readme.md"), "# hello\n").unwrap();
        fs::create_dir_all(dir.path().join("docs")).unwrap();
        fs::write(dir.path().join("docs/guide.md"), "guide\n").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();

        fs::write(dir.path().join("readme.md"), "# changed\n").unwrap();
        fs::write(dir.path().join("docs/guide.md"), "guide changed\n").unwrap();
        git_stage_all(&workspace).unwrap();
        let suggestion = git_suggest_commit(&workspace).unwrap();
        assert_eq!(suggestion.staged, 2);
        assert_eq!(suggestion.message, "docs: 更新 2 个文件");

        git_commit(&workspace, &suggestion.message).unwrap();
        fs::create_dir_all(dir.path().join("src")).unwrap();
        fs::write(dir.path().join("src/lib.rs"), "pub fn a() {}\n").unwrap();
        git_stage_all(&workspace).unwrap();
        let suggestion = git_suggest_commit(&workspace).unwrap();
        assert_eq!(suggestion.message, "feat(src): 更新 lib.rs");
        git_commit(&workspace, &suggestion.message).unwrap();

        fs::remove_file(dir.path().join("src/lib.rs")).unwrap();
        git_stage_all(&workspace).unwrap();
        let suggestion = git_suggest_commit(&workspace).unwrap();
        assert_eq!(suggestion.message, "refactor(src): 删除 lib.rs");
        git_commit(&workspace, "cleanup").unwrap();
        assert!(matches!(
            git_suggest_commit(&workspace),
            Err(FsError::NothingToCommit)
        ));
    }

    #[test]
    fn remote_management_and_pr_preview() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("readme.md"), "# hello\n").unwrap();
        init_repo(dir.path());
        let workspace = Workspace::open(dir.path()).unwrap();

        assert_eq!(
            parse_remote_url("git@github.com:acme/demo.git"),
            Some(("github.com".to_string(), "acme/demo".to_string()))
        );
        assert_eq!(
            parse_remote_url("ssh://git@gitlab.com/group/sub/repo.git"),
            Some(("gitlab.com".to_string(), "group/sub/repo".to_string()))
        );
        assert_eq!(
            parse_remote_url("https://github.com/acme/demo"),
            Some(("github.com".to_string(), "acme/demo".to_string()))
        );
        assert!(git_remote_add(&workspace, "origin", "file:///tmp/repo").is_err());
        assert!(git_remote_add(&workspace, "bad name", "https://github.com/a/b.git").is_err());
        // 无远端时无法生成 PR 预检。
        assert!(git_pr_preview(&workspace, None).is_err());

        let remotes =
            git_remote_add(&workspace, "origin", "https://github.com/acme/demo.git").unwrap();
        assert_eq!(remotes.len(), 1);
        assert!(git_remote_add(&workspace, "origin", "https://github.com/acme/other.git").is_err());
        let remotes =
            git_remote_add(&workspace, "backup", "git@github.com:acme/demo.git").unwrap();
        assert_eq!(remotes.len(), 2);
        let remotes = git_remote_remove(&workspace, "backup").unwrap();
        assert_eq!(remotes.len(), 1);
        assert!(git_remote_remove(&workspace, "backup").is_err());

        git_branch_create(&workspace, "feature", true).unwrap();
        fs::write(dir.path().join("feature.md"), "feature\n").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "feature work").unwrap();
        git_checkout(&workspace, "main").unwrap();
        fs::write(dir.path().join("main.md"), "main\n").unwrap();
        git_stage_all(&workspace).unwrap();
        git_commit(&workspace, "main work").unwrap();
        git_checkout(&workspace, "feature").unwrap();

        let preview = git_pr_preview(&workspace, Some("main")).unwrap();
        assert_eq!(preview.provider, "github");
        assert_eq!(preview.remote, "origin");
        assert_eq!(preview.base, "main");
        assert_eq!(preview.head, "feature");
        assert_eq!(preview.ahead.len(), 1);
        assert_eq!(preview.ahead[0].subject, "feature work");
        assert_eq!(preview.behind, 1);
        assert!(!preview.pushed);
        let url = preview.url.unwrap();
        assert!(
            url.contains("github.com/acme/demo/compare/main...feature"),
            "{url}"
        );

        assert!(git_pr_preview(&workspace, Some("missing")).is_err());
        let preview = git_pr_preview(&workspace, None).unwrap();
        assert_eq!(preview.base, "main");
    }

    #[test]
    fn external_link_only_accepts_web_urls() {
        assert!(checked_external_url("https://github.com/acme/demo/pull/1").is_ok());
        assert!(checked_external_url(" http://example.com/compare ").is_ok());
        assert!(checked_external_url("file:///etc/passwd").is_err());
        assert!(checked_external_url("javascript:alert(1)").is_err());
        assert!(checked_external_url("-https://example.com").is_err());
    }
}
