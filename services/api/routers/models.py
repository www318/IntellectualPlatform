"""Request bodies accepted by the IPX HTTP API.

They live in one module because several routers accept the same body type
(for example ``QueryRequest`` is used by both the knowledge and agent routes).
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal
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


class LogoutRequest(BaseModel):
    refresh_token: str | None = Field(default=None, min_length=10, max_length=512)


class PushDeviceRequest(BaseModel):
    token: str = Field(min_length=16, max_length=512)
    platform: Literal["ios", "android"]
    provider: Literal["expo", "apns", "fcm"] = "expo"


class PushDeviceTokenRequest(BaseModel):
    token: str = Field(min_length=16, max_length=512)


class PairingRedeemRequest(BaseModel):
    code: str = Field(min_length=20, max_length=512)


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


class ProjectCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    slug: str | None = Field(default=None, min_length=2, max_length=80)
    description: str = Field(default="", max_length=1000)


class ProjectRepositoryBindRequest(BaseModel):
    """绑定项目的代码仓库身份；本地路径属于设备 Workspace，不在这里。"""

    provider: Literal["local_git"] = "local_git"
    repository_url: str | None = Field(default=None, max_length=2048)
    repository_identity: str = Field(min_length=1, max_length=512)
    default_branch: str = Field(default="main", min_length=1, max_length=200)


class ProjectWorkspaceBindRequest(BaseModel):
    """绑定某台设备上经过 Tauri 授权的本地 Git 工作区。"""

    device_id: str = Field(min_length=1, max_length=128)
    local_path: str = Field(min_length=1, max_length=4096)
    git_root: str = Field(min_length=1, max_length=4096)
    branch: str | None = Field(default=None, max_length=200)
    status: Literal["active", "missing", "dirty", "error"] = "active"


class ProjectWorkspaceUpdateRequest(BaseModel):
    """重新校验后回写状态；所有字段可选，未提供的保持原值。"""

    local_path: str | None = Field(default=None, max_length=4096)
    git_root: str | None = Field(default=None, max_length=4096)
    branch: str | None = Field(default=None, max_length=200)
    status: Literal["active", "missing", "dirty", "error"] | None = None


class AgentWorktreeBindRequest(BaseModel):
    workspace_id: str
    task_id: str
    device_id: str = Field(min_length=36, max_length=36)
    path: str = Field(min_length=1, max_length=4096)
    branch: str = Field(min_length=1, max_length=200)
    base_commit: str = Field(min_length=40, max_length=64, pattern=r"^[0-9a-fA-F]{40,64}$")


class ModelProviderRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="openai-compatible", min_length=2, max_length=32)
    base_url: str = Field(default="", max_length=1024)
    auth_ref: str = Field(default="", max_length=200)

    @field_validator("kind")
    @classmethod
    def _kind(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9-]{1,31}", value):
            raise ValueError("kind must be lowercase letters, digits or '-'")
        return value

    @field_validator("base_url")
    @classmethod
    def _url(cls, value: str) -> str:
        value = value.strip()
        if value and not value.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        if value.endswith("/"):
            value = value.rstrip("/")
        return value

    @field_validator("auth_ref")
    @classmethod
    def _auth_ref(cls, value: str) -> str:
        value = value.strip()
        # 只接受环境变量名（大写），避免把真实密钥直接写进配置。
        if value and not re.fullmatch(r"[A-Z][A-Z0-9_]{2,80}", value):
            raise ValueError("auth_ref must be an uppercase environment/secret name, not a secret value")
        return value


class ModelProfileRequest(BaseModel):
    provider_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    model: str = Field(min_length=1, max_length=160)
    params: dict = Field(default_factory=dict)
    context_window: int = Field(default=0, ge=0, le=10_000_000)
    enabled: bool = True

    @field_validator("model")
    @classmethod
    def _model(cls, value: str) -> str:
        value = value.strip()
        if re.search(r"\s", value):
            raise ValueError(
                "model must be the provider's API model id (for example deepseek-flash), "
                "not a display name"
            )
        return value


#: Fields produced by the server-side capability verifier. A client may never
#: submit them, and an external Harness may never claim a verified state.
SERVER_OWNED_CAPABILITY_FIELDS = frozenset({
    "verified_capabilities",
    "effective_capabilities",
    "verification_status",
    "verification_source",
    "verified_at",
    "verification_failure_reason",
})


def _reject_server_owned_capabilities(data):
    if isinstance(data, dict):
        found = sorted(SERVER_OWNED_CAPABILITY_FIELDS.intersection(data))
        if found:
            raise ValueError(
                "不得提交服务端生成的能力验证字段: " + ", ".join(found)
            )
    return data


class HarnessRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="native", min_length=2, max_length=40)
    version: str = Field(default="1", min_length=1, max_length=32)
    description: str = Field(default="", max_length=1000)
    default_model_profile_id: str | None = None
    capabilities: list[str] = Field(default_factory=list, max_length=20)
    declared_capabilities: dict | None = None
    config_schema: dict = Field(default_factory=dict)
    config: dict = Field(default_factory=dict)
    enabled: bool = True

    @model_validator(mode="before")
    @classmethod
    def _no_verified_state(cls, data):
        return _reject_server_owned_capabilities(data)

    @field_validator("kind")
    @classmethod
    def _kind(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9-]{1,39}", value):
            raise ValueError("kind must be lowercase letters, digits or '-'")
        return value

    @field_validator("version")
    @classmethod
    def _version(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,32}", value):
            raise ValueError("version may only contain letters, digits, '.', '_' or '-'")
        return value

    @field_validator("capabilities")
    @classmethod
    def _capabilities(cls, values: list[str]) -> list[str]:
        cleaned = []
        for value in values:
            value = value.strip().lower()
            if not re.fullmatch(r"[a-z][a-z0-9_-]{1,40}", value):
                raise ValueError("invalid capability name")
            if value not in cleaned:
                cleaned.append(value)
        return cleaned


class HarnessUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    default_model_profile_id: str | None = None
    capabilities: list[str] | None = Field(default=None, max_length=20)
    declared_capabilities: dict | None = None
    config_schema: dict | None = None
    config: dict | None = None
    enabled: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_verified_state(cls, data):
        return _reject_server_owned_capabilities(data)

    @field_validator("capabilities")
    @classmethod
    def _capabilities(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        cleaned = []
        for value in values:
            value = value.strip().lower()
            if not re.fullmatch(r"[a-z][a-z0-9_-]{1,40}", value):
                raise ValueError("invalid capability name")
            if value not in cleaned:
                cleaned.append(value)
        return cleaned


class IngestUrlRequest(BaseModel):
    """把外部网页抓取为知识文档。"""

    url: str = Field(min_length=8, max_length=4000)


class TemplateRequest(BaseModel):
    """租户级资源模板。"""

    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(default="knowledge", min_length=1, max_length=64)
    description: str = Field(default="", max_length=1000)
    definition: dict = Field(default_factory=dict)


class LayoutGalleryPublishRequest(BaseModel):
    """发布一份整窗布局到租户画廊。document 的结构由路由层校验。"""

    name: str = Field(min_length=1, max_length=80)
    summary: str = Field(default="", max_length=240)
    document: dict = Field(default_factory=dict)


class PluginRequest(BaseModel):
    """注册一个租户级插件/扩展。

    ``permissions`` 与 ``hooks`` 是 Plugin L1 的声明式运行时契约（V054），
    可选：不填则只做统一登记，不参与工具调用前后的 hook 求值。
    """

    name: str = Field(min_length=1, max_length=200)
    key: str = Field(default="", max_length=128)
    kind: str = Field(default="product", min_length=1, max_length=64)
    version: str = Field(default="1.0.0", min_length=1, max_length=64)
    description: str = Field(default="", max_length=1000)
    config: dict = Field(default_factory=dict)
    permissions: list[str] = Field(default_factory=list)
    hooks: list[dict] = Field(default_factory=list)


class PluginUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    kind: str | None = Field(default=None, min_length=1, max_length=64)
    version: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=1000)
    config: dict | None = None
    enabled: bool | None = None
    permissions: list[str] | None = None
    hooks: list[dict] | None = None


class PluginVersionRequest(BaseModel):
    """登记一个插件版本（PLG-02）。

    ``manifest`` 是完整的 ipx-plugin.json 内容，服务端用
    PluginPackageManifest 做结构 + 语义校验；``digest`` 可省略，
    省略时由服务端按规范化 JSON 计算。
    """

    manifest: dict
    source: Literal["upload", "marketplace", "builtin"] = "upload"
    artifact_ref: str = Field(default="", max_length=2000)
    digest: str | None = Field(default=None, min_length=64, max_length=64)
    signature: dict | None = None


class PluginConfigRequest(BaseModel):
    """插件配置（PLG-04）：按 manifest.config_schema 校验，凭证用 $secret 引用。"""

    values: dict


class MarketplaceSubmissionRequest(BaseModel):
    """上架提交（PLG-11）：指向本租户已注册的插件与版本。"""

    plugin_id: str
    version_id: str | None = None
    note: str = Field(default="", max_length=4000)


class MarketplaceDecisionRequest(BaseModel):
    """审核决策：approved / rejected（幂等由状态机保证）。"""

    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=4000)


class SkillSelectionRequest(BaseModel):
    """一轮对话里显式或自动选择技能的方式。"""

    mode: Literal["auto", "explicit", "off"] = "auto"
    skill_ids: list[str] = Field(default_factory=list, max_length=20)
    skill_versions: dict[str, int] = Field(default_factory=dict)
    limit: int = Field(default=2, ge=1, le=10)


class ChatContextAttachmentRequest(BaseModel):
    """用户主动提供的一项材料。

    只允许用户来源（文件/选区/Diff/终端）；服务端来源（规范、技能、记忆）不能由
    客户端伪造，必须通过授权引用在服务端加载。``content_hash`` 由服务端重算，
    这里只用于对比客户端是否改动过内容。
    """

    id: str = Field(min_length=1, max_length=80)
    kind: Literal["file", "selection", "git_diff", "terminal"]
    label: str = Field(default="", max_length=200)
    relative_path: str | None = Field(default=None, max_length=1024)
    content: str = Field(min_length=1, max_length=200_000)
    content_hash: str | None = Field(default=None, max_length=100)
    line_range: dict | None = None
    origin: Literal["editor_buffer", "disk", "git", "terminal"] = "disk"
    truncated: bool = False


class ChatContextRequest(BaseModel):
    """一轮对话的结构化上下文。缺省时保持旧行为。"""

    version: Literal[1] = 1
    draft_revision: int = Field(default=0, ge=0, le=100_000)
    workspace_id: str | None = Field(default=None, max_length=64)
    device_id: str | None = Field(default=None, max_length=64)
    attachments: list[ChatContextAttachmentRequest] = Field(default_factory=list, max_length=10)


class CallLimitsRequest(BaseModel):
    """Upper bounds for one run's outbound model requests.

    ``None`` on a request means the platform default. The authorization is
    created when the run starts and every attempt (including retries, fallback
    models and background memory extraction) claims against it atomically.
    """

    max_requests: int = Field(default=16, ge=1, le=100)
    allowed_purposes: list[Literal["answer", "planner", "memory", "tool", "rerank"]] = Field(
        default_factory=lambda: ["answer", "planner", "memory", "tool"], max_length=5,
    )
    allow_fallback: bool | None = None
    ttl_seconds: int = Field(default=3600, ge=60, le=86400)


class QueryRequest(BaseModel):
    text_only: bool = Field(default=False, description="只生成回答，跳过工具规划，限只读普通对话")
    question: str = Field(min_length=2, max_length=2000)
    limit: int = Field(default=5, ge=1, le=20)
    conversation_id: str | None = Field(default=None, max_length=64)
    agent_id: str | None = None
    project_id: str | None = None
    task_id: str | None = None
    repository_id: str | None = None
    workspace_id: str | None = None
    device_id: str | None = Field(default=None, max_length=64)
    worktree_id: str | None = Field(default=None, max_length=64)
    permission_mode: Literal["default", "auto", "read_only"] = "default"
    model_profile_id: str | None = Field(default=None, max_length=64)
    """Which Model Profile answers this turn.

    ``None`` keeps the platform decision (the Agent's binding, then the
    Harness default, then the deployment default model). An explicit id is
    validated against the tenant: a profile of another tenant is rejected.
    """
    skill_selection: SkillSelectionRequest = Field(default_factory=SkillSelectionRequest)
    capability_context: dict | None = None
    """仅用于展示的能力快照备注，不参与授权或技能选择。"""
    context: ChatContextRequest | None = None
    """本轮附带的结构化材料（问题与附件分开传输）。"""
    call_limits: CallLimitsRequest | None = None
    """本次运行的外部模型调用授权上限；缺省使用平台默认值。"""
    memory_extraction: bool | None = None
    """是否在回答完成后执行记忆提取（默认 true）；false 时不下发后台模型调用。"""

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
    project_id: str | None = None
    task_id: str | None = None
    schedule_id: str | None = Field(default=None, max_length=64)
    permission_mode: Literal["default", "auto", "read_only"] = "default"
    model_profile_id: str | None = Field(default=None, max_length=64)
    skill_selection: SkillSelectionRequest = Field(default_factory=SkillSelectionRequest)
    capability_context: dict | None = None
    context: ChatContextRequest | None = None
    """排队/恢复路径同样携带结构化材料，重建运行时不丢失附件。"""
    call_limits: CallLimitsRequest | None = None
    memory_extraction: bool | None = None


class TaskPreviewRequest(BaseModel):
    """预览一次即将创建的 Agent Run，不产生任何写操作。"""

    kind: str = Field(default="agent", max_length=24)
    question: str = Field(min_length=2, max_length=2000)
    agent_id: str | None = None
    knowledge_base_id: str | None = None
    project_id: str | None = None
    model_profile_id: str | None = Field(default=None, max_length=64)
    permission_mode: Literal["default", "auto", "read_only"] = "default"
    allowed_tools: list[str] = Field(default_factory=list, max_length=50)
    max_risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "CRITICAL"


class TaskInputRequest(BaseModel):
    answer: str = Field(default="", max_length=4000)
    instruction: str = Field(default="", max_length=2000)


class TaskWaitRequest(BaseModel):
    timeout_seconds: int = Field(default=30, ge=1, le=300)


class HarnessRunRequest(BaseModel):
    """One Run created through the generic Harness API.

    ``knowledge_base_id`` is optional here: a native Harness may run without a
    knowledge base, while an external Harness still requires one (validated by
    the facade). The remaining fields mirror ``AgentRunRequest`` so both doors
    accept the same payload and produce the same response.
    """

    knowledge_base_id: str | None = None
    agent_id: str | None = None
    question: str = Field(min_length=2, max_length=2000)
    limit: int = Field(default=5, ge=1, le=20)
    conversation_id: str | None = Field(default=None, max_length=64)
    allowed_tools: list[str] = Field(default_factory=list, max_length=50)
    max_risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "CRITICAL"
    project_id: str | None = None
    task_id: str | None = None
    permission_mode: Literal["default", "auto", "read_only"] = "default"
    model_profile_id: str | None = Field(default=None, max_length=64)
    call_limits: CallLimitsRequest | None = None
    memory_extraction: bool | None = None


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
    project_id: str | None = None
    task_id: str | None = None
    repository_id: str | None = None
    workspace_id: str | None = None
    device_id: str | None = Field(default=None, max_length=64)
    worktree_ids: list[str] = Field(default_factory=list, max_length=12)
    planned_tasks: list[dict] | None = Field(default=None, max_length=12)
    run_id: str | None = Field(default=None, max_length=64)


class TeamFixLoopRequest(BaseModel):
    """BRT-13：从一次 Browser QA run 的 qa-verdict 发起修复闭环 Team run。"""

    qa_run_id: str = Field(min_length=8, max_length=64)
    knowledge_base_id: str
    # Separate writable Worktrees, ordered [Coder, Regression QA].
    worktree_ids: list[str] = Field(min_length=2, max_length=2)
    run_id: str | None = Field(default=None, max_length=64)


class TeamPlanRequest(BaseModel):
    objective: str = Field(min_length=2, max_length=2000)
    max_tasks: int | None = Field(default=None, ge=1, le=12)


SkillScope = Literal["personal", "agent", "department", "enterprise", "public", "project"]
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
    project_id: str | None = None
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
    project_id: str | None = None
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


class SkillPackageFile(BaseModel):
    path: str = Field(min_length=1, max_length=300)
    content: str = Field(max_length=200_000)


class SkillPackageRequest(BaseModel):
    """本地技能包导入：只传相对路径与文本内容。"""

    files: list[SkillPackageFile] = Field(min_length=1, max_length=500)
    scope: SkillScope = "personal"
    status: SkillStatus = "draft"
    enabled: bool = True
    owner_user_id: str | None = None
    agent_id: str | None = None
    department_id: str | None = None
    change_note: str = Field(default="", max_length=500)


class CapabilityResolveRequest(BaseModel):
    """解析当前用户/Agent 的有效能力快照。"""

    agent_id: str | None = None
    question: str = Field(default="", max_length=2000)
    skill_selection: SkillSelectionRequest = Field(default_factory=SkillSelectionRequest)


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


class LearningSourceRequest(BaseModel):
    """候选来源关联；project_id 只用于一致性校验，以服务端解析为准。"""

    source_type: Literal["run", "team_run", "delivery", "experience_session"]
    source_id: str = Field(min_length=8, max_length=64)
    project_id: str | None = None
    evidence_ref: str = Field(default="", max_length=200)
    contribution: str = Field(default="", max_length=200)


class SkillExtractionRequest(BaseModel):
    """从 experience_events 规则提取技能候选；不读原始内容。"""

    project_id: str | None = None
    limit: int = Field(default=1000, ge=1, le=5000)


class LearningDecisionRequest(BaseModel):
    decision: Literal[
        "approved", "rejected", "publish", "reject", "request_changes"
    ]
    reason: str = Field(default="", max_length=500)
    scope: Literal["agent", "enterprise", "project"] | None = None


class MemoryCreateRequest(BaseModel):
    content: str = Field(min_length=2, max_length=2000)
    kind: Literal["user", "feedback", "project", "reference", "preference", "instruction", "fact"] = "preference"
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


class MemoryUpdateRequest(BaseModel):
    """记忆的版本化编辑：旧版本收口保留，新版本另起一行。"""
    content: str = Field(min_length=2, max_length=2000)
    kind: Literal["user", "feedback", "project", "reference", "preference", "instruction", "fact"] | None = None
    expires_at: datetime | None = None

    @field_validator("content")
    @classmethod
    def strip_content(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("memory content is required")
        return value


class EntityAliasRequest(BaseModel):
    alias: str = Field(min_length=1, max_length=200)
    source_document_id: UUID | None = None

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


class AgentUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    max_steps: int | None = Field(default=None, ge=1, le=32)
    harness_id: str | None = None
    model_profile_id: str | None = None
    system_prompt: str | None = Field(default=None, max_length=8000)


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


class DocumentMetadataRequest(BaseModel):
    """文档元数据整体替换（title/tags/category/source 等自由 JSON 对象）。"""

    metadata: dict = Field(default_factory=dict)


class DocumentRelationRequest(BaseModel):
    """建立或更新一条「源文档 → 目标文档」的显式关系。"""

    target_document_id: str = Field(min_length=8, max_length=64)
    relation_type: str = Field(default="references", min_length=1, max_length=64)
    context: str = Field(default="", max_length=2000)
    weight: float = Field(default=1.0, gt=0, le=1000)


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


class AgentQuestionAnswerRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=4000)


class ToolReconciliationRequest(BaseModel):
    """人工核对一次结果不确定的工具调用。

    ``note`` 是核对依据，必须写；它和核对人、时间一起进入审计，用来解释
    为什么这次外部副作用被判定为已发生或未发生。
    """

    outcome: Literal["succeeded", "no_side_effect"]
    note: str = Field(min_length=4, max_length=1000)
    result: Any | None = None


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


class DeviceCreateRequest(BaseModel):
    """注册一台本地设备。

    ``capabilities`` 必须是该租户已定义、且 ``transport='device'`` 的工具名；
    注册时同时完成授权，避免"先建空设备再补权限"的两步操作留下半成品。
    """

    name: str = Field(min_length=1, max_length=120)
    platform: str = Field(default="", max_length=40)
    workspace: str = Field(default="", max_length=2000)
    capabilities: list[str] = Field(default_factory=list)


class DeviceUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    platform: str | None = Field(default=None, max_length=40)
    workspace: str | None = Field(default=None, max_length=2000)
    status: Literal["active", "revoked"] | None = None


class DeviceCapabilitiesRequest(BaseModel):
    capabilities: list[str] = Field(default_factory=list)


class DeviceCatalogTool(BaseModel):
    """设备目录里的一个 MCP 工具；工具名由服务端派生，``name`` 仅作展示。"""

    remote_name: str = Field(min_length=1, max_length=200)
    name: str | None = Field(default=None, max_length=200)
    description: str = Field(default="", max_length=1000)
    input_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object"})
    risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "MEDIUM"


class DeviceCatalogService(BaseModel):
    local_service_id: str = Field(min_length=1, max_length=128)
    tools: list[DeviceCatalogTool] = Field(default_factory=list, max_length=200)


class DeviceCatalogRequest(BaseModel):
    """设备目录上报；revision 必须严格大于已发布版本。"""

    revision: int = Field(ge=1)
    services: list[DeviceCatalogService] = Field(default_factory=list, max_length=20)


class ProjectMemberRequest(BaseModel):
    """向项目添加/更新一个成员。身份以 Python auth 的 users 为唯一权威。"""

    user_id: str
    role: Literal["owner", "member", "viewer"] = "member"


class TaskCreateRequest(BaseModel):
    project_id: str
    parent_task_id: str | None = None
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    priority: Literal["low", "medium", "high", "critical"] = "medium"
    assigned_user_id: str | None = None
    due_at: datetime | None = None
    files_scope: dict | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("task title is required")
        return value


class TaskUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    status: Literal["open", "in_progress", "blocked", "done", "cancelled"] | None = None
    priority: Literal["low", "medium", "high", "critical"] | None = None
    assigned_user_id: str | None = None
    parent_task_id: str | None = None
    due_at: datetime | None = None
    files_scope: dict | None = None


class TaskDependencyRequest(BaseModel):
    depends_on_task_id: str
    dependency_type: Literal["blocked_by", "related_to", "duplicates"] = "blocked_by"


class TaskAssignmentRequest(BaseModel):
    agent_id: str
    agent_version_id: str | None = None
    assignment_type: Literal["executor", "reviewer", "approver"] = "executor"


class ModelPriceRequest(BaseModel):
    provider: str = Field(default="", max_length=80)
    model: str = Field(min_length=1, max_length=160)
    price_version: int = Field(default=1, ge=1)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    input_price_per_million: float = Field(default=0, ge=0)
    output_price_per_million: float = Field(default=0, ge=0)
    cached_input_price_per_million: float = Field(default=0, ge=0)
    cache_write_price_per_million: float = Field(default=0, ge=0)
    effective_from: datetime | None = None
    effective_to: datetime | None = None


BudgetPolicy = Literal["warn", "pause", "approval"]


class BudgetRequest(BaseModel):
    project_id: str | None = None
    budget_type: Literal["cost", "tokens"] = "cost"
    limit_amount: float = Field(gt=0)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    period: Literal["daily", "weekly", "monthly", "quarterly", "yearly"] = "monthly"
    warning_threshold: float = Field(default=0.8, gt=0, le=1)
    policy: BudgetPolicy = "warn"


class BudgetUpdateRequest(BaseModel):
    limit_amount: float | None = Field(default=None, gt=0)
    warning_threshold: float | None = Field(default=None, gt=0, le=1)
    period: Literal["daily", "weekly", "monthly", "quarterly", "yearly"] | None = None
    status: Literal["active", "paused", "closed"] | None = None
    policy: BudgetPolicy | None = None


GuidanceEnvironment = Literal["web", "tauri-macos", "tauri-windows", "tauri-linux", "unknown"]


class GuidanceSearchRequest(BaseModel):
    """检索预览请求；与 ``web_guidance_search`` 工具的参数保持一致。"""

    query: str = Field(min_length=2, max_length=500)
    technologies: list[str] = Field(default_factory=list, max_length=10)
    environment: GuidanceEnvironment = "web"
    paths: list[str] = Field(default_factory=list, max_length=20)
    limit: int = Field(default=5, ge=1, le=10)


class GuidanceSettingsUpdate(BaseModel):
    """租户级开关、固定 release 与预算；空 PATCH 视为无效请求。"""

    enabled: bool | None = None
    pinned_release_id: str | None = None
    search_limit: int | None = Field(default=None, ge=1, le=10)
    budget_chars: int | None = Field(default=None, ge=1000, le=12000)

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set:
            raise ValueError("at least one setting must be provided")
        return self


class GuidanceScanFile(BaseModel):
    path: str = Field(min_length=1, max_length=240)
    content: str = Field(max_length=200_000)


class GuidanceScanRequest(BaseModel):
    files: list[GuidanceScanFile] = Field(min_length=1, max_length=10)
    environment: GuidanceEnvironment = "web"
