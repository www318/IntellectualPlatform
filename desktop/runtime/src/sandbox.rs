//! 命令执行的操作系统沙箱。
//!
//! 审批解决的是"人同意执行"，沙箱解决的是"同意了也越不出去"：`local_run_command`
//! 批准之后，命令仍可能 `rm -rf ~`。所以在 macOS 上把命令包进 Seatbelt
//! （`sandbox-exec`），只允许写工作区和临时目录，其余写操作由内核直接拒绝。
//!
//! 读与执行保持原样（`allow default`）：这两个能力本来就是 Agent 完成任务的
//! 前提，而审批卡片表达的是"允许在这台机器上做这件事"。真正的边界是写。
//!
//! 其它平台暂时原样执行；[`kind`] 会把这一点如实带回给调用方。

use std::path::{Path, PathBuf};

use tokio::process::Command;

/// 本次执行使用的沙箱种类，用于在工具结果里如实标注。
pub fn kind() -> &'static str {
    if cfg!(target_os = "macos") {
        "seatbelt"
    } else {
        "none"
    }
}

/// 构造一条受沙箱约束的命令。`workspace` 是唯一允许写入的持久目录。
pub fn wrap(program: &str, args: &[&str], workspace: &Path) -> Command {
    #[cfg(target_os = "macos")]
    {
        let roots = writable_roots(workspace);
        return sandboxed(program, args, &roots);
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = workspace;
        let mut command = Command::new(program);
        command.args(args);
        command
    }
}

/// 允许写入的目录：工作区 + 临时目录 + `/private/tmp`。
///
/// 临时目录必须放开：`git`、编辑器、编译器都会在 `TMPDIR` 里落中间文件，
/// 否则大量正常命令会以 "Operation not permitted" 失败。它仍然是受限目录，
/// 不是逃逸口。
#[cfg(target_os = "macos")]
fn writable_roots(workspace: &Path) -> Vec<PathBuf> {
    let mut roots = vec![resolve(workspace)];
    for candidate in [std::env::temp_dir(), PathBuf::from("/private/tmp")] {
        let candidate = resolve(&candidate);
        if !roots.contains(&candidate) {
            roots.push(candidate);
        }
    }
    roots
}

/// 路径会以字面量出现在策略里：先解析符号链接，才能让 Seatbelt 的 subpath 匹配生效。
#[cfg(target_os = "macos")]
fn resolve(path: &Path) -> PathBuf {
    std::fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf())
}

#[cfg(target_os = "macos")]
fn sandboxed(program: &str, args: &[&str], roots: &[PathBuf]) -> Command {
    // 策略里的路径必须先解析符号链接：/var 实际指向 /private/var，
    // 用未解析的路径写 subpath，Seatbelt 匹配不到。
    let resolved: Vec<PathBuf> = roots.iter().map(|root| resolve(root)).collect();
    let mut command = Command::new("/usr/bin/sandbox-exec");
    command.arg("-p").arg(profile(&resolved)).arg(program);
    command.args(args);
    command
}

/// SBPL：先全放开，再收回所有写操作，最后只对授权目录放行。
///
/// Seatbelt 的规则后匹配优先，所以这个顺序等价于"允许一切，但写入只能落在
/// 这些目录里"。
#[cfg(target_os = "macos")]
fn profile(roots: &[PathBuf]) -> String {
    let mut text = String::from("(version 1)\n(allow default)\n(deny file-write*)\n");
    for root in roots {
        text.push_str(&format!(
            "(allow file-write* (subpath \"{}\"))\n",
            escape(&root.to_string_lossy())
        ));
    }
    // 设备文件不是普通写：命令往 /dev/null 重定向、写 stderr 都很常见。
    text.push_str(
        "(allow file-write-data (literal \"/dev/null\") (literal \"/dev/stdout\") \
         (literal \"/dev/stderr\") (literal \"/dev/tty\") (literal \"/dev/dtracehelper\"))\n",
    );
    text
}

#[cfg(target_os = "macos")]
fn escape(value: &str) -> String {
    let mut escaped = String::with_capacity(value.len());
    for character in value.chars() {
        match character {
            '"' | '\\' => {
                escaped.push('\\');
                escaped.push(character);
            }
            '\n' | '\r' => escaped.push(' '),
            _ => escaped.push(character),
        }
    }
    escaped
}

#[cfg(all(test, target_os = "macos"))]
mod tests {
    use super::*;

    #[test]
    fn profile_denies_writes_and_allows_the_given_roots() {
        let text = profile(&[PathBuf::from("/Users/me/project")]);
        assert!(text.contains("(deny file-write*)"));
        assert!(text.contains("(allow file-write* (subpath \"/Users/me/project\"))"));
    }

    #[test]
    fn profile_escapes_quotes_in_paths() {
        let text = profile(&[PathBuf::from("/Users/me/we\"ird")]);
        assert!(text.contains(r#"/Users/me/we\"ird"#));
    }

    #[tokio::test]
    async fn seatbelt_refuses_writes_outside_the_allowed_roots() {
        let allowed = tempfile::tempdir().expect("allowed dir");
        let denied = tempfile::tempdir().expect("denied dir");
        let inside = allowed.path().join("inside.txt");
        let outside = denied.path().join("outside.txt");
        let script = format!(
            "printf ok > '{}'; printf no > '{}' || exit 9",
            inside.display(),
            outside.display()
        );

        let status = sandboxed("sh", &["-c", &script], &[allowed.path().to_path_buf()])
            .current_dir(allowed.path())
            .status()
            .await
            .expect("run sandboxed");

        assert!(inside.exists(), "工作区内的写入应该成功");
        assert!(!outside.exists(), "工作区外的写入应该被内核拒绝");
        assert_eq!(status.code(), Some(9));
    }
}
