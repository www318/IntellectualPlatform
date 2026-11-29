from __future__ import annotations

import pytest

from packages.connector_sdk import (
    ChangeEvent,
    Cursor,
    CursorAheadOfPersistence,
    InMemoryCheckpointStore,
    Resource,
    RetryableSyncError,
    RetryPolicy,
    SyncSession,
    map_permissions,
)


def resource(external_id: str = "doc-1") -> Resource:
    return Resource(kind="document", external_id=external_id, name="合同", uri="feishu://wiki/doc-1",
                    acl_subjects=("user-1",))


class RecordingSink:
    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.persisted: list[ChangeEvent] = []

    def persist(self, event: ChangeEvent) -> None:
        if self.failures:
            self.failures -= 1
            raise RetryableSyncError("429 too many requests")
        self.persisted.append(event)


def test_cursor_only_advances_after_every_change_is_persisted():
    store = InMemoryCheckpointStore()
    sink = RecordingSink()
    session = SyncSession("feishu:wiki", store, sink)

    session.apply([ChangeEvent("upsert", resource(), 1), ChangeEvent("upsert", resource("doc-2"), 2)])
    checkpoint = session.commit(Cursor("page-3"))

    assert [event.sequence for event in sink.persisted] == [1, 2]
    assert checkpoint.cursor.value == "page-3"
    assert store.load("feishu:wiki").persisted_sequence == 2


def test_commit_after_failed_persistence_is_rejected():
    class RejectingSink:
        def persist(self, event: ChangeEvent) -> None:
            raise ValueError("schema rejected")

    store = InMemoryCheckpointStore()
    session = SyncSession("feishu:wiki", store, RejectingSink())
    with pytest.raises(ValueError, match="schema rejected"):
        session.apply([ChangeEvent("upsert", resource(), 7)])

    assert session.received_sequence == 7
    assert session.persisted_sequence == 0
    with pytest.raises(CursorAheadOfPersistence):
        session.commit(Cursor("page-2"))
    assert store.load("feishu:wiki").cursor is None


def test_retryable_errors_are_retried_with_backoff():
    delays: list[float] = []
    session = SyncSession(
        "feishu:wiki",
        InMemoryCheckpointStore(),
        RecordingSink(failures=2),
        retry=RetryPolicy(max_attempts=3, base_delay=1.0, multiplier=2.0),
        sleep=delays.append,
    )
    session.apply([ChangeEvent("upsert", resource(), 1)])
    assert delays == [1.0, 2.0]
    assert session.persisted_sequence == 1


def test_non_retryable_errors_are_not_retried():
    class SchemaRejectingSink:
        def __init__(self) -> None:
            self.calls = 0

        def persist(self, event: ChangeEvent) -> None:
            self.calls += 1
            raise ValueError("schema rejected")

    sink = SchemaRejectingSink()
    session = SyncSession("feishu:wiki", InMemoryCheckpointStore(), sink)
    with pytest.raises(ValueError, match="schema rejected"):
        session.apply([ChangeEvent("upsert", resource(), 1)])
    assert sink.calls == 1


def test_already_persisted_sequences_are_skipped():
    store = InMemoryCheckpointStore()
    session = SyncSession("feishu:wiki", store, RecordingSink())
    events = [ChangeEvent("upsert", resource(), 1), ChangeEvent("delete", resource("doc-1"), 2)]
    session.apply(events)
    session.commit(Cursor("page-1"))

    resumed = SyncSession("feishu:wiki", store, RecordingSink())
    assert resumed.apply(events) == 0
    assert resumed.skipped == 2


def test_run_walks_pages_in_order():
    store = InMemoryCheckpointStore()
    sink = RecordingSink()
    session = SyncSession("feishu:wiki", store, sink)
    final = session.run([
        ([ChangeEvent("upsert", resource(), 1)], Cursor("p1")),
        ([ChangeEvent("upsert", resource("doc-2"), 2)], Cursor("p2")),
    ])
    assert final.cursor.value == "p2" and final.persisted_sequence == 2
    assert len(sink.persisted) == 2


def test_permission_mapping_defaults_unknown_actions_to_read():
    mapped = map_permissions({"user-1": ["read", "edit"], "user-2": ["teleport"]})
    assert mapped["user-1"] == frozenset({"document:read", "document:update"})
    assert mapped["user-2"] == frozenset({"document:read"})
    assert map_permissions({"user-3": ["manage"]}, resource_kind="connector") == {
        "user-3": frozenset({"connector:admin"})
    }


def test_resource_and_event_validation():
    with pytest.raises(ValueError, match="kind and external_id"):
        Resource(kind="", external_id="x")
    with pytest.raises(ValueError, match="unsupported change kind"):
        ChangeEvent("rename", resource(), 1)
    with pytest.raises(ValueError, match="sequence"):
        ChangeEvent("upsert", resource(), 0)
    with pytest.raises(ValueError, match="cursor value"):
        Cursor("")
