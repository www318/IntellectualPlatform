//! Telegram 连接器：长轮询收私聊消息，文本回复 + 内联按钮审批。
//!
//! 只处理单聊；群、频道与机器人消息一律忽略。

use std::time::Duration;

use serde::Deserialize;
use serde_json::{json, Value};

use super::manager::{Outgoing, SharedManager};

pub const DEFAULT_API_BASE: &str = "https://api.telegram.org";
const POLL_TIMEOUT_SECONDS: u64 = 50;
const MAX_CHUNK_CHARS: usize = 3500;

#[derive(Debug, Deserialize)]
struct Updates {
    ok: bool,
    #[serde(default)]
    result: Vec<Update>,
    #[serde(default)]
    description: Option<String>,
}

#[derive(Debug, Deserialize)]
struct Update {
    update_id: i64,
    #[serde(default)]
    message: Option<Message>,
    #[serde(default)]
    callback_query: Option<CallbackQuery>,
}

#[derive(Debug, Deserialize)]
struct Message {
    chat: Chat,
    #[serde(default)]
    from: Option<From>,
    #[serde(default)]
    text: Option<String>,
}

#[derive(Debug, Deserialize)]
struct Chat {
    id: i64,
    #[serde(rename = "type", default)]
    chat_type: String,
}

#[derive(Debug, Deserialize)]
struct From {
    id: i64,
    #[serde(default)]
    is_bot: bool,
    #[serde(default)]
    username: Option<String>,
    #[serde(default)]
    first_name: Option<String>,
}

#[derive(Debug, Deserialize)]
struct CallbackQuery {
    id: String,
    from: From,
    #[serde(default)]
    data: Option<String>,
    #[serde(default)]
    message: Option<Message>,
}

pub async fn run(manager: SharedManager, platform: String, token: String, api_base: String) {
    let client = match reqwest::Client::builder()
        .timeout(Duration::from_secs(POLL_TIMEOUT_SECONDS + 20))
        .build()
    {
        Ok(client) => client,
        Err(error) => {
            eprintln!("[im] telegram client: {error}");
            return;
        }
    };
    let base = api_base.trim_end_matches('/').to_string();
    let mut offset = 0i64;
    loop {
        let url = format!("{base}/bot{token}/getUpdates");
        let result = client
            .get(&url)
            .query(&[
                ("timeout", POLL_TIMEOUT_SECONDS.to_string()),
                ("offset", offset.to_string()),
                (
                    "allowed_updates",
                    json!(["message", "callback_query"]).to_string(),
                ),
            ])
            .send()
            .await;
        let updates = match result {
            Ok(response) => match response.json::<Updates>().await {
                Ok(updates) if updates.ok => updates,
                Ok(updates) => {
                    eprintln!(
                        "[im] telegram getUpdates rejected: {}",
                        updates.description.unwrap_or_default()
                    );
                    tokio::time::sleep(Duration::from_secs(10)).await;
                    continue;
                }
                Err(error) => {
                    eprintln!("[im] telegram decode: {error}");
                    tokio::time::sleep(Duration::from_secs(5)).await;
                    continue;
                }
            },
            Err(error) => {
                eprintln!("[im] telegram poll: {error}");
                tokio::time::sleep(Duration::from_secs(5)).await;
                continue;
            }
        };

        for update in updates.result {
            offset = update.update_id + 1;
            if let Some(message) = update.message {
                handle_message(&manager, &client, &base, &token, &platform, message).await;
            }
            if let Some(callback) = update.callback_query {
                handle_callback(&manager, &client, &base, &token, &platform, callback).await;
            }
        }
    }
}

async fn handle_message(
    manager: &SharedManager,
    client: &reqwest::Client,
    base: &str,
    token: &str,
    platform: &str,
    message: Message,
) {
    if message.chat.chat_type != "private" {
        return;
    }
    let Some(from) = message.from else {
        return;
    };
    if from.is_bot {
        return;
    }
    let Some(text) = message.text else {
        let _ = send_message(
            client,
            base,
            token,
            &message.chat.id.to_string(),
            &Outgoing::text("目前只支持文本消息。"),
        )
        .await;
        return;
    };
    let user_name = display_name(&from);
    let replies = manager
        .handle_text(
            platform,
            &message.chat.id.to_string(),
            &from.id.to_string(),
            &user_name,
            &text,
        )
        .await;
    for reply in replies {
        if let Err(error) =
            send_message(client, base, token, &message.chat.id.to_string(), &reply).await
        {
            eprintln!("[im] telegram reply: {error}");
        }
    }
}

async fn handle_callback(
    manager: &SharedManager,
    client: &reqwest::Client,
    base: &str,
    token: &str,
    platform: &str,
    callback: CallbackQuery,
) {
    let Some(message) = callback.message else {
        return;
    };
    if message.chat.chat_type != "private" || callback.from.is_bot {
        return;
    }
    let chat_id = message.chat.id.to_string();
    let Some(data) = callback.data else {
        return;
    };
    let reply = manager
        .handle_callback(platform, &chat_id, &callback.from.id.to_string(), &data)
        .await;
    let _ = client
        .post(format!("{base}/bot{token}/answerCallbackQuery"))
        .json(&json!({ "callback_query_id": callback.id }))
        .send()
        .await;
    if let Some(reply) = reply {
        let _ = send_message(client, base, token, &chat_id, &reply).await;
    }
}

fn display_name(from: &From) -> String {
    if let Some(username) = from.username.as_deref().filter(|value| !value.is_empty()) {
        return username.to_string();
    }
    if let Some(first_name) = from.first_name.as_deref().filter(|value| !value.is_empty()) {
        return first_name.to_string();
    }
    from.id.to_string()
}

pub async fn send_message(
    client: &reqwest::Client,
    base: &str,
    token: &str,
    chat_id: &str,
    outgoing: &Outgoing,
) -> Result<(), String> {
    let chunks = split_chunks(&outgoing.text, MAX_CHUNK_CHARS);
    let total = chunks.len();
    for (index, chunk) in chunks.into_iter().enumerate() {
        let mut body = json!({
            "chat_id": chat_id,
            "text": chunk,
            "disable_web_page_preview": true,
        });
        if index + 1 == total && !outgoing.buttons.is_empty() {
            let row = outgoing
                .buttons
                .iter()
                .map(|button| json!({ "text": button.label, "callback_data": button.data }))
                .collect::<Vec<Value>>();
            body["reply_markup"] = json!({ "inline_keyboard": [row] });
        }
        let response = client
            .post(format!("{base}/bot{token}/sendMessage"))
            .json(&body)
            .send()
            .await
            .map_err(|error| error.to_string())?;
        if !response.status().is_success() {
            let text = response.text().await.unwrap_or_default();
            return Err(format!(
                "Telegram 拒绝消息：{}",
                text.chars().take(300).collect::<String>()
            ));
        }
    }
    Ok(())
}

fn split_chunks(text: &str, limit: usize) -> Vec<String> {
    if text.chars().count() <= limit {
        return vec![text.to_string()];
    }
    let mut chunks = Vec::new();
    let mut current = String::new();
    for ch in text.chars() {
        if current.chars().count() >= limit {
            chunks.push(std::mem::take(&mut current));
        }
        current.push(ch);
    }
    if !current.is_empty() {
        chunks.push(current);
    }
    chunks
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn long_answers_are_split_without_losing_text() {
        let text = "a".repeat(MAX_CHUNK_CHARS + 10);
        let chunks = split_chunks(&text, MAX_CHUNK_CHARS);
        assert_eq!(chunks.len(), 2);
        assert_eq!(chunks.concat(), text);
    }

    #[test]
    fn short_answers_stay_one_message() {
        assert_eq!(split_chunks("hello", 10), vec!["hello".to_string()]);
    }
}
