"""KG-13 映射层的错误类型。

所有错误都继承自 ``ValueError``（参数/状态非法）或 ``LookupError``（对象不存在），
方便 API 层统一映射为 4xx，而不泄露对象存在性。
"""
from __future__ import annotations


class MappingError(ValueError):
    """映射操作被拒绝（状态、权限或约束不满足）。"""


class CrossTenantError(MappingError):
    """Memory 与 Entity 不属于同一租户。"""


class MemoryUnavailableError(MappingError):
    """Memory 不存在、已删除/已取代，或不允许被关联。"""


class EntityUnavailableError(MappingError):
    """Entity 不存在、已撤销（RETIRED）或无法解析到规范实体。"""


class DuplicateMappingError(MappingError):
    """同一 Memory 与 Entity 已存在有效映射。"""


class InvalidTransitionError(MappingError):
    """映射状态迁移不被允许。"""


class MappingNotFoundError(LookupError):
    """映射记录不存在。"""


class ProvenanceError(ValueError):
    """来源记录操作被拒绝。"""


class SourceNotFoundError(ProvenanceError):
    """来源对象在当前租户内不存在（含伪造 id 与跨租户来源）。"""


class ProvenanceNotFoundError(LookupError):
    """来源记录不存在。"""


class ProvenanceAccessDeniedError(ProvenanceError):
    """调用者无权读取该 Memory 的来源记录。"""
