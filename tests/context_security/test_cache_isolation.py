"""Batch 3 · P1：缓存隔离——进程/Redis 缓存的租户边界。

约定：
- 服务**租户数据**的缓存 key 必须含 tenant_id（限流、设备在位/能力）；
- **平台全局**内容（guidance 语料）跨租户共享，缓存 key 不含租户（设计如此），
  以目录断言钉死该边界，防止日后把租户数据塞进全局缓存。
"""
from __future__ import annotations

import pytest
from testlib import runtime_connection

pytestmark = pytest.mark.security


def test_presence_keys_are_tenant_scoped():
    from services.device_gateway.presence import Presence

    key_a = Presence.key("tenant-a", "device-1")
    key_b = Presence.key("tenant-b", "device-1")
    assert key_a != key_b
    assert "tenant-a" in key_a and "device-1" in key_a
    assert "tenant-b" in key_b


def test_rate_limit_budget_is_isolated_per_tenant_scope(monkeypatch):
    from services.api import ratelimit

    recorded: dict[str, int] = {}

    class FakeRedis:
        def incr(self, key):
            recorded[key] = recorded.get(key, 0) + 1
            return recorded[key]

        def expire(self, key, ttl):
            return True

    monkeypatch.setattr(ratelimit, "client", lambda: FakeRedis())
    monkeypatch.setenv("IPX_RATE_LIMIT_PER_MINUTE", "2")

    for _ in range(2):
        allowed, _, _ = ratelimit.check("tenant-a:1.2.3.4", limit=2)
        assert allowed
    blocked, remaining, retry = ratelimit.check("tenant-a:1.2.3.4", limit=2)
    assert not blocked and remaining == 0 and retry > 0

    # 另一租户预算独立，不被 tenant-a 的耗尽拖累。
    allowed_b, remaining_b, _ = ratelimit.check("tenant-b:1.2.3.4", limit=2)
    assert allowed_b and remaining_b == 1

    assert any("tenant-a" in key for key in recorded)
    assert any("tenant-b" in key for key in recorded)


def test_guidance_corpus_is_global_content_not_tenant_data():
    """钉死缓存边界：guidance 表无 tenant 列（全局语料），记忆表必须有。"""
    with runtime_connection() as runtime:
        columns = runtime.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name IN "
            "('guidance_guides','guidance_releases','agent_memories','fact_candidates')"
        ).fetchall()
    by_table: dict[str, set[str]] = {}
    for table_name, column_name in columns:
        by_table.setdefault(str(table_name), set()).add(str(column_name))
    assert "tenant_id" not in by_table.get("guidance_guides", set())
    assert "tenant_id" not in by_table.get("guidance_releases", set())
    assert "tenant_id" in by_table.get("agent_memories", set())
    assert "tenant_id" in by_table.get("fact_candidates", set())
