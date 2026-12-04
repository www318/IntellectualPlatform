"""A2A Server 的部署配置。

这里只有「部署必须能改」的值：受众、公开地址、限额与超时。协议常量（方法名、
Header、错误码、状态枚举）一律来自官方 SDK，不在这里复制一份。
"""
from __future__ import annotations

import os

#: 入站令牌必须携带的受众。合作组织在 ``a2a_organizations.allowed_audiences``
#: 里登记的也是这个值，两边必须一致，否则令牌在任一侧都会被拒绝。
DEFAULT_AUDIENCE = "https://ipx.example/a2a"

#: 入站令牌必须携带的授权范围。缺少它说明对方拿到的是「能进 IPX」的凭证，
#: 而不是「能调用 Agent」的凭证。
REQUIRED_SCOPES = ("a2a.invoke",)

#: 请求体上限。A2A 消息是文本与结构化数据，不需要更大的载荷；先挡住放大攻击，
#: 再谈功能。
DEFAULT_MAX_BODY_BYTES = 256 * 1024

#: 请求级防重放的时间窗。nonce 只在这个窗口内有效，超出即视为过期。
DEFAULT_NONCE_WINDOW_SECONDS = 300

#: 每个合作组织每分钟的请求上限。
DEFAULT_RATE_LIMIT_PER_MINUTE = 120

#: 非流式请求的端到端超时。流式请求不设整体超时（长任务本来就要流），
#: 由任务状态机与撤销策略负责收敛。
DEFAULT_REQUEST_TIMEOUT_SECONDS = 300

#: 执行期间重新评估信任的间隔。撤销与执行之间的时间窗不可能为零，但可以很短。
DEFAULT_RECHECK_INTERVAL_SECONDS = 5

#: 安全停止的硬上限：等到下一个步骤边界就取消，但如果一直没有边界，
#: 到这个时间必须强制取消，不能让已撤销的任务无限期跑下去。
DEFAULT_SAFE_STOP_TIMEOUT_SECONDS = 30

#: 已发布 Card 的缓存时间。内部注册表变化后最迟这么久才会反映到 Card。
DEFAULT_CARD_CACHE_SECONDS = 30

#: 信任策略没有声明并发上限时的兜底值。跨组织执行必须比内部执行更保守。
DEFAULT_MAX_CONCURRENT_TASKS = 3
DEFAULT_MAX_DAILY_TASKS = 100


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def audience() -> str:
    return os.getenv("IPX_A2A_AUDIENCE", DEFAULT_AUDIENCE).strip() or DEFAULT_AUDIENCE


def public_base_url() -> str:
    """对外可达的基地址，用于在 Agent Card 里发布真实 Endpoint。

    没有它就无法诚实地发布端点，因此 Card 发布会失败而不是编一个地址。
    """
    return os.getenv("IPX_A2A_PUBLIC_BASE_URL", "").strip().rstrip("/")


def max_body_bytes() -> int:
    return max(1024, _int("IPX_A2A_MAX_BODY_BYTES", DEFAULT_MAX_BODY_BYTES))


def nonce_window_seconds() -> int:
    return max(1, _int("IPX_A2A_NONCE_WINDOW_SECONDS", DEFAULT_NONCE_WINDOW_SECONDS))


def rate_limit_per_minute() -> int:
    return max(0, _int("IPX_A2A_RATE_LIMIT_PER_MINUTE", DEFAULT_RATE_LIMIT_PER_MINUTE))


def request_timeout_seconds() -> int:
    return max(1, _int("IPX_A2A_REQUEST_TIMEOUT_SECONDS", DEFAULT_REQUEST_TIMEOUT_SECONDS))


def recheck_interval_seconds() -> int:
    return max(1, _int("IPX_A2A_RECHECK_INTERVAL_SECONDS", DEFAULT_RECHECK_INTERVAL_SECONDS))


def safe_stop_timeout_seconds() -> int:
    return max(1, _int("IPX_A2A_SAFE_STOP_TIMEOUT_SECONDS", DEFAULT_SAFE_STOP_TIMEOUT_SECONDS))


def card_cache_seconds() -> int:
    return max(0, _int("IPX_A2A_CARD_CACHE_SECONDS", DEFAULT_CARD_CACHE_SECONDS))


def streaming_enabled() -> bool:
    return os.getenv("IPX_A2A_STREAMING", "true").strip().lower() not in ("0", "false", "no")
