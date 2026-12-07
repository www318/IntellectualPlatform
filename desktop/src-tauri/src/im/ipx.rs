//! 适配器访问 IPX 后端的瘦客户端。
//!
//! 令牌来自桌面端登录态：前端把 access/refresh token 交给适配器，适配器在 401
//! 时单飞刷新并把新 refresh token 写回配置文件。

use std::sync::Arc;

use reqwest::{Method, StatusCode};
use serde::de::DeserializeOwned;
use serde::Deserialize;
use serde_json::{json, Value};

use super::config::ConfigStore;

#[derive(Debug, thiserror::Error)]
pub enum IpxError {
    #[error("登录已过期，请在桌面端重新登录后再试")]
    Unauthorized,
    #[error("{0}")]
    Api(String),
    #[error("无法连接 IPX 服务：{0}")]
    Transport(String),
}

#[derive(Debug, Clone, Deserialize)]
pub struct CurrentUser {
    pub id: String,
    #[serde(default)]
    pub email: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct KnowledgeBase {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub document_count: i64,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Conversation {
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub message_count: i64,
    #[serde(default)]
    pub updated_at: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ConversationMessage {
    pub role: String,
    pub content: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ConversationDetail {
    #[serde(default)]
    pub messages: Vec<ConversationMessage>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct AskResult {
    pub run_id: String,
    pub conversation_id: String,
    #[serde(default)]
    pub answer: String,
    #[serde(default)]
    pub status: Option<String>,
    #[serde(default)]
    pub approval_id: Option<String>,
    #[serde(default)]
    pub citations: Vec<Value>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct RunDetail {
    pub id: String,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub answer: Option<String>,
    #[serde(default)]
    pub error: Option<String>,
    #[serde(default)]
    pub conversation_id: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Approval {
    pub id: String,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub tool_name: String,
    #[serde(default)]
    pub risk_level: Option<String>,
    #[serde(default)]
    pub arguments: Value,
}

#[derive(Debug, Clone, Deserialize)]
pub struct InboxItem {
    pub id: String,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub subtitle: String,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub run_id: Option<String>,
    #[serde(default)]
    pub approval_id: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Inbox {
    #[serde(default)]
    pub items: Vec<InboxItem>,
}

pub struct IpxClient {
    http: reqwest::Client,
    store: Arc<ConfigStore>,
    renewal: tokio::sync::Mutex<()>,
}

impl IpxClient {
    pub fn new(http: reqwest::Client, store: Arc<ConfigStore>) -> Self {
        Self {
            http,
            store,
            renewal: tokio::sync::Mutex::new(()),
        }
    }

    async fn origin(&self) -> String {
        self.store.snapshot().await.api_origin
    }

    async fn token(&self) -> String {
        self.store.snapshot().await.access_token
    }

    async fn refresh(&self) -> Result<(), IpxError> {
        let _guard = self.renewal.lock().await;
        let config = self.store.snapshot().await;
        if config.refresh_token.trim().is_empty() {
            return Err(IpxError::Unauthorized);
        }
        let response = self
            .http
            .post(format!(
                "{}/api/auth/refresh",
                config.api_origin.trim_end_matches('/')
            ))
            .json(&json!({ "refresh_token": config.refresh_token }))
            .send()
            .await
            .map_err(|error| IpxError::Transport(error.to_string()))?;
        if !response.status().is_success() {
            return Err(IpxError::Unauthorized);
        }
        let payload: Value = response
            .json()
            .await
            .map_err(|error| IpxError::Transport(error.to_string()))?;
        let access = payload
            .get("access_token")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        if access.is_empty() {
            return Err(IpxError::Unauthorized);
        }
        let refresh = payload
            .get("refresh_token")
            .and_then(Value::as_str)
            .map(str::to_string);
        self.store
            .update(|current| {
                current.access_token = access;
                if let Some(refresh) = refresh {
                    current.refresh_token = refresh;
                }
            })
            .await;
        Ok(())
    }

    async fn send(
        &self,
        method: Method,
        path: &str,
        body: Option<Value>,
    ) -> Result<Value, IpxError> {
        let mut attempt = 0;
        loop {
            let origin = self.origin().await;
            let token = self.token().await;
            let mut request = self
                .http
                .request(
                    method.clone(),
                    format!("{}{}", origin.trim_end_matches('/'), path),
                )
                .header("Authorization", format!("Bearer {token}"));
            if let Some(body) = body.clone() {
                request = request.json(&body);
            }
            let response = request
                .send()
                .await
                .map_err(|error| IpxError::Transport(error.to_string()))?;
            if response.status() == StatusCode::UNAUTHORIZED && attempt == 0 {
                self.refresh().await?;
                attempt += 1;
                continue;
            }
            let status = response.status();
            if !status.is_success() {
                let payload: Value = response.json().await.unwrap_or(Value::Null);
                let detail = payload
                    .get("detail")
                    .and_then(Value::as_str)
                    .map(str::to_string)
                    .unwrap_or_else(|| format!("请求失败 ({status})"));
                if status == StatusCode::UNAUTHORIZED {
                    return Err(IpxError::Unauthorized);
                }
                return Err(IpxError::Api(detail));
            }
            if status == StatusCode::NO_CONTENT {
                return Ok(Value::Null);
            }
            return response
                .json()
                .await
                .map_err(|error| IpxError::Transport(error.to_string()));
        }
    }

    async fn get<T: DeserializeOwned>(&self, path: &str) -> Result<T, IpxError> {
        let value = self.send(Method::GET, path, None).await?;
        serde_json::from_value(value).map_err(|error| IpxError::Api(error.to_string()))
    }

    async fn post<T: DeserializeOwned>(&self, path: &str, body: Value) -> Result<T, IpxError> {
        let value = self.send(Method::POST, path, Some(body)).await?;
        serde_json::from_value(value).map_err(|error| IpxError::Api(error.to_string()))
    }

    pub async fn me(&self) -> Result<CurrentUser, IpxError> {
        self.get("/api/auth/me").await
    }

    /// BRT-08：发布交付物证据（multipart POST /api/artifacts）。
    /// 401 时刷新令牌重试一次，与 send 的语义一致。
    pub async fn publish_artifact(
        &self,
        name: &str,
        artifact_key: &str,
        media_type: &str,
        run_id: &str,
        bytes: Vec<u8>,
    ) -> Result<Value, IpxError> {
        let mut attempt = 0;
        loop {
            let origin = self.origin().await;
            let token = self.token().await;
            let form = reqwest::multipart::Form::new()
                .text("name", name.to_string())
                .text("artifact_key", artifact_key.to_string())
                .text("media_type", media_type.to_string())
                .text("run_id", run_id.to_string())
                .part(
                    "file",
                    reqwest::multipart::Part::bytes(bytes.clone()).file_name(name.to_string()),
                );
            let response = self
                .http
                .post(format!("{}/api/artifacts", origin.trim_end_matches('/')))
                .header("Authorization", format!("Bearer {token}"))
                .multipart(form)
                .send()
                .await
                .map_err(|error| IpxError::Transport(error.to_string()))?;
            if response.status() == StatusCode::UNAUTHORIZED && attempt == 0 {
                self.refresh().await?;
                attempt += 1;
                continue;
            }
            let status = response.status();
            let payload: Value = response
                .json()
                .await
                .map_err(|error| IpxError::Transport(error.to_string()))?;
            if !status.is_success() {
                let detail = payload
                    .get("detail")
                    .and_then(Value::as_str)
                    .unwrap_or("artifact publish failed")
                    .to_string();
                return Err(IpxError::Api(detail));
            }
            return Ok(payload);
        }
    }

    pub async fn knowledge_bases(&self) -> Result<Vec<KnowledgeBase>, IpxError> {
        self.get("/api/knowledge-bases").await
    }

    pub async fn conversations(&self, limit: usize) -> Result<Vec<Conversation>, IpxError> {
        self.get(&format!("/api/agent/conversations?limit={limit}"))
            .await
    }

    pub async fn ask(
        &self,
        kb_id: &str,
        question: &str,
        conversation_id: Option<&str>,
        agent_id: Option<&str>,
        permission_mode: &str,
    ) -> Result<AskResult, IpxError> {
        self.post(
            &format!("/api/knowledge-bases/{kb_id}/agent"),
            json!({
                "question": question,
                "conversation_id": conversation_id,
                "agent_id": agent_id,
                "permission_mode": permission_mode,
            }),
        )
        .await
    }

    pub async fn run(&self, run_id: &str) -> Result<RunDetail, IpxError> {
        self.get(&format!("/api/agent/runs/{run_id}")).await
    }

    pub async fn cancel_run(&self, run_id: &str) -> Result<Value, IpxError> {
        self.post(&format!("/api/agent/runs/{run_id}/cancel"), json!({}))
            .await
    }

    pub async fn inbox(&self) -> Result<Inbox, IpxError> {
        self.get("/api/inbox?kinds=approval").await
    }

    pub async fn approval(&self, approval_id: &str) -> Result<Approval, IpxError> {
        self.get(&format!("/api/tool-approvals/{approval_id}"))
            .await
    }

    pub async fn decide_approval(
        &self,
        approval_id: &str,
        decision: &str,
        reason: &str,
    ) -> Result<Value, IpxError> {
        self.post(
            &format!("/api/tool-approvals/{approval_id}/decision"),
            json!({ "decision": decision, "reason": reason }),
        )
        .await
    }
}
