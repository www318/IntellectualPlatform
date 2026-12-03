//! `ipx-local-runtime`：不带头界面的本地运行时，供服务器、容器与排障使用。
//!
//! 桌面端走的是同一个库（`ipx_local_runtime`），这里只是把配置从命令行 / 环境
//! 变量读出来并把状态打到 stdout。

use std::path::PathBuf;
use std::process::ExitCode;

use clap::Parser;
use ipx_local_runtime::client::RuntimeEvent;
use ipx_local_runtime::{capabilities, spawn_runtime, DeviceConfig};
use serde::Deserialize;

/// 常驻模式（launchd / systemd）下的配置文件。
///
/// launchd 的 plist 会被 `launchctl print` 和系统日志暴露，所以令牌不放进
/// ProgramArguments，而是放在权限 0600 的独立文件里；plist 只引用这个路径。
#[derive(Debug, Default, Deserialize)]
struct FileConfig {
    gateway: Option<String>,
    tenant: Option<String>,
    device_id: Option<String>,
    token: Option<String>,
    workspace: Option<PathBuf>,
    capabilities: Option<Vec<String>>,
    platform: Option<String>,
    max_bytes: Option<u64>,
}

impl FileConfig {
    fn load(path: &PathBuf) -> Result<Self, String> {
        let raw = std::fs::read_to_string(path)
            .map_err(|error| format!("cannot read config {}: {error}", path.display()))?;
        serde_json::from_str(&raw)
            .map_err(|error| format!("invalid config {}: {error}", path.display()))
    }
}

#[derive(Debug, Parser)]
#[command(
    name = "ipx-local-runtime",
    about = "维持到 IPX 设备网关的出站长连接，并执行已授权的本地与 macOS Computer Use 工具"
)]
struct Args {
    /// 从 JSON 读取连接参数；命令行与环境变量优先。常驻模式用。
    #[arg(long, env = "IPX_DEVICE_CONFIG")]
    config: Option<PathBuf>,

    /// 设备网关地址；经 edge 时用 wss://。
    #[arg(long, env = "IPX_DEVICE_GATEWAY_URL")]
    gateway: Option<String>,

    /// 设备所属租户。
    #[arg(long, env = "IPX_TENANT_ID")]
    tenant: Option<String>,

    /// 设备 ID（由服务端注册设备时分配）。
    #[arg(long, env = "IPX_DEVICE_ID")]
    device_id: Option<String>,

    /// 设备令牌；由服务端用 IPX_INTERNAL_HMAC_SECRET 派生，不是把密钥交给设备。
    #[arg(long, env = "IPX_DEVICE_TOKEN")]
    token: Option<String>,

    /// 用户授权的目录。运行时的所有文件访问都被限制在这里。
    #[arg(long, env = "IPX_WORKSPACE")]
    workspace: Option<PathBuf>,

    /// 要声明给服务端的能力；本运行时只会保留自己真正实现的那些。
    #[arg(long, env = "IPX_DEVICE_CAPABILITIES", value_delimiter = ',')]
    capabilities: Vec<String>,

    /// 上报的平台标识。
    #[arg(long, env = "IPX_DEVICE_PLATFORM")]
    platform: Option<String>,

    /// 单次读取的字节上限。
    #[arg(long, env = "IPX_DEVICE_MAX_BYTES")]
    max_bytes: Option<u64>,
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
    let file = match args.config.as_ref().map(FileConfig::load).transpose() {
        Ok(config) => config.unwrap_or_default(),
        Err(message) => {
            eprintln!("{message}");
            return ExitCode::from(2);
        }
    };

    let gateway = args
        .gateway
        .or(file.gateway)
        .unwrap_or_else(|| "ws://127.0.0.1:8110/device/ws".to_string());
    let tenant = match args.tenant.or(file.tenant) {
        Some(value) => value,
        None => {
            eprintln!("missing --tenant (or tenant in --config)");
            return ExitCode::from(2);
        }
    };
    let device_id = match args.device_id.or(file.device_id) {
        Some(value) => value,
        None => {
            eprintln!("missing --device-id (or device_id in --config)");
            return ExitCode::from(2);
        }
    };
    let token = match args.token.or(file.token) {
        Some(value) => value,
        None => {
            eprintln!("missing --token (or token in --config)");
            return ExitCode::from(2);
        }
    };
    let workspace = match args.workspace.or(file.workspace) {
        Some(value) => value,
        None => {
            eprintln!("missing --workspace (or workspace in --config)");
            return ExitCode::from(2);
        }
    };
    let requested = if args.capabilities.is_empty() {
        file.capabilities
            .unwrap_or_else(|| vec!["local_read_file".into(), "local_list_dir".into()])
    } else {
        args.capabilities
    };
    let platform = args
        .platform
        .or(file.platform)
        .unwrap_or_else(|| std::env::consts::OS.to_string());
    let max_bytes = args
        .max_bytes
        .or(file.max_bytes)
        .unwrap_or(256 * 1024);

    let supported = capabilities();
    let announced: Vec<String> = requested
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
        gateway,
        tenant,
        device_id,
        token,
        workspace,
        announced,
        platform,
    );
    config.limits.max_bytes = max_bytes;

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
        RuntimeEvent::FileWritten {
            path,
            created,
            bytes,
            backup,
        } => format!(
            "wrote {path} ({bytes} bytes, created={created}, backup={})",
            backup.as_deref().unwrap_or("-")
        ),
        RuntimeEvent::Failed { message } => format!("failed: {message}"),
    }
}
