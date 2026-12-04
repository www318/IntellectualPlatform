use super::*;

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

pub(crate) fn checked_remote_name(name: &str) -> Result<String, FsError> {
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
pub(crate) fn checked_remote_url(url: &str) -> Result<String, FsError> {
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
    if git_remotes(workspace)?
        .iter()
        .any(|remote| remote.name == name)
    {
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
    if !git_remotes(workspace)?
        .iter()
        .any(|remote| remote.name == name)
    {
        return Err(FsError::Git(format!("remote {name} does not exist")));
    }
    let output = git(workspace, &["remote", "remove", &name])?;
    if !output.status.success() {
        return Err(FsError::Git(git_failure_message(&output)));
    }
    git_remotes(workspace)
}

/// 把 https / ssh / scp 形式的远端地址拆成 (host, owner/repo)。
pub(crate) fn parse_remote_url(url: &str) -> Option<(String, String)> {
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

pub(crate) fn provider_for(host: &str) -> &'static str {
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

pub(crate) fn pull_request_url(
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

pub(crate) fn git_revision_exists(workspace: &Workspace, revision: &str) -> bool {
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
pub(crate) fn detect_base_branch(workspace: &Workspace, remote: &str) -> Option<(String, String)> {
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

/// 网络类 Git 操作需要硬超时：远端不可达时不能把界面卡住。
/// 超时后杀掉子进程，返回可读的错误，而不是让它继续挂在后台。
pub(crate) fn git_network(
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
