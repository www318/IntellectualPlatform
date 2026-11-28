"""同步引擎。

职责边界（对齐 Airbyte 的 read/state 与 Singer 的 bookmark）：

1. 连接器只列举资源，不在列举阶段读取内容；
2. 引擎用 ``version``（mtime+size）做快速跳过，变化时再读内容算 SHA-256；
3. 只有内容哈希变化才算修改；仅 mtime 变化视为 touched，不重复入库；
4. 完整列举时，状态里存在但本次未出现的资源判定为删除；
5. 每处理 N 条变更写一次检查点；失败的资源不推进状态，下次自动重试。
"""
from __future__ import annotations

import time
from datetime import UTC, datetime

from packages.connector_hub.base import Connector, Sink, StateStore
from packages.connector_hub.models import (
    Change,
    ChangeType,
    DiscoveryResult,
    ResourceState,
    SourceResource,
    SyncReport,
    SyncState,
    content_checksum,
)

MAX_ERRORS = 50


class SyncEngine:
    def __init__(
        self,
        connector: Connector,
        state_store: StateStore,
        sink: Sink,
        *,
        checkpoint_every: int = 1,
    ) -> None:
        self.connector = connector
        self.state_store = state_store
        self.sink = sink
        self.checkpoint_every = max(1, checkpoint_every)

    def run(self, data_source_id: str = "") -> SyncReport:
        started = time.monotonic()
        report = SyncReport(data_source_id=data_source_id)
        state = self.state_store.load()
        discovery: DiscoveryResult = self.connector.discover(state)
        report.discovered = len(discovery.resources)
        seen: set[str] = set()
        pending = 0

        for resource in discovery.resources:
            seen.add(resource.external_id)
            try:
                changed = self._sync_resource(resource, state, report)
                if changed:
                    pending += 1
                    if pending >= self.checkpoint_every:
                        self._checkpoint(state)
                        pending = 0
            except Exception as error:  # 单条失败不阻断整次同步
                report.failed += 1
                if len(report.errors) < MAX_ERRORS:
                    report.errors.append(f"{resource.external_id}: {error}")

        if discovery.complete:
            for external_id in sorted(set(state.resources) - seen):
                previous = state.resources[external_id]
                try:
                    self.sink.delete(Change(
                        type=ChangeType.DELETED,
                        resource=SourceResource(external_id=external_id, name=external_id),
                        checksum=previous.checksum,
                        previous_checksum=previous.checksum,
                    ))
                    del state.resources[external_id]
                    report.deleted += 1
                except Exception as error:
                    report.failed += 1
                    if len(report.errors) < MAX_ERRORS:
                        report.errors.append(f"{external_id}: delete failed: {error}")

        state.cursor = discovery.cursor
        state.last_sync_at = datetime.now(UTC).isoformat()
        self._checkpoint(state)
        report.state = state
        report.duration_ms = int((time.monotonic() - started) * 1000)
        return report

    def _sync_resource(self, resource: SourceResource, state: SyncState, report: SyncReport) -> bool:
        previous = state.resources.get(resource.external_id)
        version = resource.version
        if previous is not None and previous.version == version:
            report.skipped += 1
            return False

        content = self.connector.read(resource)
        digest = content_checksum(content)
        if previous is not None and previous.checksum == digest:
            # 只改了 mtime 或大小相同但内容未变：更新版本，不触发重新索引。
            state.resources[resource.external_id] = ResourceState(
                checksum=digest, version=version, size=resource.size, modified_at=resource.modified_at,
            )
            report.skipped += 1
            return True

        change_type = ChangeType.MODIFIED if previous is not None else ChangeType.ADDED
        acl = self.connector.acl(resource)
        self.sink.apply(Change(
            type=change_type,
            resource=resource,
            checksum=digest,
            content=content,
            acl=acl,
            previous_checksum=previous.checksum if previous else "",
        ))
        state.resources[resource.external_id] = ResourceState(
            checksum=digest, version=version, size=resource.size, modified_at=resource.modified_at,
        )
        if change_type is ChangeType.ADDED:
            report.added += 1
        else:
            report.modified += 1
        return True

    def _checkpoint(self, state: SyncState) -> None:
        self.state_store.save(state)
