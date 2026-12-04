//! 把本地运行时安装成 macOS LaunchAgent，让设备连接脱离窗口进程。
//!
//! 桌面应用只是控制面：开启常驻后由 launchd 在登录时启动 `ipx-local-runtime`，
//! 关闭窗口、退出应用都不影响连接。令牌不写进 plist（`launchctl print` 会把
//! ProgramArguments 打出来），而是放在权限 0600 的配置文件里，plist 只引用路径。

use std::path::{Path, PathBuf};
use std::process::Command;

use serde::{Deserialize, Serialize};

use ipx_local_runtime::Workspace;

/// launchd 的 job 标签，卸载与状态查询都靠它定位。
const LABEL: &str = "ai.ipx.local-runtime";

#[derive(Debug, Deserialize)]
pub struct InstallRequest {
    pub gateway: String,
    pub tenant_id: String,
    pub device_id: String,
    pub token: String,
    pub workspace: String,
    pub capabilities: Vec<String>,
}

#[derive(Debug, Serialize)]
pub struct AgentStatus {
    /// 当前平台是否支持常驻模式。目前只有 macOS 实现了 launchd 版本。
    supported: bool,
    installed: bool,
    running: bool,
    binary: Option<String>,
    error: Option<String>,
}

impl AgentStatus {
    /// 仅非 macOS 分支使用；macOS 上由 `status()` 直接构造。
    #[cfg_attr(target_os = "macos", allow(dead_code))]
    fn unsupported(message: &str) -> Self {
        Self {
            supported: false,
            installed: false,
            running: false,
            binary: None,
            error: Some(message.to_string()),
        }
    }
}

fn home() -> Result<PathBuf, String> {
    std::env::var_os("HOME")
        .map(PathBuf::from)
        .ok_or_else(|| "HOME is not set".to_string())
}

fn plist_path() -> Result<PathBuf, String> {
    Ok(home()?
        .join("Library/LaunchAgents")
        .join(format!("{LABEL}.plist")))
}

fn config_path() -> Result<PathBuf, String> {
    Ok(home()?.join("Library/Application Support/IPX/local-runtime.json"))
}

fn log_path() -> Result<PathBuf, String> {
    Ok(home()?.join("Library/Logs/IPX/local-runtime.log"))
}

/// 找到可执行的运行时。开发模式下 cargo 产物在 `desktop/runtime/target`，
/// 打包后则期望它和桌面应用二进制放在同一目录。
fn runtime_binary() -> Result<PathBuf, String> {
    if let Some(path) = std::env::var_os("IPX_RUNTIME_BIN") {
        let path = PathBuf::from(path);
        if path.is_file() {
            return Ok(path);
        }
        return Err(format!(
            "IPX_RUNTIME_BIN does not exist: {}",
            path.display()
        ));
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let candidate = dir.join("ipx-local-runtime");
            if candidate.is_file() {
                return Ok(candidate);
            }
        }
    }
    let target = Path::new(env!("CARGO_MANIFEST_DIR")).join("../runtime/target");
    for profile in ["release", "debug"] {
        let candidate = target.join(profile).join("ipx-local-runtime");
        if candidate.is_file() {
            return Ok(candidate);
        }
    }
    Err("ipx-local-runtime not found; build desktop/runtime or set IPX_RUNTIME_BIN".to_string())
}

fn xml_escape(value: &str) -> String {
    value
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

fn render_plist(binary: &Path, config: &Path, log: &Path) -> String {
    let binary = xml_escape(&binary.to_string_lossy());
    let config = xml_escape(&config.to_string_lossy());
    let log = xml_escape(&log.to_string_lossy());
    format!(
        r#"<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{binary}</string>
    <string>--config</string>
    <string>{config}</string>
  </array>
  <key>RunAtLoad</key><true/>
  <!-- 运行时会自己重连；进程退出（崩溃或令牌被吊销）后不自动重启，避免死循环。 -->
  <key>KeepAlive</key><false/>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
"#
    )
}

#[cfg(target_os = "macos")]
fn uid() -> Result<String, String> {
    let output = Command::new("id")
        .arg("-u")
        .output()
        .map_err(|error| format!("cannot run id: {error}"))?;
    if !output.status.success() {
        return Err("cannot determine uid".to_string());
    }
    Ok(String::from_utf8_lossy(&output.stdout).trim().to_string())
}

#[cfg(target_os = "macos")]
fn launchctl(args: &[&str]) -> std::io::Result<std::process::Output> {
    Command::new("launchctl").args(args).output()
}

#[cfg(target_os = "macos")]
fn bootout() {
    let Ok(uid) = uid() else { return };
    let domain = format!("gui/{uid}");
    let _ = launchctl(&["bootout", &format!("{domain}/{LABEL}")]);
}

#[cfg(target_os = "macos")]
fn is_running() -> bool {
    let Ok(uid) = uid() else { return false };
    launchctl(&["print", &format!("gui/{uid}/{LABEL}")])
        .map(|output| output.status.success())
        .unwrap_or(false)
}

#[cfg(target_os = "macos")]
fn write_private(path: &Path, contents: &str) -> Result<(), String> {
    use std::io::Write;
    use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};

    // Create with 0600 from the first open: write-then-chmod leaves a window
    // where the device token is readable under the default umask.
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(path)
        .map_err(|error| format!("cannot write {}: {error}", path.display()))?;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600))
        .map_err(|error| format!("cannot chmod {}: {error}", path.display()))?;
    file.write_all(contents.as_bytes())
        .map_err(|error| format!("cannot write {}: {error}", path.display()))
}

#[cfg(target_os = "macos")]
pub fn status() -> AgentStatus {
    let installed = plist_path().map(|path| path.is_file()).unwrap_or(false);
    let running = installed && is_running();
    AgentStatus {
        supported: true,
        installed,
        running,
        binary: runtime_binary().ok().map(|path| path.display().to_string()),
        error: None,
    }
}

#[cfg(target_os = "macos")]
pub fn install(request: InstallRequest) -> Result<AgentStatus, String> {
    // 工作区此刻必须存在：否则 launchd 每次登录都会启动一个必然退出的进程。
    Workspace::open(&request.workspace).map_err(|error| error.to_string())?;
    let binary = runtime_binary()?;
    let config_path = config_path()?;
    let plist_path = plist_path()?;
    let log = log_path()?;
    for path in [&config_path, &plist_path, &log] {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)
                .map_err(|error| format!("cannot create {}: {error}", parent.display()))?;
        }
    }

    let config = serde_json::json!({
        "gateway": request.gateway,
        "tenant": request.tenant_id,
        "device_id": request.device_id,
        "token": request.token,
        "workspace": request.workspace,
        "capabilities": request.capabilities,
    });
    let config = serde_json::to_string_pretty(&config)
        .map_err(|error| format!("cannot encode config: {error}"))?;
    write_private(&config_path, &config)?;

    std::fs::write(&plist_path, render_plist(&binary, &config_path, &log))
        .map_err(|error| format!("cannot write {}: {error}", plist_path.display()))?;

    bootout();
    let uid = uid()?;
    let output = launchctl(&[
        "bootstrap",
        &format!("gui/{uid}"),
        &plist_path.to_string_lossy(),
    ])
    .map_err(|error| format!("cannot run launchctl: {error}"))?;
    if !output.status.success() {
        let message = String::from_utf8_lossy(&output.stderr).trim().to_string();
        return Err(if message.is_empty() {
            "launchctl bootstrap failed".to_string()
        } else {
            message
        });
    }
    Ok(status())
}

#[cfg(target_os = "macos")]
pub fn uninstall() -> Result<AgentStatus, String> {
    bootout();
    if let Ok(path) = plist_path() {
        let _ = std::fs::remove_file(path);
    }
    if let Ok(path) = config_path() {
        let _ = std::fs::remove_file(path);
    }
    Ok(status())
}

#[cfg(not(target_os = "macos"))]
pub fn status() -> AgentStatus {
    AgentStatus::unsupported("常驻模式目前只实现了 macOS（launchd）")
}

#[cfg(not(target_os = "macos"))]
pub fn install(_request: InstallRequest) -> Result<AgentStatus, String> {
    Err("常驻模式目前只实现了 macOS（launchd）".to_string())
}

#[cfg(not(target_os = "macos"))]
pub fn uninstall() -> Result<AgentStatus, String> {
    Err("常驻模式目前只实现了 macOS（launchd）".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rendered_plist_is_valid_xml() {
        let dir = tempfile::tempdir().expect("tempdir");
        let path = dir.path().join("agent.plist");
        std::fs::write(
            &path,
            render_plist(
                Path::new("/usr/local/bin/ipx-local-runtime"),
                Path::new("/Users/me/Library/Application Support/IPX/local-runtime.json"),
                Path::new("/Users/me/Library/Logs/IPX/local-runtime.log"),
            ),
        )
        .expect("write plist");
        // macOS 自带 plutil；用它确认 launchd 拿到的是合法 plist。
        let output = Command::new("plutil")
            .arg("-lint")
            .arg(&path)
            .output()
            .expect("run plutil");
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
    }

    #[test]
    fn plist_escapes_paths_and_never_contains_the_token() {
        let plist = render_plist(
            Path::new("/Applications/A & B/ipx-local-runtime"),
            Path::new("/Users/me/Library/Application Support/IPX/local-runtime.json"),
            Path::new("/Users/me/Library/Logs/IPX/local-runtime.log"),
        );
        assert!(plist.contains("A &amp; B"));
        assert!(plist.contains("<string>--config</string>"));
        assert!(plist.contains("<key>RunAtLoad</key><true/>"));
        assert!(!plist.contains("<key>KeepAlive</key><true/>"));
    }
}
