//! BRT-08：浏览器任务证据（Evidence）采集与发布。
//!
//! Chrome 后端任务到达终态后，把「任务结果 + Network/Console 采集 + 页面截图」
//! 组装为证据，经既有 Artifact 体系发布并关联 `root_run_id`（网关 run 授权、
//! 租户 RLS、文件头校验、审计全部复用，不新建证据平面）。
//!
//! 语义约束：
//! * **旁路发布**：证据失败只写审计，绝不影响任务状态（与预算推送同构）。
//! * **脱敏前置**：Network URL 去 query/fragment；Console 文本按凭据关键词
//!   掩码；步骤输出只保留状态摘要，不内嵌整页快照。
//! * **真实关联**：仅当任务绑定真实网关 run（非 UI 占位 `local_` 前缀）才发布。

use serde_json::{json, Value};
use tauri::{AppHandle, Emitter, Manager as _};

use super::core::BrowserState;
use super::provider::BrowserProvider;
use super::provider_chrome::ChromeDevToolsProvider;
use super::store::{new_id, now_ms, AuditEntry};
use super::task::BrowserTask;
use super::task_tools::CHROME_PROVIDER;

/// 证据 schema 版本，随报告发布，便于后续演进。
pub const EVIDENCE_SCHEMA_VERSION: &str = "1.0";
/// 采集上限：与网关工具契约的截断风格一致，防止超大页面拖垮上传。
const COLLECT_LIMIT: u32 = 50;

/// 组装后的证据包。
pub struct EvidenceBundle {
    pub report: Vec<u8>,
    pub screenshot: Option<Vec<u8>>,
}

/// URL 脱敏：去掉 query 与 fragment（凭据常藏于查询串）。
pub fn redact_url(url: &str) -> String {
    let cut = url.find(['?', '#']).unwrap_or(url.len());
    url[..cut].to_string()
}

/// 文本脱敏：凭据关键词后的值替换为 [REDACTED]。
/// 关键词沿用 snapshot.rs / risk.rs 同一套保守清单；宁可多遮不可漏遮。
pub fn redact_text(text: &str) -> String {
    const MARKERS: [&str; 12] = [
        "password",
        "passcode",
        "token",
        "secret",
        "apikey",
        "api_key",
        "authorization",
        "cookie",
        "otp",
        "cvv",
        "密码",
        "验证码",
    ];
    let lower = text.to_lowercase();
    let mut out = String::with_capacity(text.len());
    let mut cursor = 0usize;
    while cursor < text.len() {
        let mut earliest: Option<(usize, usize)> = None;
        for marker in MARKERS {
            if let Some(offset) = lower[cursor..].find(marker) {
                let at = cursor + offset;
                if earliest.map(|(index, _)| at < index).unwrap_or(true) {
                    earliest = Some((at, marker.len()));
                }
            }
        }
        let Some((at, length)) = earliest else {
            out.push_str(&text[cursor..]);
            break;
        };
        out.push_str(&text[cursor..at + length]);
        // 越过 = : 空格等分隔符，定位值起点。
        let mut value_start = at + length;
        let bytes = text.as_bytes();
        while value_start < bytes.len() && matches!(bytes[value_start], b'=' | b':' | b' ' | b'\t')
        {
            value_start += 1;
        }
        // 值终点：空白、引号、& 或行尾。
        let mut value_end = value_start;
        while value_end < bytes.len()
            && !matches!(
                bytes[value_end],
                b' ' | b'\t' | b'\n' | b'&' | b'"' | b'\'' | b'|'
            )
        {
            value_end += 1;
        }
        if value_end > value_start {
            // 关键词本身保留，值替换。
            out.push_str("=[REDACTED]");
            cursor = value_end;
        } else {
            cursor = value_start;
        }
    }
    out
}

/// 采集指定 Chrome 会话的证据。`task` 为 None 时只产出运行期快照
/// （调试桥验证用），不组装任务摘要。
pub async fn collect_evidence(
    state: &BrowserState,
    session_id: &str,
    task: Option<&BrowserTask>,
) -> Result<EvidenceBundle, String> {
    let provider = ChromeDevToolsProvider::connect(state.clone())
        .await
        .map_err(|error| error.message)?;
    let snapshot = provider
        .snapshot(session_id)
        .await
        .map_err(|error| error.message)?;
    let network = provider
        .network_entries(session_id, COLLECT_LIMIT)
        .await
        .unwrap_or_default();
    let console = provider
        .console_messages(session_id, COLLECT_LIMIT)
        .await
        .unwrap_or_default();
    let screenshot = provider.screenshot(session_id).await.ok();

    let network_json: Vec<Value> = network
        .iter()
        .map(|entry| {
            json!({
                "method": entry.method,
                "url": redact_url(&entry.url),
                "status": entry.status,
            })
        })
        .collect();
    let console_json: Vec<Value> = console
        .iter()
        .map(|entry| {
            json!({
                "level": entry.level,
                "text": redact_text(&entry.text),
                "timestamp": entry.timestamp,
            })
        })
        .collect();

    let mut report = json!({
        "schemaVersion": EVIDENCE_SCHEMA_VERSION,
        "kind": "browser-task-evidence",
        "provider": CHROME_PROVIDER,
        "capturedAt": now_ms(),
        "page": {
            "url": redact_url(&snapshot.url),
            "title": snapshot.title,
            "elementCount": snapshot.elements.len(),
            "omitted": snapshot.omitted,
        },
        "network": network_json,
        "console": console_json,
    });
    if let Some(task) = task {
        report["task"] = task.summary();
        report["steps"] = Value::Array(
            task.steps
                .iter()
                .map(|step| {
                    json!({
                        "sequence": step.sequence,
                        "action": step.action,
                        "status": step.status,
                        "lastError": step.last_error,
                        // 只留输出摘要，不内嵌整页快照。
                        "output": step.output.as_ref().and_then(|value| {
                            value.get("status").and_then(Value::as_str).map(str::to_string)
                        }),
                    })
                })
                .collect(),
        );
    }

    Ok(EvidenceBundle {
        report: serde_json::to_vec_pretty(&report)
            .map_err(|error| format!("证据序列化失败：{error}"))?,
        screenshot,
    })
}

/// 终态任务的证据发布入口（executor 在 spawn 的任务里调用；旁路语义）。
pub async fn publish_for_task(app: &AppHandle, state: &BrowserState, task: &BrowserTask) {
    let skip = |reason: &str| {
        if let Ok(mut manager) = state.manager.lock() {
            manager.audit(AuditEntry {
                id: new_id("au"),
                tab_id: task.tab_ids.first().cloned().unwrap_or_default(),
                action: "evidence_publish".to_string(),
                target: task.id.clone(),
                snapshot_id: String::new(),
                action_hash: String::new(),
                approval_id: String::new(),
                actor: "agent".to_string(),
                result: format!("skipped:{reason}"),
                created_at: now_ms(),
            });
        }
    };
    if task.provider != CHROME_PROVIDER {
        return; // WKWebView 后端暂无观测数据源（BRT-01 审计 §07）。
    }
    let Some(session_id) = task.tab_ids.first().cloned() else {
        skip("no-session");
        return;
    };
    if task.root_run_id.is_empty() || task.root_run_id.starts_with("local_") {
        skip("no-run");
        return;
    }

    let bundle = match collect_evidence(state, &session_id, Some(task)).await {
        Ok(bundle) => bundle,
        Err(error) => {
            skip(&format!("collect-failed:{}", error.replace(' ', "_")));
            return;
        }
    };

    let Some(im_manager) = app.try_state::<crate::im::manager::SharedManager>() else {
        skip("no-gateway-client");
        return;
    };
    let ipx = im_manager.ipx().clone();

    let mut artifacts = Vec::new();
    let mut errors = Vec::new();
    match ipx
        .publish_artifact(
            &format!("browser-{}-report.json", task.id),
            &format!("browser-evidence/{}/report.json", task.id),
            "application/json",
            &task.root_run_id,
            bundle.report,
        )
        .await
    {
        Ok(value) => artifacts.push(value.get("id").cloned().unwrap_or(Value::Null)),
        Err(error) => errors.push(format!("report:{error:?}")),
    }
    if let Some(png) = bundle.screenshot {
        match ipx
            .publish_artifact(
                &format!("browser-{}-screenshot.png", task.id),
                &format!("browser-evidence/{}/screenshot.png", task.id),
                "image/png",
                &task.root_run_id,
                png,
            )
            .await
        {
            Ok(value) => artifacts.push(value.get("id").cloned().unwrap_or(Value::Null)),
            Err(error) => errors.push(format!("screenshot:{error:?}")),
        }
    }

    let result = if errors.is_empty() {
        format!("published:{}", artifacts.len())
    } else {
        format!("partial:{} errors:{}", artifacts.len(), errors.join(";"))
    };
    if let Ok(mut manager) = state.manager.lock() {
        manager.audit(AuditEntry {
            id: new_id("au"),
            tab_id: session_id.clone(),
            action: "evidence_publish".to_string(),
            target: task.id.clone(),
            snapshot_id: String::new(),
            action_hash: String::new(),
            approval_id: String::new(),
            actor: "agent".to_string(),
            result: result.clone(),
            created_at: now_ms(),
        });
        let _ = manager.app.emit(
            "browser-evidence",
            json!({ "taskId": task.id, "rootRunId": task.root_run_id, "artifacts": artifacts, "result": result }),
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn url_query_and_fragment_are_stripped() {
        assert_eq!(
            redact_url("https://a.test/path?token=abc#frag"),
            "https://a.test/path"
        );
        assert_eq!(redact_url("https://a.test/path"), "https://a.test/path");
    }

    #[test]
    fn credential_values_are_masked() {
        let masked = redact_text("Failed with token=abc123 and password: hunter2 for user");
        assert!(masked.contains("token=[REDACTED]"), "{masked}");
        assert!(masked.contains("password=[REDACTED]"), "{masked}");
        assert!(!masked.contains("abc123"), "{masked}");
        assert!(!masked.contains("hunter2"), "{masked}");
    }

    #[test]
    fn chinese_markers_are_masked() {
        let masked = redact_text("字段 密码=Qw123456 提交失败");
        assert!(masked.contains("密码=[REDACTED]"), "{masked}");
        assert!(!masked.contains("Qw123456"), "{masked}");
    }

    #[test]
    fn plain_text_passes_through() {
        assert_eq!(redact_text("hello world"), "hello world");
    }
}
