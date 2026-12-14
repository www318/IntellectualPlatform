"""Browser 抓取的 URL 安全边界（纯 stdlib，无服务依赖）。

原先位于 ``services.web_search.security`` 与 ``services/browser_runtime.security``。
下沉到 packages 后，Connector Hub 的 Web Connector 与 services 层共用同一套
SSRF 防护、协议/端口白名单与域名白名单实现；services 侧保留同名模块作为
向后兼容的 re-export。``socket`` 必须在模块级导入，供测试 monkeypatch
``services.web_search.security.socket.getaddrinfo`` 时作用于同一个 stdlib 模块对象。
"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_PORTS = {None, 80, 443}
MAX_URL_LENGTH = 2048


class UnsafeURLError(ValueError):
    """URL 不安全或不在允许范围内。"""


def _is_blocked(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any((
        address.is_private, address.is_loopback, address.is_link_local,
        address.is_multicast, address.is_reserved, address.is_unspecified,
    ))


def validate_url(url: str, *, allow_private: bool = False) -> str:
    """校验 URL 并返回规范化后的形式；不合法时抛 ``UnsafeURLError``。"""
    value = (url or "").strip()
    if not value:
        raise UnsafeURLError("URL 不能为空")
    if len(value) > MAX_URL_LENGTH:
        raise UnsafeURLError("URL 过长")
    parts = urlsplit(value)
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise UnsafeURLError("只允许 http/https")
    if parts.username or parts.password:
        raise UnsafeURLError("URL 不能包含凭据")
    if not parts.hostname:
        raise UnsafeURLError("URL 缺少主机名")
    try:
        port = parts.port
    except ValueError as error:
        raise UnsafeURLError("URL 端口不合法") from error
    if port not in ALLOWED_PORTS:
        raise UnsafeURLError(f"端口 {port} 不在允许范围内")
    assert_public_host(parts.hostname, allow_private=allow_private)
    return value


def assert_public_host(host: str, *, allow_private: bool = False) -> None:
    """解析主机名并拒绝任何指向内网/保留地址的结果。

    检查全部解析结果而不是第一条：DNS 轮询或双栈环境下，只要有一条指向
    127.0.0.1/169.254.x/10.x 就必须整体拒绝。
    """
    if allow_private:
        return
    # 字面量 IP 直接判定，避免被 DNS 解析结果（或伪造解析）绕过。
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if _is_blocked(literal):
            raise UnsafeURLError(f"目标地址 {host} 属于内网或保留地址")
        return
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as error:
        raise UnsafeURLError(f"无法解析主机：{host}") from error
    if not infos:
        raise UnsafeURLError(f"无法解析主机：{host}")
    for info in infos:
        raw = info[4][0]
        try:
            address = ipaddress.ip_address(raw)
        except ValueError:
            raise UnsafeURLError(f"无法识别的地址：{raw}")
        if _is_blocked(address):
            raise UnsafeURLError(f"目标地址 {raw} 属于内网或保留地址")


def validate_fetch_url(
    url: str,
    *,
    allow_private: bool = False,
    allowed_hosts: tuple[str, ...] = (),
) -> str:
    """校验抓取目标，返回规范化后的 URL；不安全时抛 ``UnsafeURLError``。"""
    safe = validate_url(url, allow_private=allow_private)
    if allowed_hosts:
        host = (urlsplit(safe).hostname or "").lower()
        if not any(host == item or host.endswith("." + item) for item in allowed_hosts):
            raise UnsafeURLError(f"目标主机 {host} 不在浏览器白名单内")
    return safe


__all__ = [
    "ALLOWED_PORTS",
    "ALLOWED_SCHEMES",
    "MAX_URL_LENGTH",
    "UnsafeURLError",
    "assert_public_host",
    "validate_fetch_url",
    "validate_url",
]
