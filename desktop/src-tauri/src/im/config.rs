//! IM adapter 的本机配置。
//!
//! 平台凭据、配对状态和聊天窗口到会话的映射都落在这一个文件里（权限 0600）。
//! 设置页读回配置时敏感字段一律打码，明文只在进程内使用。

use std::collections::BTreeMap;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};
use tokio::sync::Mutex;

pub const PLATFORM_IDS: [&str; 8] = [
    "feishu", "telegram", "wechat", "dingtalk", "whatsapp", "wecom", "qq", "slack",
];

pub fn now_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs())
        .unwrap_or(0)
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct DefaultTarget {
    #[serde(default)]
    pub knowledge_base_id: String,
    #[serde(default)]
    pub agent_id: Option<String>,
    #[serde(default = "default_permission_mode")]
    pub permission_mode: String,
}

fn default_permission_mode() -> String {
    "default".to_string()
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct PlatformConfig {
    #[serde(default)]
    pub enabled: bool,
    #[serde(default)]
    pub fields: BTreeMap<String, String>,
    #[serde(default)]
    pub allowed_users: Vec<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PairedUser {
    pub platform: String,
    pub user_id: String,
    #[serde(default)]
    pub display_name: String,
    pub paired_at: u64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ChatSession {
    pub platform: String,
    pub chat_id: String,
    #[serde(default)]
    pub conversation_id: Option<String>,
    #[serde(default)]
    pub knowledge_base_id: String,
    #[serde(default)]
    pub agent_id: Option<String>,
    #[serde(default)]
    pub last_run_id: Option<String>,
    pub updated_at: u64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PairingGrant {
    pub code: String,
    pub created_at: u64,
    pub expires_at: u64,
    #[serde(default)]
    pub used_by: Option<String>,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct AdaptersConfig {
    #[serde(default = "one")]
    pub version: u32,
    #[serde(default = "default_api_origin")]
    pub api_origin: String,
    #[serde(default)]
    pub access_token: String,
    #[serde(default)]
    pub refresh_token: String,
    #[serde(default)]
    pub tenant_slug: String,
    #[serde(default)]
    pub user_id: String,
    #[serde(default)]
    pub default_target: DefaultTarget,
    #[serde(default)]
    pub platforms: BTreeMap<String, PlatformConfig>,
    #[serde(default)]
    pub paired_users: Vec<PairedUser>,
    #[serde(default)]
    pub sessions: BTreeMap<String, ChatSession>,
    #[serde(default)]
    pub pairings: Vec<PairingGrant>,
    #[serde(default)]
    pub pairing_failures: BTreeMap<String, Vec<u64>>,
    #[serde(default)]
    pub notified_approvals: Vec<String>,
}

fn one() -> u32 {
    1
}

pub fn default_api_origin() -> String {
    "http://127.0.0.1:18080".to_string()
}

impl AdaptersConfig {
    pub fn platform(&self, platform: &str) -> PlatformConfig {
        self.platforms.get(platform).cloned().unwrap_or_default()
    }

    pub fn session(&self, platform: &str, chat_id: &str) -> Option<ChatSession> {
        self.sessions.get(&session_key(platform, chat_id)).cloned()
    }

    pub fn is_paired(&self, platform: &str, user_id: &str) -> bool {
        self.paired_users
            .iter()
            .any(|user| user.platform == platform && user.user_id == user_id)
    }

    /// 「允许的用户」与已配对用户取并集；两者都为空时拒绝。
    pub fn is_authorized(&self, platform: &str, user_id: &str) -> bool {
        self.is_paired(platform, user_id)
            || self
                .platform(platform)
                .allowed_users
                .iter()
                .any(|allowed| allowed.trim() == user_id)
    }
}

pub fn session_key(platform: &str, chat_id: &str) -> String {
    format!("{platform}:{chat_id}")
}

pub struct ConfigStore {
    path: PathBuf,
    inner: Mutex<AdaptersConfig>,
}

impl ConfigStore {
    pub fn load(path: PathBuf) -> Arc<Self> {
        let config = match fs::read_to_string(&path) {
            Ok(raw) => serde_json::from_str::<AdaptersConfig>(&raw).unwrap_or_else(|error| {
                eprintln!(
                    "[im] cannot parse {}: {error}; starting with defaults",
                    path.display()
                );
                AdaptersConfig::default()
            }),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => AdaptersConfig::default(),
            Err(error) => {
                eprintln!(
                    "[im] cannot read {}: {error}; starting with defaults",
                    path.display()
                );
                AdaptersConfig::default()
            }
        };
        Arc::new(Self {
            path,
            inner: Mutex::new(config),
        })
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    pub async fn snapshot(&self) -> AdaptersConfig {
        self.inner.lock().await.clone()
    }

    pub async fn update<R>(&self, change: impl FnOnce(&mut AdaptersConfig) -> R) -> R {
        let mut guard = self.inner.lock().await;
        let result = change(&mut guard);
        if let Err(error) = save(&self.path, &guard) {
            eprintln!("[im] cannot save {}: {error}", self.path.display());
        }
        result
    }
}

fn save(path: &Path, config: &AdaptersConfig) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let raw = serde_json::to_string_pretty(config)
        .map_err(|error| std::io::Error::new(std::io::ErrorKind::InvalidData, error))?;
    let temp = path.with_extension("json.tmp");
    {
        let mut options = fs::OpenOptions::new();
        options.create(true).truncate(true).write(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600);
        }
        let mut file = options.open(&temp)?;
        file.write_all(raw.as_bytes())?;
        file.flush()?;
    }
    fs::rename(&temp, path)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(path, fs::Permissions::from_mode(0o600));
    }
    Ok(())
}

/// 设置页需要的配置视图。密钥只返回打码后的形式。
#[derive(Clone, Debug, Serialize)]
pub struct RedactedConfig {
    pub api_origin: String,
    pub tenant_slug: String,
    pub user_id: String,
    pub authenticated: bool,
    pub default_target: DefaultTarget,
    pub platforms: BTreeMap<String, RedactedPlatform>,
    pub paired_users: Vec<PairedUser>,
    pub pairing: Option<PairingGrant>,
    pub session_count: usize,
}

#[derive(Clone, Debug, Serialize)]
pub struct RedactedPlatform {
    pub enabled: bool,
    pub fields: BTreeMap<String, String>,
    pub allowed_users: Vec<String>,
    pub configured: bool,
}

pub fn redact(config: &AdaptersConfig) -> RedactedConfig {
    let now = now_secs();
    let platforms = PLATFORM_IDS
        .iter()
        .map(|id| {
            let platform = config.platform(id);
            let fields = platform
                .fields
                .iter()
                .map(|(key, value)| (key.clone(), mask_if_secret(key, value)))
                .collect::<BTreeMap<_, _>>();
            let configured = platform
                .fields
                .iter()
                .any(|(_, value)| !value.trim().is_empty());
            (
                (*id).to_string(),
                RedactedPlatform {
                    enabled: platform.enabled,
                    fields,
                    allowed_users: platform.allowed_users,
                    configured,
                },
            )
        })
        .collect();
    RedactedConfig {
        api_origin: config.api_origin.clone(),
        tenant_slug: config.tenant_slug.clone(),
        user_id: config.user_id.clone(),
        authenticated: !config.access_token.is_empty() || !config.refresh_token.is_empty(),
        default_target: config.default_target.clone(),
        platforms,
        paired_users: config.paired_users.clone(),
        pairing: config
            .pairings
            .iter()
            .filter(|grant| grant.used_by.is_none() && grant.expires_at > now)
            .max_by_key(|grant| grant.created_at)
            .cloned(),
        session_count: config.sessions.len(),
    }
}

fn mask_if_secret(key: &str, value: &str) -> String {
    if value.is_empty() {
        return String::new();
    }
    let lower = key.to_ascii_lowercase();
    let secret = lower.contains("token")
        || lower.contains("secret")
        || lower.contains("password")
        || lower.ends_with("_key");
    if !secret {
        return value.to_string();
    }
    let chars: Vec<char> = value.chars().collect();
    if chars.len() <= 8 {
        return "••••".to_string();
    }
    let head: String = chars.iter().take(4).collect();
    let tail: String = chars.iter().skip(chars.len() - 4).collect();
    format!("{head}…{tail}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn secrets_are_masked_but_public_fields_survive() {
        assert_eq!(mask_if_secret("bot_token", "1234567890abcdef"), "1234…cdef");
        assert_eq!(mask_if_secret("app_secret", "short"), "••••");
        assert_eq!(mask_if_secret("app_id", "cli_abc123"), "cli_abc123");
        assert_eq!(mask_if_secret("bot_token", ""), "");
    }

    #[test]
    fn authorization_is_the_union_of_pairing_and_allow_list() {
        let mut config = AdaptersConfig::default();
        config.platforms.insert(
            "telegram".into(),
            PlatformConfig {
                enabled: true,
                fields: BTreeMap::new(),
                allowed_users: vec!["42".into()],
            },
        );
        config.paired_users.push(PairedUser {
            platform: "telegram".into(),
            user_id: "7".into(),
            display_name: "Seven".into(),
            paired_at: now_secs(),
        });
        assert!(config.is_authorized("telegram", "42"));
        assert!(config.is_authorized("telegram", "7"));
        assert!(!config.is_authorized("telegram", "9"));
    }
}
