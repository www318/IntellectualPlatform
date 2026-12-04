//! 浏览器 URL 安全策略。
//!
//! 分两套策略：用户手动导航可以访问本地开发地址；Agent 自动导航默认拒绝
//! loopback、私有网段、链路本地、云元数据地址与未授权内部服务。重定向会在
//! `on_navigation` 中再次经过同一套判断，因此「最初地址合法、跳转后进入危险
//! 地址」也会被拦下。
//!
//! 域名解析校验无法放在同步的 `on_navigation` 回调里，Agent 导航在执行前由
//! 命令层单独做 DNS 解析检查（见 `commands::validate_agent_navigation`）。

use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};

use tauri::Url;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum NavigationScope {
    #[default]
    User,
    Agent,
}

#[derive(Debug, Clone, Default)]
pub struct UrlPolicy {
    pub blocked_hosts: Vec<String>,
    pub scope: NavigationScope,
    /// 用户策略是否允许本地 / 内网目标，对应设置里的「允许浏览本地/内网」。
    ///
    /// 默认 `false`，与受控出口代理的默认策略一致。BW-11 实测证明 macOS 上
    /// WebView 的本地网络流量**不经过出口代理**，因此顶层导航必须自己把关，
    /// 否则 `allowLocalEgress` 对回环地址完全无效。
    pub allow_local: bool,
}

impl UrlPolicy {
    pub fn new(blocked_hosts: &[String]) -> Self {
        Self {
            blocked_hosts: blocked_hosts
                .iter()
                .map(|host| host.trim().to_lowercase())
                .filter(|host| !host.is_empty())
                .collect(),
            scope: NavigationScope::User,
            allow_local: false,
        }
    }

    pub fn agent(blocked_hosts: &[String]) -> Self {
        Self {
            scope: NavigationScope::Agent,
            ..Self::new(blocked_hosts)
        }
    }

    pub fn with_agent_scope(mut self, agent: bool) -> Self {
        self.scope = if agent {
            NavigationScope::Agent
        } else {
            NavigationScope::User
        };
        self
    }

    /// 设置用户策略的本地 / 内网开关（Agent 策略不受影响，始终严格）。
    pub fn with_local(mut self, allow_local: bool) -> Self {
        self.allow_local = allow_local;
        self
    }

    pub fn parse(&self, raw: &str) -> Result<Url, String> {
        let trimmed = raw.trim();
        if trimmed.is_empty() {
            return Err("地址不能为空".to_string());
        }
        let parsed: Url = trimmed.parse().map_err(|_| "无法识别该地址".to_string())?;
        self.check(&parsed)?;
        Ok(parsed)
    }

    pub fn check(&self, url: &Url) -> Result<(), String> {
        if !matches!(url.scheme(), "http" | "https") {
            return Err("仅支持 http/https 地址".to_string());
        }
        if !url.username().is_empty() || url.password().is_some() {
            return Err("地址不能内嵌账号密码".to_string());
        }
        let Some(host) = url.host_str() else {
            return Err("地址缺少有效域名".to_string());
        };
        let host = host.to_lowercase();
        for blocked in &self.blocked_hosts {
            if host == *blocked || host.ends_with(&format!(".{blocked}")) {
                return Err(format!("已按策略拦截该域名：{blocked}"));
            }
        }
        if self.scope == NavigationScope::Agent {
            check_agent_target(&host)?;
        } else {
            check_user_target(&host, self.allow_local)?;
        }
        Ok(())
    }
}

/// 用户策略的目标检查（字面 IP + 主机名，不做 DNS）。
///
/// 判定与受控出口代理的 `egress::decide` 一致：
/// * 链路本地（含 `169.254.169.254`）、未指定、广播、`0/8`、CGNAT、基准网段与
///   云元数据主机名 **始终拒绝**；
/// * 回环、RFC1918、IPv6 ULA 由 `allow_local` 决定。
///
/// 域名不在这里解析（同步回调里做不到），由命令层的 `validate_user_navigation`
/// 在导航前补一次解析校验。
pub fn check_user_target(host: &str, allow_local: bool) -> Result<(), String> {
    let host = host.trim_end_matches('.').to_lowercase();
    if is_forbidden_hostname(&host) && !allow_local {
        return Err(format!("出口策略禁止访问内部主机：{host}"));
    }
    if is_metadata_hostname(&host) {
        return Err(format!("出口策略禁止访问云元数据主机：{host}"));
    }
    if let Some(ip) = ip_of_host(&host) {
        if !super::egress::ip_allowed(ip, allow_local) {
            return Err(format!("出口策略禁止连接目标地址：{ip}"));
        }
    }
    Ok(())
}

/// 云元数据主机名：无论本地出口开关如何都拒绝。
pub fn is_metadata_hostname(host: &str) -> bool {
    host == "metadata"
        || host == "metadata.google.internal"
        || host == "instance-data"
        || host.ends_with(".metadata.google.internal")
}

/// Agent 导航的字面目标检查（不做 DNS）。返回 Err 表示明确禁止。
pub fn check_agent_target(host: &str) -> Result<(), String> {
    let host = host.trim_end_matches('.').to_lowercase();
    if is_forbidden_hostname(&host) {
        return Err(format!("Agent 不能访问本地或内部地址：{host}"));
    }
    if let Some(ip) = ip_of_host(&host) {
        if is_forbidden_ip(ip) {
            return Err(format!("Agent 不能访问私有或本地地址：{ip}"));
        }
    }
    Ok(())
}

pub fn is_forbidden_hostname(host: &str) -> bool {
    if host == "localhost"
        || host.ends_with(".localhost")
        || host.ends_with(".local")
        || host == "metadata"
        || host == "metadata.google.internal"
        || host == "instance-data"
    {
        return true;
    }
    false
}

pub fn ip_of_host(host: &str) -> Option<IpAddr> {
    host.trim_matches(|ch| ch == '[' || ch == ']')
        .parse::<IpAddr>()
        .ok()
}

pub fn is_forbidden_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(value) => is_forbidden_ipv4(value),
        IpAddr::V6(value) => is_forbidden_ipv6(value),
    }
}

fn is_forbidden_ipv4(ip: Ipv4Addr) -> bool {
    let octets = ip.octets();
    ip.is_loopback()
        || ip.is_private()
        || ip.is_link_local()
        || ip.is_unspecified()
        || ip.is_broadcast()
        || octets[0] == 0
        // 运营商级 NAT 100.64.0.0/10
        || (octets[0] == 100 && (64..=127).contains(&octets[1]))
        // 基准测试网段 198.18.0.0/15
        || (octets[0] == 198 && matches!(octets[1], 18 | 19))
}

fn is_forbidden_ipv6(ip: Ipv6Addr) -> bool {
    if let Some(mapped) = ip.to_ipv4_mapped() {
        return is_forbidden_ipv4(mapped);
    }
    let segments = ip.segments();
    ip.is_loopback()
        || ip.is_unspecified()
        // fc00::/7 唯一本地地址
        || (segments[0] & 0xfe00) == 0xfc00
        // fe80::/10 链路本地
        || (segments[0] & 0xffc0) == 0xfe80
}

/// 判断两个地址是否指向同一个页面（忽略片段标识）。
pub fn same_document(left: &str, right: &str) -> bool {
    if left == right {
        return true;
    }
    match (left.parse::<Url>(), right.parse::<Url>()) {
        (Ok(left), Ok(right)) => {
            left.scheme() == right.scheme()
                && left.host_str() == right.host_str()
                && left.port_or_known_default() == right.port_or_known_default()
                && left.path() == right.path()
                && left.query() == right.query()
        }
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_http_and_https_are_allowed() {
        let policy = UrlPolicy::default();
        assert!(policy.parse("https://example.com").is_ok());
        // 默认策略拒绝本地地址（与出口代理默认策略一致）。
        assert!(policy.parse("http://localhost:5173").is_err());
        assert!(policy.parse("file:///etc/passwd").is_err());
        assert!(policy.parse("javascript:alert(1)").is_err());
        assert!(policy.parse("https://user:pass@example.com").is_err());
    }

    #[test]
    fn blocked_hosts_match_subdomains() {
        let policy = UrlPolicy::new(&["example.com".to_string()]);
        assert!(policy.parse("https://example.com").is_err());
        assert!(policy.parse("https://docs.example.com/a").is_err());
        assert!(policy.parse("https://example.org").is_ok());
    }

    #[test]
    fn user_scope_blocks_local_by_default() {
        let policy = UrlPolicy::new(&[]);
        for url in [
            "http://localhost:5173",
            "http://app.localhost",
            "http://printer.local/",
            "http://127.0.0.1:8080",
            "http://10.0.0.8",
            "http://172.16.0.1",
            "http://192.168.1.1",
            "http://[::1]/",
            "http://[fc00::1]/",
        ] {
            assert!(policy.parse(url).is_err(), "默认应拦截 {url}");
        }
        assert!(policy.parse("https://example.com/docs").is_ok());
    }

    #[test]
    fn local_switch_opens_loopback_and_private_only() {
        let policy = UrlPolicy::new(&[]).with_local(true);
        for url in [
            "http://localhost:5173",
            "http://127.0.0.1:8080",
            "http://10.0.0.8",
            "http://192.168.1.1",
            "http://[::1]/",
            "http://[fc00::1]/",
        ] {
            assert!(policy.parse(url).is_ok(), "开关打开后应放行 {url}");
        }
        // 链路本地 / 元数据 / CGNAT / 基准网段不受开关影响。
        for url in [
            "http://169.254.169.254/latest/meta-data/",
            "http://[fe80::1]/",
            "http://100.100.100.200/",
            "http://198.18.0.1/",
            "http://0.0.0.0/",
            "http://metadata.google.internal/",
            "http://instance-data/",
        ] {
            assert!(policy.parse(url).is_err(), "开关打开后仍应拦截 {url}");
        }
    }

    #[test]
    fn agent_scope_blocks_loopback_private_and_metadata() {
        let policy = UrlPolicy::agent(&[]);
        for url in [
            "http://localhost:5173",
            "http://app.localhost",
            "http://127.0.0.1",
            "http://127.10.0.1",
            "http://10.0.0.8",
            "http://172.16.0.1",
            "http://192.168.1.1",
            "http://169.254.169.254/latest/meta-data",
            "http://[::1]/",
            "http://[fc00::1]/",
            "http://[fe80::1]/",
            "http://metadata.google.internal/",
            "http://printer.local/",
            "http://0.0.0.0/",
        ] {
            assert!(policy.parse(url).is_err(), "应拦截 {url}");
        }
        assert!(policy.parse("https://example.com/docs").is_ok());
    }

    #[test]
    fn ipv4_mapped_ipv6_is_checked_as_ipv4() {
        assert!(is_forbidden_ip("::ffff:127.0.0.1".parse().unwrap()));
        assert!(is_forbidden_ip("::ffff:192.168.1.10".parse().unwrap()));
        assert!(!is_forbidden_ip("::ffff:8.8.8.8".parse().unwrap()));
    }

    #[test]
    fn same_document_ignores_fragments_only() {
        assert!(same_document("https://a.com/x#1", "https://a.com/x#2"));
        assert!(!same_document("https://a.com/x", "https://a.com/y"));
        assert!(!same_document("https://a.com/x", "https://b.com/x"));
    }
}
