//! IPX 本地运行时。
//!
//! 它只做三件事，且都必须在用户自己的机器上完成：
//!
//! * 主动出站连到 device gateway，保持一条 WebSocket 长连接（服务端从不反向拨号）
//! * 把网关下发的工具调用限制在用户授权的目录里执行（[`workspace`]）
//! * 把结果按同一套帧格式回传（[`protocol`]）
//!
//! 因此这里没有"服务端地址列表"、没有监听端口，也没有任何越界读文件的入口：
//! 唯一的文件访问路径是 [`tools::execute`]，它只接受 [`workspace::Workspace`]。

pub mod client;
pub mod computer_use;
pub mod files_scope;
pub mod mcp;
pub mod protocol;
mod sandbox;
pub mod tools;
pub mod workspace;

pub use client::{spawn_runtime, DeviceConfig, Runtime, RuntimeEvent};
pub use protocol::{FrameError, ServerFrame};
pub use tools::{capabilities, execute, Limits, ToolError};
pub use workspace::{Workspace, WorkspaceError};
