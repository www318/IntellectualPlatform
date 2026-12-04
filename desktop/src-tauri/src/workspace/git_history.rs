use super::*;

pub(crate) fn is_doc_path(path: &str) -> bool {
    let lowered = path.to_ascii_lowercase();
    lowered.starts_with("docs/")
        || lowered.ends_with(".md")
        || lowered.ends_with(".mdx")
        || lowered.ends_with(".rst")
        || lowered.ends_with(".txt")
}

pub(crate) fn is_test_path(path: &str) -> bool {
    let lowered = path.to_ascii_lowercase();
    lowered.contains("test") || lowered.contains("spec") || lowered.contains("__tests__")
}

pub(crate) fn is_config_path(path: &str) -> bool {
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
pub(crate) fn commit_scope(paths: &[&str]) -> Option<String> {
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
    let paths = staged
        .iter()
        .map(|file| file.path.as_str())
        .collect::<Vec<_>>();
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

pub(crate) fn checked_commit_hash(hash: &str) -> Result<String, FsError> {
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

pub(crate) fn parse_refs(raw: &str) -> Vec<String> {
    raw.split(',')
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(str::to_string)
        .collect()
}

pub(crate) fn parse_log(bytes: &[u8]) -> Vec<GitCommit> {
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
pub(crate) const LOG_FORMAT: &str = "--format=%H%x00%h%x00%an%x00%ae%x00%aI%x00%s%x00%D%x00%P";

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

pub(crate) const MAX_BLAME_LINES: usize = 4000;

/// 解析 `git blame --line-porcelain`：缺省行只有头部，元数据按提交分块出现。
pub(crate) fn parse_blame(bytes: &[u8]) -> (Vec<GitBlameLine>, bool) {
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

pub(crate) fn parse_name_status(text: &str) -> Vec<(String, String, Option<String>)> {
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

pub(crate) fn parse_numstat(bytes: &[u8]) -> std::collections::HashMap<String, (u64, u64, bool)> {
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
