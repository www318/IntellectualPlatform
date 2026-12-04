"""KG-13 Memory × Knowledge Graph 集成层。

只做身份映射、来源关联、时间视图与晋升治理的**适配**，不重写 Memory 与
Knowledge Graph 的既有语义。所有写操作都记录到 ``kg_governance_audit``。
"""

__all__ = [
    "entity_resolver",
    "errors",
    "mapping_policy",
    "mapping_service",
    "models",
    "repository",
]
