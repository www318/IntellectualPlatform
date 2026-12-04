//! 浏览器本地持久化。
//!
//! 桌面端的浏览历史、书签、下载记录与会话标签只属于当前用户本机，不进入租户
//! 数据库。这里用单个 JSON 文件保存，写入采用「临时文件 + 原子 rename」，
//! 避免进程退出时留下半截文件。数据结构与方案中的 SQLite 表一一对应，
//! 后续若需要迁移到 SQLite，只需替换本模块的读写实现。

use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};

use super::task::BrowserTask;

/// 当前存储格式版本。读取到更高版本时拒绝加载，避免旧程序覆盖新数据。
pub const SCHEMA_VERSION: u32 = 1;

const HISTORY_LIMIT: usize = 2_000;
const AUDIT_LIMIT: usize = 500;
const DOWNLOAD_LIMIT: usize = 200;

static ID_SEQ: AtomicU64 = AtomicU64::new(0);

pub fn now_ms() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|value| value.as_millis() as i64)
        .unwrap_or(0)
}

pub fn new_id(prefix: &str) -> String {
    let seq = ID_SEQ.fetch_add(1, Ordering::Relaxed);
    format!("{prefix}_{}_{}", now_ms(), seq)
}

/// FNV-1a 64 位校验和：只用于检测本地文件损坏，不承担密码学用途。
pub fn checksum_of(text: &str) -> String {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in text.bytes() {
        hash ^= u64::from(byte);
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    format!("{hash:016x}")
}

/// 下载处于「进行中」状态（包括刚创建、启动中、传输中）。
pub fn is_active_download(status: &str) -> bool {
    matches!(status, "created" | "starting" | "downloading")
}

fn default_download_mode() -> String {
    "native".to_string()
}

fn default_actor() -> String {
    "user".to_string()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct BrowserSettings {
    pub homepage: String,
    pub search_engine: String,
    pub download_dir: String,
    pub restore_session: bool,
    pub agent_enabled: bool,
    /// 额外拦截的域名；URL 策略始终只放行 http/https。
    pub blocked_hosts: Vec<String>,
    /// BW-08：出口代理是否允许本地/私有网段（开发场景显式开启，默认关闭）。
    /// 云元数据、链路本地等最危险网段不受该开关影响。
    pub allow_local_egress: bool,
}

impl Default for BrowserSettings {
    fn default() -> Self {
        Self {
            homepage: String::new(),
            search_engine: "https://www.google.com/search?q={query}".to_string(),
            download_dir: String::new(),
            restore_session: true,
            agent_enabled: true,
            blocked_hosts: Vec::new(),
            allow_local_egress: false,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct HistoryEntry {
    pub id: String,
    pub tab_id: String,
    pub url: String,
    pub title: String,
    pub visited_at: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Bookmark {
    pub id: String,
    pub url: String,
    pub title: String,
    pub favicon: String,
    pub created_at: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DownloadRecord {
    pub id: String,
    pub url: String,
    pub file_name: String,
    pub file_path: String,
    pub total_bytes: Option<u64>,
    pub received_bytes: u64,
    pub status: String,
    /// 下载执行模式：native（WebView 原生）或 managed（受控 HTTP）。
    #[serde(default = "default_download_mode")]
    pub mode: String,
    pub created_at: i64,
    pub updated_at: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AuditEntry {
    pub id: String,
    pub tab_id: String,
    pub action: String,
    pub target: String,
    pub snapshot_id: String,
    pub action_hash: String,
    #[serde(default)]
    pub approval_id: String,
    /// 操作发起者：user / agent。
    #[serde(default = "default_actor")]
    pub actor: String,
    pub result: String,
    pub created_at: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct StoredTab {
    pub id: String,
    pub url: String,
    pub title: String,
    pub pinned: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase", default)]
pub struct BrowserStore {
    pub tabs: Vec<StoredTab>,
    #[serde(default)]
    pub active_tab_id: String,
    pub history: Vec<HistoryEntry>,
    pub bookmarks: Vec<Bookmark>,
    pub downloads: Vec<DownloadRecord>,
    pub settings: BrowserSettings,
    pub audit: Vec<AuditEntry>,
    /// BW-06：浏览器任务（Task Runtime）。旧数据缺少该字段时按空列表迁移。
    #[serde(default)]
    pub tasks: Vec<BrowserTask>,
    /// 内存中的版本号，不写入 data（写入信封的 revision）。
    #[serde(skip)]
    pub revision: u64,
}

/// 持久化信封：带版本、修订号与校验和，便于检测损坏并从备份恢复。
#[derive(Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct StoreEnvelope {
    schema_version: u32,
    revision: u64,
    updated_at: i64,
    checksum: String,
    data: serde_json::Value,
}

/// 只探测是否为信封格式；旧版扁平结构没有 `data` 字段。
#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct EnvelopeProbe {
    data: Option<serde_json::Value>,
}

fn backup_path(path: &Path) -> PathBuf {
    let stem = path
        .file_stem()
        .map(|value| value.to_string_lossy().to_string())
        .unwrap_or_else(|| "browser-store".to_string());
    path.with_file_name(format!("{stem}.previous.json"))
}

impl BrowserStore {
    pub fn load(path: &Path) -> Self {
        match Self::load_file(path) {
            Ok(store) => store,
            Err(error) => {
                let backup = backup_path(path);
                eprintln!(
                    "读取浏览器数据失败（{}）：{error}，尝试备份 {}",
                    path.display(),
                    backup.display()
                );
                match Self::load_file(&backup) {
                    Ok(store) => {
                        eprintln!("已从浏览器数据备份恢复");
                        store
                    }
                    Err(backup_error) => {
                        eprintln!("浏览器数据备份也不可用：{backup_error}");
                        Self::default()
                    }
                }
            }
        }
    }

    fn load_file(path: &Path) -> Result<Self, String> {
        let text =
            std::fs::read_to_string(path).map_err(|error| format!("无法读取文件：{error}"))?;
        let probe: EnvelopeProbe =
            serde_json::from_str(&text).map_err(|error| format!("JSON 解析失败：{error}"))?;
        let Some(data) = probe.data else {
            // 旧版扁平结构：整份文件就是 BrowserStore，下次保存自动升级为信封。
            let mut store: BrowserStore =
                serde_json::from_str(&text).map_err(|error| format!("旧格式解析失败：{error}"))?;
            store.migrate();
            return Ok(store);
        };
        let envelope: StoreEnvelope =
            serde_json::from_str(&text).map_err(|error| format!("信封解析失败：{error}"))?;
        if envelope.schema_version > SCHEMA_VERSION {
            return Err(format!(
                "数据版本 {} 高于当前支持的 {}",
                envelope.schema_version, SCHEMA_VERSION
            ));
        }
        let data_text =
            serde_json::to_string(&data).map_err(|error| format!("无法校验数据：{error}"))?;
        if checksum_of(&data_text) != envelope.checksum {
            return Err("校验和不匹配，文件可能已损坏".to_string());
        }
        let mut store: BrowserStore =
            serde_json::from_value(data).map_err(|error| format!("数据结构不匹配：{error}"))?;
        store.revision = envelope.revision;
        store.migrate();
        Ok(store)
    }

    /// 旧版本状态迁移；必须幂等。
    fn migrate(&mut self) {
        for record in &mut self.downloads {
            if record.status == "inProgress" {
                record.status = "downloading".to_string();
            }
        }
    }

    pub fn save(&mut self, path: &Path) -> Result<(), String> {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)
                .map_err(|error| format!("无法创建浏览器数据目录: {error}"))?;
        }
        let data = serde_json::to_value(&*self)
            .map_err(|error| format!("无法序列化浏览器数据: {error}"))?;
        let data_text =
            serde_json::to_string(&data).map_err(|error| format!("无法校验浏览器数据: {error}"))?;
        let envelope = StoreEnvelope {
            schema_version: SCHEMA_VERSION,
            revision: self.revision + 1,
            updated_at: now_ms(),
            checksum: checksum_of(&data_text),
            data,
        };
        let text = serde_json::to_string_pretty(&envelope)
            .map_err(|error| format!("无法序列化浏览器数据: {error}"))?;
        // 保留上一份可用文件；即使新写入损坏，也能从备份恢复。
        if path.exists() {
            let backup = backup_path(path);
            std::fs::copy(path, &backup).map_err(|error| format!("无法备份浏览器数据: {error}"))?;
        }
        let temp = path.with_extension("json.tmp");
        {
            let mut file = std::fs::File::create(&temp)
                .map_err(|error| format!("无法写入浏览器数据: {error}"))?;
            file.write_all(text.as_bytes())
                .map_err(|error| format!("无法写入浏览器数据: {error}"))?;
            file.sync_all()
                .map_err(|error| format!("无法同步浏览器数据: {error}"))?;
        }
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(&temp, std::fs::Permissions::from_mode(0o600));
        }
        std::fs::rename(&temp, path).map_err(|error| format!("无法更新浏览器数据: {error}"))?;
        self.revision += 1;
        Ok(())
    }

    pub fn record_visit(&mut self, tab_id: &str, url: &str, title: &str) {
        if url.is_empty() {
            return;
        }
        // 同一标签连续访问同一地址时只刷新标题与时间，避免产生重复记录。
        if let Some(last) = self
            .history
            .iter_mut()
            .find(|entry| entry.tab_id == tab_id && entry.url == url)
        {
            last.title = title.to_string();
            last.visited_at = now_ms();
        } else {
            self.history.push(HistoryEntry {
                id: new_id("h"),
                tab_id: tab_id.to_string(),
                url: url.to_string(),
                title: title.to_string(),
                visited_at: now_ms(),
            });
        }
        if self.history.len() > HISTORY_LIMIT {
            let overflow = self.history.len() - HISTORY_LIMIT;
            self.history.drain(0..overflow);
        }
    }

    pub fn add_bookmark(&mut self, url: &str, title: &str) -> Bookmark {
        let bookmark = Bookmark {
            id: new_id("b"),
            url: url.to_string(),
            title: title.to_string(),
            favicon: String::new(),
            created_at: now_ms(),
        };
        self.bookmarks.push(bookmark.clone());
        bookmark
    }

    pub fn remove_bookmark(&mut self, id: &str) {
        self.bookmarks.retain(|item| item.id != id);
    }

    pub fn upsert_download(&mut self, record: DownloadRecord) {
        if let Some(existing) = self.downloads.iter_mut().find(|item| item.id == record.id) {
            *existing = record;
        } else {
            self.downloads.push(record);
        }
        if self.downloads.len() > DOWNLOAD_LIMIT {
            let overflow = self.downloads.len() - DOWNLOAD_LIMIT;
            self.downloads.drain(0..overflow);
        }
    }

    pub fn audit(&mut self, entry: AuditEntry) {
        self.audit.push(entry);
        if self.audit.len() > AUDIT_LIMIT {
            let overflow = self.audit.len() - AUDIT_LIMIT;
            self.audit.drain(0..overflow);
        }
    }

    pub fn sync_tabs(&mut self, tabs: &[StoredTab]) {
        self.tabs = tabs.to_vec();
    }

    pub fn history_matches(&self, query: &str, limit: usize) -> Vec<HistoryEntry> {
        let needle = query.trim().to_lowercase();
        let mut items: Vec<HistoryEntry> = self
            .history
            .iter()
            .filter(|entry| {
                needle.is_empty()
                    || entry.url.to_lowercase().contains(&needle)
                    || entry.title.to_lowercase().contains(&needle)
            })
            .cloned()
            .collect();
        items.sort_by_key(|item| std::cmp::Reverse(item.visited_at));
        items.truncate(limit.max(1));
        items
    }
}

pub fn store_path(app_config_dir: &Path) -> PathBuf {
    app_config_dir.join("browser-store.json")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn repeated_visit_updates_instead_of_duplicating() {
        let mut store = BrowserStore::default();
        store.record_visit("t1", "https://example.com", "Example");
        store.record_visit("t1", "https://example.com", "Example 2");
        assert_eq!(store.history.len(), 1);
        assert_eq!(store.history[0].title, "Example 2");
    }

    #[test]
    fn history_is_capped() {
        let mut store = BrowserStore::default();
        for index in 0..(HISTORY_LIMIT + 20) {
            store.record_visit("t1", &format!("https://example.com/{index}"), "");
        }
        assert_eq!(store.history.len(), HISTORY_LIMIT);
    }

    #[test]
    fn bookmarks_round_trip() {
        let mut store = BrowserStore::default();
        let bookmark = store.add_bookmark("https://example.com", "Example");
        store.remove_bookmark(&bookmark.id);
        assert!(store.bookmarks.is_empty());
    }

    #[test]
    fn store_round_trips_tabs_settings_and_history() {
        let dir = std::env::temp_dir().join(format!("ipx-browser-store-{}", new_id("test")));
        let path = store_path(&dir);
        let mut store = BrowserStore::default();
        store.record_visit("t1", "https://example.com", "Example");
        store.settings.search_engine = "https://example.com/search?q={query}".to_string();
        store.sync_tabs(&[StoredTab {
            id: "t1".to_string(),
            url: "https://example.com".to_string(),
            title: "Example".to_string(),
            pinned: true,
        }]);
        store.save(&path).unwrap();

        let loaded = BrowserStore::load(&path);
        assert_eq!(loaded.tabs.len(), 1);
        assert!(loaded.tabs[0].pinned);
        assert_eq!(loaded.history.len(), 1);
        assert!(loaded.settings.search_engine.contains("{query}"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn save_writes_versioned_envelope_and_checksum() {
        let dir = std::env::temp_dir().join(format!("ipx-browser-envelope-{}", new_id("test")));
        let path = store_path(&dir);
        let mut store = BrowserStore::default();
        store.record_visit("t1", "https://example.com", "Example");
        store.save(&path).unwrap();

        let text = std::fs::read_to_string(&path).unwrap();
        let value: serde_json::Value = serde_json::from_str(&text).unwrap();
        assert_eq!(value["schemaVersion"], SCHEMA_VERSION);
        assert_eq!(value["revision"], 1);
        assert_eq!(
            value["checksum"].as_str().unwrap().len(),
            16,
            "校验和应为 16 位十六进制"
        );
        assert!(value["data"]["history"].is_array());
        assert_eq!(store.revision, 1);

        let loaded = BrowserStore::load(&path);
        assert_eq!(loaded.revision, 1);
        assert_eq!(loaded.history.len(), 1);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn corrupt_primary_recovers_from_previous_backup() {
        let dir = std::env::temp_dir().join(format!("ipx-browser-backup-{}", new_id("test")));
        let path = store_path(&dir);
        let mut store = BrowserStore::default();
        store.record_visit("t1", "https://example.com/first", "First");
        store.save(&path).unwrap();
        store.record_visit("t1", "https://example.com/second", "Second");
        store.save(&path).unwrap();
        assert!(backup_path(&path).exists());

        // 模拟主文件损坏：不是合法 JSON。
        std::fs::write(&path, "{ broken").unwrap();
        let recovered = BrowserStore::load(&path);
        assert_eq!(recovered.history.len(), 1);
        assert_eq!(recovered.history[0].url, "https://example.com/first");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn checksum_mismatch_is_detected() {
        let dir = std::env::temp_dir().join(format!("ipx-browser-checksum-{}", new_id("test")));
        let path = store_path(&dir);
        let mut store = BrowserStore::default();
        store.record_visit("t1", "https://example.com", "Example");
        store.save(&path).unwrap();

        let text = std::fs::read_to_string(&path).unwrap();
        let mut value: serde_json::Value = serde_json::from_str(&text).unwrap();
        value["checksum"] = serde_json::Value::String("0000000000000000".to_string());
        std::fs::write(&path, serde_json::to_string_pretty(&value).unwrap()).unwrap();

        // 没有可用备份时不能静默加载被篡改的数据。
        let loaded = BrowserStore::load(&path);
        assert!(loaded.history.is_empty());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn legacy_flat_store_is_migrated() {
        let dir = std::env::temp_dir().join(format!("ipx-browser-legacy-{}", new_id("test")));
        std::fs::create_dir_all(&dir).unwrap();
        let path = store_path(&dir);
        let legacy = serde_json::json!({
            "tabs": [],
            "activeTabId": "t1",
            "history": [],
            "bookmarks": [],
            "downloads": [{
                "id": "d1",
                "url": "https://example.com/file.zip",
                "fileName": "file.zip",
                "filePath": "/tmp/file.zip",
                "totalBytes": null,
                "receivedBytes": 10,
                "status": "inProgress",
                "createdAt": 1,
                "updatedAt": 2
            }],
            "settings": {},
            "audit": []
        });
        std::fs::write(&path, serde_json::to_string_pretty(&legacy).unwrap()).unwrap();

        let mut loaded = BrowserStore::load(&path);
        assert_eq!(loaded.downloads[0].status, "downloading");
        assert_eq!(loaded.downloads[0].mode, "native");
        loaded.save(&path).unwrap();
        let text = std::fs::read_to_string(&path).unwrap();
        let value: serde_json::Value = serde_json::from_str(&text).unwrap();
        assert_eq!(value["schemaVersion"], SCHEMA_VERSION);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn active_download_statuses_are_recognised() {
        for status in ["created", "starting", "downloading"] {
            assert!(is_active_download(status));
        }
        for status in ["completed", "failed", "cancelRequested", "cancelled"] {
            assert!(!is_active_download(status));
        }
    }
}
