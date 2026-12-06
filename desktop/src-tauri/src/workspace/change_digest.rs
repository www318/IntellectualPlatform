//! AI Change Digest 的数据层：本地采集 Git 变更、脱敏、生成 Diff、按预算分批。
//!
//! 这里只处理本机数据，不发起任何模型请求；清洗后的内容交给上层审阅流程外发。
//! 路径黑名单和内容脱敏是保守过滤，不等于绝对安全保证——外发前仍需用户确认。

use std::collections::HashMap;

use ipx_local_runtime::Workspace;
use serde::{Deserialize, Serialize};

use super::{
    git_blob, git_status, inspect_blob, inspect_working_tree, relative, BlobInfo, FsError, GitFile,
};

const DEFAULT_MAX_FILE_DIFF_CHARS: usize = 8_000;
const DEFAULT_MAX_FILE_BYTES: u64 = 512 * 1024;
const DEFAULT_MAX_FILES: usize = 200;
const DEFAULT_BATCH_CHARS: usize = 30_000;
const DEFAULT_BATCH_FILES: usize = 60;
const DEFAULT_MIN_FILE_CHARS: usize = 600;
const MAX_DIFF_LINES: usize = 2_000;
const TRUNCATION_NOTE: &str = "\n…（Diff 已截断）";
const REDACTED: &str = "[REDACTED: potential credential]";

fn default_max_file_diff_chars() -> usize {
    DEFAULT_MAX_FILE_DIFF_CHARS
}
fn default_max_file_bytes() -> u64 {
    DEFAULT_MAX_FILE_BYTES
}
fn default_max_files() -> usize {
    DEFAULT_MAX_FILES
}
fn default_batch_chars() -> usize {
    DEFAULT_BATCH_CHARS
}
fn default_batch_files() -> usize {
    DEFAULT_BATCH_FILES
}
fn default_min_file_chars() -> usize {
    DEFAULT_MIN_FILE_CHARS
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CollectOptions {
    #[serde(default = "default_max_file_diff_chars")]
    pub max_file_diff_chars: usize,
    #[serde(default = "default_max_file_bytes")]
    pub max_file_bytes: u64,
    #[serde(default = "default_max_files")]
    pub max_files: usize,
}

impl Default for CollectOptions {
    fn default() -> Self {
        Self {
            max_file_diff_chars: default_max_file_diff_chars(),
            max_file_bytes: default_max_file_bytes(),
            max_files: default_max_files(),
        }
    }
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChunkOptions {
    #[serde(default = "default_batch_chars")]
    pub max_chars: usize,
    #[serde(default = "default_batch_files")]
    pub max_files: usize,
    #[serde(default = "default_min_file_chars")]
    pub min_file_diff_chars: usize,
}

impl Default for ChunkOptions {
    fn default() -> Self {
        Self {
            max_chars: default_batch_chars(),
            max_files: default_batch_files(),
            min_file_diff_chars: default_min_file_chars(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChangeFile {
    pub path: String,
    pub status: String,
    pub additions: usize,
    pub deletions: usize,
    pub diff: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChangeDigestStats {
    pub total: usize,
    pub included: usize,
    pub additions: usize,
    pub deletions: usize,
    pub diff_chars: usize,
    pub sensitive: usize,
    pub binary: usize,
    pub too_large: usize,
    pub undecodable: usize,
    pub unreadable: usize,
    pub truncated: usize,
    pub omitted_by_file_limit: usize,
    pub partial: usize,
    pub with_diff: usize,
    pub redacted: usize,
    /// Gitlink（submodule）：只能给出路径与状态，没有可审阅的文本 Diff。
    pub submodules: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChangeDigest {
    pub files: Vec<ChangeFile>,
    pub stats: ChangeDigestStats,
    /// Git 状态签名；审阅后用它判断工作区是否变化。
    pub signature: String,
    pub branch: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChangeDigestBatch {
    pub index: usize,
    pub files: Vec<ChangeFile>,
    pub additions: usize,
    pub deletions: usize,
    pub diff_chars: usize,
    pub with_diff: usize,
    pub path_only: usize,
    pub partial: usize,
}

#[derive(Debug, Clone, Deserialize)]
pub struct BatchRequest {
    pub digest: ChangeDigest,
    #[serde(default)]
    pub options: Option<ChunkOptions>,
}

#[tauri::command]
pub async fn workspace_change_digest(
    state: tauri::State<'_, super::WorkspaceState>,
    options: Option<CollectOptions>,
) -> Result<ChangeDigest, String> {
    let workspace = super::current(&state).await?;
    super::blocking(move || collect_change_digest(&workspace, options.unwrap_or_default())).await
}

#[tauri::command]
pub async fn workspace_change_digest_batches(
    request: BatchRequest,
) -> Result<Vec<ChangeDigestBatch>, String> {
    Ok(plan_change_batches(
        &request.digest,
        &request.options.unwrap_or_default(),
    ))
}

fn char_len(text: &str) -> usize {
    text.chars().count()
}

fn truncate_chars(text: &str, limit: usize) -> String {
    text.chars().take(limit).collect()
}

fn is_sensitive_path(path: &str) -> bool {
    let parts = path
        .split('/')
        .filter(|part| !part.is_empty())
        .collect::<Vec<_>>();
    let Some(name) = parts.last() else {
        return false;
    };
    const SENSITIVE_DIRS: [&str; 4] = [".ssh", ".aws", ".gnupg", "secrets"];
    if parts[..parts.len() - 1]
        .iter()
        .any(|part| SENSITIVE_DIRS.contains(&part.to_ascii_lowercase().as_str()))
    {
        return true;
    }
    let lower = name.to_ascii_lowercase();
    if lower == ".env" || lower.starts_with(".env.") {
        return true;
    }
    if [".npmrc", ".pypirc", ".netrc", ".git-credentials"].contains(&lower.as_str()) {
        return true;
    }
    for prefix in [
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "credential",
        "credentials",
        "secret",
        "secrets",
    ] {
        if lower == prefix || lower.starts_with(&format!("{prefix}.")) {
            return true;
        }
    }
    [".pem", ".key", ".p12", ".pfx", ".keystore", ".jks", ".kdbx"]
        .iter()
        .any(|extension| lower.ends_with(extension))
}

fn looks_undecodable(text: &str) -> bool {
    if text.is_empty() {
        return false;
    }
    let bad = text.chars().filter(|ch| *ch == '\u{FFFD}').count();
    bad > 20.max(char_len(text) / 5)
}

/// 高置信度的凭据特征：命中就把整行替换掉，而不是试图猜出值域。
fn is_secret_line(line: &str) -> bool {
    let trimmed = line.trim();
    if trimmed.is_empty() {
        return false;
    }
    let lower = trimmed.to_ascii_lowercase();
    if lower.contains("-----begin") && lower.contains("private key-----") {
        return true;
    }

    const TOKEN_PREFIXES: [&str; 11] = [
        "akia",
        "sk-",
        "ghp_",
        "gho_",
        "ghu_",
        "ghs_",
        "ghr_",
        "github_pat_",
        "xoxb-",
        "xoxp-",
        "xoxs-",
    ];
    for word in trimmed.split(|ch: char| !ch.is_ascii_alphanumeric() && ch != '_' && ch != '-') {
        let candidate = word.to_ascii_lowercase();
        if word.len() >= 16
            && TOKEN_PREFIXES
                .iter()
                .any(|prefix| candidate.starts_with(prefix))
        {
            return true;
        }
    }

    let Some(position) = trimmed.find(|ch| ch == '=' || ch == ':') else {
        return false;
    };
    let key = trimmed[..position].to_ascii_lowercase();
    const SECRET_MARKERS: [&str; 8] = [
        "api_key",
        "apikey",
        "secret",
        "token",
        "password",
        "passwd",
        "private_key",
        "access_key",
    ];
    if !SECRET_MARKERS.iter().any(|marker| key.contains(marker)) {
        return false;
    }
    let value = trimmed[position + 1..]
        .trim()
        .trim_matches(|ch| ch == '\'' || ch == '"' || ch == '`');
    if value.len() < 8 || value.starts_with("${") || value.starts_with("{{") {
        return false;
    }
    !["changeme", "placeholder", "example"].contains(&value.to_ascii_lowercase().as_str())
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum DiffKind {
    Same,
    Add,
    Del,
}

struct DiffRow {
    kind: DiffKind,
    text: String,
}

/// 与桌面端 `lineDiff` 同构：削掉公共前后缀后对中间段做 LCS；
/// 超长文件退化为整段替换，避免大文件把界面和模型请求拖垮。
fn line_diff(before: &str, after: &str) -> Vec<DiffRow> {
    let left = before.split('\n').collect::<Vec<_>>();
    let right = after.split('\n').collect::<Vec<_>>();
    if left.len() > MAX_DIFF_LINES || right.len() > MAX_DIFF_LINES {
        let mut rows = Vec::with_capacity(left.len() + right.len());
        rows.extend(left.iter().map(|text| DiffRow {
            kind: DiffKind::Del,
            text: (*text).to_string(),
        }));
        rows.extend(right.iter().map(|text| DiffRow {
            kind: DiffKind::Add,
            text: (*text).to_string(),
        }));
        return rows;
    }

    let mut prefix = 0;
    while prefix < left.len() && prefix < right.len() && left[prefix] == right[prefix] {
        prefix += 1;
    }
    let mut suffix = 0;
    while suffix < left.len() - prefix
        && suffix < right.len() - prefix
        && left[left.len() - 1 - suffix] == right[right.len() - 1 - suffix]
    {
        suffix += 1;
    }

    let mut rows = Vec::new();
    for text in &left[..prefix] {
        rows.push(DiffRow {
            kind: DiffKind::Same,
            text: (*text).to_string(),
        });
    }
    let left_middle = &left[prefix..left.len() - suffix];
    let right_middle = &right[prefix..right.len() - suffix];
    let (n, m) = (left_middle.len(), right_middle.len());
    let mut table = vec![vec![0usize; m + 1]; n + 1];
    for i in (0..n).rev() {
        for j in (0..m).rev() {
            table[i][j] = if left_middle[i] == right_middle[j] {
                table[i + 1][j + 1] + 1
            } else {
                table[i + 1][j].max(table[i][j + 1])
            };
        }
    }
    let mut i = 0;
    let mut j = 0;
    while i < n && j < m {
        if left_middle[i] == right_middle[j] {
            rows.push(DiffRow {
                kind: DiffKind::Same,
                text: left_middle[i].to_string(),
            });
            i += 1;
            j += 1;
        } else if table[i + 1][j] >= table[i][j + 1] {
            rows.push(DiffRow {
                kind: DiffKind::Del,
                text: left_middle[i].to_string(),
            });
            i += 1;
        } else {
            rows.push(DiffRow {
                kind: DiffKind::Add,
                text: right_middle[j].to_string(),
            });
            j += 1;
        }
    }
    while i < n {
        rows.push(DiffRow {
            kind: DiffKind::Del,
            text: left_middle[i].to_string(),
        });
        i += 1;
    }
    while j < m {
        rows.push(DiffRow {
            kind: DiffKind::Add,
            text: right_middle[j].to_string(),
        });
        j += 1;
    }
    for text in &left[left.len() - suffix..] {
        rows.push(DiffRow {
            kind: DiffKind::Same,
            text: (*text).to_string(),
        });
    }
    rows
}

struct BuiltDiff {
    diff: String,
    additions: usize,
    deletions: usize,
    truncated: bool,
    redacted: usize,
}

fn build_file_diff(path: &str, original: &str, modified: &str, max_chars: usize) -> BuiltDiff {
    let rows = line_diff(original, modified);
    let mut diff = format!("--- a/{path}\n+++ b/{path}\n");
    let mut additions = 0;
    let mut deletions = 0;
    let mut redacted = 0;
    let mut truncated = false;

    for row in &rows {
        let sign = match row.kind {
            DiffKind::Same => continue,
            DiffKind::Add => '+',
            DiffKind::Del => '-',
        };
        if sign == '+' {
            additions += 1;
        } else {
            deletions += 1;
        }
        let text = if is_secret_line(&row.text) {
            redacted += 1;
            REDACTED.to_string()
        } else {
            row.text.clone()
        };
        let line = format!("{sign}{text}\n");
        if char_len(&diff) + char_len(&line) > max_chars {
            diff = truncate_chars(&diff, max_chars.saturating_sub(char_len(TRUNCATION_NOTE)));
            diff.push_str(TRUNCATION_NOTE);
            truncated = true;
            break;
        }
        diff.push_str(&line);
    }

    BuiltDiff {
        diff: truncate_chars(&diff, max_chars),
        additions,
        deletions,
        truncated,
        redacted,
    }
}

fn git_files_signature(files: &[GitFile]) -> String {
    files
        .iter()
        .map(|file| {
            let mut flags = String::new();
            if file.staged {
                flags.push('s');
            }
            if file.untracked {
                flags.push('u');
            }
            // 分隔符不能是 NUL：签名会随 Digest 持久化到 Postgres text 字段。
            format!(
                "{}\u{1f}{}\u{1f}{}{}{}",
                file.path, file.status, file.index, file.worktree, flags
            )
        })
        .collect::<Vec<_>>()
        .join("\u{1}")
}

/// gitlink 在 porcelain 里看起来像普通修改，但工作树是目录，读不出文本 Diff。
fn is_submodule(workspace: &Workspace, path: &str) -> bool {
    let Ok(output) = super::git(workspace, &["ls-files", "-s", "--", path]) else {
        return false;
    };
    if !output.status.success() {
        return false;
    }
    String::from_utf8_lossy(&output.stdout)
        .lines()
        .any(|line| line.starts_with("160000 "))
}

/// 与 `git_diff` 的 head 模式一致，但复用已经取到的 status，避免每个文件都跑一遍 `git status`。
fn diff_blobs(workspace: &Workspace, file: &GitFile) -> Option<(BlobInfo, BlobInfo)> {
    let from = file.from.as_deref().unwrap_or(&file.path);
    let original = if file.untracked {
        BlobInfo::default()
    } else {
        inspect_blob(from, git_blob(workspace, &format!("HEAD:{from}")))
    };
    let modified = if file.status == "deleted" {
        BlobInfo::default()
    } else {
        inspect_working_tree(workspace, &file.path)
    };
    Some((original, modified))
}

pub(crate) fn collect_change_digest(
    workspace: &Workspace,
    options: CollectOptions,
) -> Result<ChangeDigest, FsError> {
    let status = git_status(workspace)?.ok_or(FsError::NotGitRepository)?;
    let mut stats = ChangeDigestStats {
        total: status.files.len(),
        ..ChangeDigestStats::default()
    };
    let mut candidates = Vec::new();

    for file in &status.files {
        if relative(&file.path).is_err() {
            stats.unreadable += 1;
            continue;
        }
        if is_sensitive_path(&file.path) {
            stats.sensitive += 1;
            continue;
        }
        if is_submodule(workspace, &file.path) {
            stats.submodules += 1;
            candidates.push((
                ChangeFile {
                    path: file.path.clone(),
                    status: "submodule".to_string(),
                    additions: 0,
                    deletions: 0,
                    diff: String::new(),
                },
                false,
            ));
            continue;
        }
        let Some((original, modified)) = diff_blobs(workspace, file) else {
            stats.unreadable += 1;
            continue;
        };
        if original.binary || modified.binary {
            stats.binary += 1;
            continue;
        }
        let bytes = original.size.unwrap_or(0).max(modified.size.unwrap_or(0));
        if bytes > options.max_file_bytes {
            stats.too_large += 1;
            continue;
        }
        if looks_undecodable(&original.text) || looks_undecodable(&modified.text) {
            stats.undecodable += 1;
            continue;
        }
        let built = build_file_diff(
            &file.path,
            &original.text,
            &modified.text,
            options.max_file_diff_chars,
        );
        stats.redacted += built.redacted;
        candidates.push((
            ChangeFile {
                path: file.path.clone(),
                status: file.status.clone(),
                additions: built.additions,
                deletions: built.deletions,
                diff: built.diff,
            },
            built.truncated,
        ));
    }

    candidates.sort_by(|(left, _), (right, _)| {
        let left_size = left.additions + left.deletions;
        let right_size = right.additions + right.deletions;
        right_size
            .cmp(&left_size)
            .then_with(|| left.path.cmp(&right.path))
    });
    let selected_len = candidates.len().min(options.max_files);
    stats.omitted_by_file_limit = candidates.len() - selected_len;

    let mut files = Vec::with_capacity(selected_len);
    for (file, truncated) in candidates.into_iter().take(selected_len) {
        stats.additions += file.additions;
        stats.deletions += file.deletions;
        stats.diff_chars += char_len(&file.diff);
        if !file.diff.is_empty() {
            stats.with_diff += 1;
        }
        if truncated {
            stats.truncated += 1;
            stats.partial += 1;
        }
        files.push(file);
    }
    stats.included = files.len();

    Ok(ChangeDigest {
        files,
        stats,
        signature: git_files_signature(&status.files),
        branch: status.branch,
    })
}

fn allocate_batch_budget(
    files: Vec<ChangeFile>,
    budget: usize,
    max_file_chars: usize,
    min_file_chars: usize,
) -> Vec<ChangeFile> {
    let mut allowance: HashMap<String, usize> = HashMap::new();
    let with_content = files
        .iter()
        .filter(|file| !file.diff.is_empty())
        .collect::<Vec<_>>();
    if with_content.is_empty() {
        return files;
    }

    let quota = (budget / with_content.len()).max(min_file_chars);
    let mut remaining = budget;
    for file in &with_content {
        let allowed = char_len(&file.diff).min(quota).min(max_file_chars);
        allowance.insert(file.path.clone(), allowed);
        remaining = remaining.saturating_sub(allowed);
    }
    for file in &with_content {
        if remaining == 0 {
            break;
        }
        let current = allowance.get(&file.path).copied().unwrap_or(0);
        let spare = char_len(&file.diff).saturating_sub(current);
        if spare == 0 {
            continue;
        }
        let extra = remaining
            .min(spare)
            .min(max_file_chars.saturating_sub(current));
        if extra == 0 {
            continue;
        }
        allowance.insert(file.path.clone(), current + extra);
        remaining -= extra;
    }

    files
        .into_iter()
        .map(|mut file| {
            let allowed = allowance.get(&file.path).copied().unwrap_or(0);
            if allowed == 0 {
                file.diff.clear();
                return file;
            }
            if allowed >= char_len(&file.diff) {
                return file;
            }
            let keep = allowed.saturating_sub(char_len(TRUNCATION_NOTE));
            file.diff = truncate_chars(&file.diff, keep);
            file.diff.push_str(TRUNCATION_NOTE);
            file
        })
        .collect()
}

pub(crate) fn plan_change_batches(
    input: &ChangeDigest,
    options: &ChunkOptions,
) -> Vec<ChangeDigestBatch> {
    let max_chars = options.max_chars.max(options.min_file_diff_chars);
    // 批内会做「均分 + 补差」，所以单文件原始长度不决定拆批：只要每个文件还能
    // 分到 min_file_diff_chars，整批就能压进预算。按最小可分配footprint拆批，
    // 避免 161 个文件被切成过多批次。
    let footprint = options.min_file_diff_chars.max(1);
    let limit = options.max_files.max(1).min((max_chars / footprint).max(1));
    let mut chains: Vec<Vec<ChangeFile>> = Vec::new();
    let mut current: Vec<ChangeFile> = Vec::new();

    for file in &input.files {
        if current.len() >= limit {
            chains.push(std::mem::take(&mut current));
        }
        current.push(file.clone());
    }
    if !current.is_empty() {
        chains.push(current);
    }

    chains
        .into_iter()
        .enumerate()
        .map(|(index, chain)| {
            let files = allocate_batch_budget(
                chain,
                max_chars,
                DEFAULT_MAX_FILE_DIFF_CHARS,
                options.min_file_diff_chars,
            );
            let additions = files.iter().map(|file| file.additions).sum();
            let deletions = files.iter().map(|file| file.deletions).sum();
            let diff_chars = files.iter().map(|file| char_len(&file.diff)).sum();
            let with_diff = files.iter().filter(|file| !file.diff.is_empty()).count();
            let partial = files
                .iter()
                .filter(|file| file.diff.contains("…（Diff 已截断）"))
                .count();
            let path_only = files.len() - with_diff;
            ChangeDigestBatch {
                index: index + 1,
                files,
                additions,
                deletions,
                diff_chars,
                with_diff,
                path_only,
                partial,
            }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::process::Command;

    use super::*;

    fn change_file(path: &str, size: usize) -> ChangeFile {
        ChangeFile {
            path: path.to_string(),
            status: "modified".to_string(),
            additions: 1,
            deletions: 1,
            diff: "x".repeat(size),
        }
    }

    fn digest(files: Vec<ChangeFile>) -> ChangeDigest {
        ChangeDigest {
            files,
            stats: ChangeDigestStats::default(),
            signature: "sig".to_string(),
            branch: "main".to_string(),
        }
    }

    fn init_repo(dir: &std::path::Path) {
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
        run(&["config", "user.email", "digest@example.test"]);
        run(&["config", "user.name", "Digest Test"]);
        run(&["add", "-A"]);
        run(&["commit", "-qm", "initial"]);
    }

    #[test]
    fn sensitive_paths_are_excluded() {
        for path in [
            ".env",
            ".env.production",
            "config/.env.local",
            ".ssh/id_rsa.pub",
            ".aws/credentials",
            "deploy/server.pem",
            "secrets/token.txt",
            "id_ed25519",
        ] {
            assert!(is_sensitive_path(path), "{path}");
        }
        for path in ["src/main.rs", "docs/environment.md", "package.json"] {
            assert!(!is_sensitive_path(path), "{path}");
        }
    }

    #[test]
    fn line_diff_counts_changes() {
        let rows = line_diff("a\nb\nc\n", "a\nx\nc\n");
        assert_eq!(
            rows.iter().filter(|row| row.kind == DiffKind::Add).count(),
            1
        );
        assert_eq!(
            rows.iter().filter(|row| row.kind == DiffKind::Del).count(),
            1
        );
    }

    #[test]
    fn secret_lines_are_redacted() {
        assert!(is_secret_line("api_key = \"abcdefghijklmnop\""));
        assert!(is_secret_line("-----BEGIN RSA PRIVATE KEY-----"));
        assert!(is_secret_line("token: sk-proj-abcdefghijklmnopqrst"));
        assert!(is_secret_line("AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE"));
        assert!(is_secret_line(
            "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCY"
        ));
        assert!(!is_secret_line("const name = \"abcdefghijklmnop\""));
        assert!(!is_secret_line("password = \"${DB_PASSWORD}\""));

        let built = build_file_diff(
            "src/config.rs",
            "",
            "api_key = \"abcdefghijklmnop\"\n",
            8000,
        );
        assert_eq!(built.redacted, 1);
        assert!(built.diff.contains(REDACTED));
        assert!(!built.diff.contains("abcdefghijklmnop"));
    }

    #[test]
    fn file_diff_truncates_with_note() {
        let built = build_file_diff("big.txt", "", &"line\n".repeat(100), 200);
        assert!(built.truncated);
        assert!(char_len(&built.diff) <= 200);
        assert!(built.diff.contains("…（Diff 已截断）"));
    }

    #[test]
    fn batches_respect_file_count_and_budget() {
        let input = digest(
            (0..10)
                .map(|index| change_file(&format!("src/f{index}.ts"), 9000))
                .collect(),
        );
        let options = ChunkOptions {
            max_chars: 30_000,
            max_files: 3,
            min_file_diff_chars: 600,
        };
        let batches = plan_change_batches(&input, &options);
        assert_eq!(batches.len(), 4);
        assert!(batches.iter().all(|batch| batch.files.len() <= 3));
        assert!(batches.iter().all(|batch| batch.diff_chars <= 30_000));
        assert!(batches.iter().all(|batch| batch.with_diff > 0));
    }

    #[test]
    fn batch_budget_is_shared_instead_of_first_come_first_served() {
        let input = digest(vec![
            change_file("a.ts", 900),
            change_file("b.ts", 900),
            change_file("c.ts", 900),
        ]);
        let options = ChunkOptions {
            max_chars: 2_400,
            max_files: 60,
            min_file_diff_chars: 600,
        };
        let batches = plan_change_batches(&input, &options);
        assert_eq!(batches.len(), 1);
        let batch = &batches[0];
        assert_eq!(batch.with_diff, 3);
        assert_eq!(batch.path_only, 0);
        assert!(batch.diff_chars <= 2_400);
        assert!(batch.files.iter().all(|file| char_len(&file.diff) >= 600));
    }

    #[test]
    fn signature_tracks_git_status() {
        let file = GitFile {
            path: "src/main.rs".to_string(),
            status: "modified".to_string(),
            staged: false,
            from: None,
            index: String::new(),
            worktree: "M".to_string(),
            unstaged: true,
            untracked: false,
            conflicted: false,
        };
        let mut files = vec![file.clone()];
        let first = git_files_signature(&files);
        files[0].staged = true;
        assert_ne!(first, git_files_signature(&files));
    }

    #[test]
    fn signature_avoids_nul_bytes_for_postgres() {
        let file = GitFile {
            path: "src/main.rs".to_string(),
            status: "modified".to_string(),
            staged: false,
            from: None,
            index: String::new(),
            worktree: "M".to_string(),
            unstaged: true,
            untracked: false,
            conflicted: false,
        };
        assert!(!git_files_signature(&[file]).contains('\0'));
    }

    #[test]
    fn collects_and_sanitizes_a_real_repository() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("src.txt"), "alpha\nbeta\ngamma\n").unwrap();
        fs::create_dir(dir.path().join("nested")).unwrap();
        fs::write(dir.path().join("nested/data.txt"), "one\ntwo\n").unwrap();
        init_repo(dir.path());

        fs::write(dir.path().join("src.txt"), "alpha\nBETA\ngamma\n").unwrap();
        fs::write(dir.path().join(".env"), "API_KEY=abcdefghijklmnop\n").unwrap();
        fs::write(
            dir.path().join("nested/config.txt"),
            "token: sk-proj-abcdefghijklmnopqrst\n",
        )
        .unwrap();

        let workspace = Workspace::open(dir.path()).unwrap();
        let digest = collect_change_digest(&workspace, CollectOptions::default()).unwrap();
        assert_eq!(digest.stats.sensitive, 1);
        assert_eq!(digest.stats.included, 2);
        assert_eq!(digest.branch, "main");
        assert!(digest.signature.contains("src.txt"));
        let src = digest
            .files
            .iter()
            .find(|file| file.path == "src.txt")
            .unwrap();
        assert_eq!(src.additions, 1);
        assert_eq!(src.deletions, 1);
        let secret = digest
            .files
            .iter()
            .find(|file| file.path == "nested/config.txt")
            .unwrap();
        assert!(secret.diff.contains(REDACTED));
        assert!(digest.stats.redacted >= 1);

        let batches = plan_change_batches(&digest, &ChunkOptions::default());
        assert_eq!(batches.len(), 1);
    }

    #[test]
    fn binary_oversize_and_undecodable_content_is_filtered() {
        assert!(looks_undecodable(&"\u{fffd}".repeat(100)));
        assert!(!looks_undecodable("normal source code\n"));
        assert!(!is_secret_line("const value = \"not-a-secret\";"));

        let built = build_file_diff("blob.bin", "", "line\n", 8000);
        assert!(built.diff.contains("+++ b/blob.bin"));

        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("huge.txt"), "x".repeat(2048)).unwrap();
        fs::write(dir.path().join("binary.bin"), [0u8, 1, 2, 3]).unwrap();
        init_repo(dir.path());
        fs::write(dir.path().join("huge.txt"), "y".repeat(2048)).unwrap();
        fs::write(dir.path().join("binary.bin"), [9u8, 8, 7, 0]).unwrap();

        let workspace = Workspace::open(dir.path()).unwrap();
        let options = CollectOptions {
            max_file_bytes: 1024,
            ..CollectOptions::default()
        };
        let digest = collect_change_digest(&workspace, options).unwrap();
        assert_eq!(digest.stats.too_large, 1);
        assert_eq!(digest.stats.binary, 1);
        assert!(digest.files.is_empty());
    }

    #[test]
    fn rename_delete_and_untracked_are_reported_by_status() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("old.txt"), "alpha\n").unwrap();
        fs::write(dir.path().join("gone.txt"), "beta\n").unwrap();
        init_repo(dir.path());

        let run = |args: &[&str]| {
            let output = Command::new("git")
                .arg("-C")
                .arg(dir.path())
                .args(args)
                .output()
                .unwrap();
            assert!(output.status.success(), "git {args:?} failed");
        };
        run(&["mv", "old.txt", "new.txt"]);
        run(&["rm", "gone.txt"]);
        fs::write(dir.path().join("fresh.txt"), "gamma\n").unwrap();

        let workspace = Workspace::open(dir.path()).unwrap();
        let digest = collect_change_digest(&workspace, CollectOptions::default()).unwrap();
        let status = |path: &str| {
            digest
                .files
                .iter()
                .find(|file| file.path == path)
                .map(|file| file.status.as_str())
        };
        assert_eq!(status("new.txt"), Some("renamed"));
        assert_eq!(status("gone.txt"), Some("deleted"));
        assert_eq!(status("fresh.txt"), Some("untracked"));
    }
}
