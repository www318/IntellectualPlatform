//! 设备通道的帧格式。
//!
//! 与服务端 `services/device_gateway/protocol.py` 一一对应。这里刻意手写解析而
//! 不是给每个帧派生一次 `Deserialize`：服务端可能给同一类帧加字段，旧客户端要
//! 能继续工作，而不是因为多了一个键就整条连接断掉。

use serde_json::{json, Value};
use thiserror::Error;

pub const HELLO: &str = "hello";
pub const HELLO_OK: &str = "hello_ok";
pub const HELLO_REJECTED: &str = "hello_rejected";
pub const INVOKE: &str = "invoke";
pub const RESULT: &str = "result";
pub const PING: &str = "ping";
pub const PONG: &str = "pong";

/// 与服务端 `MAX_FRAME_BYTES` 相同：超限的帧直接判错，不尝试解析。
pub const MAX_FRAME_BYTES: usize = 2_000_000;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ServerFrame {
    HelloOk {
        device_id: String,
        capabilities: Vec<String>,
    },
    HelloRejected {
        reason: String,
    },
    Invoke {
        request_id: String,
        tool: String,
        arguments: Value,
        deadline_ms: Option<u64>,
    },
    Ping,
    Pong,
    /// 服务端新增了本客户端还不认识的帧：忽略即可，不要断开连接。
    Unknown(String),
}

#[derive(Debug, Error, PartialEq, Eq)]
pub enum FrameError {
    #[error("frame exceeds the {MAX_FRAME_BYTES} byte limit")]
    TooLarge,
    #[error("frame is not valid json: {0}")]
    NotJson(String),
    #[error("frame must be an object with a string type")]
    MissingType,
    #[error("frame is missing the '{0}' field")]
    MissingField(&'static str),
}

impl ServerFrame {
    pub fn parse(raw: &str) -> Result<Self, FrameError> {
        if raw.len() > MAX_FRAME_BYTES {
            return Err(FrameError::TooLarge);
        }
        let value: Value =
            serde_json::from_str(raw).map_err(|error| FrameError::NotJson(error.to_string()))?;
        let kind = value
            .get("type")
            .and_then(Value::as_str)
            .ok_or(FrameError::MissingType)?;
        Ok(match kind {
            HELLO_OK => Self::HelloOk {
                device_id: text(&value, "device_id"),
                capabilities: strings(&value, "capabilities"),
            },
            HELLO_REJECTED => Self::HelloRejected {
                reason: text(&value, "reason"),
            },
            INVOKE => Self::Invoke {
                request_id: required_text(&value, "request_id")?,
                tool: required_text(&value, "tool")?,
                arguments: value.get("arguments").cloned().unwrap_or_else(|| json!({})),
                deadline_ms: value.get("deadline_ms").and_then(Value::as_u64),
            },
            PING => Self::Ping,
            PONG => Self::Pong,
            other => Self::Unknown(other.to_string()),
        })
    }
}

/// 设备发起的握手。
pub fn hello(
    tenant_id: &str,
    device_id: &str,
    token: &str,
    workspace: &str,
    platform: &str,
    capabilities: &[String],
) -> Value {
    json!({
        "type": HELLO,
        "tenant": tenant_id,
        "device_id": device_id,
        "token": token,
        "workspace": workspace,
        "platform": platform,
        "capabilities": capabilities,
    })
}

pub fn result_ok(request_id: &str, result: &Value, elapsed_ms: u64) -> Value {
    json!({
        "type": RESULT,
        "request_id": request_id,
        "ok": true,
        "result": result,
        "elapsed_ms": elapsed_ms,
    })
}

pub fn result_error(request_id: &str, error: &str, elapsed_ms: u64) -> Value {
    json!({
        "type": RESULT,
        "request_id": request_id,
        "ok": false,
        "error": error,
        "elapsed_ms": elapsed_ms,
    })
}

pub fn ping() -> Value {
    json!({ "type": PING })
}

pub fn pong() -> Value {
    json!({ "type": PONG })
}

fn text(value: &Value, key: &str) -> String {
    value
        .get(key)
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string()
}

fn required_text(value: &Value, key: &'static str) -> Result<String, FrameError> {
    value
        .get(key)
        .and_then(Value::as_str)
        .filter(|item| !item.is_empty())
        .map(str::to_string)
        .ok_or(FrameError::MissingField(key))
}

fn strings(value: &Value, key: &str) -> Vec<String> {
    value
        .get(key)
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_hello_ok_and_ignores_extra_fields() {
        let frame = ServerFrame::parse(
            r#"{"type":"hello_ok","device_id":"d1","capabilities":["local_read_file"],"new_field":1}"#,
        )
        .unwrap();
        assert_eq!(
            frame,
            ServerFrame::HelloOk {
                device_id: "d1".into(),
                capabilities: vec!["local_read_file".into()],
            }
        );
    }

    #[test]
    fn parses_invoke_with_default_arguments() {
        let frame =
            ServerFrame::parse(r#"{"type":"invoke","request_id":"r1","tool":"local_list_dir"}"#)
                .unwrap();
        match frame {
            ServerFrame::Invoke {
                request_id,
                tool,
                arguments,
                deadline_ms,
            } => {
                assert_eq!(request_id, "r1");
                assert_eq!(tool, "local_list_dir");
                assert_eq!(arguments, json!({}));
                assert_eq!(deadline_ms, None);
            }
            other => panic!("unexpected frame: {other:?}"),
        }
    }

    #[test]
    fn rejects_frames_without_request_id() {
        let error =
            ServerFrame::parse(r#"{"type":"invoke","tool":"local_read_file"}"#).unwrap_err();
        assert_eq!(error, FrameError::MissingField("request_id"));
    }

    #[test]
    fn rejects_non_object_and_unknown_but_keeps_the_connection() {
        assert_eq!(
            ServerFrame::parse("[1,2,3]").unwrap_err(),
            FrameError::MissingType
        );
        assert_eq!(
            ServerFrame::parse(r#"{"type":"something_new"}"#).unwrap(),
            ServerFrame::Unknown("something_new".into())
        );
    }

    #[test]
    fn result_frames_carry_the_request_id() {
        let ok = result_ok("r1", &json!({"content": "hi"}), 12);
        assert_eq!(ok["ok"], json!(true));
        assert_eq!(ok["request_id"], json!("r1"));
        assert_eq!(ok["elapsed_ms"], json!(12));

        let failed = result_error("r1", "permission denied", 3);
        assert_eq!(failed["ok"], json!(false));
        assert_eq!(failed["error"], json!("permission denied"));
    }
}
