//! 工作区边界。
//!
//! 用户授权的是"某个目录"，所以这里的每一条判断都要回答同一个问题：**这个路径
//! 真的是那个目录里面的东西吗**。三道检查缺一不可：
//!
//! 1. 拒绝绝对路径（否则 `path` 参数可以直接指向 `/etc/passwd`）
//! 2. 拒绝 `..`（否则 `a/../../x` 会跳出工作区）
//! 3. 解析符号链接后再比对前缀（否则工作区里一个指向外部的 `link` 就绕过了前两条）
//!
//! 第 3 条只能靠 `canonicalize` 完成，而 `canonicalize` 要求路径存在——所以"越界"
//! 和"不存在"必须是两个不同的错误，不能合并成一句"打不开"。

use std::path::{Component, Path, PathBuf};

use thiserror::Error;

#[derive(Debug, Clone)]
pub struct Workspace {
    root: PathBuf,
}

#[derive(Debug, Error)]
pub enum WorkspaceError {
    #[error("workspace root {0} is not an existing directory")]
    RootInvalid(String),
    #[error("'{0}' must be a relative path inside the workspace")]
    NotRelative(String),
    #[error("'{0}' resolves outside the authorised workspace")]
    Outside(String),
    #[error("'{0}' does not exist")]
    NotFound(String),
    #[error("could not access '{path}': {source}")]
    Io {
        path: String,
        #[source]
        source: std::io::Error,
    },
}

impl Workspace {
    /// 打开用户授权的目录；根目录本身也做一次 `canonicalize`，否则在 macOS 上
    /// `/var` 与 `/private/var` 会被判成两个不同的前缀。
    pub fn open(root: impl AsRef<Path>) -> Result<Self, WorkspaceError> {
        let root = root.as_ref();
        let display = root.display().to_string();
        let canonical = root.canonicalize().map_err(|error| match error.kind() {
            std::io::ErrorKind::NotFound => WorkspaceError::RootInvalid(display.clone()),
            _ => WorkspaceError::Io {
                path: display.clone(),
                source: error,
            },
        })?;
        if !canonical.is_dir() {
            return Err(WorkspaceError::RootInvalid(display));
        }
        Ok(Self { root: canonical })
    }

    pub fn root(&self) -> &Path {
        &self.root
    }

    /// 把设备收到的相对路径解析成工作区里的真实路径。
    pub fn resolve(&self, requested: &str) -> Result<PathBuf, WorkspaceError> {
        let requested = requested.trim();
        let relative = if requested.is_empty() {
            Path::new(".")
        } else {
            Path::new(requested)
        };
        if relative.is_absolute() {
            return Err(WorkspaceError::NotRelative(requested.to_string()));
        }
        for component in relative.components() {
            match component {
                Component::Normal(_) | Component::CurDir => {}
                Component::ParentDir | Component::RootDir | Component::Prefix(_) => {
                    return Err(WorkspaceError::NotRelative(requested.to_string()));
                }
            }
        }

        let candidate = self.root.join(relative);
        let display = candidate.display().to_string();
        let real = candidate
            .canonicalize()
            .map_err(|error| match error.kind() {
                std::io::ErrorKind::NotFound => WorkspaceError::NotFound(requested.to_string()),
                _ => WorkspaceError::Io {
                    path: display,
                    source: error,
                },
            })?;
        if !real.starts_with(&self.root) {
            return Err(WorkspaceError::Outside(requested.to_string()));
        }
        Ok(real)
    }

    /// 输出里只给相对路径：设备不需要、也不应该把本机绝对路径交给服务端。
    pub fn display_path(&self, path: &Path) -> String {
        path.strip_prefix(&self.root)
            .unwrap_or(path)
            .components()
            .map(|component| component.as_os_str().to_string_lossy().to_string())
            .collect::<Vec<_>>()
            .join("/")
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn sample() -> (tempfile::TempDir, Workspace) {
        let dir = tempfile::tempdir().unwrap();
        fs::create_dir(dir.path().join("sub")).unwrap();
        fs::write(dir.path().join("note.md"), "hello").unwrap();
        fs::write(dir.path().join("sub/inner.txt"), "inner").unwrap();
        let workspace = Workspace::open(dir.path()).unwrap();
        (dir, workspace)
    }

    #[test]
    fn resolves_a_nested_file() {
        let (_dir, workspace) = sample();
        let resolved = workspace.resolve("sub/inner.txt").unwrap();
        assert!(resolved.ends_with("sub/inner.txt"));
        assert_eq!(workspace.display_path(&resolved), "sub/inner.txt");
    }

    #[test]
    fn an_empty_path_means_the_root_itself() {
        let (_dir, workspace) = sample();
        assert_eq!(workspace.resolve("  ").unwrap(), workspace.root());
        assert_eq!(workspace.display_path(workspace.root()), "");
    }

    #[test]
    fn rejects_absolute_paths() {
        let (_dir, workspace) = sample();
        for requested in ["/etc/passwd", "//etc/passwd"] {
            assert!(
                matches!(
                    workspace.resolve(requested),
                    Err(WorkspaceError::NotRelative(_))
                ),
                "{requested} was not rejected"
            );
        }
    }

    #[test]
    fn rejects_parent_traversal() {
        let (_dir, workspace) = sample();
        for requested in ["../secret", "sub/../../secret", "./../x"] {
            assert!(
                matches!(
                    workspace.resolve(requested),
                    Err(WorkspaceError::NotRelative(_))
                ),
                "{requested} was not rejected"
            );
        }
    }

    #[cfg(unix)]
    #[test]
    fn rejects_a_symlink_that_escapes_the_workspace() {
        let (dir, workspace) = sample();
        let outside = tempfile::tempdir().unwrap();
        fs::write(outside.path().join("secret.txt"), "top secret").unwrap();
        std::os::unix::fs::symlink(outside.path(), dir.path().join("escape")).unwrap();

        // 前两道检查都放行（相对路径、没有 ..），只有解析真实路径才能挡住它。
        assert!(matches!(
            workspace.resolve("escape/secret.txt"),
            Err(WorkspaceError::Outside(_))
        ));
    }

    #[test]
    fn reports_a_missing_file_as_not_found() {
        let (_dir, workspace) = sample();
        assert!(matches!(
            workspace.resolve("nope.txt"),
            Err(WorkspaceError::NotFound(_))
        ));
    }

    #[test]
    fn refuses_a_root_that_is_not_a_directory() {
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("file.txt");
        fs::write(&file, "x").unwrap();
        assert!(matches!(
            Workspace::open(&file),
            Err(WorkspaceError::RootInvalid(_))
        ));
        assert!(matches!(
            Workspace::open(dir.path().join("missing")),
            Err(WorkspaceError::RootInvalid(_))
        ));
    }
}
