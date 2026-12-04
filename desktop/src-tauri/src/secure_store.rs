//! System credential storage for the desktop session tokens.
//!
//! The WebView's `localStorage` belongs to the page's script context: anything
//! that can run script in the window can read a token from it, and it survives
//! as plain text on disk. Session tokens are kept in the OS credential store
//! instead — Keychain on macOS, Credential Manager on Windows — so the WebView
//! only ever holds them in memory.
//!
//! Linux is intentionally not wired to a kernel keyring here: it is
//! session-scoped, so users would be silently logged out on reboot. The
//! commands report "unsupported" there and the frontend keeps its previous
//! storage; this is a known limitation, not an accident.

#[cfg(any(target_os = "macos", target_os = "windows"))]
use std::collections::HashMap;
#[cfg(any(target_os = "macos", target_os = "windows"))]
use std::sync::{Mutex, OnceLock};

/// 进程内缓存：HMR 重载页面会反复 hydrate，不能每次都去问系统凭据存储。
#[cfg(any(target_os = "macos", target_os = "windows"))]
fn cache() -> &'static Mutex<HashMap<String, Option<String>>> {
    static CACHE: OnceLock<Mutex<HashMap<String, Option<String>>>> = OnceLock::new();
    CACHE.get_or_init(|| Mutex::new(HashMap::new()))
}

/// 用户拒绝授权后本轮进程不再弹框；登录写入新令牌时解除。
#[cfg(any(target_os = "macos", target_os = "windows"))]
fn denied() -> &'static Mutex<bool> {
    static DENIED: OnceLock<Mutex<bool>> = OnceLock::new();
    DENIED.get_or_init(|| Mutex::new(false))
}

#[cfg(target_os = "macos")]
mod backend {
    use std::io::Write;
    use std::process::{Command, Output, Stdio};

    use super::{cache, denied};

    /// 通过 /usr/bin/security 访问登录钥匙串。
    ///
    /// 直接调 Security.framework 时，钥匙串条目的 ACL 会绑定到当前可执行文件的
    /// 代码签名上；而 `tauri dev` 每次重建都会生成新的签名，于是每次启动都要重新
    /// 授权，输密码也难以“始终允许”。`security` 是 Apple 签名且路径固定的系统
    /// 工具，ACL 只认它，开发期反复重建不再触发授权弹框。
    const SECURITY: &str = "/usr/bin/security";

    /// 独立 service，避免和旧条目（ACL 只信任旧二进制）冲突后再次弹框。
    const SERVICE: &str = "com.pegasus.ipx.desktop.session";

    fn error_text(output: &Output) -> String {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let text = stderr.trim();
        if text.is_empty() {
            format!(
                "钥匙串操作失败（退出码 {}）",
                output.status.code().unwrap_or(-1)
            )
        } else {
            text.to_string()
        }
    }

    /// security 找不到条目时的退出码（errSecItemNotFound）。
    fn not_found(output: &Output) -> bool {
        output.status.code() == Some(44)
            || String::from_utf8_lossy(&output.stderr).contains("could not be found")
    }

    /// Only an explicit user cancellation should suppress further prompts.
    /// Transient keychain failures must not poison the session permanently.
    fn user_denied(output: &Output) -> bool {
        let text = String::from_utf8_lossy(&output.stderr).to_ascii_lowercase();
        text.contains("user canceled") || text.contains("user cancelled")
            || text.contains("user interaction is not allowed")
    }

    fn run(args: &[&str]) -> Result<Output, String> {
        Command::new(SECURITY)
            .args(args)
            .output()
            .map_err(|error| format!("无法调用 security：{error}"))
    }

    /// 密码走 stdin，避免出现在进程命令行里。
    fn run_with_secret(args: &[&str], secret: &str) -> Result<Output, String> {
        let mut child = Command::new(SECURITY)
            .args(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|error| format!("无法调用 security：{error}"))?;
        if let Some(mut stdin) = child.stdin.take() {
            let payload = format!("{secret}\n{secret}\n");
            stdin
                .write_all(payload.as_bytes())
                .map_err(|error| format!("写入钥匙串失败：{error}"))?;
        }
        child
            .wait_with_output()
            .map_err(|error| format!("写入钥匙串失败：{error}"))
    }

    pub fn set(key: &str, value: &str) -> Result<(), String> {
        let output = run_with_secret(
            &["add-generic-password", "-U", "-s", SERVICE, "-a", key, "-w"],
            value,
        )?;
        if !output.status.success() {
            return Err(error_text(&output));
        }
        cache()
            .lock()
            .unwrap()
            .insert(key.to_string(), Some(value.to_string()));
        *denied().lock().unwrap() = false;
        Ok(())
    }

    pub fn get(key: &str) -> Result<Option<String>, String> {
        if *denied().lock().unwrap() {
            return Ok(None);
        }
        if let Some(value) = cache().lock().unwrap().get(key) {
            return Ok(value.clone());
        }
        let output = run(&["find-generic-password", "-s", SERVICE, "-a", key, "-w"])?;
        if output.status.success() {
            let value = String::from_utf8_lossy(&output.stdout)
                .trim_end_matches(['\r', '\n'])
                .to_string();
            cache()
                .lock()
                .unwrap()
                .insert(key.to_string(), Some(value.clone()));
            Ok(Some(value))
        } else if not_found(&output) {
            // 没有条目是正常的“未登录”状态，不是错误。
            cache().lock().unwrap().insert(key.to_string(), None);
            Ok(None)
        } else {
            if user_denied(&output) {
                *denied().lock().unwrap() = true;
            }
            Err(error_text(&output))
        }
    }

    pub fn delete(key: &str) -> Result<(), String> {
        let output = run(&["delete-generic-password", "-s", SERVICE, "-a", key])?;
        let outcome = if output.status.success() || not_found(&output) {
            Ok(())
        } else {
            Err(error_text(&output))
        };
        if outcome.is_ok() {
            cache().lock().unwrap().insert(key.to_string(), None);
        }
        outcome
    }
}

#[cfg(target_os = "windows")]
mod backend {
    use keyring::Entry;

    use super::{cache, denied};

    /// Keychain service name; the account name is the frontend-provided key.
    const SERVICE: &str = "com.pegasus.ipx.desktop";

    fn entry(key: &str) -> Result<Entry, String> {
        Entry::new(SERVICE, key).map_err(|error| error.to_string())
    }

    pub fn set(key: &str, value: &str) -> Result<(), String> {
        entry(key)?
            .set_password(value)
            .map_err(|error| error.to_string())?;
        cache()
            .lock()
            .unwrap()
            .insert(key.to_string(), Some(value.to_string()));
        *denied().lock().unwrap() = false;
        Ok(())
    }

    pub fn get(key: &str) -> Result<Option<String>, String> {
        if *denied().lock().unwrap() {
            return Ok(None);
        }
        if let Some(value) = cache().lock().unwrap().get(key) {
            return Ok(value.clone());
        }
        match entry(key)?.get_password() {
            Ok(value) => {
                cache()
                    .lock()
                    .unwrap()
                    .insert(key.to_string(), Some(value.clone()));
                Ok(Some(value))
            }
            // No entry is the normal "not logged in" state, not an error.
            Err(keyring::Error::NoEntry) => {
                cache().lock().unwrap().insert(key.to_string(), None);
                Ok(None)
            }
            Err(error) => {
                let text = error.to_string().to_ascii_lowercase();
                // Only an explicit cancellation suppresses further prompts;
                // transient errors are retried on the next load.
                if text.contains("cancel") || text.contains("denied") {
                    *denied().lock().unwrap() = true;
                }
                Err(error.to_string())
            }
        }
    }

    pub fn delete(key: &str) -> Result<(), String> {
        let outcome = match entry(key)?.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(error) => Err(error.to_string()),
        };
        if outcome.is_ok() {
            cache().lock().unwrap().insert(key.to_string(), None);
        }
        outcome
    }
}

#[cfg(not(any(target_os = "macos", target_os = "windows")))]
mod backend {
    const UNSUPPORTED: &str = "当前平台未接入系统凭据存储";

    pub fn set(_key: &str, _value: &str) -> Result<(), String> {
        Err(UNSUPPORTED.to_string())
    }

    pub fn get(_key: &str) -> Result<Option<String>, String> {
        Err(UNSUPPORTED.to_string())
    }

    pub fn delete(_key: &str) -> Result<(), String> {
        Err(UNSUPPORTED.to_string())
    }
}

#[tauri::command]
pub fn secure_store_set(key: String, value: String) -> Result<(), String> {
    backend::set(&key, &value)
}

#[tauri::command]
pub fn secure_store_get(key: String) -> Result<Option<String>, String> {
    backend::get(&key)
}

#[tauri::command]
pub fn secure_store_delete(key: String) -> Result<(), String> {
    backend::delete(&key)
}

#[cfg(all(test, any(target_os = "macos", target_os = "windows")))]
mod tests {
    use super::backend;

    /// 真实凭据存储往返：写入、轮换、删除，以及"没有条目"要当成 None 而不是错误。
    #[test]
    fn round_trips_and_deletes_a_secret() {
        let key = "ipx-test-session-access";
        backend::delete(key).expect("cleanup");
        backend::set(key, "token-value").expect("write");
        assert_eq!(
            backend::get(key).expect("read").as_deref(),
            Some("token-value")
        );

        backend::set(key, "rotated-value").expect("rotate");
        assert_eq!(
            backend::get(key).expect("read rotated").as_deref(),
            Some("rotated-value")
        );

        backend::delete(key).expect("delete");
        assert_eq!(backend::get(key).expect("read after delete"), None);
    }
}
