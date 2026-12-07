//! 适配器生命周期与消息路由。
//!
//! 平台连接器只负责收/发消息，授权、命令、会话映射与审批全部收敛在这里，
//! 新增平台时不需要再复制一份业务逻辑。

use std::collections::{BTreeMap, HashMap, HashSet};
use std::sync::Arc;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use tauri::AppHandle;
use tokio::sync::Mutex;
use tokio::task::JoinHandle;

use super::commands::{help_text, parse_command, usage_text, ImCommand};
use super::config::{
    now_secs, redact, session_key, AdaptersConfig, ChatSession, ConfigStore, DefaultTarget,
    RedactedConfig, PLATFORM_IDS,
};
use super::ipx::{IpxClient, IpxError};
use super::pairing;
use super::telegram;

const SELECTION_TTL_SECONDS: u64 = 15 * 60;
const RUN_FOLLOW_TIMEOUT: Duration = Duration::from_secs(15 * 60);

#[derive(Debug, Clone, Serialize)]
pub struct Button {
    pub label: String,
    pub data: String,
}

#[derive(Debug, Clone, Serialize, Default)]
pub struct Outgoing {
    pub text: String,
    pub buttons: Vec<Button>,
}

impl Outgoing {
    pub fn text(text: impl Into<String>) -> Self {
        Self {
            text: text.into(),
            buttons: Vec::new(),
        }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct PlatformStatus {
    pub platform: String,
    pub running: bool,
    pub enabled: bool,
    pub configured: bool,
    pub detail: String,
}

#[derive(Debug, Deserialize)]
pub struct SessionInput {
    pub api_origin: String,
    pub access_token: String,
    #[serde(default)]
    pub refresh_token: String,
    #[serde(default)]
    pub tenant_slug: String,
}

#[derive(Debug, Deserialize)]
pub struct PlatformInput {
    #[serde(default)]
    pub enabled: bool,
    #[serde(default)]
    pub fields: BTreeMap<String, String>,
    #[serde(default)]
    pub allowed_users: Vec<String>,
}

#[derive(Debug, Deserialize)]
pub struct TargetInput {
    #[serde(default)]
    pub knowledge_base_id: String,
    #[serde(default)]
    pub agent_id: Option<String>,
    #[serde(default)]
    pub permission_mode: String,
}

struct Selection {
    items: Vec<(String, String)>,
    expires_at: u64,
}

pub struct AdapterManager {
    store: Arc<ConfigStore>,
    http: reqwest::Client,
    ipx: Arc<IpxClient>,
    running: Mutex<HashMap<String, JoinHandle<()>>>,
    busy: Mutex<HashSet<String>>,
    selections: Mutex<HashMap<String, Selection>>,
    approval_runs: Mutex<HashMap<String, String>>,
    notified: Mutex<HashSet<String>>,
}

pub type SharedManager = Arc<AdapterManager>;

impl AdapterManager {
    /// BRT-08：浏览器证据发布复用同一网关会话（认证与刷新逻辑单一来源）。
    pub fn ipx(&self) -> &Arc<IpxClient> {
        &self.ipx
    }

    pub fn new(_app: AppHandle, store: Arc<ConfigStore>) -> SharedManager {
        let http = reqwest::Client::builder()
            .timeout(Duration::from_secs(120))
            .build()
            .expect("reqwest client");
        let ipx = Arc::new(IpxClient::new(http.clone(), store.clone()));
        let manager = Arc::new(Self {
            store,
            http,
            ipx,
            running: Mutex::new(HashMap::new()),
            busy: Mutex::new(HashSet::new()),
            selections: Mutex::new(HashMap::new()),
            approval_runs: Mutex::new(HashMap::new()),
            notified: Mutex::new(HashSet::new()),
        });
        let poller = manager.clone();
        tauri::async_runtime::spawn(async move {
            poller.poll_approvals().await;
        });
        manager
    }

    pub async fn redacted(&self) -> RedactedConfig {
        redact(&self.store.snapshot().await)
    }

    pub async fn statuses(&self) -> Vec<PlatformStatus> {
        let config = self.store.snapshot().await;
        let running = self.running.lock().await;
        PLATFORM_IDS
            .iter()
            .map(|platform| {
                let settings = config.platform(platform);
                let configured = settings
                    .fields
                    .iter()
                    .any(|(_, value)| !value.trim().is_empty());
                PlatformStatus {
                    platform: (*platform).to_string(),
                    running: running.contains_key(*platform),
                    enabled: settings.enabled,
                    configured,
                    detail: platform_detail(platform).to_string(),
                }
            })
            .collect()
    }

    pub async fn set_session(
        self: &SharedManager,
        input: SessionInput,
    ) -> Result<RedactedConfig, String> {
        let origin = input.api_origin.trim().trim_end_matches('/').to_string();
        if !(origin.starts_with("http://") || origin.starts_with("https://")) {
            return Err("服务地址必须以 http:// 或 https:// 开头".to_string());
        }
        self.store
            .update(|config| {
                config.api_origin = origin;
                config.access_token = input.access_token.trim().to_string();
                if !input.refresh_token.trim().is_empty() {
                    config.refresh_token = input.refresh_token.trim().to_string();
                }
                config.tenant_slug = input.tenant_slug.trim().to_string();
            })
            .await;
        match self.ipx.me().await {
            Ok(user) => {
                self.store.update(|config| config.user_id = user.id).await;
            }
            Err(IpxError::Unauthorized) => {
                return Err("登录已过期，请重新登录桌面端后再保存 IM 接入".to_string());
            }
            Err(error) => return Err(error.to_string()),
        }
        self.start_enabled().await;
        Ok(self.redacted().await)
    }

    pub async fn save_platform(
        &self,
        platform: &str,
        input: PlatformInput,
    ) -> Result<RedactedConfig, String> {
        if !PLATFORM_IDS.contains(&platform) {
            return Err("未知的 IM 平台".to_string());
        }
        self.store
            .update(|config| {
                let settings = config.platforms.entry(platform.to_string()).or_default();
                for (key, value) in input.fields {
                    if is_masked(&value) {
                        continue;
                    }
                    settings.fields.insert(key, value);
                }
                settings.enabled = input.enabled;
                settings.allowed_users = input
                    .allowed_users
                    .into_iter()
                    .map(|item| item.trim().to_string())
                    .filter(|item| !item.is_empty())
                    .collect();
            })
            .await;
        Ok(self.redacted().await)
    }

    pub async fn set_target(&self, input: TargetInput) -> Result<RedactedConfig, String> {
        let mode = input.permission_mode.trim();
        let permission_mode = match mode {
            "auto" | "read_only" | "default" => mode.to_string(),
            "" => "default".to_string(),
            _ => return Err("权限模式只能是 default、auto 或 read_only".to_string()),
        };
        self.store
            .update(|config| {
                config.default_target = DefaultTarget {
                    knowledge_base_id: input.knowledge_base_id.trim().to_string(),
                    agent_id: input
                        .agent_id
                        .map(|value| value.trim().to_string())
                        .filter(|value| !value.is_empty()),
                    permission_mode,
                };
            })
            .await;
        Ok(self.redacted().await)
    }

    pub async fn generate_pairing(&self) -> Result<super::config::PairingGrant, String> {
        Ok(self
            .store
            .update(|config| pairing::create_grant(config))
            .await)
    }

    pub async fn revoke_pairing(
        &self,
        platform: &str,
        user_id: &str,
    ) -> Result<RedactedConfig, String> {
        self.store
            .update(|config| {
                pairing::revoke(config, platform, user_id);
            })
            .await;
        Ok(self.redacted().await)
    }

    pub async fn stop(&self, platform: &str) {
        if let Some(handle) = self.running.lock().await.remove(platform) {
            handle.abort();
        }
    }

    pub async fn start_enabled(self: &SharedManager) {
        let config = self.store.snapshot().await;
        for platform in PLATFORM_IDS {
            let settings = config.platform(platform);
            if !settings.enabled {
                continue;
            }
            if platform != "telegram" {
                continue;
            }
            if settings
                .fields
                .get("bot_token")
                .map(|value| value.trim().is_empty())
                .unwrap_or(true)
            {
                continue;
            }
            if let Err(error) = self.start_shared(platform).await {
                eprintln!("[im] cannot start {platform}: {error}");
            }
        }
    }

    pub async fn stop_all(&self) {
        let mut running = self.running.lock().await;
        for (_, handle) in running.drain() {
            handle.abort();
        }
    }

    /// 平台连接器收到私聊消息后调用。返回需要发送的回复。
    pub async fn handle_text(
        self: &SharedManager,
        platform: &str,
        chat_id: &str,
        user_id: &str,
        user_name: &str,
        text: &str,
    ) -> Vec<Outgoing> {
        let config = self.store.snapshot().await;
        if !config.is_authorized(platform, user_id) {
            if is_pairing_code(text) {
                return self
                    .redeem_pairing(platform, user_id, user_name, text)
                    .await;
            }
            return vec![Outgoing::text(
                "这个账号还没有配对。请打开桌面端「IM 接入」，生成 6 位配对码后直接发给我。",
            )];
        }

        let command = parse_command(text);
        match command {
            ImCommand::Help => vec![Outgoing::text(help_text())],
            ImCommand::Status => vec![Outgoing::text(self.status_text(platform, chat_id).await)],
            ImCommand::New(arg) => vec![Outgoing::text(
                self.new_session(platform, chat_id, arg).await,
            )],
            ImCommand::Sessions(arg) => vec![Outgoing::text(
                self.list_sessions(platform, chat_id, arg).await,
            )],
            ImCommand::Resume(arg) => vec![Outgoing::text(
                self.resume_session(platform, chat_id, &arg).await,
            )],
            ImCommand::Projects(arg) => vec![Outgoing::text(
                self.list_projects(platform, chat_id, arg).await,
            )],
            ImCommand::Stop => vec![Outgoing::text(self.stop_run(platform, chat_id).await)],
            ImCommand::Clear => {
                vec![Outgoing::text(self.clear_session(platform, chat_id).await)]
            }
            ImCommand::Cancel => {
                self.selections
                    .lock()
                    .await
                    .remove(&session_key(platform, chat_id));
                vec![Outgoing::text("已退出选择，当前会话保持不变。")]
            }
            ImCommand::Approve(id) => self.decide_from_text(platform, chat_id, &id, true).await,
            ImCommand::Reject(id) => self.decide_from_text(platform, chat_id, &id, false).await,
            ImCommand::Unknown(name) => vec![Outgoing::text(format!(
                "不认识命令 {name}。\n{}",
                usage_text()
            ))],
            ImCommand::Chat(question) => self.dispatch_chat(platform, chat_id, question).await,
        }
    }

    async fn redeem_pairing(
        &self,
        platform: &str,
        user_id: &str,
        user_name: &str,
        code: &str,
    ) -> Vec<Outgoing> {
        let display_name = if user_name.trim().is_empty() {
            user_id.to_string()
        } else {
            user_name.to_string()
        };
        let result = self
            .store
            .update(|config| pairing::redeem_grant(config, platform, user_id, &display_name, code))
            .await;
        match result {
            Ok(user) => {
                let target = self.store.snapshot().await.default_target;
                let hint = if target.knowledge_base_id.is_empty() {
                    "\n还需要在桌面端「IM 接入」里选择默认知识库，之后发消息才能执行。"
                } else {
                    "\n现在直接发一句话就能让 Agent 开始工作。发 /help 查看命令。"
                };
                vec![Outgoing::text(format!(
                    "配对成功，{}。{hint}",
                    user.display_name
                ))]
            }
            Err(error) => vec![Outgoing::text(error)],
        }
    }

    async fn dispatch_chat(
        self: &SharedManager,
        platform: &str,
        chat_id: &str,
        question: String,
    ) -> Vec<Outgoing> {
        if question.trim().is_empty() {
            return vec![Outgoing::text("请直接发一句话，或发 /help 查看命令。")];
        }
        let session = match self.ensure_session(platform, chat_id).await {
            Ok(session) => session,
            Err(error) => return vec![Outgoing::text(error)],
        };
        if session.knowledge_base_id.trim().is_empty() {
            return vec![Outgoing::text(
                "请先在桌面端「IM 接入」里选择默认知识库，之后发消息才能执行。",
            )];
        }
        let key = session_key(platform, chat_id);
        {
            let mut busy = self.busy.lock().await;
            if !busy.insert(key.clone()) {
                return vec![Outgoing::text(
                    "上一轮还在执行。发 /stop 可以中断，或稍后再试。",
                )];
            }
        }

        let manager = self.clone();
        let platform = platform.to_string();
        let chat_id = chat_id.to_string();
        let session_for_task = session.clone();
        tauri::async_runtime::spawn(async move {
            manager
                .execute_chat(&platform, &chat_id, session_for_task, question)
                .await;
            manager.busy.lock().await.remove(&key);
        });

        vec![Outgoing::text("已收到，正在执行…")]
    }

    async fn execute_chat(
        self: &SharedManager,
        platform: &str,
        chat_id: &str,
        session: ChatSession,
        question: String,
    ) {
        let mode = self.store.snapshot().await.default_target.permission_mode;
        let result = self
            .ipx
            .ask(
                &session.knowledge_base_id,
                &question,
                session.conversation_id.as_deref(),
                session.agent_id.as_deref(),
                &mode,
            )
            .await;
        match result {
            Ok(result) => {
                let run_id = result.run_id.clone();
                let conversation_id = result.conversation_id.clone();
                self.store
                    .update(|config| {
                        let key = session_key(platform, chat_id);
                        let entry = config
                            .sessions
                            .entry(key)
                            .or_insert_with(|| session.clone());
                        entry.conversation_id = Some(conversation_id);
                        entry.last_run_id = Some(run_id.clone());
                        entry.updated_at = now_secs();
                    })
                    .await;
                self.approval_runs
                    .lock()
                    .await
                    .insert(run_id.clone(), session_key(platform, chat_id));

                if let Some(approval_id) = result.approval_id.clone() {
                    self.mark_notified(&approval_id).await;
                    self.send_approval_card(platform, chat_id, &approval_id)
                        .await;
                } else if !result.answer.trim().is_empty() {
                    let mut text = result.answer;
                    if !result.citations.is_empty() {
                        text.push_str(&format!("\n\n引用 {} 条", result.citations.len()));
                    }
                    self.send_text(platform, chat_id, text).await;
                } else {
                    self.send_text(
                        platform,
                        chat_id,
                        format!("任务已提交（{}）。运行详情可在桌面端任务中心查看。", run_id),
                    )
                    .await;
                }
            }
            Err(error) => {
                self.send_text(platform, chat_id, format!("执行失败：{error}"))
                    .await;
            }
        }
    }

    async fn status_text(&self, platform: &str, chat_id: &str) -> String {
        let config = self.store.snapshot().await;
        let Some(session) = config.session(platform, chat_id) else {
            return "还没有会话。直接发一句话开始。".to_string();
        };
        let mut lines = vec![
            format!(
                "会话：{}",
                session
                    .conversation_id
                    .as_deref()
                    .map(short_id)
                    .unwrap_or_else(|| "新会话".to_string())
            ),
            format!(
                "知识库：{}",
                if session.knowledge_base_id.is_empty() {
                    "未选择".to_string()
                } else {
                    short_id(&session.knowledge_base_id)
                }
            ),
        ];
        if let Some(run_id) = session.last_run_id.as_deref() {
            match self.ipx.run(run_id).await {
                Ok(run) => lines.push(format!("最近运行：{} · {}", short_id(&run.id), run.status)),
                Err(error) => lines.push(format!("最近运行：{run_id}（读取失败：{error}）")),
            }
        } else {
            lines.push("最近运行：无".to_string());
        }
        if self
            .busy
            .lock()
            .await
            .contains(&session_key(platform, chat_id))
        {
            lines.push("当前：执行中".to_string());
        }
        lines.join("\n")
    }

    async fn new_session(&self, platform: &str, chat_id: &str, arg: Option<String>) -> String {
        if let Some(arg) = arg {
            if let Ok(index) = arg.parse::<usize>() {
                if let Ok(bases) = self.ipx.knowledge_bases().await {
                    if let Some(kb) = bases.get(index.saturating_sub(1)) {
                        self.switch_kb(platform, chat_id, &kb.id).await;
                        return format!("已切换到知识库「{}」，并开了新会话。", kb.name);
                    }
                    return format!("知识库编号 {index} 不存在。先发 /projects 看列表。");
                }
            }
        }
        self.clear_session(platform, chat_id).await
    }

    async fn clear_session(&self, platform: &str, chat_id: &str) -> String {
        self.store
            .update(|config| {
                let key = session_key(platform, chat_id);
                if let Some(session) = config.sessions.get_mut(&key) {
                    session.conversation_id = None;
                    session.last_run_id = None;
                    session.updated_at = now_secs();
                }
            })
            .await;
        "已开一条新会话，知识库保持不变。".to_string()
    }

    async fn switch_kb(&self, platform: &str, chat_id: &str, kb_id: &str) {
        self.store
            .update(|config| {
                let key = session_key(platform, chat_id);
                let entry = config.sessions.entry(key).or_insert_with(|| ChatSession {
                    platform: platform.to_string(),
                    chat_id: chat_id.to_string(),
                    conversation_id: None,
                    knowledge_base_id: kb_id.to_string(),
                    agent_id: None,
                    last_run_id: None,
                    updated_at: now_secs(),
                });
                entry.knowledge_base_id = kb_id.to_string();
                entry.conversation_id = None;
                entry.last_run_id = None;
                entry.updated_at = now_secs();
            })
            .await;
    }

    async fn list_projects(&self, platform: &str, chat_id: &str, arg: Option<String>) -> String {
        let bases = match self.ipx.knowledge_bases().await {
            Ok(bases) => bases,
            Err(error) => return format!("读取知识库失败：{error}"),
        };
        if bases.is_empty() {
            return "还没有可用的知识库，请先在桌面端创建。".to_string();
        }
        if let Some(arg) = arg {
            if let Ok(index) = arg.parse::<usize>() {
                if let Some(kb) = bases.get(index.saturating_sub(1)) {
                    self.switch_kb(platform, chat_id, &kb.id).await;
                    return format!("已切换到知识库「{}」。", kb.name);
                }
                return format!("知识库编号 {index} 不存在。");
            }
        }
        let mut lines = vec!["最近的知识库：".to_string()];
        for (index, kb) in bases.iter().take(8).enumerate() {
            lines.push(format!(
                "{}. {}（{} 篇）",
                index + 1,
                kb.name,
                kb.document_count
            ));
        }
        lines.push("发 /projects <编号> 切换。".to_string());
        lines.join("\n")
    }

    async fn list_sessions(&self, platform: &str, chat_id: &str, arg: Option<String>) -> String {
        if arg.as_deref() == Some("projects") {
            return self.list_projects(platform, chat_id, None).await;
        }
        let conversations = match self.ipx.conversations(8).await {
            Ok(items) => items,
            Err(error) => return format!("读取历史会话失败：{error}"),
        };
        if conversations.is_empty() {
            return "还没有历史会话。直接发一句话开始。".to_string();
        }
        let mut items = Vec::new();
        let mut lines = vec!["历史会话（15 分钟内有效）：".to_string()];
        for (index, conversation) in conversations.iter().enumerate() {
            let title = if conversation.title.trim().is_empty() {
                "未命名会话".to_string()
            } else {
                conversation.title.clone()
            };
            lines.push(format!(
                "{}. {} · {} 条",
                index + 1,
                truncate(&title, 48),
                conversation.message_count
            ));
            items.push((conversation.id.clone(), title));
        }
        lines.push("发 /resume <编号> 继续某条会话。".to_string());
        self.selections.lock().await.insert(
            session_key(platform, chat_id),
            Selection {
                items,
                expires_at: now_secs() + SELECTION_TTL_SECONDS,
            },
        );
        lines.join("\n")
    }

    async fn resume_session(&self, platform: &str, chat_id: &str, arg: &str) -> String {
        let key = session_key(platform, chat_id);
        let selection = {
            let mut selections = self.selections.lock().await;
            match selections.get(&key) {
                Some(selection) if selection.expires_at > now_secs() => selection
                    .items
                    .iter()
                    .map(|(id, title)| (id.clone(), title.clone()))
                    .collect::<Vec<_>>(),
                _ => {
                    selections.remove(&key);
                    Vec::new()
                }
            }
        };
        if selection.is_empty() {
            return "会话列表已过期，请先发 /sessions 重新查询。".to_string();
        }
        let Ok(index) = arg.trim().parse::<usize>() else {
            return "用法：/resume <编号>。先发 /sessions 看列表。".to_string();
        };
        let Some((conversation_id, title)) = selection.get(index.saturating_sub(1)).cloned() else {
            return format!("编号 {index} 不在当前列表中。");
        };
        self.store
            .update(|config| {
                let session = config
                    .sessions
                    .entry(key.clone())
                    .or_insert_with(|| ChatSession {
                        platform: platform.to_string(),
                        chat_id: chat_id.to_string(),
                        conversation_id: None,
                        knowledge_base_id: config.default_target.knowledge_base_id.clone(),
                        agent_id: config.default_target.agent_id.clone(),
                        last_run_id: None,
                        updated_at: now_secs(),
                    });
                session.conversation_id = Some(conversation_id);
                session.last_run_id = None;
                session.updated_at = now_secs();
            })
            .await;
        self.selections.lock().await.remove(&key);
        format!("已切换到会话「{}」，直接发消息继续。", truncate(&title, 48))
    }

    async fn stop_run(&self, platform: &str, chat_id: &str) -> String {
        let config = self.store.snapshot().await;
        let Some(run_id) = config
            .session(platform, chat_id)
            .and_then(|session| session.last_run_id)
        else {
            return "当前没有可停止的运行。".to_string();
        };
        match self.ipx.cancel_run(&run_id).await {
            Ok(_) => format!("已请求停止 {}。", short_id(&run_id)),
            Err(error) => format!("停止失败：{error}"),
        }
    }

    async fn decide_from_text(
        self: &SharedManager,
        platform: &str,
        chat_id: &str,
        approval_id: &str,
        approve: bool,
    ) -> Vec<Outgoing> {
        if approval_id.trim().is_empty() {
            return vec![Outgoing::text(
                "用法：/approve <审批ID> 或 /reject <审批ID>。",
            )];
        }
        vec![Outgoing::text(
            self.decide(platform, chat_id, approval_id.trim(), approve)
                .await,
        )]
    }

    async fn decide(
        self: &SharedManager,
        platform: &str,
        chat_id: &str,
        approval_id: &str,
        approve: bool,
    ) -> String {
        let decision = if approve { "approved" } else { "rejected" };
        let reason = if approve { "IM 批准" } else { "IM 拒绝" };
        match self
            .ipx
            .decide_approval(approval_id, decision, reason)
            .await
        {
            Ok(_) => {
                let label = if approve { "已批准" } else { "已拒绝" };
                if approve {
                    if let Some(run_id) = self.run_for_approval(approval_id).await {
                        let manager = self.clone();
                        let platform = platform.to_string();
                        let chat_id = chat_id.to_string();
                        tauri::async_runtime::spawn(async move {
                            manager.follow_run(&platform, &chat_id, &run_id).await;
                        });
                    }
                }
                format!("{label}审批 {approval_id}。")
            }
            Err(error) => format!("审批处理失败：{error}"),
        }
    }

    async fn run_for_approval(&self, approval_id: &str) -> Option<String> {
        if let Some(run_id) = self.approval_runs.lock().await.get(approval_id) {
            return Some(run_id.clone());
        }
        let inbox = self.ipx.inbox().await.ok()?;
        inbox
            .items
            .into_iter()
            .find(|item| item.approval_id.as_deref() == Some(approval_id))
            .and_then(|item| item.run_id)
    }

    async fn follow_run(&self, platform: &str, chat_id: &str, run_id: &str) {
        let started = Instant::now();
        let mut last_status = String::new();
        while started.elapsed() < RUN_FOLLOW_TIMEOUT {
            match self.ipx.run(run_id).await {
                Ok(run) => {
                    last_status = run.status.clone();
                    if !is_active_status(&run.status) {
                        let text = if let Some(error) =
                            run.error.filter(|value| !value.trim().is_empty())
                        {
                            format!("运行结束（{}）：{error}", run.status)
                        } else if let Some(answer) =
                            run.answer.filter(|value| !value.trim().is_empty())
                        {
                            answer
                        } else {
                            format!("运行结束：{}", run.status)
                        };
                        self.send_text(platform, chat_id, text).await;
                        return;
                    }
                }
                Err(error) => {
                    self.send_text(platform, chat_id, format!("读取运行状态失败：{error}"))
                        .await;
                    return;
                }
            }
            tokio::time::sleep(Duration::from_secs(5)).await;
        }
        self.send_text(
            platform,
            chat_id,
            format!(
                "运行 {} 仍在进行（{last_status}），可在桌面端查看。",
                short_id(run_id)
            ),
        )
        .await;
    }

    async fn poll_approvals(self: SharedManager) {
        loop {
            tokio::time::sleep(Duration::from_secs(15)).await;
            let config = self.store.snapshot().await;
            if !config.platforms.values().any(|platform| platform.enabled) {
                continue;
            }
            let inbox = match self.ipx.inbox().await {
                Ok(inbox) => inbox,
                Err(_) => continue,
            };
            for item in inbox.items {
                if item.kind != "approval" || item.status != "pending" {
                    continue;
                }
                let Some(approval_id) = item.approval_id else {
                    continue;
                };
                if self.is_notified(&approval_id).await {
                    continue;
                }
                let Some(chat) = self.chat_for_run(item.run_id.as_deref()).await else {
                    continue;
                };
                self.mark_notified(&approval_id).await;
                self.approval_runs
                    .lock()
                    .await
                    .insert(approval_id.clone(), session_key(&chat.0, &chat.1));
                self.send_approval_card(&chat.0, &chat.1, &approval_id)
                    .await;
            }
        }
    }

    async fn chat_for_run(&self, run_id: Option<&str>) -> Option<(String, String)> {
        let run_id = run_id?;
        let config = self.store.snapshot().await;
        for (key, session) in config.sessions {
            if session.last_run_id.as_deref() == Some(run_id) {
                let (platform, chat_id) = key.split_once(':')?;
                return Some((platform.to_string(), chat_id.to_string()));
            }
        }
        None
    }

    async fn is_notified(&self, approval_id: &str) -> bool {
        if self.notified.lock().await.contains(approval_id) {
            return true;
        }
        self.store
            .snapshot()
            .await
            .notified_approvals
            .iter()
            .any(|item| item == approval_id)
    }

    async fn mark_notified(&self, approval_id: &str) {
        self.notified.lock().await.insert(approval_id.to_string());
        self.store
            .update(|config| {
                if !config
                    .notified_approvals
                    .iter()
                    .any(|item| item == approval_id)
                {
                    config.notified_approvals.push(approval_id.to_string());
                }
                if config.notified_approvals.len() > 200 {
                    let drain = config.notified_approvals.len() - 200;
                    config.notified_approvals.drain(0..drain);
                }
            })
            .await;
    }

    async fn send_approval_card(&self, platform: &str, chat_id: &str, approval_id: &str) {
        let approval = match self.ipx.approval(approval_id).await {
            Ok(approval) => approval,
            Err(error) => {
                self.send_text(platform, chat_id, format!("读取审批失败：{error}"))
                    .await;
                return;
            }
        };
        let arguments = serde_json::to_string(&approval.arguments).unwrap_or_default();
        let text = format!(
            "需要审批 · {}\n风险：{}\n参数：{}\n审批 ID：{}",
            approval.tool_name,
            approval.risk_level.as_deref().unwrap_or("未知"),
            truncate(&arguments, 600),
            approval.id
        );
        let outgoing = Outgoing {
            text,
            buttons: vec![
                Button {
                    label: "批准".to_string(),
                    data: format!("approve:{}", approval.id),
                },
                Button {
                    label: "拒绝".to_string(),
                    data: format!("reject:{}", approval.id),
                },
            ],
        };
        self.send(platform, chat_id, outgoing).await;
    }

    pub async fn handle_callback(
        self: &SharedManager,
        platform: &str,
        chat_id: &str,
        user_id: &str,
        data: &str,
    ) -> Option<Outgoing> {
        let config = self.store.snapshot().await;
        if !config.is_authorized(platform, user_id) {
            return Some(Outgoing::text("这个账号还没有配对。"));
        }
        let (decision, approval_id) = data.split_once(':')?;
        let approve = decision == "approve";
        Some(Outgoing::text(
            self.decide(platform, chat_id, approval_id, approve).await,
        ))
    }

    async fn ensure_session(&self, platform: &str, chat_id: &str) -> Result<ChatSession, String> {
        if let Some(session) = self.store.snapshot().await.session(platform, chat_id) {
            return Ok(session);
        }
        let target = self.store.snapshot().await.default_target;
        let session = ChatSession {
            platform: platform.to_string(),
            chat_id: chat_id.to_string(),
            conversation_id: None,
            knowledge_base_id: target.knowledge_base_id,
            agent_id: target.agent_id,
            last_run_id: None,
            updated_at: now_secs(),
        };
        let cloned = session.clone();
        self.store
            .update(|config| {
                config
                    .sessions
                    .insert(session_key(platform, chat_id), cloned);
            })
            .await;
        Ok(session)
    }

    async fn send(&self, platform: &str, chat_id: &str, outgoing: Outgoing) {
        match platform {
            "telegram" => {
                let config = self.store.snapshot().await;
                let settings = config.platform("telegram");
                let token = settings
                    .fields
                    .get("bot_token")
                    .cloned()
                    .unwrap_or_default();
                let api_base = settings
                    .fields
                    .get("api_base")
                    .filter(|value| !value.trim().is_empty())
                    .cloned()
                    .unwrap_or_else(|| telegram::DEFAULT_API_BASE.to_string());
                if let Err(error) =
                    telegram::send_message(&self.http, &api_base, &token, chat_id, &outgoing).await
                {
                    eprintln!("[im] telegram send failed: {error}");
                }
            }
            _ => {}
        }
    }

    async fn send_text(&self, platform: &str, chat_id: &str, text: impl Into<String>) {
        self.send(platform, chat_id, Outgoing::text(text)).await;
    }

    pub async fn start_shared(
        self: &SharedManager,
        platform: &str,
    ) -> Result<PlatformStatus, String> {
        if !PLATFORM_IDS.contains(&platform) {
            return Err("未知的 IM 平台".to_string());
        }
        if platform != "telegram" {
            return Err(format!(
                "{} 适配器将在后续批次接入；当前版本可用的是 Telegram",
                platform_name(platform)
            ));
        }
        let config = self.store.snapshot().await;
        let settings = config.platform(platform);
        let token = settings
            .fields
            .get("bot_token")
            .map(|value| value.trim().to_string())
            .unwrap_or_default();
        if token.is_empty() {
            return Err("请先填写 Telegram Bot Token".to_string());
        }
        let api_base = settings
            .fields
            .get("api_base")
            .filter(|value| !value.trim().is_empty())
            .cloned()
            .unwrap_or_else(|| telegram::DEFAULT_API_BASE.to_string());
        self.stop(platform).await;
        let manager = self.clone();
        let platform_name = platform.to_string();
        let handle = tokio::spawn(async move {
            telegram::run(manager, platform_name, token, api_base).await;
        });
        self.running
            .lock()
            .await
            .insert(platform.to_string(), handle);
        Ok(PlatformStatus {
            platform: platform.to_string(),
            running: true,
            enabled: settings.enabled,
            configured: true,
            detail: platform_detail(platform).to_string(),
        })
    }
}

fn is_masked(value: &str) -> bool {
    value.contains('…') || value.contains('•')
}

fn is_pairing_code(text: &str) -> bool {
    let trimmed = text.trim();
    trimmed.len() == 6 && trimmed.chars().all(|ch| ch.is_ascii_digit())
}

fn is_active_status(status: &str) -> bool {
    matches!(
        status,
        "queued" | "running" | "waiting_approval" | "waiting_input" | "pending" | "cancelling"
    )
}

fn short_id(id: &str) -> String {
    id.chars().take(8).collect()
}

fn truncate(text: &str, limit: usize) -> String {
    let mut out = String::new();
    for (index, ch) in text.chars().enumerate() {
        if index >= limit {
            out.push('…');
            break;
        }
        out.push(ch);
    }
    out
}

fn platform_name(platform: &str) -> &'static str {
    match platform {
        "feishu" => "飞书",
        "telegram" => "Telegram",
        "wechat" => "微信",
        "dingtalk" => "钉钉",
        "whatsapp" => "WhatsApp",
        "wecom" => "企业微信",
        "qq" => "QQ",
        "slack" => "Slack",
        _ => "未知平台",
    }
}

fn platform_detail(platform: &str) -> &'static str {
    match platform {
        "telegram" => "长轮询；私聊配对、文本命令、按钮审批",
        "feishu" => "后续批次接入：长连接与卡片审批",
        "slack" => "后续批次接入：Socket Mode",
        "dingtalk" => "后续批次接入：Stream 模式",
        "qq" => "后续批次接入：官方 Bot WebSocket",
        "wecom" => "需要公网回调地址",
        "wechat" => "个人号无官方接口，需外部桥接",
        "whatsapp" => "个人号无官方接口，需外部桥接",
        _ => "",
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pairing_codes_are_six_digits() {
        assert!(is_pairing_code("123456"));
        assert!(!is_pairing_code("12345"));
        assert!(!is_pairing_code("12345a"));
        assert!(!is_pairing_code("/12345"));
    }

    #[test]
    fn active_statuses_cover_the_waiting_states() {
        assert!(is_active_status("running"));
        assert!(is_active_status("waiting_approval"));
        assert!(!is_active_status("succeeded"));
        assert!(!is_active_status("failed"));
    }

    #[test]
    fn truncation_keeps_the_limit() {
        assert_eq!(truncate("abcdef", 3), "abc…");
        assert_eq!(truncate("abc", 3), "abc");
    }

    #[test]
    fn masked_values_are_not_saved_back() {
        assert!(is_masked("1234…cdef"));
        assert!(is_masked("••••"));
        assert!(!is_masked("1234567890"));
    }
}
