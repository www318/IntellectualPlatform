//! `ipx-local-runtime`：不带头界面的本地运行时，供服务器、容器与排障使用。
//!
//! 桌面端走的是同一个库（`ipx_local_runtime`），这里只是把配置从命令行 / 环境
//! 变量读出来并把状态打到 stdout。

use std::path::PathBuf;
use std::process::ExitCode;

use clap::Parser;
use ipx_local_runtime::client::RuntimeEvent;
use ipx_local_runtime::{capabilities, spawn_runtime, DeviceConfig};

#[derive(Debug, Parser)]
#[command(
    name = "ipx-local-runtime",
    about = "维持到 IPX 设备网关的出站长连接，并执行已授权的本地与 macOS Computer Use 工具"
)]
struct Args {
    /// 设备网关地址；经 edge 时用 wss://。
    #[arg(
        long,
        env = "IPX_DEVICE_GATEWAY_URL",
        default_value = "ws://127.0.0.1:8110/device/ws"
    )]
    gateway: String,

    /// 设备所属租户。
    #[arg(long, env = "IPX_TENANT_ID")]
    tenant: String,

    /// 设备 ID（由服务端注册设备时分配）。
    #[arg(long, env = "IPX_DEVICE_ID")]
    device_id: String,

    /// 设备令牌；由服务端用 IPX_INTERNAL_HMAC_SECRET 派生，不是把密钥交给设备。
    #[arg(long, env = "IPX_DEVICE_TOKEN")]
    token: String,

    /// 用户授权的目录。运行时的所有文件访问都被限制在这里。
    #[arg(long, env = "IPX_WORKSPACE")]
    workspace: PathBuf,

    /// 要声明给服务端的能力；本运行时只会保留自己真正实现的那些。
    #[arg(
        long,
        env = "IPX_DEVICE_CAPABILITIES",
        value_delimiter = ',',
        default_value = "local_read_file,local_list_dir"
    )]
    capabilities: Vec<String>,

    /// 上报的平台标识。
    #[arg(long, env = "IPX_DEVICE_PLATFORM", default_value_t = std::env::consts::OS.to_string())]
    platform: String,

    /// 单次读取的字节上限。
    #[arg(long, env = "IPX_DEVICE_MAX_BYTES", default_value_t = 256 * 1024)]
    max_bytes: u64,
}

#[tokio::main]
async fn main() -> ExitCode {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| tracing_subscriber::EnvFilter::new("info")),
        )
        .init();

    let args = Args::parse();
    let supported = capabilities();
    let announced: Vec<String> = args
        .capabilities
        .iter()
        .filter(|name| supported.contains(&name.as_str()))
        .cloned()
        .collect();
    if announced.is_empty() {
        eprintln!(
            "no supported capability requested; this runtime implements {:?}",
            supported
        );
        return ExitCode::from(2);
    }

    let mut config = DeviceConfig::new(
        args.gateway,
        args.tenant,
        args.device_id,
        args.token,
        args.workspace,
        announced,
        args.platform,
    );
    config.limits.max_bytes = args.max_bytes;

    let (sender, mut receiver) = tokio::sync::mpsc::unbounded_channel();
    let runtime = spawn_runtime(config, sender);

    loop {
        tokio::select! {
            _ = tokio::signal::ctrl_c() => break,
            event = receiver.recv() => match event {
                Some(RuntimeEvent::Rejected { reason }) => {
                    eprintln!("device channel rejected: {reason}");
                    runtime.stop();
                    runtime.join().await;
                    return ExitCode::from(3);
                }
                Some(event) => println!("{}", describe(&event)),
                None => break,
            },
        }
    }

    runtime.stop();
    runtime.join().await;
    ExitCode::SUCCESS
}

fn describe(event: &RuntimeEvent) -> String {
    match event {
        RuntimeEvent::Connecting { attempt } => format!("connecting (attempt {attempt})"),
        RuntimeEvent::Online { capabilities } => format!("online capabilities={capabilities:?}"),
        RuntimeEvent::Rejected { reason } => format!("rejected: {reason}"),
        RuntimeEvent::Disconnected {
            attempt,
            retry_in_secs,
        } => format!("disconnected (attempt {attempt}), retrying in {retry_in_secs}s"),
        RuntimeEvent::ToolCalled {
            tool,
            ok,
            elapsed_ms,
            error,
        } => match error {
            Some(message) => format!("{tool} failed in {elapsed_ms}ms: {message}"),
            None => format!("{tool} ok={ok} in {elapsed_ms}ms"),
        },
        RuntimeEvent::Failed { message } => format!("failed: {message}"),
    }
}
