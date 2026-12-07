//! 设备通道的帧格式。
//!
//! 与服务端 `services/device_gateway/protocol.py` 一一对应。这里刻意手写解析而
//! 不是给每个帧派生一次 `Deserialize`：服务端可能给同一类帧加字段，旧客户端要
//! 能继续工作，而不是因为多了一个键就整条连接断掉。

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use thiserror::Error;

pub const HELLO: &str = "hello";
pub const HELLO_OK: &str = "hello_ok";
pub const HELLO_REJECTED: &str = "hello_rejected";
pub const INVOKE: &str = "invoke";
pub const RESULT: &str = "result";
pub const PING: &str = "ping";
pub const PONG: &str = "pong";
pub const CATALOG: &str = "catalog";
pub const CATALOG_OK: &str = "catalog_ok";
pub const CATALOG_REJECTED: &str = "catalog_rejected";

/// 握手能力位：声明后才能发送 catalog 帧。
pub const LOCAL_MCP_CATALOG_FEATURE: &str = "local_mcp_catalog";

/// 与服务端 `MAX_FRAME_BYTES` 相同：超限的帧直接判错，不尝试解析。
pub const MAX_FRAME_BYTES: usize = 2_000_000;

fn default_schema() -> Value {
    json!({"type": "object"})
}

fn default_risk() -> String {
    "MEDIUM".to_string()
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct CatalogTool {
    pub remote_name: String,
    #[serde(default)]
    pub name: Option<String>,
    #[serde(default)]
    pub description: String,
    #[serde(default = "default_schema")]
    pub input_schema: Value,
    #[serde(default = "default_risk")]
    pub risk_level: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct CatalogService {
    pub local_service_id: String,
    #[serde(default)]
    pub tools: Vec<CatalogTool>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct CatalogPayload {
    pub revision: u64,
    #[serde(default)]
    pub services: Vec<CatalogService>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct InvokeRoute {
    pub device_id: String,
    pub local_service_id: String,
    pub remote_name: String,
    pub revision: u64,
    pub schema_digest: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ServerFrame {
    HelloOk {
        device_id: String,
        capabilities: Vec<String>,
        features: Vec<String>,
    },
    HelloRejected {
        reason: String,
    },
    Invoke {
        request_id: String,
        tool: String,
        arguments: Value,
        deadline_ms: Option<u64>,
        route: Option<InvokeRoute>,
        execution_context: Option<Value>,
    },
    CatalogOk {
        revision: u64,
        added: Vec<String>,
        updated: Vec<String>,
        unchanged: Vec<String>,
        removed: Vec<String>,
    },
    CatalogRejected {
        code: String,
        reason: String,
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
                features: strings(&value, "features"),
            },
            HELLO_REJECTED => Self::HelloRejected {
                reason: text(&value, "reason"),
            },
            INVOKE => Self::Invoke {
                request_id: required_text(&value, "request_id")?,
                tool: required_text(&value, "tool")?,
                arguments: value.get("arguments").cloned().unwrap_or_else(|| json!({})),
                deadline_ms: value.get("deadline_ms").and_then(Value::as_u64),
                route: parse_route(value.get("route")),
                execution_context: value.get("execution_context").cloned(),
            },
            CATALOG_OK => Self::CatalogOk {
                revision: value.get("revision").and_then(Value::as_u64).unwrap_or(0),
                added: strings(&value, "added"),
                updated: strings(&value, "updated"),
                unchanged: strings(&value, "unchanged"),
                removed: strings(&value, "removed"),
            },
            CATALOG_REJECTED => Self::CatalogRejected {
                code: text(&value, "code"),
                reason: text(&value, "reason"),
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
        "features": [LOCAL_MCP_CATALOG_FEATURE],
    })
}

pub fn catalog(payload: &CatalogPayload) -> Value {
    json!({
        "type": CATALOG,
        "catalog": payload,
    })
}

/// 与服务端 `device_catalog._tool_name` 相同的派生规则，保证设备声明的能力名
/// 与服务端登记的工具名一致。服务端仍会做唯一性校验。
pub fn catalog_tool_name(device_id: &str, service_id: &str, remote_name: &str) -> String {
    let short: String = device_id.chars().take(8).collect();
    let raw = format!("device_{short}_{service_id}_{remote_name}").to_lowercase();
    let mut cleaned = String::new();
    for ch in raw.chars() {
        let mapped = if ch.is_ascii_alphanumeric() || ch == '_' || ch == '-' { ch } else { '_' };
        if mapped == '_' && cleaned.ends_with('_') {
            continue;
        }
        cleaned.push(mapped);
    }
    cleaned = cleaned.trim_matches('_').to_string();
    if cleaned.is_empty() || !cleaned.chars().next().is_some_and(|ch| ch.is_ascii_alphabetic()) {
        cleaned = format!("device_{cleaned}");
    }
    cleaned.chars().take(120).collect()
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

fn parse_route(raw: Option<&Value>) -> Option<InvokeRoute> {
    let route = raw?.as_object()?;
    Some(InvokeRoute {
        device_id: route.get("device_id")?.as_str()?.to_string(),
        local_service_id: route.get("local_service_id")?.as_str()?.to_string(),
        remote_name: route.get("remote_name")?.as_str()?.to_string(),
        revision: route.get("revision").and_then(Value::as_u64).unwrap_or(0),
        schema_digest: route
            .get("schema_digest")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string(),
    })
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
                features: vec![],
            }
        );
    }

    #[test]
    fn parses_catalog_ack_and_rejection() {        let ok = ServerFrame::parse(
            r#"{"type":"catalog_ok","revision":3,"added":["a"],"updated":[],"unchanged":["b"],"removed":["c"]}"#,
        )
        .unwrap();
        assert_eq!(
            ok,
            ServerFrame::CatalogOk {
                revision: 3,
                added: vec!["a".into()],
                updated: vec![],
                unchanged: vec!["b".into()],
                removed: vec!["c".into()],
            }
        );
        let rejected = ServerFrame::parse(
            r#"{"type":"catalog_rejected","code":"STALE_REVISION","reason":"older"}"#,
        )
        .unwrap();
        assert_eq!(
            rejected,
            ServerFrame::CatalogRejected {
                code: "STALE_REVISION".into(),
                reason: "older".into(),
            }
        );
    }

    #[test]
    fn hello_declares_catalog_feature_and_encodes_payload() {
        let frame = hello("t1", "d1", "tok", "/tmp", "macos", &[]);
        assert_eq!(frame["features"], json!([LOCAL_MCP_CATALOG_FEATURE]));
        let payload = CatalogPayload {
            revision: 2,
            services: vec![CatalogService {
                local_service_id: "files".into(),
                tools: vec![CatalogTool {
                    remote_name: "read_file".into(),
                    name: Some("Read file".into()),
                    description: "read".into(),
                    input_schema: json!({"type": "object"}),
                    risk_level: "LOW".into(),
                }],
            }],
        };
        let encoded = catalog(&payload);
        assert_eq!(encoded["type"], json!(CATALOG));
        assert_eq!(encoded["catalog"]["revision"], json!(2));
        assert_eq!(
            encoded["catalog"]["services"][0]["tools"][0]["remote_name"],
            json!("read_file")
        );
        assert_eq!(
            catalog_tool_name("12345678-abcd", "files", "read_file"),
            "device_12345678_files_read_file"
        );
        assert_eq!(
            catalog_tool_name("12345678-abcd", "files", "../escape"),
            "device_12345678_files_escape"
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
                route,
                execution_context,
            } => {
                assert_eq!(request_id, "r1");
                assert_eq!(tool, "local_list_dir");
                assert_eq!(arguments, json!({}));
                assert_eq!(deadline_ms, None);
                assert!(route.is_none());
                assert!(execution_context.is_none());
            }
            other => panic!("unexpected frame: {other:?}"),
        }
    }

    #[test]
    fn parses_catalog_route_on_invoke() {
        let frame = ServerFrame::parse(
            r#"{"type":"invoke","request_id":"r2","tool":"device_abc_files_read",
                "arguments":{"path":"/tmp/a"},"route":{"device_id":"d1",
                "local_service_id":"files","remote_name":"read_file","revision":4,
                "schema_digest":"digest"}}"#,
        )
        .unwrap();
        match frame {
            ServerFrame::Invoke { route: Some(route), .. } => {
                assert_eq!(route.device_id, "d1");
                assert_eq!(route.local_service_id, "files");
                assert_eq!(route.remote_name, "read_file");
                assert_eq!(route.revision, 4);
                assert_eq!(route.schema_digest, "digest");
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
