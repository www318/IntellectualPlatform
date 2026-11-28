//! IPX MCP reference server — Rust.
//!
//! Implements the IPX MCP Tool Protocol v1:
//!   - JSON-RPC 2.0 over Streamable HTTP (POST /mcp)
//!   - HMAC identity context `ipx-mcp-context-v1`
//!   - the shared `crm_customer_lookup` tool
//!
//! Run:
//!   IPX_INTERNAL_HMAC_SECRET=dev-secret IPX_MCP_PORT=8204 cargo run --release
//!
//! The HTTP layer is a minimal HTTP/1.1 implementation on top of `std::net`
//! so the reference stays dependency-light and readable.

use std::collections::HashMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::time::{SystemTime, UNIX_EPOCH};

use hmac::{Hmac, Mac};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

const SIGNATURE_VERSION: &str = "ipx-mcp-context-v1";
const PROTOCOL_VERSIONS: [&str; 3] = ["2025-11-25", "2025-06-18", "2025-03-26"];
const MAX_BODY_BYTES: usize = 2 * 1024 * 1024;
const CLOCK_SKEW_SECONDS: i64 = 300;

const ERR_PARSE: i64 = -32700;
const ERR_INVALID_REQUEST: i64 = -32600;
const ERR_METHOD_NOT_FOUND: i64 = -32601;
const ERR_INVALID_PARAMS: i64 = -32602;
const ERR_INTERNAL: i64 = -32603;
const ERR_UNAUTHORIZED: i64 = -32001;
const ERR_TOOL_NOT_FOUND: i64 = -32002;
const AUTH_MODE_HMAC: &str = "hmac";
const AUTH_MODE_BEARER: &str = "bearer";

const TOOL_NAME: &str = "crm_customer_lookup";
// The second tool of the reference chain: it consumes the output of the first
// one, which is what the orchestrator dependency handling is verified against.
const REPORT_TOOL_NAME: &str = "crm_customer_report";

type HmacSha256 = Hmac<Sha256>;

struct RpcError {
    code: i64,
    message: String,
    http_status: u16,
}

impl RpcError {
    fn new(code: i64, message: impl Into<String>) -> Self {
        RpcError { code, message: message.into(), http_status: 200 }
    }

    fn with_status(code: i64, message: impl Into<String>, status: u16) -> Self {
        RpcError { code, message: message.into(), http_status: status }
    }
}

/// The authentication mode of this server.
fn auth_mode() -> &'static str {
    match std::env::var("IPX_MCP_AUTH_MODE") {
        Ok(value) => match value.trim().to_lowercase().as_str() {
            AUTH_MODE_BEARER => AUTH_MODE_BEARER,
            AUTH_MODE_HMAC => AUTH_MODE_HMAC,
            _ => "unknown",
        },
        Err(_) => AUTH_MODE_HMAC,
    }
}

fn tool_schema() -> Value {
    json!({
        "type": "object",
        "properties": { "customer_id": { "type": "string" } },
        "required": ["customer_id"],
        "additionalProperties": false
    })
}

fn report_tool_schema() -> Value {
    json!({
        "type": "object",
        "properties": { "customer_id": { "type": "string" }, "level": { "type": "string" } },
        "required": ["customer_id", "level"],
        "additionalProperties": false
    })
}

fn build_report(arguments: &Value) -> Result<Value, RpcError> {
    let object = arguments
        .as_object()
        .ok_or_else(|| RpcError::new(ERR_INVALID_PARAMS, "arguments must be an object"))?;
    for name in ["customer_id", "level"] {
        if !object.contains_key(name) {
            return Err(RpcError::new(ERR_INVALID_PARAMS, format!("missing required argument: {name}")));
        }
    }
    for key in object.keys() {
        if key != "customer_id" && key != "level" {
            return Err(RpcError::new(ERR_INVALID_PARAMS, format!("unexpected argument: {key}")));
        }
    }
    let level = object.get("level").and_then(Value::as_str).unwrap_or("");
    if !matches!(level, "VIP" | "NORMAL" | "UNKNOWN") {
        return Err(RpcError::new(ERR_INVALID_PARAMS, "level must be VIP, NORMAL or UNKNOWN"));
    }
    let customer_id = object.get("customer_id").and_then(Value::as_str).unwrap_or("").trim();
    Ok(json!({
        "customer_id": customer_id,
        "level": level,
        "report": format!("客户 {customer_id} 等级 {level}，经营分析报告已生成")
    }))
}

fn lookup_customer(arguments: &Value) -> Result<Value, RpcError> {
    let object = arguments
        .as_object()
        .ok_or_else(|| RpcError::new(ERR_INVALID_PARAMS, "arguments must be an object"))?;
    let customer_id = object
        .get("customer_id")
        .ok_or_else(|| RpcError::new(ERR_INVALID_PARAMS, "missing required argument: customer_id"))?;
    let customer_id = customer_id
        .as_str()
        .ok_or_else(|| RpcError::new(ERR_INVALID_PARAMS, "argument customer_id must be a string"))?;
    for key in object.keys() {
        if key != "customer_id" {
            return Err(RpcError::new(ERR_INVALID_PARAMS, format!("unexpected argument: {key}")));
        }
    }
    let trimmed = customer_id.trim();
    if trimmed.is_empty() {
        return Err(RpcError::new(ERR_INVALID_PARAMS, "customer_id must not be blank"));
    }
    let (name, level) = match trimmed {
        "C-10086" => ("张三", "VIP"),
        "C-10087" => ("李四", "NORMAL"),
        _ => ("未知客户", "UNKNOWN"),
    };
    Ok(json!({ "customer_id": trimmed, "name": name, "level": level }))
}

fn canonical_context(
    tenant_id: &str,
    user_id: &str,
    agent_id: &str,
    approval_id: &str,
    timestamp: &str,
    nonce: &str,
    method: &str,
    path: &str,
    body: &[u8],
) -> String {
    let body_hash = format!("{:x}", Sha256::digest(body));
    [
        SIGNATURE_VERSION,
        tenant_id,
        user_id,
        agent_id,
        approval_id,
        timestamp,
        nonce,
        &method.to_uppercase(),
        path,
        &body_hash,
    ]
    .join("\n")
}

fn sign(secret: &str, context: &str) -> String {
    let mut mac = HmacSha256::new_from_slice(secret.as_bytes()).expect("hmac accepts any key length");
    mac.update(context.as_bytes());
    format!("{:x}", mac.finalize().into_bytes())
}

fn now_seconds() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0)
}

fn verify_identity(headers: &HashMap<String, String>, method: &str, path: &str, body: &[u8]) -> Result<(), RpcError> {
    let get = |name: &str| headers.get(&name.to_lowercase()).cloned().unwrap_or_default();
    if get("x-ipx-signature-version") != SIGNATURE_VERSION {
        return Err(RpcError::new(
            ERR_UNAUTHORIZED,
            format!("unsupported signature version, expected {SIGNATURE_VERSION}"),
        ));
    }
    let tenant_id = get("x-ipx-tenant-id");
    let user_id = get("x-ipx-user-id");
    let agent_id = get("x-ipx-agent-id");
    let approval_id = get("x-ipx-approval-id");
    let timestamp = get("x-ipx-timestamp");
    let nonce = get("x-ipx-nonce");
    let signature = get("x-ipx-signature").trim().to_lowercase();

    for value in [&tenant_id, &user_id, &agent_id, &timestamp, &nonce] {
        if value.trim().is_empty() {
            return Err(RpcError::new(ERR_UNAUTHORIZED, "missing identity context"));
        }
    }
    let parsed: i64 = timestamp
        .parse()
        .map_err(|_| RpcError::new(ERR_UNAUTHORIZED, "invalid timestamp"))?;
    if (now_seconds() - parsed).abs() > CLOCK_SKEW_SECONDS {
        return Err(RpcError::new(ERR_UNAUTHORIZED, "request timestamp outside the allowed window"));
    }
    let secret = std::env::var("IPX_INTERNAL_HMAC_SECRET").unwrap_or_default();
    let expected = sign(
        &secret,
        &canonical_context(&tenant_id, &user_id, &agent_id, &approval_id, &timestamp, &nonce, method, path, body),
    );
    if expected != signature {
        return Err(RpcError::new(ERR_UNAUTHORIZED, "invalid internal signature"));
    }
    Ok(())
}

/// Validate a plain bearer token, used by enterprise facing tool servers.
fn verify_bearer(headers: &HashMap<String, String>) -> Result<(), RpcError> {
    let expected = std::env::var("IPX_MCP_EXAMPLE_TOKEN").unwrap_or_default();
    if expected.is_empty() {
        return Err(RpcError::new(ERR_UNAUTHORIZED, "IPX_MCP_EXAMPLE_TOKEN is not configured"));
    }
    let header = headers.get("authorization").cloned().unwrap_or_default();
    let lowered = header.to_lowercase();
    if !lowered.starts_with("bearer ") {
        return Err(RpcError::new(ERR_UNAUTHORIZED, "missing bearer token"));
    }
    let supplied = header[7..].trim().to_string();
    if supplied.len() != expected.len() {
        return Err(RpcError::new(ERR_UNAUTHORIZED, "invalid bearer token"));
    }
    // Constant time comparison on the raw bytes.
    let mut difference = 0u8;
    for (left, right) in supplied.bytes().zip(expected.bytes()) {
        difference |= left ^ right;
    }
    if difference != 0 {
        return Err(RpcError::new(ERR_UNAUTHORIZED, "invalid bearer token"));
    }
    Ok(())
}

/// The MCP transport requires the client to accept both content types.
fn check_accept(headers: &HashMap<String, String>) -> Result<(), RpcError> {
    let accept = headers.get("accept").cloned().unwrap_or_default().to_lowercase();
    if !accept.contains("application/json") || !accept.contains("text/event-stream") {
        return Err(RpcError::with_status(
            ERR_INVALID_REQUEST,
            "Accept must include application/json and text/event-stream",
            406,
        ));
    }
    Ok(())
}

/// A protocol version the server does not implement must be refused.
fn check_protocol_version(headers: &HashMap<String, String>) -> Result<(), RpcError> {
    let version = headers.get("mcp-protocol-version").cloned().unwrap_or_default();
    let version = version.trim();
    if !version.is_empty() && !PROTOCOL_VERSIONS.contains(&version) {
        return Err(RpcError::new(
            ERR_INVALID_PARAMS,
            format!("unsupported MCP protocol version: {version}"),
        ));
    }
    Ok(())
}

/// Authenticate a request according to the configured mode. The HMAC mode is
/// the platform internal contract and must not be weakened.
fn authenticate(
    headers: &HashMap<String, String>,
    method: &str,
    path: &str,
    body: &[u8],
) -> Result<(), RpcError> {
    match auth_mode() {
        AUTH_MODE_BEARER => verify_bearer(headers),
        AUTH_MODE_HMAC => verify_identity(headers, method, path, body),
        other => Err(RpcError::new(ERR_UNAUTHORIZED, format!("unsupported auth mode: {other}"))),
    }
}

fn handle_rpc(message: &Value) -> Result<Value, RpcError> {
    let object = message
        .as_object()
        .ok_or_else(|| RpcError::new(ERR_INVALID_REQUEST, "request must be a JSON-RPC object"))?;
    if object.get("jsonrpc").and_then(Value::as_str) != Some("2.0") {
        return Err(RpcError::new(ERR_INVALID_REQUEST, "invalid JSON-RPC envelope"));
    }
    let method = object
        .get("method")
        .and_then(Value::as_str)
        .ok_or_else(|| RpcError::new(ERR_INVALID_REQUEST, "invalid JSON-RPC envelope"))?;
    let params = object.get("params").cloned().unwrap_or_else(|| json!({}));
    if !params.is_object() && !params.is_null() {
        return Err(RpcError::new(ERR_INVALID_PARAMS, "params must be an object"));
    }
    let params = if params.is_null() { json!({}) } else { params };

    match method {
        "initialize" => {
            let requested = params
                .get("protocolVersion")
                .and_then(Value::as_str)
                .unwrap_or(PROTOCOL_VERSIONS[0]);
            if !PROTOCOL_VERSIONS.contains(&requested) {
                return Err(RpcError::new(ERR_INVALID_PARAMS, "unsupported MCP protocol version"));
            }
            Ok(json!({
                "protocolVersion": requested,
                "capabilities": { "tools": { "listChanged": false } },
                "serverInfo": { "name": "ipx-mcp-reference-rust", "version": "1.0.0" }
            }))
        }
        "ping" => Ok(json!({})),
        "tools/list" => Ok(json!({
            "tools": [
                {
                    "name": TOOL_NAME,
                    "description": "查询企业 CRM 客户信息",
                    "inputSchema": tool_schema()
                },
                {
                    "name": REPORT_TOOL_NAME,
                    "description": "根据客户等级生成经营分析报告",
                    "inputSchema": report_tool_schema()
                }
            ]
        })),
        "tools/call" => {
            let name = params.get("name").and_then(Value::as_str).unwrap_or("");
            if name != TOOL_NAME && name != REPORT_TOOL_NAME {
                return Err(RpcError::new(ERR_TOOL_NOT_FOUND, format!("unknown tool: {name}")));
            }
            let arguments = params.get("arguments").cloned().unwrap_or_else(|| json!({}));
            if name == REPORT_TOOL_NAME {
                let report = build_report(&arguments)?;
                let summary = report["report"].as_str().unwrap_or("").to_string();
                return Ok(json!({
                    "content": [{ "type": "text", "text": summary }],
                    "structuredContent": report,
                    "isError": false
                }));
            }
            let record = lookup_customer(&arguments)?;
            let summary = format!(
                "客户 {} 姓名 {} 等级 {}",
                record["customer_id"].as_str().unwrap_or(""),
                record["name"].as_str().unwrap_or(""),
                record["level"].as_str().unwrap_or("")
            );
            Ok(json!({
                "content": [{ "type": "text", "text": summary }],
                "structuredContent": record,
                "isError": false
            }))
        }
        other => Err(RpcError::new(ERR_METHOD_NOT_FOUND, format!("unknown method: {other}"))),
    }
}

fn write_response(stream: &mut TcpStream, status: &str, payload: &Value) {
    let body = payload.to_string();
    let head = format!(
        "HTTP/1.1 {status}\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        body.len()
    );
    let _ = stream.write_all(head.as_bytes());
    let _ = stream.write_all(body.as_bytes());
    let _ = stream.flush();
}

fn read_request(stream: &mut TcpStream) -> Option<(String, String, HashMap<String, String>, Vec<u8>)> {
    let mut reader = BufReader::new(stream.try_clone().ok()?);
    let mut request_line = String::new();
    if reader.read_line(&mut request_line).ok()? == 0 {
        return None;
    }
    let mut parts = request_line.split_whitespace();
    let method = parts.next()?.to_string();
    let path = parts.next()?.to_string();
    let mut headers = HashMap::new();
    loop {
        let mut line = String::new();
        if reader.read_line(&mut line).ok()? == 0 {
            break;
        }
        let trimmed = line.trim_end();
        if trimmed.is_empty() {
            break;
        }
        if let Some((name, value)) = trimmed.split_once(':') {
            headers.insert(name.trim().to_lowercase(), value.trim().to_string());
        }
    }
    let length: usize = headers.get("content-length").and_then(|v| v.parse().ok()).unwrap_or(0);
    let mut body = vec![0u8; length.min(MAX_BODY_BYTES)];
    if !body.is_empty() {
        reader.read_exact(&mut body).ok()?;
    }
    Some((method, path, headers, body))
}

fn handle_connection(stream: TcpStream) {
    let _ = stream.set_nodelay(true);
    let mut stream = stream;
    let Some((method, path, headers, body)) = read_request(&mut stream) else {
        return;
    };
    let route = path.split('?').next().unwrap_or("/");

    if method == "GET" && route == "/health" {
        write_response(
            &mut stream,
            "200 OK",
            &json!({
                "status": "ok",
                "service": "ipx-mcp-reference-rust",
                "protocol": SIGNATURE_VERSION,
                "auth_mode": auth_mode(),
                "timestamp": now_seconds()
            }),
        );
        return;
    }
    if method != "POST" || route != "/mcp" {
        write_response(&mut stream, "404 Not Found", &json!({ "error": "not found" }));
        return;
    }
    if let Err(error) = check_accept(&headers) {
        write_response(
            &mut stream,
            if error.http_status == 406 { "406 Not Acceptable" } else { "200 OK" },
            &json!({ "jsonrpc": "2.0", "error": { "code": error.code, "message": error.message } }),
        );
        return;
    }
    if let Err(error) = check_protocol_version(&headers) {
        write_response(
            &mut stream,
            "200 OK",
            &json!({ "jsonrpc": "2.0", "error": { "code": error.code, "message": error.message } }),
        );
        return;
    }
    let secret = std::env::var("IPX_INTERNAL_HMAC_SECRET").unwrap_or_default();
    if auth_mode() == AUTH_MODE_HMAC && secret.is_empty() {
        write_response(
            &mut stream,
            "200 OK",
            &json!({ "jsonrpc": "2.0", "error": { "code": ERR_INTERNAL, "message": "IPX_INTERNAL_HMAC_SECRET is not configured" } }),
        );
        return;
    }
    if let Err(error) = authenticate(&headers, &method, route, &body) {
        write_response(
            &mut stream,
            "200 OK",
            &json!({ "jsonrpc": "2.0", "error": { "code": error.code, "message": error.message } }),
        );
        return;
    }
    let message: Value = match serde_json::from_slice(&body) {
        Ok(value) => value,
        Err(_) => {
            write_response(
                &mut stream,
                "200 OK",
                &json!({ "jsonrpc": "2.0", "error": { "code": ERR_PARSE, "message": "request body is not valid JSON" } }),
            );
            return;
        }
    };
    let request_id = message.get("id").cloned().unwrap_or(Value::Null);
    let method_name = message.get("method").and_then(Value::as_str).unwrap_or("");
    if method_name.starts_with("notifications/") {
        let _ = stream.write_all(b"HTTP/1.1 202 Accepted\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
        let _ = stream.flush();
        return;
    }
    match handle_rpc(&message) {
        Ok(result) => write_response(&mut stream, "200 OK", &json!({ "jsonrpc": "2.0", "id": request_id, "result": result })),
        Err(error) => write_response(
            &mut stream,
            "200 OK",
            &json!({ "jsonrpc": "2.0", "id": request_id, "error": { "code": error.code, "message": error.message } }),
        ),
    }
}

fn main() {
    let port: u16 = std::env::var("IPX_MCP_PORT").ok().and_then(|v| v.parse().ok()).unwrap_or(8204);
    let listener = TcpListener::bind(("127.0.0.1", port)).expect("bind");
    eprintln!("ipx-mcp-reference-rust listening on 127.0.0.1:{port}");
    for incoming in listener.incoming() {
        if let Ok(stream) = incoming {
            std::thread::spawn(move || handle_connection(stream));
        }
    }
}
