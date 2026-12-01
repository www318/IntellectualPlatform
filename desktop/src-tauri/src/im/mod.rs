//! Tauri 侧的 IM 接入命令。
//!
//! 适配器只在桌面端本机运行：平台凭据、配对关系与会话映射都保存在本机配置里，
//! 消息经桌面端转发到 IPX 后端执行。

pub mod commands;
pub mod config;
pub mod ipx;
pub mod manager;
pub mod pairing;
pub mod telegram;

use tauri::{AppHandle, Manager as TauriManager, State};

use config::{ConfigStore, PairingGrant, RedactedConfig};
use manager::{
    AdapterManager, PlatformInput, PlatformStatus, SessionInput, SharedManager, TargetInput,
};

pub fn setup(app: &AppHandle) -> SharedManager {
    let directory = app
        .path()
        .app_config_dir()
        .unwrap_or_else(|_| std::env::temp_dir().join("ipx-desktop"));
    let store = ConfigStore::load(directory.join("adapters.json"));
    let manager = AdapterManager::new(app.clone(), store);
    let starter = manager.clone();
    tauri::async_runtime::spawn(async move {
        starter.start_enabled().await;
    });
    manager
}

#[tauri::command]
pub async fn im_config(manager: State<'_, SharedManager>) -> Result<RedactedConfig, String> {
    Ok(manager.redacted().await)
}

#[tauri::command]
pub async fn im_status(
    manager: State<'_, SharedManager>,
) -> Result<Vec<PlatformStatus>, String> {
    Ok(manager.statuses().await)
}

#[tauri::command]
pub async fn im_set_session(
    manager: State<'_, SharedManager>,
    input: SessionInput,
) -> Result<RedactedConfig, String> {
    manager.set_session(input).await
}

#[tauri::command]
pub async fn im_save_platform(
    manager: State<'_, SharedManager>,
    platform: String,
    input: PlatformInput,
) -> Result<RedactedConfig, String> {
    manager.save_platform(&platform, input).await
}

#[tauri::command]
pub async fn im_set_target(
    manager: State<'_, SharedManager>,
    input: TargetInput,
) -> Result<RedactedConfig, String> {
    manager.set_target(input).await
}

#[tauri::command]
pub async fn im_generate_pairing(
    manager: State<'_, SharedManager>,
) -> Result<PairingGrant, String> {
    manager.generate_pairing().await
}

#[tauri::command]
pub async fn im_revoke_pairing(
    manager: State<'_, SharedManager>,
    platform: String,
    user_id: String,
) -> Result<RedactedConfig, String> {
    manager.revoke_pairing(&platform, &user_id).await
}

#[tauri::command]
pub async fn im_start(
    manager: State<'_, SharedManager>,
    platform: String,
) -> Result<PlatformStatus, String> {
    manager.start_shared(&platform).await
}

#[tauri::command]
pub async fn im_stop(
    manager: State<'_, SharedManager>,
    platform: String,
) -> Result<Vec<PlatformStatus>, String> {
    manager.stop(&platform).await;
    Ok(manager.statuses().await)
}

#[tauri::command]
pub async fn im_start_all(
    manager: State<'_, SharedManager>,
) -> Result<Vec<PlatformStatus>, String> {
    manager.start_enabled().await;
    Ok(manager.statuses().await)
}

#[tauri::command]
pub async fn im_stop_all(
    manager: State<'_, SharedManager>,
) -> Result<Vec<PlatformStatus>, String> {
    manager.stop_all().await;
    Ok(manager.statuses().await)
}
