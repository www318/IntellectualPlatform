"""IPX Context 服务层：装配、预算、快照与实体解析。

依赖 packages/fact_extraction 的事实抽取算法，但不重复实现抽取规则；上层
API/MCP/Harness 通过本包取 ContextEngine，不要直接引用 packages 层。
"""
from .service import ContextBundle, ContextEngine, Entity, EntityResolver, Episode

__all__ = ["ContextBundle", "ContextEngine", "Entity", "EntityResolver", "Episode"]
