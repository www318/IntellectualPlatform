//! 本地 MCP stdio 的 JSON-RPC 编解码。
//!
//! 只实现本项目需要的最小子集：请求、通知、响应与错误映射。stdout 按行分隔，
//! 超长行直接判错，避免一个坏服务把内存吃满。

use serde::Serialize;
use serde_json::{json, Value};
use thiserror::Error;

pub const JSONRPC_VERSION: &str = "2.0";
pub const MAX_MESSAGE_BYTES: usize = 1_048_576;

#[derive(Debug, Error, PartialEq, Eq)]
pub enum ProtocolError {
    #[error("MCP message exceeds the {MAX_MESSAGE_BYTES} byte limit")]
    TooLarge,
    #[error("MCP message is not valid json: {0}")]
    NotJson(String),
    #[error("MCP response is missing the '{0}' field")]
    MissingField(&'static str),
    #[error("MCP server returned error {code}: {message}")]
    Remote { code: i64, message: String },
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct RemoteError {
    pub code: i64,
    pub message: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Response {
    pub id: Option<Value>,
    pub result: Value,
    pub error: Option<RemoteError>,
}

pub fn request(id: u64, method: &str, params: Value) -> String {
    json!({
        "jsonrpc": JSONRPC_VERSION,
        "id": id,
        "method": method,
        "params": params,
    })
    .to_string()
}

pub fn notification(method: &str, params: Value) -> String {
    json!({
        "jsonrpc": JSONRPC_VERSION,
        "method": method,
        "params": params,
    })
    .to_string()
}

pub fn parse_response(raw: &str) -> Result<Response, ProtocolError> {
    if raw.len() > MAX_MESSAGE_BYTES {
        return Err(ProtocolError::TooLarge);
    }
    let value: Value =
        serde_json::from_str(raw).map_err(|error| ProtocolError::NotJson(error.to_string()))?;
    if !value.is_object() {
        return Err(ProtocolError::MissingField("jsonrpc"));
    }
    let error = match value.get("error") {
        Some(Value::Null) | None => None,
        Some(Value::Object(item)) => Some(RemoteError {
            code: item.get("code").and_then(Value::as_i64).unwrap_or(-1),
            message: item
                .get("message")
                .and_then(Value::as_str)
                .unwrap_or("unknown MCP error")
                .to_string(),
        }),
        Some(other) => {
            return Err(ProtocolError::NotJson(format!(
                "error must be an object, got {other}"
            )))
        }
    };
    Ok(Response {
        id: value.get("id").cloned(),
        result: value.get("result").cloned().unwrap_or(Value::Null),
        error,
    })
}

/// 增量按行切分 stdout，支持一条消息跨多个 chunk。
#[derive(Debug, Default)]
pub struct LineDecoder {
    buffer: Vec<u8>,
}

impl LineDecoder {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn push(&mut self, chunk: &[u8]) -> Result<Vec<String>, ProtocolError> {
        self.buffer.extend_from_slice(chunk);
        if self.buffer.len() > MAX_MESSAGE_BYTES {
            self.buffer.clear();
            return Err(ProtocolError::TooLarge);
        }
        let mut lines = Vec::new();
        while let Some(index) = self.buffer.iter().position(|byte| *byte == b'\n') {
            let raw: Vec<u8> = self.buffer.drain(..=index).collect();
            let text = String::from_utf8_lossy(&raw);
            let trimmed = text.trim();
            if !trimmed.is_empty() {
                lines.push(trimmed.to_string());
            }
        }
        Ok(lines)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn request_and_notification_are_json_rpc() {
        let text = request(7, "tools/list", json!({}));
        let value: Value = serde_json::from_str(&text).unwrap();
        assert_eq!(value["jsonrpc"], "2.0");
        assert_eq!(value["id"], 7);
        assert_eq!(value["method"], "tools/list");

        let note: Value = serde_json::from_str(&notification("notifications/initialized", json!({}))).unwrap();
        assert!(note.get("id").is_none());
    }

    #[test]
    fn response_maps_remote_error() {
        let response = parse_response(
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":"no such tool"}}"#,
        )
        .unwrap();
        assert_eq!(response.error.unwrap().code, -32601);
    }

    #[test]
    fn response_rejects_invalid_json() {
        assert!(matches!(parse_response("not json"), Err(ProtocolError::NotJson(_))));
    }

    #[test]
    fn decoder_handles_partial_lines_and_skips_blank_lines() {
        let mut decoder = LineDecoder::new();
        assert!(decoder.push(b"{\"id\":1").unwrap().is_empty());
        let lines = decoder.push(b"}\n\n").unwrap();
        assert_eq!(lines, vec!["{\"id\":1}".to_string()]);
    }

    #[test]
    fn decoder_rejects_oversized_buffer() {
        let mut decoder = LineDecoder::new();
        let chunk = vec![b'a'; MAX_MESSAGE_BYTES + 1];
        assert!(matches!(decoder.push(&chunk), Err(ProtocolError::TooLarge)));
    }
}
