//! BW-08：受控网络出口（Controlled Egress Proxy）。
//!
//! BW-02 的 URL 策略与 DNS 预检只覆盖 Agent 顶层导航；网页里的图片、iframe、
//! 脚本、Fetch/XHR、WebSocket 与原生下载同样会发起真实连接，且预检与 WebView
//! 自行解析之间存在 DNS rebinding 时间窗。本模块把「实际连接」收口到一个只监听
//! 127.0.0.1 的本地 HTTP 代理：
//!
//! ```text
//! WebView(全部流量) ──► Egress Proxy ──► 策略校验 ──► 解析一次 ──► 校验全部 IP
//!                                      │                          │
//!                                      └──── 403 + 审计 ◄── 任一记录违规
//!                                                            连接到已校验 IP（不再二次解析）
//! ```
//!
//! 关键点：
//! - CONNECT / 绝对 URI 两种形态都经过策略；HTTPS 隧道内是端到端 TLS，代理只
//!   决定「能不能连到这个 IP」，不做中间人解密。
//! - 域名只解析一次并直接连接已校验 IP，WebView 不再自行解析，rebinding 的
//!   「第二次解析拿到内网 IP」路径被消除。
//! - A/AAAA 多记录：任一记录落在禁止网段即整体拒绝，防止 Happy Eyeballs 绕过。
//! - 重定向：每一跳都是 WebView 的新请求，因此逐跳经过本代理（连接层强制，
//!   不再依赖 on_navigation 回调覆盖子资源跳转）。
//! - 已知不覆盖：WebRTC（UDP/ICE 不走 HTTP 代理）与 QUIC/HTTP3（取决于
//!   Network.framework 对代理的 UDP 处理），见架构文档「已知限制」。

use std::io;
use std::net::{IpAddr, SocketAddr};
use std::sync::Arc;

use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufStream};
use tokio::net::{TcpListener, TcpStream};

use super::url_policy::{is_forbidden_hostname, is_metadata_hostname};

/// 请求行 + 头部的大小上限，防止恶意客户端撑爆内存。
const MAX_HEAD_BYTES: usize = 64 * 1024;
/// 单次隧道复制的空闲超时（秒）。
const TUNNEL_IDLE_SECS: u64 = 120;

/// 主机名解析抽象：生产用系统解析器，测试注入 mock 以覆盖
/// 多记录 / rebinding 时序场景。
pub trait HostResolver: Send + Sync {
    fn resolve(&self, host: &str, port: u16) -> Result<Vec<IpAddr>, String>;
}

pub struct SystemResolver;

impl HostResolver for SystemResolver {
    fn resolve(&self, host: &str, port: u16) -> Result<Vec<IpAddr>, String> {
        use std::net::ToSocketAddrs;
        let addrs = (host, port)
            .to_socket_addrs()
            .map_err(|error| format!("域名解析失败：{error}"))?;
        let mut ips: Vec<IpAddr> = addrs.map(|addr| addr.ip()).collect();
        ips.sort_by_key(|ip| match ip {
            IpAddr::V4(_) => 0u8,
            IpAddr::V6(_) => 1,
        });
        ips.dedup();
        if ips.is_empty() {
            return Err("域名没有可用解析结果".to_string());
        }
        Ok(ips)
    }
}

/// 出口策略。`allow_local` 是用户显式开启的「允许浏览本地/内网」开关
/// （开发场景 opt-in）；链路本地、云元数据等最危险网段不受该开关影响。
#[derive(Debug, Clone)]
pub struct EgressPolicy {
    pub blocked_hosts: Vec<String>,
    pub allow_local: bool,
}

impl EgressPolicy {
    pub fn new(blocked_hosts: &[String], allow_local: bool) -> Self {
        Self {
            blocked_hosts: blocked_hosts
                .iter()
                .map(|host| host.trim().to_lowercase())
                .filter(|host| !host.is_empty())
                .collect(),
            allow_local,
        }
    }
}

/// 判断单个 IP 是否允许作为连接目标。
/// 无论 `allow_local` 取值，链路本地（含 169.254.169.254 元数据）、
/// 未指定地址、广播、CGNAT 与基准测试网段一律拒绝。
pub fn ip_allowed(ip: IpAddr, allow_local: bool) -> bool {
    match ip {
        IpAddr::V4(value) => {
            let octets = value.octets();
            let always_forbidden = value.is_link_local()
                || value.is_unspecified()
                || value.is_broadcast()
                || octets[0] == 0
                || (octets[0] == 100 && (64..=127).contains(&octets[1]))
                || (octets[0] == 198 && matches!(octets[1], 18 | 19));
            if always_forbidden {
                return false;
            }
            if allow_local {
                return true;
            }
            !(value.is_loopback() || value.is_private())
        }
        IpAddr::V6(value) => {
            if let Some(mapped) = value.to_ipv4_mapped() {
                return ip_allowed(IpAddr::V4(mapped), allow_local);
            }
            let segments = value.segments();
            let always_forbidden = value.is_unspecified()
                // fe80::/10 链路本地
                || (segments[0] & 0xffc0) == 0xfe80;
            if always_forbidden {
                return false;
            }
            if allow_local {
                return true;
            }
            !(value.is_loopback() || (segments[0] & 0xfe00) == 0xfc00)
        }
    }
}

/// 纯决策函数：给定主机、端口与策略，返回允许连接的 IP 列表（解析一次）。
/// Err 表示拒绝并携带可审计的原因。
pub fn evaluate_authority(
    host: &str,
    port: u16,
    policy: &EgressPolicy,
    resolver: &dyn HostResolver,
    proxy_addr: Option<SocketAddr>,
) -> Result<Vec<IpAddr>, String> {
    if host.is_empty() {
        return Err("缺少目标主机".to_string());
    }
    let normalized = host.trim().trim_matches(|ch| ch == '[' || ch == ']');
    let lower = normalized.trim_end_matches('.').to_lowercase();

    for blocked in &policy.blocked_hosts {
        if lower == *blocked || lower.ends_with(&format!(".{blocked}")) {
            return Err(format!("已按出口策略拦截域名：{blocked}"));
        }
    }
    // 元数据与 mDNS 类主机名永远禁止，不受 allow_local 影响。
    if is_forbidden_hostname(&lower) && !policy.allow_local {
        return Err(format!("出口策略禁止访问内部主机：{lower}"));
    }
    if is_metadata_hostname(&lower) {
        return Err(format!("出口策略禁止访问云元数据主机：{lower}"));
    }

    let ips = match normalized.parse::<IpAddr>() {
        Ok(ip) => vec![ip],
        Err(_) => resolver
            .resolve(&lower, port)
            .map_err(|error| format!("出口解析失败：{error}"))?,
    };
    if ips.is_empty() {
        return Err("域名没有可用解析结果".to_string());
    }
    // 任一记录落在禁止网段即整体拒绝（多记录 / Happy Eyeballs 绕过防护）。
    for ip in &ips {
        if !ip_allowed(*ip, policy.allow_local) {
            return Err(format!("出口策略禁止连接目标地址：{ip}"));
        }
        // 代理绕过防护：不允许把连接再指回代理自身。
        if let Some(addr) = proxy_addr {
            if addr.port() == port && addr.ip() == *ip {
                return Err("出口目标即代理自身，已拒绝以防回环".to_string());
            }
        }
    }
    Ok(ips)
}

/// 审计记录（由调用方写入 Actor Audit 通道）。
#[derive(Debug, Clone)]
pub struct EgressAudit {
    pub target: String,
    pub kind: &'static str,
    pub allowed: bool,
    pub reason: String,
}

/// 面向 UI 的出口日志行（内存环形，不落盘，避免高频子资源请求拖垮持久化）。
#[derive(Debug, Clone, serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EgressLogEntry {
    pub target: String,
    pub kind: &'static str,
    pub allowed: bool,
    pub reason: String,
    pub created_at: i64,
}

pub const EGRESS_LOG_CAP: usize = 200;

pub type AuditSink = Arc<dyn Fn(EgressAudit) + Send + Sync + 'static>;

/// 已启动的出口代理句柄。Drop 不会终止监听（由任务自行运行），
/// `shutdown` 置位后 accept 循环退出。`stop`/`proxy_url` 属于对外 API，
/// 供优雅停机与调用方构造代理地址使用，lib 目标内暂无调用点。
pub struct EgressProxy {
    pub port: u16,
    shutdown: Arc<std::sync::atomic::AtomicBool>,
}

impl EgressProxy {
    /// 绑定 127.0.0.1:0 并启动 accept 循环。策略放在 Arc 中，设置变更可热更新。
    ///
    /// 调用方可能不在 Tokio 运行时上下文里（应用 `setup` 在主线程执行），因此
    /// 只在这里做 std 绑定与取端口；`TcpListener::from_std` 需要 reactor，必须放到
    /// 运行时任务里完成——直接在同步上下文转换会让应用启动时 panic。
    /// std 监听器已处于 listen 状态，转换前到达的连接会留在 backlog 里，不会丢。
    pub fn start(
        policy: EgressPolicy,
        resolver: Arc<dyn HostResolver>,
        audit: AuditSink,
    ) -> io::Result<(Self, Arc<std::sync::RwLock<EgressPolicy>>)> {
        let std_listener = std::net::TcpListener::bind("127.0.0.1:0")?;
        std_listener.set_nonblocking(true)?;
        let addr = std_listener.local_addr()?;
        let shared = Arc::new(std::sync::RwLock::new(policy));
        let shutdown = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let loop_shared = Arc::clone(&shared);
        let loop_shutdown = Arc::clone(&shutdown);
        tauri::async_runtime::spawn(async move {
            let Ok(listener) = TcpListener::from_std(std_listener) else {
                return;
            };
            let _ = serve(listener, loop_shared, resolver, audit, addr, loop_shutdown).await;
        });
        Ok((
            Self {
                port: addr.port(),
                shutdown,
            },
            shared,
        ))
    }

    /// 优雅停机：置位后 accept 循环退出。当前代理随应用会话存活，
    /// 主要供测试与未来显式停机使用。
    #[allow(dead_code)]
    pub fn stop(&self) {
        self.shutdown
            .store(true, std::sync::atomic::Ordering::Relaxed);
    }

    /// 供 WebView / reqwest 使用的代理 URL。
    pub fn proxy_url(&self) -> String {
        format!("http://127.0.0.1:{}", self.port)
    }
}

async fn serve(
    listener: TcpListener,
    policy: Arc<std::sync::RwLock<EgressPolicy>>,
    resolver: Arc<dyn HostResolver>,
    audit: AuditSink,
    proxy_addr: SocketAddr,
    shutdown: Arc<std::sync::atomic::AtomicBool>,
) -> io::Result<()> {
    loop {
        if shutdown.load(std::sync::atomic::Ordering::Relaxed) {
            return Ok(());
        }
        let Ok((stream, _)) = listener.accept().await else {
            return Ok(());
        };
        let policy = Arc::clone(&policy);
        let resolver = Arc::clone(&resolver);
        let audit = Arc::clone(&audit);
        tauri::async_runtime::spawn(async move {
            let _ = handle_connection(stream, policy, resolver, audit, proxy_addr).await;
        });
    }
}

async fn handle_connection(
    stream: TcpStream,
    policy: Arc<std::sync::RwLock<EgressPolicy>>,
    resolver: Arc<dyn HostResolver>,
    audit: AuditSink,
    proxy_addr: SocketAddr,
) -> io::Result<()> {
    let mut client = BufStream::new(stream);
    let mut head = String::new();
    let mut line = String::new();
    let mut bytes = 0usize;
    // 读取请求行与全部头部（上限防撑爆）。
    loop {
        line.clear();
        let read = client.read_line(&mut line).await?;
        if read == 0 {
            return Ok(());
        }
        bytes += read;
        if bytes > MAX_HEAD_BYTES {
            return deny(&mut client, 431, "请求头过大").await;
        }
        if line == "\r\n" || line == "\n" {
            break;
        }
        head.push_str(&line);
    }
    let mut lines = head.lines();
    let Some(request_line) = lines.next() else {
        return Ok(());
    };
    let headers: Vec<String> = lines.map(|line| format!("{line}\r\n")).collect();
    let mut parts = request_line.split_whitespace();
    let (Some(method), Some(target)) = (parts.next(), parts.next()) else {
        return deny(&mut client, 400, "请求行无法解析").await;
    };
    let method = method.to_ascii_uppercase();

    let result = if method == "CONNECT" {
        handle_connect(&mut client, target, &policy, &resolver, proxy_addr, &audit).await
    } else if target.starts_with("http://") || target.starts_with("https://") {
        handle_absolute(
            &method, target, &headers, &policy, &resolver, proxy_addr, &audit,
        )
        .await
    } else {
        // 直连形态（origin-form）不应出现在代理上；拒绝以防旁路。
        Err((400, "代理只接受 CONNECT 或绝对 URI".to_string()))
    };
    match result {
        // 隧道拷贝在 handle_connection 里做：此处持有 client 所有权，
        // 用 tokio::io::split 保证 BufStream 的预读缓冲不丢数据。
        Ok(upstream) => tunnel(client, upstream).await.map_err(io::Error::other),
        Err((code, reason)) => deny(&mut client, code, &reason).await,
    }
}

async fn handle_connect(
    client: &mut BufStream<TcpStream>,
    target: &str,
    policy: &std::sync::RwLock<EgressPolicy>,
    resolver: &Arc<dyn HostResolver>,
    proxy_addr: SocketAddr,
    audit: &AuditSink,
) -> Result<TcpStream, (u16, String)> {
    let (host, port) = split_authority(target).ok_or((400, "CONNECT 目标不合法".to_string()))?;
    let (ips, reason) = decide(&host, port, policy, resolver, Some(proxy_addr));
    let Some(ips) = ips else {
        audit(EgressAudit {
            target: target.to_string(),
            kind: "connect",
            allowed: false,
            reason: reason.clone(),
        });
        return Err((403, reason));
    };
    let upstream = connect_any(&ips, port).await.map_err(|error| {
        let reason = format!("连接目标失败：{error}");
        audit(EgressAudit {
            target: target.to_string(),
            kind: "connect",
            allowed: false,
            reason: reason.clone(),
        });
        (502, reason)
    })?;
    audit(EgressAudit {
        target: target.to_string(),
        kind: "connect",
        allowed: true,
        reason: format!(
            "pinned {}",
            upstream.peer_addr().map(|a| a.ip()).unwrap_or(ips[0])
        ),
    });
    client
        .write_all(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        .await
        .map_err(|error| (500, error.to_string()))?;
    client
        .flush()
        .await
        .map_err(|error| (500, error.to_string()))?;
    Ok(upstream)
}

async fn handle_absolute(
    method: &str,
    target: &str,
    headers: &[String],
    policy: &std::sync::RwLock<EgressPolicy>,
    resolver: &Arc<dyn HostResolver>,
    proxy_addr: SocketAddr,
    audit: &AuditSink,
) -> Result<TcpStream, (u16, String)> {
    let rest = target.split_once("://").map(|(_, r)| r).unwrap_or(target);
    let (authority, path) = match rest.find('/') {
        Some(index) => (&rest[..index], &rest[index..]),
        None => (rest, "/"),
    };
    let (host, port) = split_authority(authority).ok_or((400, "目标地址不合法".to_string()))?;
    let (ips, reason) = decide(&host, port, policy, resolver, Some(proxy_addr));
    let Some(ips) = ips else {
        audit(EgressAudit {
            target: target.to_string(),
            kind: "http",
            allowed: false,
            reason: reason.clone(),
        });
        return Err((403, reason));
    };
    let mut upstream = connect_any(&ips, port).await.map_err(|error| {
        let reason = format!("连接目标失败：{error}");
        audit(EgressAudit {
            target: target.to_string(),
            kind: "http",
            allowed: false,
            reason: reason.clone(),
        });
        (502, reason)
    })?;
    audit(EgressAudit {
        target: target.to_string(),
        kind: "http",
        allowed: true,
        reason: format!(
            "pinned {}",
            upstream.peer_addr().map(|a| a.ip()).unwrap_or(ips[0])
        ),
    });
    // 改写为 origin-form 后把原始头部逐行转发（Host 头保持客户端给的值）。
    let rewritten = format!("{method} {path} HTTP/1.1\r\n");
    upstream
        .write_all(rewritten.as_bytes())
        .await
        .map_err(|error| (500, error.to_string()))?;
    for header in headers {
        // 去掉代理相关的连接管理头，其余原样转发。
        let lower = header.to_ascii_lowercase();
        if lower.starts_with("proxy-") || lower.starts_with("connection:") {
            continue;
        }
        upstream
            .write_all(header.as_bytes())
            .await
            .map_err(|error| (500, error.to_string()))?;
    }
    upstream
        .write_all(b"\r\n")
        .await
        .map_err(|e| (500, e.to_string()))?;
    upstream.flush().await.map_err(|e| (500, e.to_string()))?;
    Ok(upstream)
}

fn decide(
    host: &str,
    port: u16,
    policy: &std::sync::RwLock<EgressPolicy>,
    resolver: &Arc<dyn HostResolver>,
    proxy_addr: Option<SocketAddr>,
) -> (Option<Vec<IpAddr>>, String) {
    let current = match policy.read() {
        Ok(guard) => guard.clone(),
        Err(_) => EgressPolicy::new(&[], false),
    };
    match evaluate_authority(host, port, &current, resolver.as_ref(), proxy_addr) {
        Ok(ips) => (Some(ips), String::new()),
        Err(reason) => (None, reason),
    }
}

async fn connect_any(ips: &[IpAddr], port: u16) -> io::Result<TcpStream> {
    let mut last: Option<io::Error> = None;
    for ip in ips {
        match TcpStream::connect(SocketAddr::new(*ip, port)).await {
            Ok(stream) => return Ok(stream),
            Err(error) => last = Some(error),
        }
    }
    Err(last.unwrap_or_else(|| io::Error::other("没有可用地址")))
}

/// 双向裸拷贝（CONNECT 隧道 / HTTP 转发共用）。`tokio::io::split` 消费所有权
/// 并共享 BufStream 内部缓冲，保证头部之后已预读的字节不丢失。
async fn tunnel(client: BufStream<TcpStream>, upstream: TcpStream) -> Result<(), String> {
    let (mut cr, mut cw) = tokio::io::split(client);
    let (mut ur, mut uw) = tokio::io::split(upstream);
    let to_up = tokio::io::copy(&mut cr, &mut uw);
    let to_client = tokio::io::copy(&mut ur, &mut cw);
    let outcome = tokio::time::timeout(std::time::Duration::from_secs(TUNNEL_IDLE_SECS), async {
        tokio::try_join!(to_up, to_client)?;
        Ok::<(), io::Error>(())
    })
    .await;
    match outcome {
        Err(_) => Err("隧道空闲超时".to_string()),
        Ok(Err(error)) => Err(error.to_string()),
        Ok(Ok(())) => Ok(()),
    }
}

async fn deny(client: &mut BufStream<TcpStream>, code: u16, reason: &str) -> io::Result<()> {
    let body = format!("{{\"error\":\"{reason}\"}}");
    let head = format!(
        "HTTP/1.1 {code} Blocked\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        body.len()
    );
    client.write_all(head.as_bytes()).await?;
    client.write_all(body.as_bytes()).await?;
    client.flush().await
}

fn split_authority(raw: &str) -> Option<(String, u16)> {
    let (host, port) = raw.rsplit_once(':')?;
    let port: u16 = port.parse().ok()?;
    Some((host.to_string(), port))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::Ipv4Addr;
    use tokio::io::AsyncReadExt;

    struct MockResolver(Vec<IpAddr>);

    impl HostResolver for MockResolver {
        fn resolve(&self, _host: &str, _port: u16) -> Result<Vec<IpAddr>, String> {
            Ok(self.0.clone())
        }
    }

    fn strict() -> EgressPolicy {
        EgressPolicy::new(&[], false)
    }

    fn mock(ips: &[&str]) -> Arc<dyn HostResolver> {
        Arc::new(MockResolver(
            ips.iter().map(|ip| ip.parse().unwrap()).collect(),
        ))
    }

    /// 回归（BW-11 真实 E2E 暴露）：应用 `setup` 在主线程执行，不在 Tokio 上下文里。
    /// 原实现在这里同步调用 `TcpListener::from_std`，启动即 panic
    /// （there is no reactor running）。必须用普通 `#[test]` 复现，`#[tokio::test]`
    /// 会掩盖这个问题。
    #[test]
    fn proxy_starts_outside_a_tokio_runtime() {
        let audit: AuditSink = Arc::new(|_| {});
        let (proxy, _shared) =
            EgressProxy::start(EgressPolicy::new(&[], true), mock(&["127.0.0.1"]), audit)
                .expect("代理必须能在无 Tokio 运行时上下文时启动");
        assert!(proxy.port > 0);
        // std 监听器已处于 listen 状态：即使 accept 循环还没跑起来，连接也进入 backlog。
        std::net::TcpStream::connect(("127.0.0.1", proxy.port)).expect("应能连上代理端口");
    }

    #[test]
    fn literal_public_ip_is_allowed() {
        let ips = evaluate_authority("93.184.216.34", 443, &strict(), &*mock(&[]), None).unwrap();
        assert_eq!(ips, vec![IpAddr::V4(Ipv4Addr::new(93, 184, 216, 34))]);
    }

    #[test]
    fn private_and_loopback_literals_are_denied() {
        for host in [
            "127.0.0.1",
            "10.0.0.5",
            "192.168.1.1",
            "172.16.0.9",
            "169.254.169.254",
            "::1",
            "fc00::1",
            "fe80::2",
            "::ffff:127.0.0.1",
        ] {
            let error = evaluate_authority(host, 80, &strict(), &*mock(&[]), None).unwrap_err();
            assert!(error.contains("禁止"), "{host} 应被拒绝：{error}");
        }
    }

    #[test]
    fn metadata_hostnames_are_denied_even_with_local() {
        let policy = EgressPolicy::new(&[], true);
        for host in ["metadata.google.internal", "instance-data"] {
            assert!(evaluate_authority(host, 80, &policy, &*mock(&[]), None).is_err());
        }
    }

    #[test]
    fn multi_record_any_private_denies_whole_name() {
        // example.test 同时解析出公网与内网记录：整体拒绝。
        let error = evaluate_authority(
            "example.test",
            443,
            &strict(),
            &*mock(&["93.184.216.34", "10.1.2.3"]),
            None,
        )
        .unwrap_err();
        assert!(error.contains("10.1.2.3"), "{error}");
    }

    #[test]
    fn rebinding_second_answer_cannot_take_effect() {
        // 代理只调用一次 resolve；后续连接固定用返回的已校验 IP。
        // mock 永远返回公网记录，验证连接目标即解析结果（无二次解析路径）。
        let ips = evaluate_authority(
            "rebind.test",
            80,
            &strict(),
            &*mock(&["93.184.216.34"]),
            None,
        )
        .unwrap();
        assert_eq!(ips.len(), 1);
        assert!(ip_allowed(ips[0], false));
    }

    #[test]
    fn allow_local_opens_loopback_but_not_metadata_ranges() {
        let policy = EgressPolicy::new(&[], true);
        assert!(evaluate_authority("127.0.0.1", 5173, &policy, &*mock(&[]), None).is_ok());
        assert!(evaluate_authority("169.254.169.254", 80, &policy, &*mock(&[]), None).is_err());
    }

    #[test]
    fn blocked_hosts_match_suffix() {
        let policy = EgressPolicy::new(&["evil.example".to_string()], false);
        let error = evaluate_authority(
            "cdn.evil.example",
            443,
            &policy,
            &*mock(&["93.184.216.34"]),
            None,
        )
        .unwrap_err();
        assert!(error.contains("evil.example"), "{error}");
        // 前缀相似但不属于该域：不能误伤。
        assert!(evaluate_authority(
            "evil.example.com",
            443,
            &policy,
            &*mock(&["93.184.216.34"]),
            None
        )
        .is_ok());
    }

    #[test]
    fn proxy_loopback_target_is_denied() {
        let addr = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), 8899);
        let error = evaluate_authority(
            "127.0.0.1",
            8899,
            &EgressPolicy::new(&[], true),
            &*mock(&[]),
            Some(addr),
        )
        .unwrap_err();
        assert!(error.contains("回环"), "{error}");
    }

    #[test]
    fn ipv6_mapped_private_is_denied() {
        let mapped: IpAddr = "::ffff:10.0.0.1".parse().unwrap();
        assert!(!ip_allowed(mapped, false));
        let loopback_mapped: IpAddr = "::ffff:127.0.0.1".parse().unwrap();
        assert!(!ip_allowed(loopback_mapped, false));
    }

    #[tokio::test]
    async fn connect_tunnel_pins_resolved_ip() {
        // 起一个本地回显「上游」，让代理把 example.test 解析到 127.0.0.1。
        // allow_local=true 场景验证 CONNECT 隧道真实可用且连接由代理发起。
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_addr = listener.local_addr().unwrap();
        tokio::spawn(async move {
            let (mut stream, _) = listener.accept().await.unwrap();
            let mut buf = [0u8; 8];
            if let Ok(read) = stream.read(&mut buf).await {
                let _ = stream.write_all(&buf[..read]).await;
                let _ = stream.flush().await;
            }
        });
        let policy = EgressPolicy::new(&[], true);
        let audit: AuditSink = Arc::new(|_| {});
        let resolver = mock(&["127.0.0.1"]);
        let (proxy, shared) = EgressProxy::start(policy, resolver, audit).unwrap();
        let _ = shared;
        let mut client = TcpStream::connect(format!("127.0.0.1:{}", proxy.port))
            .await
            .unwrap();
        client
            .write_all(
                format!(
                    "CONNECT example.test:{} HTTP/1.1\r\n\r\n",
                    upstream_addr.port()
                )
                .as_bytes(),
            )
            .await
            .unwrap();
        let mut head = vec![0u8; 64];
        let read = client.read(&mut head).await.unwrap();
        let response = String::from_utf8_lossy(&head[..read]).to_string();
        assert!(response.starts_with("HTTP/1.1 200"), "{response}");
        // 隧道内数据应被回显（证明连接目标就是 mock 解析出的上游）。
        client.write_all(b"ping").await.unwrap();
        let mut echo = [0u8; 4];
        client.read_exact(&mut echo).await.unwrap();
        assert_eq!(&echo, b"ping");
        proxy.stop();
    }

    #[tokio::test]
    async fn denied_connect_returns_403_and_audits() {
        let seen = Arc::new(std::sync::Mutex::new(Vec::<EgressAudit>::new()));
        let sink_seen = Arc::clone(&seen);
        let audit: AuditSink = Arc::new(move |record| sink_seen.lock().unwrap().push(record));
        let (proxy, _shared) = EgressProxy::start(strict(), mock(&["10.0.0.1"]), audit).unwrap();
        let mut client = TcpStream::connect(format!("127.0.0.1:{}", proxy.port))
            .await
            .unwrap();
        client
            .write_all(b"CONNECT internal.test:80 HTTP/1.1\r\n\r\n")
            .await
            .unwrap();
        let mut head = vec![0u8; 128];
        let read = client.read(&mut head).await.unwrap();
        let response = String::from_utf8_lossy(&head[..read]).to_string();
        assert!(response.starts_with("HTTP/1.1 403"), "{response}");
        let records = seen.lock().unwrap();
        assert_eq!(records.len(), 1);
        assert!(!records[0].allowed);
        assert!(records[0].reason.contains("10.0.0.1"));
        proxy.stop();
    }
}
