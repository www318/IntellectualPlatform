//! Pegasus 的命令层。
//!
//! 界面只做两件事：配置并启动本地运行时、在本地预览工具结果。真正的连接与文件
//! 访问都在 `ipx_local_runtime` 里，这里不重复实现一份——否则桌面端和服务器上
//! 跑的无头运行时就会对"什么算越界"给出两种答案。

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tauri::{AppHandle, Emitter, Manager, State};
use tokio::sync::Mutex;

use ipx_local_runtime::client::RuntimeEvent;
use ipx_local_runtime::{
    capabilities, spawn_runtime, tools, DeviceConfig, Limits, Runtime, Workspace,
};

mod browser;
mod im;
mod runtime_agent;
mod secure_store;
mod terminal;
mod workspace;

/// 当前账户下只有一条设备连接：重复点"连接"时先把旧的停掉，而不是叠两条。
#[derive(Default)]
struct RuntimeState {
    current: Mutex<Option<ActiveRuntime>>,
}

struct ActiveRuntime {
    runtime: Runtime,
    device_id: String,
}

#[derive(Debug, Deserialize)]
struct StartRequest {
    gateway: String,
    tenant_id: String,
    device_id: String,
    token: String,
    workspace: String,
}

#[derive(Debug, Serialize)]
struct StatusPayload {
    running: bool,
    device_id: Option<String>,
}

#[tauri::command]
async fn runtime_status(state: State<'_, RuntimeState>) -> Result<StatusPayload, String> {
    let guard = state.current.lock().await;
    Ok(match guard.as_ref() {
        Some(active) => StatusPayload {
            running: true,
            device_id: Some(active.device_id.clone()),
        },
        None => StatusPayload {
            running: false,
            device_id: None,
        },
    })
}

#[tauri::command]
fn runtime_agent_status() -> runtime_agent::AgentStatus {
    runtime_agent::status()
}

#[tauri::command]
async fn install_runtime_agent(request: runtime_agent::InstallRequest) -> Result<runtime_agent::AgentStatus, String> {
    tauri::async_runtime::spawn_blocking(move || runtime_agent::install(request))
        .await
        .map_err(|error| format!("install task failed: {error}"))?
}

#[tauri::command]
async fn uninstall_runtime_agent() -> Result<runtime_agent::AgentStatus, String> {
    tauri::async_runtime::spawn_blocking(runtime_agent::uninstall)
        .await
        .map_err(|error| format!("uninstall task failed: {error}"))?
}

#[tauri::command]
async fn start_runtime(
    app: AppHandle,
    state: State<'_, RuntimeState>,
    request: StartRequest,
) -> Result<StatusPayload, String> {
    validate_gateway(&request.gateway)?;
    if request.tenant_id.trim().is_empty()
        || request.device_id.trim().is_empty()
        || request.token.trim().is_empty()
    {
        return Err("租户、设备 ID 与令牌都不能为空".to_string());
    }

    // 工作区必须此刻就存在且是目录：否则运行时会连上去再报错，
    // 用户看到的却是"已连接"，问题被推迟到一个工具调用失败时。
    let workspace = request.workspace.clone();
    tokio::task::spawn_blocking(move || Workspace::open(&workspace))
        .await
        .map_err(|error| format!("workspace check failed: {error}"))?
        .map_err(|error| error.to_string())?;

    let announced = capabilities()
        .iter()
        .map(|name| (*name).to_string())
        .collect::<Vec<_>>();
    let config = DeviceConfig::new(
        request.gateway,
        request.tenant_id,
        request.device_id.clone(),
        request.token,
        request.workspace,
        announced,
        std::env::consts::OS,
    );

    let (sender, mut receiver) = tokio::sync::mpsc::unbounded_channel();
    let runtime = spawn_runtime(config, sender);

    // 事件泵：把运行时状态转给界面。窗口关了也不影响运行时，事件直接丢弃。
    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        while let Some(event) = receiver.recv().await {
            let _ = handle.emit("runtime-event", event_payload(&event));
        }
    });

    let mut guard = state.current.lock().await;
    if let Some(previous) = guard.take() {
        previous.runtime.stop();
    }
    *guard = Some(ActiveRuntime {
        runtime,
        device_id: request.device_id.clone(),
    });

    Ok(StatusPayload {
        running: true,
        device_id: Some(request.device_id),
    })
}

#[tauri::command]
async fn stop_runtime(state: State<'_, RuntimeState>) -> Result<(), String> {
    let mut guard = state.current.lock().await;
    if let Some(active) = guard.take() {
        active.runtime.stop();
    }
    Ok(())
}

#[tauri::command]
async fn run_local_tool(workspace: String, tool: String, path: String) -> Result<Value, String> {
    tokio::task::spawn_blocking(move || {
        let workspace = Workspace::open(&workspace).map_err(|error| error.to_string())?;
        let arguments = if path.trim().is_empty() {
            json!({})
        } else {
            json!({ "path": path.trim() })
        };
        tools::execute(&workspace, &tool, &arguments, &Limits::default())
            .map_err(|error| error.to_string())
    })
    .await
    .map_err(|error| format!("tool task failed: {error}"))?
}

#[tauri::command]
async fn read_backup_text(workspace: String, backup: String) -> Result<Value, String> {
    tokio::task::spawn_blocking(move || {
        let workspace = Workspace::open(&workspace).map_err(|error| error.to_string())?;
        tools::read_backup(&workspace, &backup).map_err(|error| error.to_string())
    })
    .await
    .map_err(|error| format!("tool task failed: {error}"))?
}

#[tauri::command]
async fn revert_local_file(workspace: String, path: String, backup: String) -> Result<Value, String> {
    tokio::task::spawn_blocking(move || {
        let workspace = Workspace::open(&workspace).map_err(|error| error.to_string())?;
        tools::revert_file(&workspace, &backup, &path).map_err(|error| error.to_string())
    })
    .await
    .map_err(|error| format!("tool task failed: {error}"))?
}

#[tauri::command]
fn default_workspace() -> String {
    std::env::var("HOME")
        .or_else(|_| std::env::var("USERPROFILE"))
        .unwrap_or_default()
}

fn validate_gateway(gateway: &str) -> Result<(), String> {
    let gateway = gateway.trim();
    if gateway.starts_with("ws://") || gateway.starts_with("wss://") {
        Ok(())
    } else {
        // 明文 http:// 在这里是常见的配置错误：连上去只会得到一次握手失败。
        Err("网关地址必须以 ws:// 或 wss:// 开头".to_string())
    }
}

fn event_payload(event: &RuntimeEvent) -> Value {
    match event {
        RuntimeEvent::Connecting { attempt } => json!({ "kind": "connecting", "attempt": attempt }),
        RuntimeEvent::Online { capabilities } => {
            json!({ "kind": "online", "capabilities": capabilities })
        }
        RuntimeEvent::Rejected { reason } => json!({ "kind": "rejected", "reason": reason }),
        RuntimeEvent::Disconnected {
            attempt,
            retry_in_secs,
        } => json!({
            "kind": "disconnected",
            "attempt": attempt,
            "retry_in_secs": retry_in_secs,
        }),
        RuntimeEvent::ToolCalled {
            tool,
            ok,
            elapsed_ms,
            error,
        } => json!({
            "kind": "tool_called",
            "tool": tool,
            "ok": ok,
            "elapsed_ms": elapsed_ms,
            "error": error,
        }),
        RuntimeEvent::FileWritten {
            path,
            created,
            bytes,
            backup,
        } => json!({
            "kind": "file_written",
            "path": path,
            "created": created,
            "bytes": bytes,
            "backup": backup,
        }),
        RuntimeEvent::Failed { message } => json!({ "kind": "failed", "message": message }),
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let manager = im::setup(app.handle());
            app.manage(manager);
            Ok(())
        })
        .manage(RuntimeState::default())
        .manage(workspace::WorkspaceState::default())
        .manage(terminal::TerminalState::default())
        .invoke_handler(tauri::generate_handler![
            runtime_status,
            start_runtime,
            stop_runtime,
            runtime_agent_status,
            install_runtime_agent,
            uninstall_runtime_agent,
            run_local_tool,
            read_backup_text,
            revert_local_file,
            default_workspace,
            secure_store::secure_store_set,
            secure_store::secure_store_get,
            secure_store::secure_store_delete,
            im::im_config,
            im::im_status,
            im::im_set_session,
            im::im_save_platform,
            im::im_set_target,
            im::im_generate_pairing,
            im::im_revoke_pairing,
            im::im_start,
            im::im_stop,
            im::im_start_all,
            im::im_stop_all,
            workspace::workspace_open,
            workspace::workspace_close,
            workspace::workspace_list,
            workspace::workspace_read,
            workspace::workspace_write,
            workspace::workspace_create,
            workspace::workspace_search,
            workspace::workspace_rename,
            workspace::workspace_delete,
            workspace::workspace_git_status,
            workspace::workspace_git_diff,
            workspace::workspace_git_commit,
            workspace::workspace_git_stage,
            workspace::workspace_git_unstage,
            workspace::workspace_git_stage_all,
            workspace::workspace_git_unstage_all,
            workspace::workspace_git_discard,
            workspace::workspace_git_branches,
            workspace::workspace_git_branch_create,
            workspace::workspace_git_branch_delete,
            workspace::workspace_git_tags,
            workspace::workspace_git_tag_create,
            workspace::workspace_git_tag_delete,
            workspace::workspace_git_file_history,
            workspace::workspace_git_blame,
            workspace::workspace_git_suggest_commit,
            workspace::workspace_git_log,
            workspace::workspace_git_commit_detail,
            workspace::workspace_git_commit_diff,
            workspace::workspace_git_reset,
            workspace::workspace_git_remotes,
            workspace::workspace_git_remote_add,
            workspace::workspace_git_remote_remove,
            workspace::workspace_git_pr_preview,
            workspace::workspace_open_external,
            workspace::workspace_reveal,
            workspace::workspace_import_attachment,
            workspace::workspace_git_fetch,
            workspace::workspace_git_pull,
            workspace::workspace_git_push,
            workspace::workspace_git_merge,
            workspace::workspace_git_merge_abort,
            workspace::workspace_git_rebase,
            workspace::workspace_git_rebase_continue,
            workspace::workspace_git_rebase_abort,
            workspace::workspace_git_resolve_conflict,
            workspace::workspace_git_checkout,
            workspace::workspace_git_checkout_preview,
            workspace::workspace_git_stash_list,
            workspace::workspace_git_stash_push,
            workspace::workspace_git_stash_pop,
            workspace::workspace_git_stash_drop,
            workspace::workspace_git_stash_show,
            workspace::workspace_git_worktree_list,
            workspace::workspace_git_worktree_create,
            workspace::workspace_git_worktree_remove,
            workspace::workspace_git_checkpoint_create,
            workspace::workspace_git_checkpoint_list,
            workspace::workspace_git_checkpoint_restore,
            terminal::terminal_start,
            terminal::terminal_list,
            terminal::terminal_bind_run,
            terminal::terminal_write,
            terminal::terminal_resize,
            terminal::terminal_stop,
            terminal::terminal_stop_all,
            terminal::terminal_clipboard_read,
            browser::browser_open,
            browser::browser_check,
            browser::browser_bounds,
            browser::browser_show,
            browser::browser_hide,
            browser::browser_reload,
            browser::browser_close
        ])
        .run(tauri::generate_context!())
        .expect("failed to run Pegasus");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_websocket_gateways_are_accepted() {
        assert!(validate_gateway("ws://127.0.0.1:8110/device/ws").is_ok());
        assert!(validate_gateway("wss://ipx.example.com/device/ws").is_ok());
        assert!(validate_gateway("http://ipx.example.com/device/ws").is_err());
        assert!(validate_gateway("127.0.0.1:8110").is_err());
    }

    #[test]
    fn events_map_to_the_shapes_the_ui_switches_on() {
        let payload = event_payload(&RuntimeEvent::Online {
            capabilities: vec!["local_read_file".into()],
        });
        assert_eq!(payload["kind"], json!("online"));
        assert_eq!(payload["capabilities"], json!(["local_read_file"]));

        let payload = event_payload(&RuntimeEvent::ToolCalled {
            tool: "local_read_file".into(),
            ok: false,
            elapsed_ms: 7,
            error: Some("outside".into()),
        });
        assert_eq!(payload["kind"], json!("tool_called"));
        assert_eq!(payload["ok"], json!(false));
    }
}
