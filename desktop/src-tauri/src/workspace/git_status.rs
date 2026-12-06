use super::*;

pub(crate) fn status_label(index: char, worktree: char) -> &'static str {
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

pub(crate) fn explicit_code(code: char) -> String {
    if code == ' ' {
        String::new()
    } else {
        code.to_string()
    }
}

pub(crate) fn is_conflict(index: char, worktree: char) -> bool {
    matches!(index, 'U')
        || matches!(worktree, 'U')
        || (index == 'A' && worktree == 'A')
        || (index == 'D' && worktree == 'D')
}

pub(crate) fn parse_status_output(bytes: &[u8]) -> Vec<GitFile> {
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
pub(crate) fn git_tracking(workspace: &Workspace) -> (Option<String>, u32, u32) {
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
pub(crate) fn rebase_in_progress(workspace: &Workspace) -> bool {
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
pub(crate) fn git_blob(workspace: &Workspace, revision: &str) -> Option<Vec<u8>> {
    let output = git(workspace, &["show", revision]).ok()?;
    if !output.status.success() {
        return None;
    }
    Some(output.stdout)
}

/// 二进制文件里可以直接在 Diff 视图预览的图片格式。
pub(crate) fn image_mime(path: &str) -> Option<&'static str> {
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

pub(crate) fn image_preview(path: &str, bytes: &[u8]) -> Option<String> {
    let mime = image_mime(path)?;
    if bytes.len() as u64 > MAX_READ_BYTES {
        return None;
    }
    Some(format!("data:{mime};base64,{}", BASE64.encode(bytes)))
}

/// Diff 单侧的内容：文本、字节数与可选的图片预览。
#[derive(Default)]
pub(crate) struct BlobInfo {
    pub(crate) text: String,
    pub(crate) binary: bool,
    pub(crate) size: Option<u64>,
    pub(crate) preview: Option<String>,
}

pub(crate) fn inspect_blob(path: &str, bytes: Option<Vec<u8>>) -> BlobInfo {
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

pub(crate) fn inspect_working_tree(workspace: &Workspace, path: &str) -> BlobInfo {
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

pub(crate) fn revision_of_head(workspace: &Workspace) -> Option<String> {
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
pub(crate) fn require_git_change<'a>(
    status: &'a GitStatus,
    path: &str,
) -> Result<&'a GitFile, FsError> {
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

pub(crate) fn parse_branch_list(bytes: &[u8]) -> Vec<GitBranch> {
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

pub(crate) fn valid_branch_name(workspace: &Workspace, branch: &str) -> Result<String, FsError> {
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
    // Git 不允许同一分支在多个 Worktree 中同时检出；先给出明确错误，
    // 避免把原始 fatal 文本直接暴露到界面。
    if let Some(path) = branch_worktree_path(workspace, branch)? {
        return Err(FsError::Git(format!(
            "branch {branch} is already checked out in worktree {path}"
        )));
    }
    // 末尾的 `--` 把参数固定在"分支"位置，避免同名文件被当成路径恢复。
    let output = git(workspace, &["checkout", branch, "--"])?;
    if !output.status.success() {
        return Err(FsError::Git(
            String::from_utf8_lossy(&output.stderr).trim().to_string(),
        ));
    }
    git_status(workspace)?.ok_or(FsError::NotGitRepository)
}

pub(crate) fn checked_branch(branch: &str) -> Result<&str, FsError> {
    let branch = branch.trim();
    if branch.is_empty() || branch.len() > 200 || branch.contains('\0') || branch.starts_with('-') {
        return Err(FsError::Git("branch name is invalid".to_string()));
    }
    Ok(branch)
}

pub(crate) fn git_name_list(workspace: &Workspace, args: &[&str]) -> Result<Vec<String>, FsError> {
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
    if let Some(path) = branch_worktree_path(workspace, branch)? {
        return Ok(CheckoutPreview {
            branch: branch.to_string(),
            conflicts: vec![],
            untracked: vec![],
            worktree: Some(path),
        });
    }
    if status.clean {
        return Ok(CheckoutPreview {
            branch: branch.to_string(),
            conflicts: vec![],
            untracked: vec![],
            worktree: None,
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
        worktree: None,
    })
}

/// 返回目标分支已检出的其它 Worktree 路径；当前工作区自身不算冲突。
fn branch_worktree_path(workspace: &Workspace, branch: &str) -> Result<Option<String>, FsError> {
    let output = git(workspace, &["worktree", "list", "--porcelain"])?;
    if !output.status.success() {
        return Ok(None);
    }
    let target = format!("branch refs/heads/{branch}");
    let root = fs::canonicalize(workspace.root()).unwrap_or_else(|_| workspace.root().to_path_buf());
    let mut current: Option<String> = None;
    for line in String::from_utf8_lossy(&output.stdout).lines() {
        if let Some(path) = line.strip_prefix("worktree ") {
            current = Some(path.to_string());
            continue;
        }
        if line.trim() == target {
            if let Some(path) = &current {
                let canonical = fs::canonicalize(path).unwrap_or_else(|_| PathBuf::from(path));
                if canonical != root {
                    return Ok(Some(path.clone()));
                }
            }
        }
    }
    Ok(None)
}

pub(crate) fn parse_tag_list(bytes: &[u8]) -> Vec<GitTag> {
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

pub(crate) fn checked_tag_name(workspace: &Workspace, name: &str) -> Result<String, FsError> {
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
