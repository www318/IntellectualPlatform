"""Request bodies accepted by the IPX HTTP API.

They live in one module because several routers accept the same body type
(for example ``QueryRequest`` is used by both the knowledge and agent routes).
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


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


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=512)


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


class ProfileUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    bio: str | None = Field(default=None, max_length=500)

    @field_validator("display_name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Display name cannot be blank")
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
    allowed_tools: list[str] = Field(default_factory=list, max_length=50)
    max_risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "CRITICAL"


class AgentDelegateRequest(BaseModel):
    """An explicit Agent-to-Agent delegation.

    The target Agent performs the work in a restricted child run; the parent
    run is the orchestration record that ties the delegation to its caller.
    """

    target_agent_id: str
    knowledge_base_id: str
    question: str = Field(min_length=2, max_length=2000)
    limit: int = Field(default=5, ge=1, le=20)
    parent_run_id: str | None = None


class TeamCreateRequest(BaseModel):
    """多 Agent 团队的配置：谁当 Supervisor、包含哪些成员、预算上限。"""

    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=500)
    supervisor_agent_id: str | None = None
    member_ids: list[str] = Field(default_factory=list, max_length=12)
    max_parallel: int = Field(default=3, ge=1, le=4)
    max_tasks: int = Field(default=6, ge=1, le=12)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("团队名称不能为空")
        return value


class TeamRunRequest(BaseModel):
    knowledge_base_id: str
    objective: str = Field(min_length=2, max_length=2000)
    max_tasks: int | None = Field(default=None, ge=1, le=12)
    max_parallel: int | None = Field(default=None, ge=1, le=4)


SkillScope = Literal["personal", "agent", "department", "enterprise", "public"]
SkillStatus = Literal["draft", "published", "archived"]


class SkillCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,119}$")
    description: str = Field(default="", max_length=500)
    content: str = Field(min_length=1, max_length=20000)
    enabled: bool = True
    scope: SkillScope = "enterprise"
    status: SkillStatus = "published"
    owner_user_id: str | None = None
    agent_id: str | None = None
    department_id: str | None = None
    change_note: str = Field(default="", max_length=500)

    @field_validator("name", "content")
    @classmethod
    def strip_required(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class SkillUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,119}$")
    description: str | None = Field(default=None, max_length=500)
    content: str | None = Field(default=None, min_length=1, max_length=20000)
    enabled: bool | None = None
    scope: SkillScope | None = None
    status: SkillStatus | None = None
    owner_user_id: str | None = None
    agent_id: str | None = None
    department_id: str | None = None
    change_note: str = Field(default="", max_length=500)

    @field_validator("name", "content")
    @classmethod
    def strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class SkillRollbackRequest(BaseModel):
    version: int = Field(ge=1)
    change_note: str = Field(default="", max_length=500)


class SkillPreviewRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    agent_id: str | None = None
    limit: int = Field(default=5, ge=1, le=20)


class SkillImportRequest(BaseModel):
    skills: list[SkillCreateRequest] = Field(min_length=1, max_length=200)


class AgentScheduleCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    agent_id: str
    knowledge_base_id: str
    question: str = Field(min_length=2, max_length=2000)
    interval_seconds: int = Field(default=3600, ge=60, le=86400)
    enabled: bool = True
    allowed_tools: list[str] = Field(default_factory=list, max_length=50)
    max_risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "MEDIUM"

    @field_validator("name", "question")
    @classmethod
    def strip_schedule_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class AgentScheduleUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    agent_id: str | None = None
    knowledge_base_id: str | None = None
    question: str | None = Field(default=None, min_length=2, max_length=2000)
    interval_seconds: int | None = Field(default=None, ge=60, le=86400)
    enabled: bool | None = None
    allowed_tools: list[str] | None = Field(default=None, max_length=50)
    max_risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] | None = None


class LearningCandidateRequest(BaseModel):
    run_id: str = Field(min_length=8, max_length=64)


class LearningDecisionRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    reason: str = Field(default="", max_length=500)
    scope: Literal["agent", "enterprise"] | None = None


class MemoryCreateRequest(BaseModel):
    content: str = Field(min_length=2, max_length=2000)
    kind: Literal["preference", "instruction", "fact"] = "preference"
    agent_id: str | None = None
    expires_at: datetime | None = None
    confidence: float = Field(default=0.8, ge=0, le=1)

    @field_validator("content")
    @classmethod
    def strip_content(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("memory content is required")
        return value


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


class ContextConventionRequest(BaseModel):
    """企业规范 / 历史经验：常驻注入 Agent 上下文，与具体问题无关。"""

    kind: Literal["convention", "experience"] = "convention"
    scope: Literal["tenant", "department", "agent"] = "tenant"
    title: str = Field(min_length=2, max_length=200)
    content: str = Field(min_length=2, max_length=4000)
    priority: int = Field(default=50, ge=0, le=100)
    department_id: UUID | None = None
    agent_id: UUID | None = None

    @field_validator("title", "content")
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("value is required")
        return value

    @model_validator(mode="after")
    def require_target(self):
        if self.scope == "department" and self.department_id is None:
            raise ValueError("department scope requires department_id")
        if self.scope == "agent" and self.agent_id is None:
            raise ValueError("agent scope requires agent_id")
        return self


class ContextConventionUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=200)
    content: str | None = Field(default=None, min_length=2, max_length=4000)
    priority: int | None = Field(default=None, ge=0, le=100)
    status: Literal["active", "archived"] | None = None

    @field_validator("title", "content")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("value is required")
        return value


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


class WorkspaceCreateRequest(BaseModel):
    name: str = Field(default="workspace", max_length=120)
    agent_id: str | None = None


class WorkspaceWriteRequest(BaseModel):
    path: str = Field(min_length=1, max_length=240)
    content: str = ""
    encoding: Literal["utf8", "base64"] = "utf8"
    append: bool = False
