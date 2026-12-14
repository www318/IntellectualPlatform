//! Pegasus 的命令层。
//!
//! 界面只做两件事：配置并启动本地运行时、在本地预览工具结果。真正的连接与文件
//! 访问都在 `ipx_local_runtime` 里，这里不重复实现一份——否则桌面端和服务器上
//! 跑的无头运行时就会对"什么算越界"给出两种答案。

use std::path::PathBuf;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tauri::{AppHandle, Emitter, Manager, State};
use tokio::sync::{mpsc, Mutex};

use ipx_local_runtime::client::{
    publish_catalog, CatalogAck, CatalogRequest, McpRequest, RuntimeEvent,
};
use ipx_local_runtime::mcp::{McpManager, McpServiceConfig, McpStatus};
use ipx_local_runtime::protocol::CatalogService;
use ipx_local_runtime::{
    capabilities, protocol::catalog_tool_name, protocol::CatalogPayload, spawn_runtime, tools,
    DeviceConfig, Limits, Runtime, Workspace,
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
    /// 运行中连接上的目录热发布通道；在锁外等待服务端确认。
    catalog: mpsc::UnboundedSender<CatalogRequest>,
}

#[derive(Debug, Deserialize)]
struct StartRequest {
    gateway: String,
    tenant_id: String,
    device_id: String,
    token: String,
    workspace: String,
    /// 本地 MCP 目录；没有本地服务时为空。
    #[serde(default)]
    catalog: Option<CatalogPayload>,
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
async fn install_runtime_agent(
    request: runtime_agent::InstallRequest,
) -> Result<runtime_agent::AgentStatus, String> {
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

    let mut announced = capabilities()
        .iter()
        .map(|name| (*name).to_string())
        .collect::<Vec<_>>();
    announced.extend(browser::DEVICE_TOOLS.iter().map(|name| (*name).to_string()));
    // 本地 MCP 目录里的工具也要在握手中声明，否则网关不会把它们投递到本设备。
    if let Some(catalog) = request.catalog.as_ref() {
        for service in &catalog.services {
            for tool in &service.tools {
                announced.push(catalog_tool_name(
                    &request.device_id,
                    &service.local_service_id,
                    &tool.remote_name,
                ));
            }
        }
    }
    announced.sort();
    announced.dedup();
    let config = DeviceConfig::new(
        request.gateway,
        request.tenant_id,
        request.device_id.clone(),
        request.token,
        request.workspace,
        announced,
        std::env::consts::OS,
    )
    .with_catalog(request.catalog);

    let (browser_sender, mut browser_receiver) = tokio::sync::mpsc::unbounded_channel();
    let mut config = config;
    config.browser_sender = Some(browser_sender);
    let browser_app = app.clone();
    tauri::async_runtime::spawn(async move {
        while let Some(request) = browser_receiver.recv().await {
            let result =
                browser::execute_agent_tool(browser_app.clone(), &request.tool, request.arguments)
                    .await;
            let _ = request.response.send(result);
        }
    });

    // 目录工具执行桥：运行时校验完路由/修订后，把调用交给本地 MCP 管理器；
    // 首次调用会用已保存的配置启动子进程。
    let (mcp_sender, mut mcp_receiver) = tokio::sync::mpsc::unbounded_channel::<McpRequest>();
    let mut config = config;
    config.mcp_sender = Some(mcp_sender);
    let mcp_app = app.clone();
    tauri::async_runtime::spawn(async move {
        while let Some(request) = mcp_receiver.recv().await {
            let manager = mcp_app.state::<McpManager>();
            let result = manager
                .call_tool(
                    &request.local_service_id,
                    &request.remote_name,
                    request.arguments,
                    std::time::Duration::from_secs(30),
                )
                .await
                .map_err(|error| error.to_string());
            let _ = request.response.send(result);
        }
    });

    let (sender, mut receiver) = tokio::sync::mpsc::unbounded_channel();
    let runtime = spawn_runtime(config, sender);
    let catalog = runtime.catalog_sender();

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
        catalog,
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
async fn revert_local_file(
    workspace: String,
    path: String,
    backup: String,
) -> Result<Value, String> {
    tokio::task::spawn_blocking(move || {
        let workspace = Workspace::open(&workspace).map_err(|error| error.to_string())?;
        tools::revert_file_checked(&workspace, &backup, &path).map_err(|error| error.to_string())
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

/// 本地 MCP 配置落盘文件；只存本机命令与参数，不进入租户数据库。
const LOCAL_MCP_STORE: &str = "local-mcp-services.json";

#[derive(Debug, Default, Serialize, Deserialize)]
struct LocalMcpStore {
    #[serde(default)]
    services: Vec<McpServiceConfig>,
}

fn local_mcp_store_path(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = app
        .path()
        .app_config_dir()
        .map_err(|error| format!("无法定位应用配置目录: {error}"))?;
    std::fs::create_dir_all(&dir)
        .map_err(|error| format!("无法创建配置目录 {}: {error}", dir.display()))?;
    Ok(dir.join(LOCAL_MCP_STORE))
}

fn read_local_mcp_store(app: &AppHandle) -> LocalMcpStore {
    let Ok(path) = local_mcp_store_path(app) else {
        return LocalMcpStore::default();
    };
    std::fs::read_to_string(path)
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default()
}

fn write_local_mcp_store(app: &AppHandle, services: &[McpServiceConfig]) -> Result<(), String> {
    let path = local_mcp_store_path(app)?;
    let text = serde_json::to_string_pretty(&LocalMcpStore {
        services: services.to_vec(),
    })
    .map_err(|error| format!("无法序列化本地 MCP 配置: {error}"))?;
    std::fs::write(&path, text).map_err(|error| format!("无法写入 {}: {error}", path.display()))?;
    // 环境变量里可能有令牌：配置只允许当前用户读取。
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600))
            .map_err(|error| format!("无法设置 {} 权限: {error}", path.display()))?;
    }
    Ok(())
}

async fn persist_local_mcp(app: &AppHandle, manager: &McpManager) -> Result<(), String> {
    write_local_mcp_store(app, &manager.configs().await)
}

/// 本地 MCP 生命周期桥接：界面只传配置，进程由运行时统一管理。
#[tauri::command]
async fn mcp_local_status(state: State<'_, McpManager>) -> Result<Vec<McpStatus>, String> {
    Ok(state.list().await)
}

#[tauri::command]
async fn mcp_local_services(state: State<'_, McpManager>) -> Result<Vec<McpServiceConfig>, String> {
    Ok(state.configs().await)
}

#[tauri::command]
async fn mcp_local_configure(
    app: AppHandle,
    state: State<'_, McpManager>,
    config: McpServiceConfig,
) -> Result<(), String> {
    state
        .configure(config)
        .await
        .map_err(|error| error.to_string())?;
    persist_local_mcp(&app, &state).await
}

#[tauri::command]
async fn mcp_local_start(
    app: AppHandle,
    state: State<'_, McpManager>,
    config: McpServiceConfig,
) -> Result<McpStatus, String> {
    let status = state
        .start(config, std::time::Duration::from_secs(30))
        .await
        .map_err(|error| error.to_string())?;
    persist_local_mcp(&app, &state).await?;
    Ok(status)
}

/// 删除一条本地配置并停止进程；下一次目录调用不会再自动启动它。
#[tauri::command]
async fn mcp_local_forget(
    app: AppHandle,
    state: State<'_, McpManager>,
    id: String,
) -> Result<(), String> {
    state.forget(&id).await.map_err(|error| error.to_string())?;
    persist_local_mcp(&app, &state).await
}

/// 已发现工具目录：界面据此预览并发布给服务端。
#[tauri::command]
async fn mcp_local_catalog(state: State<'_, McpManager>) -> Result<Vec<CatalogService>, String> {
    Ok(state.catalog().await)
}

/// 在已连接的运行时上热发布目录；返回服务端的 added/updated/removed 摘要。
#[tauri::command]
async fn runtime_publish_catalog(
    state: State<'_, RuntimeState>,
    catalog: CatalogPayload,
) -> Result<CatalogAck, String> {
    let sender = {
        let guard = state.current.lock().await;
        guard
            .as_ref()
            .ok_or_else(|| "本地运行时尚未连接".to_string())?
            .catalog
            .clone()
    };
    publish_catalog(&sender, catalog).await
}

#[tauri::command]
async fn mcp_local_stop(state: State<'_, McpManager>, id: String) -> Result<McpStatus, String> {
    state.stop(&id).await.map_err(|error| error.to_string())
}

#[tauri::command]
async fn mcp_local_tools(state: State<'_, McpManager>, id: String) -> Result<Vec<String>, String> {
    let status = state
        .status(&id)
        .await
        .ok_or_else(|| format!("MCP service {id} is not managed"))?;
    Ok(status.tools)
}

#[tauri::command]
async fn mcp_local_logs(state: State<'_, McpManager>, id: String) -> Result<Vec<String>, String> {
    state
        .logs(&id)
        .await
        .ok_or_else(|| format!("MCP service {id} is not managed"))
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let manager = im::setup(app.handle());
            app.manage(manager);
            app.manage(browser::BrowserState::new(app.handle().clone()));
            // BW-11：仅调试构建 + IPX_E2E=1 时监听回环控制通道；否则不打开端口。
            #[cfg(debug_assertions)]
            browser::e2e_control::start(app.handle().clone());
            app.manage(McpManager::new());
            // 启动时把上次保存的本地 MCP 配置装回管理器；界面打开即可看到。
            let handle = app.handle().clone();
            let store = read_local_mcp_store(&handle);
            tauri::async_runtime::spawn(async move {
                let manager = handle.state::<McpManager>();
                for config in store.services {
                    if let Err(error) = manager.configure(config).await {
                        eprintln!("忽略无效的本地 MCP 配置: {error}");
                    }
                }
            });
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
            mcp_local_status,
            mcp_local_services,
            mcp_local_configure,
            mcp_local_start,
            mcp_local_stop,
            mcp_local_forget,
            mcp_local_tools,
            mcp_local_logs,
            mcp_local_catalog,
            runtime_publish_catalog,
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
            workspace::project_repository_inspect,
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
            workspace::workspace_change_digest,
            workspace::workspace_change_digest_batches,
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
            workspace::workspace_git_branch_cleanup,
            workspace::project_git_worktree_list,
            workspace::project_git_branch_list,
            workspace::project_git_worktree_create,
            workspace::project_git_worktree_remove,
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
            browser::browser_check,
            browser::browser_state,
            browser::browser_create_tab,
            browser::browser_ensure_tab,
            browser::browser_open,
            browser::browser_activate_tab,
            browser::browser_close_tab,
            browser::browser_reopen_tab,
            browser::browser_close_all,
            browser::browser_reorder_tab,
            browser::browser_toggle_pin,
            browser::browser_navigate,
            browser::browser_back,
            browser::browser_forward,
            browser::browser_reload,
            browser::browser_stop,
            browser::browser_set_bounds,
            browser::browser_hide,
            browser::browser_show,
            browser::browser_sync_url,
            browser::browser_snapshot,
            browser::browser_history,
            browser::browser_history_delete,
            browser::browser_history_clear,
            browser::browser_bookmarks,
            browser::browser_bookmark_add,
            browser::browser_bookmark_remove,
            browser::browser_downloads,
            browser::browser_download_cancel,
            browser::browser_download_retry,
            browser::browser_settings,
            browser::browser_settings_save,
            browser::browser_audit,
            browser::browser_approval_grant,
            browser::browser_devtools,
            browser::browser_tasks,
            browser::browser_task_detail,
            browser::browser_task_pause,
            browser::browser_task_resume,
            browser::browser_task_cancel,
            browser::browser_task_approve,
            browser::browser_egress_log,
            browser::browser_task_budget_snapshot,
            browser::browser_navigation_integrity,
            browser::browser_provider_info,
            browser::browser_e2e_bridge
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
