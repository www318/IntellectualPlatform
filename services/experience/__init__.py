"""IPX 经验学习：可信终态的证据采集与后续归纳。

当前阶段（E2E-06-01a）只提供证据采集：``publisher`` 在业务事务内追加
``ipx.experience.event.v1`` 事件，``ingestion_worker.experience_jobs`` 落到
``experience_events``。归纳、治理与检索在后续阶段实现，不在这里预置空壳。
"""
from .publisher import EVENT_TYPE, build_payload, dedupe_key, emit

__all__ = ["EVENT_TYPE", "build_payload", "dedupe_key", "emit"]
