//! Agent 原生桌面浏览器子系统。
//!
//! 模块划分对应实现计划：
//! - `core`：标签、原生子 WebView 生命周期、导航与动作执行编排
//! - `commands`：React / Agent 的命令入口
//! - `events`：统一事件路由、导航代际与事件序列
//! - `snapshot`：语义快照与元素引用
//! - `actions`：动作可执行性校验与审批令牌
//! - `risk`：Agent 动作风险分级
//! - `url_policy`：URL 安全策略（用户 / Agent 双策略）
//! - `store`：本地持久化（历史、书签、下载、设置、审计）
//! - `downloads`：下载文件命名与记录（实现在 core 的原生下载回调中）

mod actions;
mod budget_sync;
mod commands;
mod core;
mod downloads;
mod egress;
mod evidence;
// BW-11：调试态回环控制通道。只在调试构建里存在，Release 产物不含本模块。
#[cfg(debug_assertions)]
pub mod e2e_control;
mod events;
mod executor;
mod planner;
mod provider;
mod provider_chrome;
mod risk;
mod snapshot;
mod store;
mod task;
mod task_policy;
mod task_repository;
mod task_state;
mod task_step;
mod task_tools;
mod url_policy;

pub use commands::*;
pub use core::{BrowserState, DEVICE_TOOLS};
