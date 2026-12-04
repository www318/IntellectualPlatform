"""受控的 Agent Card 发现。

远端 Agent Card 是不可信输入：URL 由用户给出，正文由对方控制。因此出站请求
沿用 Web 抓取的网络安全层——协议、端口、凭据与每一跳的 DNS 解析结果都要过
SSRF 校验，重定向手动跟随，响应大小有上限。
"""
from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from services.a2a.protocol import AGENT_CARD_WELL_KNOWN_PATH
from services.web_search.security import UnsafeURLError, validate_url

logger = logging.getLogger("ipx.a2a.discovery")

MAX_REDIRECTS = 3
#: Agent Card 是一份声明文件，不该有 MB 级正文；上限同时防止被当成下载通道。
MAX_CARD_BYTES = 256 * 1024
DEFAULT_TIMEOUT_SECONDS = 10.0
JSON_TYPES = {"application/json", "application/a2a+json", "text/json"}
USER_AGENT = "IPX-A2A-Discovery/1.0"


class DiscoveryError(RuntimeError):
    """发现失败：地址不安全、响应不是 Agent Card 或网络错误。"""


def card_url(base_url: str) -> str:
    """把 Agent 根地址补成标准发现入口。

    已经指向 ``.well-known/agent-card.json`` 的地址原样返回，避免注册时把
    完整 Card 地址再拼一次。
    """
    value = (base_url or "").strip()
    if not value:
        raise DiscoveryError("发现地址不能为空")
    path = urlsplit(value).path.rstrip("/")
    if path.endswith(AGENT_CARD_WELL_KNOWN_PATH):
        return value
    return value.rstrip("/") + AGENT_CARD_WELL_KNOWN_PATH


async def fetch_agent_card(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = MAX_CARD_BYTES,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """取回并解析 Agent Card JSON；不做语义校验，也不落库。

    调用方负责用 :func:`services.a2a.protocol.card_from_dict` 校验后再登记，
    这样「取到了」与「可以登记」是两件可分别观察的事。
    """
    try:
        current = assert_safe_https(url)
    except UnsafeURLError as error:
        raise DiscoveryError(f"发现地址不安全：{error}") from error

    async with httpx.AsyncClient(
        timeout=timeout,
        transport=transport,
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    ) as client:
        for _ in range(MAX_REDIRECTS + 1):
            try:
                async with client.stream("GET", current) as response:
                    if response.is_redirect:
                        location = response.headers.get("location", "")
                        if not location:
                            raise DiscoveryError("重定向缺少 Location")
                        try:
                            current = assert_safe_https(urljoin(current, location))
                        except UnsafeURLError as error:
                            raise DiscoveryError(f"重定向目标不安全：{error}") from error
                        continue
                    if response.status_code >= 400:
                        raise DiscoveryError(f"Agent Card 请求返回 HTTP {response.status_code}")
                    media_type = _media_type(response.headers.get("content-type", ""))
                    if media_type and media_type not in JSON_TYPES:
                        raise DiscoveryError(f"Agent Card 内容类型不受支持：{media_type}")
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > max_bytes:
                            raise DiscoveryError(f"Agent Card 超过 {max_bytes} 字节上限")
                        chunks.append(chunk)
                    body = b"".join(chunks)
            except httpx.HTTPError as error:
                raise DiscoveryError(f"Agent Card 请求失败：{error}") from error
            return _decode(body)
    raise DiscoveryError("重定向次数过多")


def assert_safe_https(url: str) -> str:
    """SSRF 校验 + 跨组织通信必须走 TLS。

    所有 A2A 出站请求（Card 发现、令牌端点）都必须经过这里，不能各写各的。
    """
    value = validate_url(url)
    if urlsplit(value).scheme != "https":
        raise UnsafeURLError("跨组织 Agent 通信只允许 https")
    return value


def _media_type(header: str) -> str:
    return (header or "").split(";")[0].strip().lower()


def _decode(body: bytes) -> dict[str, Any]:
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DiscoveryError(f"Agent Card 不是合法 JSON：{error}") from error
    if not isinstance(data, dict):
        raise DiscoveryError("Agent Card 必须是 JSON 对象")
    return data
