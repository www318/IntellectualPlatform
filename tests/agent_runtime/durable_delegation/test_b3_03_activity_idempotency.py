"""B3-03: Activity idempotency — operation key lifecycle tests.

Verifies that Temporal activity retries do not repeat side effects, that
reusing an operation key with different parameters is rejected, and that
uncertain outcomes are marked UNKNOWN for reconciliation.
"""
from __future__ import annotations

import pytest

from conftest import open_conn, register_account
from services.agent_runtime.activity_idempotency import (
    FAILED,
    IN_PROGRESS,
    SUCCEEDED,
    UNKNOWN,
    OperationConflict,
    OperationStateError,
    begin_operation,
    complete_operation,
    fail_operation,
    operation_context,
)


def _setup():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    db = open_conn(tenant_id)
    return db, tenant_id


class TestBeginOperation:
    def test_first_call_claims_the_operation(self) -> None:
        db, tenant_id = _setup()
        try:
            result = begin_operation(
                db, tenant_id=tenant_id,
                operation_key="op-1", request_params={"a": 1},
            )
            assert result is not None
            assert result.status == IN_PROGRESS
            db.commit()
        finally:
            db.close()

    def test_succeeded_operation_returns_stored_result(self) -> None:
        db, tenant_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1})
            complete_operation(db, tenant_id=tenant_id, operation_key="op-1", result={"answer": 42})
            db.commit()

            result = begin_operation(
                db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1},
            )
            assert result is not None
            assert result.status == SUCCEEDED
            assert result.result == {"answer": 42}
        finally:
            db.close()

    def test_same_key_different_params_is_rejected(self) -> None:
        db, tenant_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1})
            db.commit()

            with pytest.raises(OperationConflict):
                begin_operation(
                    db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 2},
                )
            db.rollback()
        finally:
            db.close()

    def test_in_progress_operation_raises_state_error(self) -> None:
        db, tenant_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1})
            db.commit()

            with pytest.raises(OperationStateError):
                begin_operation(
                    db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1},
                )
            db.rollback()
        finally:
            db.close()

    def test_failed_operation_can_be_retried(self) -> None:
        db, tenant_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1})
            fail_operation(db, tenant_id=tenant_id, operation_key="op-1", error="boom")
            db.commit()

            result = begin_operation(
                db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1},
            )
            assert result is not None
            assert result.status == IN_PROGRESS
            db.commit()
        finally:
            db.close()

    def test_unknown_operation_can_be_retried(self) -> None:
        db, tenant_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1})
            fail_operation(db, tenant_id=tenant_id, operation_key="op-1", error="timeout", uncertain=True)
            db.commit()

            result = begin_operation(
                db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1},
            )
            assert result is not None
            assert result.status == IN_PROGRESS
            db.commit()
        finally:
            db.close()


class TestCompleteOperation:
    def test_stores_result_json(self) -> None:
        db, tenant_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1})
            complete_operation(db, tenant_id=tenant_id, operation_key="op-1", result={"x": "y"})
            db.commit()

            row = db.execute(
                "SELECT status, result_json FROM agent_activity_operations "
                "WHERE tenant_id=? AND operation_key=?",
                (tenant_id, "op-1"),
            ).fetchone()
            assert str(row["status"]) == SUCCEEDED
            import json
            assert json.loads(row["result_json"]) == {"x": "y"}
        finally:
            db.close()


class TestFailOperation:
    def test_failed_state(self) -> None:
        db, tenant_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1})
            fail_operation(db, tenant_id=tenant_id, operation_key="op-1", error="bad")
            db.commit()

            row = db.execute(
                "SELECT status, error FROM agent_activity_operations "
                "WHERE tenant_id=? AND operation_key=?",
                (tenant_id, "op-1"),
            ).fetchone()
            assert str(row["status"]) == FAILED
            assert "bad" in str(row["error"])
        finally:
            db.close()

    def test_uncertain_state(self) -> None:
        db, tenant_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1})
            fail_operation(db, tenant_id=tenant_id, operation_key="op-1", error="timeout", uncertain=True)
            db.commit()

            row = db.execute(
                "SELECT status FROM agent_activity_operations "
                "WHERE tenant_id=? AND operation_key=?",
                (tenant_id, "op-1"),
            ).fetchone()
            assert str(row["status"]) == UNKNOWN
        finally:
            db.close()


class TestOperationContext:
    def test_successful_block_stores_result(self) -> None:
        db, tenant_id = _setup()
        try:
            with operation_context(
                db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1},
            ) as op:
                assert op.status == IN_PROGRESS
                op.store({"answer": 42})
            db.commit()

            row = db.execute(
                "SELECT status, result_json FROM agent_activity_operations "
                "WHERE tenant_id=? AND operation_key=?",
                (tenant_id, "op-1"),
            ).fetchone()
            assert str(row["status"]) == SUCCEEDED
            import json
            assert json.loads(row["result_json"]) == {"answer": 42}
        finally:
            db.close()

    def test_exception_marks_failed(self) -> None:
        db, tenant_id = _setup()
        try:
            with pytest.raises(RuntimeError, match="boom"):
                with operation_context(
                    db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1},
                ):
                    raise RuntimeError("boom")
            db.commit()

            row = db.execute(
                "SELECT status FROM agent_activity_operations "
                "WHERE tenant_id=? AND operation_key=?",
                (tenant_id, "op-1"),
            ).fetchone()
            assert str(row["status"]) == FAILED
        finally:
            db.close()

    def test_succeeded_operation_short_circuits(self) -> None:
        db, tenant_id = _setup()
        try:
            # First call succeeds
            with operation_context(
                db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1},
            ) as op:
                op.store({"answer": 42})
            db.commit()

            # Second call should short-circuit and return stored result
            with operation_context(
                db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1},
            ) as op:
                assert op.status == SUCCEEDED
                assert op.result == {"answer": 42}
        finally:
            db.close()
