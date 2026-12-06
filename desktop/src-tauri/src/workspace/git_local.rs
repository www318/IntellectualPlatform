use std::collections::HashSet;

use super::*;

pub(crate) fn parse_stash_list(bytes: &[u8]) -> Vec<GitStash> {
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

pub(crate) fn stash_reference(index: usize) -> String {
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

pub(crate) fn require_stash(workspace: &Workspace, index: usize) -> Result<String, FsError> {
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

/// 解析 `git worktree list --porcelain`。
///
/// `git` 保证第一项是主工作树；`is_current` 只跟传入的工作区根比较，
/// 与“主工作树”是两个独立语义，不能用当前打开目录反推主工作树。
pub(crate) fn parse_worktree_list(bytes: &[u8], current_root: Option<&Path>) -> Vec<GitWorktree> {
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
                is_main: false,
                is_current: false,
                detached: true,
                managed: false,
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
                item.detached = false;
            } else if line == "locked" || line.starts_with("locked ") {
                item.locked = true;
            }
        }
    }
    if let Some(item) = current.take() {
        result.push(item);
    }
    for (index, item) in result.iter_mut().enumerate() {
        item.is_main = index == 0;
        item.is_current = current_root
            .map(|root| same_path(Path::new(&item.path), root))
            .unwrap_or(false);
    }
    result
}

/// 读取由 IPX 写入的分支归属标记；没有标记的分支一律视为来源不可验证。
fn managed_branches(workspace: &Workspace) -> HashSet<String> {
    let Ok(output) = git(
        workspace,
        &[
            "config",
            "--local",
            "--get-regexp",
            r"^branch\..*\.ipxmanaged$",
        ],
    ) else {
        return HashSet::new();
    };
    if !output.status.success() {
        return HashSet::new();
    }
    String::from_utf8_lossy(&output.stdout)
        .lines()
        .filter_map(|line| {
            let (key, value) = line.split_once(' ')?;
            if !value.trim().eq_ignore_ascii_case("true") {
                return None;
            }
            let name = key.strip_prefix("branch.")?.strip_suffix(".ipxmanaged")?;
            Some(name.to_string())
        })
        .collect()
}

/// 创建成功后写入归属标记。写入失败不阻断创建，只是该分支不会被自动清理。
fn mark_branch_managed(workspace: &Workspace, branch: &str) -> Result<(), FsError> {
    let key = format!("branch.{branch}.ipxManaged");
    let output = git(workspace, &["config", "--local", &key, "true"])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    Ok(())
}

pub fn git_worktree_list(workspace: &Workspace) -> Result<Vec<GitWorktree>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let output = git(workspace, &["worktree", "list", "--porcelain"])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    let mut rows = parse_worktree_list(&output.stdout, Some(workspace.root()));
    let managed = managed_branches(workspace);
    for row in &mut rows {
        row.managed = !row.detached && managed.contains(&row.branch);
    }
    Ok(rows)
}

/// 集成分支候选：`origin/HEAD` 指向的默认分支，以及本地/远端的 main、master。
///
/// 分支清理不能拿主工作区当前 HEAD 当“已合并”基准：用户可能正停在某个
/// 功能分支上，此时已合并进 main 的分支会被误判为未合并而残留。
fn integration_references(workspace: &Workspace) -> Vec<String> {
    let mut candidates = Vec::new();
    if let Ok(output) = git(
        workspace,
        &["symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"],
    ) {
        if output.status.success() {
            let value = String::from_utf8_lossy(&output.stdout).trim().to_string();
            if value.starts_with("refs/remotes/") {
                candidates.push(value);
            }
        }
    }
    for candidate in [
        "refs/heads/main",
        "refs/heads/master",
        "refs/remotes/origin/main",
        "refs/remotes/origin/master",
    ] {
        candidates.push(candidate.to_string());
    }
    let mut references = Vec::new();
    for candidate in candidates {
        if references.contains(&candidate) {
            continue;
        }
        let Ok(output) = git(workspace, &["rev-parse", "--verify", "--quiet", &candidate])
        else {
            continue;
        };
        if output.status.success() {
            references.push(candidate);
        }
    }
    references
}

fn branch_merged_into(
    workspace: &Workspace,
    branch: &str,
    base: &str,
) -> Result<bool, FsError> {
    let output = git(
        workspace,
        &[
            "merge-base",
            "--is-ancestor",
            &format!("refs/heads/{branch}"),
            base,
        ],
    )?;
    match output.status.code() {
        Some(0) => Ok(true),
        Some(1) => Ok(false),
        _ => Err(FsError::Git(git_failure_message(&output))),
    }
}

fn short_reference(reference: &str) -> &str {
    reference
        .strip_prefix("refs/heads/")
        .or_else(|| reference.strip_prefix("refs/remotes/"))
        .unwrap_or(reference)
}

/// 安全删除 IPX 创建的本地分支。
///
/// “已合并”以集成分支（`origin/HEAD`、main、master）为基准，不用主工作区
/// 当前 HEAD：否则停在功能分支时，已合并进 main 的分支会残留。未合并、归属
/// 或占用情况无法验证时一律保留，调用方不会误删用户分支。
pub fn git_branch_cleanup(workspace: &Workspace, branch: &str) -> Result<BranchCleanup, FsError> {
    let branch = branch.trim();
    if branch.is_empty() || branch == "(detached)" {
        return Err(FsError::Git("branch is invalid".to_string()));
    }
    let managed = managed_branches(workspace);
    if !managed.contains(branch) {
        return Err(FsError::Git(format!(
            "branch {branch} is not managed by IPX"
        )));
    }
    let worktrees = git_worktree_list(workspace)?;
    if worktrees
        .iter()
        .any(|worktree| !worktree.detached && worktree.branch == branch)
    {
        return Err(FsError::Git(format!(
            "branch {branch} is checked out in another worktree"
        )));
    }
    let bases = integration_references(workspace);
    if bases.is_empty() {
        return Ok(BranchCleanup {
            branch: branch.to_string(),
            removed: false,
            reason: Some(
                "cannot determine the integration branch (main/master or origin/HEAD)"
                    .to_string(),
            ),
        });
    }
    let mut merged = false;
    for base in &bases {
        if branch_merged_into(workspace, branch, base)? {
            merged = true;
            break;
        }
    }
    if !merged {
        let names = bases
            .iter()
            .map(|base| short_reference(base))
            .collect::<Vec<_>>()
            .join(", ");
        return Ok(BranchCleanup {
            branch: branch.to_string(),
            removed: false,
            reason: Some(format!("branch {branch} is not merged into {names}")),
        });
    }
    // 已按集成分支确认祖先关系，使用 -D 避免 `git branch -d` 再次用 HEAD 误判。
    let output = git(workspace, &["branch", "-D", branch])?;
    if output.status.success() {
        let key = format!("branch.{branch}.ipxManaged");
        let _ = git(workspace, &["config", "--local", "--unset", &key]);
        return Ok(BranchCleanup {
            branch: branch.to_string(),
            removed: true,
            reason: None,
        });
    }
    Ok(BranchCleanup {
        branch: branch.to_string(),
        removed: false,
        reason: Some(git_failure_message(&output)),
    })
}

/// Worktree 目标路径必须留在仓库父目录内，且不能落在仓库自身。
/// 这是比“任意绝对路径”更强的限制：一个被恶意编辑的按钮参数无法把
/// checkout 写到用户主目录之外。
pub(crate) fn checked_worktree_path(workspace: &Workspace, path: &str) -> Result<PathBuf, FsError> {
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
    let _ = mark_branch_managed(workspace, branch);
    git_worktree_list(workspace)
}

pub fn git_worktree_create_from_branch(
    workspace: &Workspace,
    path: &str,
    branch: &str,
    base_branch: &str,
) -> Result<Vec<GitWorktree>, FsError> {
    git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let branch = checked_branch(branch)?;
    let target = checked_worktree_path(workspace, path)?;
    let base = valid_branch_name(workspace, base_branch)?;
    let reference = format!("refs/heads/{base}^{{commit}}");
    let output = git(workspace, &["rev-parse", "--verify", &reference])?;
    if !output.status.success() {
        return Err(FsError::Git(format!("base branch '{base}' is not available")));
    }
    let commit = String::from_utf8_lossy(&output.stdout).trim().to_string();
    if !commit.bytes().all(|byte| byte.is_ascii_hexdigit()) || commit.len() < 40 {
        return Err(FsError::Git("base branch did not resolve to a commit".to_string()));
    }
    let target_text = target.to_string_lossy().to_string();
    let output = git(workspace, &["worktree", "add", "-b", &branch, &target_text, &commit])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    let _ = mark_branch_managed(workspace, branch);
    git_worktree_list(workspace)
}

pub(crate) fn same_path(left: &Path, right: &Path) -> bool {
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
            return Err(FsError::Git("worktree has uncommitted changes".to_string()));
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

pub(crate) fn checkpoint_id() -> String {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or_default();
    format!("{nanos:x}")
}

pub(crate) fn checked_checkpoint_id(id: &str) -> Result<&str, FsError> {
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

pub(crate) fn parse_checkpoint_list(bytes: &[u8]) -> Vec<GitCheckpoint> {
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

/// Project orchestration operates on the explicitly selected registered workspace,
/// which may differ from the app's currently open editor workspace.
#[tauri::command]
pub async fn project_git_worktree_list(root: String) -> Result<Vec<GitWorktree>, String> {
    let workspace = Workspace::open(root).map_err(|error| error.to_string())?;
    blocking(move || git_worktree_list(&workspace)).await
}

#[tauri::command]
pub async fn project_git_branch_list(root: String) -> Result<Vec<GitBranch>, String> {
    let workspace = Workspace::open(root).map_err(|error| error.to_string())?;
    blocking(move || git_branches(&workspace)).await
}

#[tauri::command]
pub async fn project_git_worktree_create(
    app: AppHandle,
    root: String,
    path: String,
    branch: String,
    base_branch: String,
) -> Result<Vec<GitWorktree>, String> {
    let workspace = Workspace::open(root).map_err(|error| error.to_string())?;
    let audit_path = path.clone();
    let audit_branch = branch.clone();
    let audit_base_branch = base_branch.clone();
    let worktrees = blocking(move || git_worktree_create_from_branch(&workspace, &path, &branch, &base_branch)).await?;
    audit(
        &app,
        "project.git_worktree_create",
        json!({ "path": audit_path, "branch": audit_branch, "base_branch": audit_base_branch }),
    );
    Ok(worktrees)
}

#[tauri::command]
pub async fn project_git_worktree_remove(
    app: AppHandle,
    root: String,
    path: String,
) -> Result<Vec<GitWorktree>, String> {
    let workspace = Workspace::open(root).map_err(|error| error.to_string())?;
    let audit_path = path.clone();
    let worktrees = blocking(move || git_worktree_remove(&workspace, &path, false)).await?;
    audit(
        &app,
        "project.git_worktree_remove",
        json!({ "path": audit_path, "force": false }),
    );
    Ok(worktrees)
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

/// 分支清理的审计载荷。成功与拒绝（来源不可验证、被其他工作树占用、
/// 未合并等）都要留痕，拒绝原因通过 `error` 或 `reason` 记录。
pub(crate) fn branch_cleanup_audit_payload(
    branch: &str,
    outcome: &Result<BranchCleanup, String>,
) -> serde_json::Value {
    match outcome {
        Ok(result) => json!({
            "branch": branch,
            "removed": result.removed,
            "reason": result.reason,
        }),
        Err(error) => json!({
            "branch": branch,
            "removed": false,
            "error": error,
        }),
    }
}

/// 安全清理 IPX 创建的分支；未合并、被占用或来源不可验证时保留。
#[tauri::command]
pub async fn workspace_git_branch_cleanup(
    app: AppHandle,
    state: State<'_, WorkspaceState>,
    branch: String,
) -> Result<BranchCleanup, String> {
    let workspace = current(&state).await?;
    let audit_branch = branch.clone();
    let outcome = blocking(move || git_branch_cleanup(&workspace, &branch)).await;
    audit(
        &app,
        "workspace.git_branch_cleanup",
        branch_cleanup_audit_payload(&audit_branch, &outcome),
    );
    outcome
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
