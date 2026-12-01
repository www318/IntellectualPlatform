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
mod backend {
    use keyring::Entry;

    /// Keychain service name; the account name is the frontend-provided key.
    const SERVICE: &str = "com.pegasus.ipx.desktop";

    fn entry(key: &str) -> Result<Entry, String> {
        Entry::new(SERVICE, key).map_err(|error| error.to_string())
    }

    pub fn set(key: &str, value: &str) -> Result<(), String> {
        entry(key)?
            .set_password(value)
            .map_err(|error| error.to_string())
    }

    pub fn get(key: &str) -> Result<Option<String>, String> {
        match entry(key)?.get_password() {
            Ok(value) => Ok(Some(value)),
            // No entry is the normal "not logged in" state, not an error.
            Err(keyring::Error::NoEntry) => Ok(None),
            Err(error) => Err(error.to_string()),
        }
    }

    pub fn delete(key: &str) -> Result<(), String> {
        match entry(key)?.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(error) => Err(error.to_string()),
        }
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
        assert_eq!(backend::get(key).expect("read").as_deref(), Some("token-value"));

        backend::set(key, "rotated-value").expect("rotate");
        assert_eq!(backend::get(key).expect("read rotated").as_deref(), Some("rotated-value"));

        backend::delete(key).expect("delete");
        assert_eq!(backend::get(key).expect("read after delete"), None);
    }
}
