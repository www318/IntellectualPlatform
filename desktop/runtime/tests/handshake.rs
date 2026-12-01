//! 端到端的握手与工具调用：用一个真的 WebSocket 服务端替身跑完整条链路。
//!
//! 这里不 mock 协议层，是为了确保"发出去的是服务端认得的那几个键"。帧格式一旦
//! 漂移，这个测试会先失败，而不是等到真机联调。

use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use ipx_local_runtime::client::RuntimeEvent;
use ipx_local_runtime::{spawn_runtime, DeviceConfig};
use serde_json::{json, Value};
use tokio::net::TcpListener;
use tokio::sync::mpsc;
use tokio_tungstenite::tungstenite::Message;

fn text_of(message: &Message) -> Value {
    match message {
        Message::Text(text) => serde_json::from_str(text.as_str()).expect("frame is json"),
        other => panic!("expected a text frame, got {other:?}"),
    }
}

#[tokio::test]
async fn handshake_then_answer_read_and_list() {
    let dir = tempfile::tempdir().unwrap();
    std::fs::write(dir.path().join("notes.md"), "hello from the device").unwrap();

    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let gateway = format!("ws://{}/device/ws", listener.local_addr().unwrap());

    let server = tokio::spawn(async move {
        let (stream, _) = listener.accept().await.unwrap();
        let mut ws = tokio_tungstenite::accept_async(stream).await.unwrap();

        let hello = text_of(&ws.next().await.unwrap().unwrap());
        assert_eq!(hello["type"], json!("hello"));
        assert_eq!(hello["tenant"], json!("tenant-1"));
        assert_eq!(hello["device_id"], json!("device-1"));
        assert_eq!(
            hello["capabilities"],
            json!(["local_read_file", "local_list_dir"])
        );
        assert!(!hello["token"].as_str().unwrap().is_empty());

        ws.send(Message::Text(
            json!({
                "type": "hello_ok",
                "device_id": "device-1",
                // 服务端只授权了读文件：客户端应当以这个交集为准。
                "capabilities": ["local_read_file"],
            })
            .to_string(),
        ))
        .await
        .unwrap();

        // 1) 正常读取
        ws.send(Message::Text(
            json!({
                "type": "invoke",
                "request_id": "req-1",
                "tool": "local_read_file",
                "arguments": {"path": "notes.md"},
                "deadline_ms": 30000,
            })
            .to_string(),
        ))
        .await
        .unwrap();
        let read = text_of(&ws.next().await.unwrap().unwrap());
        assert_eq!(read["type"], json!("result"));
        assert_eq!(read["request_id"], json!("req-1"));
        assert_eq!(read["ok"], json!(true));
        assert_eq!(read["result"]["content"], json!("hello from the device"));
        assert!(read["elapsed_ms"].as_u64().is_some());

        // 2) 越界读取必须是失败结果，而不是把错误抛到连接外面
        ws.send(Message::Text(
            json!({
                "type": "invoke",
                "request_id": "req-2",
                "tool": "local_read_file",
                "arguments": {"path": "../../etc/passwd"},
            })
            .to_string(),
        ))
        .await
        .unwrap();
        let denied = text_of(&ws.next().await.unwrap().unwrap());
        assert_eq!(denied["request_id"], json!("req-2"));
        assert_eq!(denied["ok"], json!(false));
        assert!(denied.get("result").is_none());
        let message = denied["error"].as_str().unwrap();
        assert!(message.contains("relative path"), "{message}");
    });

    let (sender, mut events) = mpsc::unbounded_channel();
    let runtime = spawn_runtime(
        DeviceConfig::new(
            gateway,
            "tenant-1",
            "device-1",
            "token-1",
            dir.path(),
            vec!["local_read_file".into(), "local_list_dir".into()],
            "test",
        ),
        sender,
    );

    let mut online = false;
    let mut calls: Vec<(String, bool)> = Vec::new();
    let deadline = tokio::time::Instant::now() + Duration::from_secs(10);
    while calls.len() < 2 {
        let remaining = deadline.saturating_duration_since(tokio::time::Instant::now());
        let event = tokio::time::timeout(remaining, events.recv())
            .await
            .expect("the runtime produced events in time")
            .expect("runtime channel stayed open");
        match event {
            RuntimeEvent::Online { capabilities } => {
                // 服务端回的是交集：客户端不能自行把 local_list_dir 加回来。
                assert_eq!(capabilities, vec!["local_read_file".to_string()]);
                online = true;
            }
            RuntimeEvent::ToolCalled { tool, ok, .. } => calls.push((tool, ok)),
            _ => {}
        }
    }
    assert!(online, "never reached the online state");
    assert_eq!(
        calls,
        vec![
            ("local_read_file".to_string(), true),
            ("local_read_file".to_string(), false),
        ]
    );

    runtime.stop();
    runtime.join().await;
    server.await.unwrap();
}

#[tokio::test]
async fn the_backoff_resets_after_an_online_session() {
    let dir = tempfile::tempdir().unwrap();
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let gateway = format!("ws://{}/device/ws", listener.local_addr().unwrap());

    let server = tokio::spawn(async move {
        for _ in 0..2 {
            // 客户端看到第二次 Connecting 就停了，不一定会真的连上来第二次：
            // 这里必须给 accept 一个期限，否则 server.await 会一直等下去。
            let Ok(Ok((stream, _))) =
                tokio::time::timeout(Duration::from_secs(3), listener.accept()).await
            else {
                break;
            };
            // 第二次连接可能在握手途中就被测试停掉了，这不算服务端失败。
            let Ok(mut ws) = tokio_tungstenite::accept_async(stream).await else {
                break;
            };
            if !matches!(ws.next().await, Some(Ok(_))) {
                break;
            }
            if ws
                .send(Message::Text(
                    json!({"type": "hello_ok", "device_id": "device-1", "capabilities": ["local_read_file"]})
                        .to_string(),
                ))
                .await
                .is_err()
            {
                break;
            }
            // 握手成功后立刻断开：客户端下一次重连应当从 1 秒重新起算。
            let _ = ws.close(None).await;
        }
    });

    let (sender, mut events) = mpsc::unbounded_channel();
    let runtime = spawn_runtime(
        DeviceConfig::new(
            gateway,
            "tenant-1",
            "device-1",
            "token-1",
            dir.path(),
            vec!["local_read_file".into()],
            "test",
        ),
        sender,
    );

    let mut online = false;
    let mut reconnect_attempt = None;
    let deadline = tokio::time::Instant::now() + Duration::from_secs(15);
    while reconnect_attempt.is_none() {
        let remaining = deadline.saturating_duration_since(tokio::time::Instant::now());
        let event = tokio::time::timeout(remaining, events.recv())
            .await
            .expect("the runtime reconnected in time")
            .expect("runtime channel stayed open");
        match event {
            RuntimeEvent::Online { .. } => online = true,
            RuntimeEvent::Connecting { attempt } if online => reconnect_attempt = Some(attempt),
            _ => {}
        }
    }
    // 第一次连接是 attempt=1；断线后如果退避没重置，这里会是 2。
    assert_eq!(reconnect_attempt, Some(1));

    runtime.stop();
    runtime.join().await;
    server.await.unwrap();
}

#[tokio::test]
async fn a_rejected_handshake_stops_without_reconnecting() {
    let dir = tempfile::tempdir().unwrap();
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let gateway = format!("ws://{}/device/ws", listener.local_addr().unwrap());

    let server = tokio::spawn(async move {
        let (stream, _) = listener.accept().await.unwrap();
        let mut ws = tokio_tungstenite::accept_async(stream).await.unwrap();
        let _hello = ws.next().await.unwrap().unwrap();
        ws.send(Message::Text(
            json!({"type": "hello_rejected", "reason": "device is not registered or has been revoked"})
                .to_string(),
        ))
        .await
        .unwrap();
        // 故意不关连接：运行时应主动退出，而不是挂在这里等超时。
        tokio::time::sleep(Duration::from_millis(200)).await;
    });

    let (sender, mut events) = mpsc::unbounded_channel();
    let runtime = spawn_runtime(
        DeviceConfig::new(
            gateway,
            "tenant-1",
            "device-1",
            "token-1",
            dir.path(),
            vec!["local_read_file".into()],
            "test",
        ),
        sender,
    );

    let reason = tokio::time::timeout(Duration::from_secs(5), async {
        loop {
            if let Some(RuntimeEvent::Rejected { reason }) = events.recv().await {
                return reason;
            }
        }
    })
    .await
    .expect("a rejected handshake must be reported");
    assert!(reason.contains("revoked"));

    runtime.stop();
    runtime.join().await;
    server.await.unwrap();
}
