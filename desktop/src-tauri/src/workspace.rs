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

use serde::Serialize;
use serde_json::json;
use tauri::{AppHandle, Manager, State};
use thiserror::Error;
use tokio::sync::Mutex;

use ipx_local_runtime::{Workspace, WorkspaceError};

const MAX_READ_BYTES: u64 = 2 * 1024 * 1024;
const MAX_WRITE_BYTES: usize = 5 * 1024 * 1024;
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
    TooLarge {
        path: String,
        size: u64,
        limit: u64,
    },
    #[error("git is not available for this workspace")]
    NotGitRepository,
    #[error("nothing to commit")]
    NothingToCommit,
    #[error("nothing to stash")]
    NothingToStash,
    #[error("git failed: {0}")]
    Git(String),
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
}

#[derive(Debug, Serialize)]
pub struct GitStatus {
    pub branch: String,
    pub files: Vec<GitFile>,
    pub clean: bool,
}

#[derive(Debug, Serialize)]
pub struct GitDiff {
    pub path: String,
    pub status: String,
    pub original: String,
    pub modified: String,
    pub binary: bool,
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

pub fn search(workspace: &Workspace, query: &str) -> Vec<SearchHit> {    let needle = query.trim().to_lowercase();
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
        } else if name.to_lowercase().contains(needle)
            || relative.to_lowercase().contains(needle)
        {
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
    Command::new("git")
        .arg("-C")
        .arg(workspace.root())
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
    if index == 'A' {
        return "added";
    }
    if index == 'M' || worktree == 'M' {
        return "modified";
    }
    "changed"
}

fn parse_status_output(bytes: &[u8]) -> Vec<GitFile> {
    let mut tokens = bytes.split(|byte| *byte == 0).filter(|token| !token.is_empty());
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
        files.push(GitFile {
            path,
            status: status_label(index, worktree).to_string(),
            staged: index != ' ' && index != '?',
            from,
        });
    }
    files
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
    Ok(Some(GitStatus {
        branch: info.branch,
        clean: files.is_empty(),
        files,
    }))
}

pub fn git_diff(workspace: &Workspace, path: &str) -> Result<GitDiff, FsError> {
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let file = status
        .files
        .iter()
        .find(|file| file.path == path)
        .ok_or_else(|| FsError::Git(format!("'{path}' has no uncommitted changes")))?;

    let original = if file.status == "untracked" || file.status == "added" {
        String::new()
    } else {
        let from = file.from.as_deref().unwrap_or(&file.path);
        match git(workspace, &["show", &format!("HEAD:{from}")]) {
            Ok(output) if output.status.success() => {
                String::from_utf8_lossy(&output.stdout).to_string()
            }
            _ => String::new(),
        }
    };

    if file.status == "deleted" {
        return Ok(GitDiff {
            path: file.path.clone(),
            status: file.status.clone(),
            original,
            modified: String::new(),
            binary: false,
        });
    }

    let current = read_file(workspace, &file.path)?;
    Ok(GitDiff {
        path: file.path.clone(),
        status: file.status.clone(),
        original,
        modified: if current.binary {
            String::new()
        } else {
            current.content.unwrap_or_default()
        },
        binary: current.binary,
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
    if status.clean {
        return Err(FsError::NothingToCommit);
    }
    let add = git(workspace, &["add", "-A"])?;
    if !add.status.success() {
        return Err(FsError::Git(
            String::from_utf8_lossy(&add.stderr).trim().to_string(),
        ));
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

pub fn git_discard(workspace: &Workspace, path: &str) -> Result<GitStatus, FsError> {
    relative(path)?;
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let file = require_git_change(&status, path)?.clone();
    if file.staged {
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

pub fn git_branches(workspace: &Workspace) -> Result<Vec<String>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let output = git(workspace, &["branch", "--format=%(refname:short)"])?;
    if !output.status.success() {
        return Err(FsError::Git(
            String::from_utf8_lossy(&output.stderr).trim().to_string(),
        ));
    }
    let mut branches = String::from_utf8_lossy(&output.stdout)
        .lines()
        .map(|line| line.trim().to_string())
        .filter(|line| !line.is_empty())
        .collect::<Vec<_>>();
    branches.sort();
    Ok(branches)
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
        &["rev-parse", "--verify", "--quiet", &format!("refs/heads/{branch}")],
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
    let target_set: std::collections::HashSet<&str> =
        target.iter().map(String::as_str).collect();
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
        let tree = git_name_list(workspace, &["ls-tree", "-r", "--name-only", branch])
            .unwrap_or_default();
        let tree_set: std::collections::HashSet<&str> =
            tree.iter().map(String::as_str).collect();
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

fn git_failure_message(output: &std::process::Output) -> String {
    let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
    if !stderr.is_empty() {
        stderr
    } else {
        String::from_utf8_lossy(&output.stdout).trim().to_string()
    }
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
    if !git_stash_list(workspace)?.iter().any(|stash| stash.index == index) {
        return Err(FsError::Git(format!("{} does not exist", stash_reference(index))));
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
        &["stash", "show", "-p", "--no-color", "--include-untracked", &reference],
    )?;
    if !output.status.success() {
        output = git(workspace, &["stash", "show", "-p", "--no-color", &reference])?;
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
        return Err(FsError::Git("worktree path must not contain '..'".to_string()));
    }
    let repo = workspace.root();
    let parent = repo
        .parent()
        .ok_or_else(|| FsError::Git("repository has no parent directory".to_string()))?;
    let requested_parent = requested
        .parent()
        .ok_or_else(|| FsError::Git("worktree path has no parent directory".to_string()))?;
    let canonical_parent =
        requested_parent.canonicalize().map_err(|error| io_error(requested_parent, error))?;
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
        &["show-ref", "--verify", "--quiet", &format!("refs/heads/{branch}")],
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
    let tree = String::from_utf8_lossy(&tree_output.stdout).trim().to_string();
    let has_head = git(workspace, &["rev-parse", "--verify", "--quiet", "HEAD"])?
        .status
        .success();

    let mut args = vec![
        "-c", "user.name=IPX Checkpoint",
        "-c", "user.email=checkpoint@ipx.local",
        "commit-tree", tree.as_str(), "-m", subject.as_str(),
    ];
    if has_head {
        args.push("-p");
        args.push("HEAD");
    }
    let commit_output = git(workspace, &args)?;
    if !commit_output.status.success() {
        return Err(FsError::Git(git_failure_message(&commit_output)));
    }
    let commit = String::from_utf8_lossy(&commit_output.stdout).trim().to_string();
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
    [app.path().app_data_dir().ok(), app.path().app_log_dir().ok()]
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
) -> Result<GitDiff, String> {
    let workspace = current(&state).await?;
    blocking(move || git_diff(&workspace, &path)).await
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
) -> Result<Vec<String>, String> {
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
        assert!(run(&["config", "user.email", "desktop@example.test"]).status.success());
        assert!(run(&["config", "user.name", "Desktop Test"]).status.success());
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
        let file = status.files.iter().find(|file| file.path == "readme.md").unwrap();
        assert!(file.staged);
        assert!(matches!(
            git_discard(&workspace, "readme.md"),
            Err(FsError::StillStaged(_))
        ));

        // 分支列表与切换。
        let branches = git_branches(&workspace).unwrap();
        assert!(branches.contains(&"feature".to_string()));
        assert!(branches.contains(&"main".to_string()));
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
        assert!(run(&["config", "user.email", "desktop@example.test"]).status.success());
        assert!(run(&["config", "user.name", "Desktop Test"]).status.success());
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
        assert!(run(&["config", "user.email", "desktop@example.test"]).status.success());
        assert!(run(&["config", "user.name", "Desktop Test"]).status.success());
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
        let files = parse_status_output(
            b" M src/app.ts\0?? docs/new.md\0R  src/renamed.ts\0src/old.ts\0",
        );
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
        assert!(run(&["config", "user.email", "desktop@example.test"]).status.success());
        assert!(run(&["config", "user.name", "Desktop Test"]).status.success());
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

        let diff = git_diff(&workspace, "readme.md").unwrap();
        assert_eq!(diff.original, "# hello");
        assert_eq!(diff.modified, "# changed");

        let committed = git_commit(&workspace, "update readme").unwrap();
        assert!(committed.clean);
        assert!(git_diff(&workspace, "readme.md")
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
        let created = git_worktree_create(&workspace, sibling.to_string_lossy().as_ref(), "feature")
            .unwrap();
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
        let outside = std::env::temp_dir().join(format!(
            "ipx-worktree-outside-{}",
            std::process::id()
        ));
        assert!(git_worktree_create(
            &workspace,
            outside.to_string_lossy().as_ref(),
            "escape",
        )
        .is_err());
        assert!(git_worktree_create(
            &workspace,
            sibling.to_string_lossy().as_ref(),
            "-bad",
        )
        .is_err());

        let remaining =
            git_worktree_remove(&workspace, sibling.to_string_lossy().as_ref(), true).unwrap();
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
}
