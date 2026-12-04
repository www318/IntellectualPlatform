"""Batch 1：统一访问上下文 ``ContextAccess`` 的来源约束。

租户只能来自可信认证上下文（JWT / 已验证签名），绝不接受请求体自报的
tenant_id；服务身份与用户身份必须可区分。
"""
from __future__ import annotations

import uuid

import pytest

from services.api.context_access import (
    ContextAccess,
    ContextAccessError,
    tenant_of,
)


def test_from_auth_takes_tenant_from_token_context_only():
    tenant_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())
    access = ContextAccess.from_auth({"tenant": tenant_id, "sub": user_id, "roles": ["admin"]})
    assert access.tenant_id == tenant_id
    assert access.user_id == user_id
    assert access.roles == ("admin",)
    assert not access.is_service

    # 令牌上下文缺 tenant → 拒绝（而不是回退到别的字段）。
    with pytest.raises(ContextAccessError):
        ContextAccess.from_auth({"sub": user_id, "tenant_id": tenant_id})
    with pytest.raises(ContextAccessError):
        ContextAccess.from_auth("not-a-mapping")


def test_service_identity_is_marked_and_validated():
    tenant_id = str(uuid.uuid4())
    access = ContextAccess.service(tenant_id, source="internal")
    assert access.is_service
    assert access.user_id is None
    assert access.tenant_id == tenant_id

    with pytest.raises(ContextAccessError):
        ContextAccess.service("", source="worker")
    with pytest.raises(ContextAccessError):
        ContextAccess.service("not-a-uuid", source="worker")
    # 来源必须在白名单内，防止调用方自造 "trusted" 标签。
    with pytest.raises(ContextAccessError):
        ContextAccess.service(tenant_id, source="attacker")


def test_tenant_of_accepts_access_or_transition_string():
    tenant_id = str(uuid.uuid4())
    assert tenant_of(ContextAccess.service(tenant_id)) == tenant_id
    assert tenant_of(tenant_id) == tenant_id
    with pytest.raises(ContextAccessError):
        tenant_of("nope")
    with pytest.raises(ContextAccessError):
        tenant_of(None)
