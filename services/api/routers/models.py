"""Request bodies accepted by the IPX HTTP API.

They live in one module because several routers accept the same body type
(for example ``QueryRequest`` is used by both the knowledge and agent routes).
"""
from __future__ import annotations

import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class RegisterRequest(BaseModel):
    tenant_name: str = Field(min_length=2, max_length=120)
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=10, max_length=200)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Enter a valid email address")
        return value


class LoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str
    tenant_slug: str | None = Field(default=None, min_length=2, max_length=120)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Enter a valid email address")
        return value


class KnowledgeBaseRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)


class QueryRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    limit: int = Field(default=5, ge=1, le=20)
    conversation_id: str | None = Field(default=None, max_length=64)
    agent_id: str | None = None

    @field_validator("conversation_id", "agent_id", mode="before")
    @classmethod
    def _stringify_identifier(cls, value):
        # 恢复运行/队列执行会直接把 agent_runs 的 UUID 列喂进这个模型。
        return str(value) if isinstance(value, UUID) else value


class AgentRunRequest(BaseModel):
    knowledge_base_id: str
    agent_id: str | None = None
    question: str = Field(min_length=2, max_length=2000)
    limit: int = Field(default=5, ge=1, le=20)
    conversation_id: str | None = Field(default=None, max_length=64)


class EntityAliasRequest(BaseModel):
    alias: str = Field(min_length=1, max_length=200)

    @field_validator("alias")
    @classmethod
    def strip_alias(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("alias is required")
        return value


class EntityMergeRequest(BaseModel):
    source_entity_id: str = Field(min_length=8, max_length=64)


class AgentCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=1000)
    tool_ids: list[str] = Field(default_factory=list, max_length=40)
    max_steps: int = Field(default=8, ge=1, le=32)


class AgentToolBindingRequest(BaseModel):
    enabled: bool = True
    requires_approval: bool = False


class McpServerCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    endpoint_url: str = Field(min_length=10, max_length=2048)
    auth_env: str = Field(default="", pattern=r"^(|IPX_MCP_TOKEN_[A-Z0-9_]+)$")


class DataSourceCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    kind: str = Field(min_length=2, max_length=40)
    config: dict = Field(default_factory=dict)
    knowledge_base_id: str
    sync_mode: Literal["full", "incremental"] = "incremental"
    schedule: str = Field(default="manual", max_length=64)


class DataSourceUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    config: dict | None = None
    sync_mode: Literal["full", "incremental"] | None = None
    schedule: str | None = Field(default=None, max_length=64)
    status: Literal["active", "paused"] | None = None


class OAuthConnectionCreateRequest(BaseModel):
    provider: Literal["github", "google", "feishu"]
    name: str = Field(min_length=1, max_length=120)
    client_id_env: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,80}$")
    client_secret_env: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,80}$")
    scopes: str = Field(default="", max_length=1000)


class DocumentAclRequest(BaseModel):
    entries: list[dict] = Field(default_factory=list, max_length=200)


class SyncMcpServerRequest(BaseModel):
    pass


class McpEndpointCreateRequest(BaseModel):
    """Registration payload for a remote MCP endpoint (WP11.4)."""

    name: str = Field(min_length=2, max_length=100)
    endpointUrl: str = Field(min_length=10, max_length=2048)
    authSecretRef: str = Field(default="", pattern=r"^(|IPX_TOOL_SECRET_[A-Z0-9_]+|IPX_MCP_TOKEN_[A-Z0-9_]+)$")
    protocolVersion: str = Field(default="", max_length=32)


class ToolApprovalDecisionRequest(BaseModel):
    decision: str = Field(pattern=r"^(approved|rejected)$")
    reason: str = Field(default="", max_length=500)


class FeishuUserMappingRequest(BaseModel):
    open_id: str = Field(min_length=3, max_length=160)
    user_id: str
    default_knowledge_base_id: str | None = None


class FeishuChatBindingRequest(BaseModel):
    chat_id: str = Field(min_length=3, max_length=160)
    knowledge_base_id: str
    enabled: bool = True


class OrganizationRequest(BaseModel):
    name: str = Field(min_length=2, max_length=160)


class PresignUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    media_type: str = Field(min_length=1, max_length=160)
    byte_size: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[a-fA-F0-9]{64}$")


class WorkflowDefinitionRequest(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    description: str = Field(default="", max_length=1000)
    definition: dict
