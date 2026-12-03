"""Coding-agent step records: verification status, changed files and events."""
from __future__ import annotations

from services.agent_runtime.orchestrator import PlanStep, StepOutcome
from services.api.execution_events import map_event
from services.api.routers.agent import _step_review_fields


def _outcome(tool: str, result=None, status: str = "completed") -> StepOutcome:
    return StepOutcome(step_id="step1", tool=tool, status=status, result=result)


def test_an_edit_records_its_backup_as_the_undo_basis():
    step = PlanStep(step_id="step1", tool="local_apply_patch")
    purpose, verification, changed = _step_review_fields(
        step,
        _outcome("local_apply_patch", {"path": "src/a.py", "backup": "b1", "bytes": 10}),
        [],
    )
    assert purpose == "edit"
    assert verification is None
    assert changed == [
        {"path": "src/a.py", "backup_id": "b1", "undo_basis": "backup", "diff_ref": ""},
    ]


def test_a_created_file_without_a_backup_is_explicitly_unrecoverable():
    step = PlanStep(step_id="step1", tool="local_write_file")
    _, _, changed = _step_review_fields(
        step, _outcome("local_write_file", {"path": "new.txt", "backup": None}), [],
    )
    assert changed[0]["undo_basis"] == "none"


def test_a_candidate_command_is_recognised_as_verification():
    step = PlanStep(step_id="step1", tool="local_run_command",
                    arguments={"command": "npm test"})
    candidates = [{"command": "npm test", "source": "package.json"}]
    purpose, status, _ = _step_review_fields(
        step, _outcome("local_run_command", {"ok": True, "exit_code": 0}), candidates,
    )
    assert purpose == "verification"
    assert status == "passed"

    purpose, status, _ = _step_review_fields(
        step, _outcome("local_run_command", {"ok": False, "exit_code": 1}), candidates,
    )
    assert purpose == "verification"
    assert status == "failed"


def test_shell_changed_files_keep_their_undo_basis():
    step = PlanStep(step_id="step1", tool="local_run_command",
                    arguments={"command": "sed -i s/a/b/ notes.md"})
    result = {
        "changed_files": [
            {"path": "notes.md", "status": "modified", "undo_basis": "none"},
        ],
    }
    _, _, changed = _step_review_fields(step, _outcome("local_run_command", result), [])
    assert changed[0] == {
        "path": "notes.md", "backup_id": "", "undo_basis": "none", "diff_ref": "",
    }


def test_route_and_step_events_are_projected_into_the_timeline():
    mapped = map_event(
        {"type": "route_hint", "bias": "local_file", "keywords": ["notes.txt"],
         "prefilled_step": True},
        "run-1", 1,
    )
    assert mapped is not None
    assert mapped[0] == "execution.route.hinted"
    assert mapped[3]["bias"] == "local_file"
    assert mapped[3]["prefilled_step"] is True

    verified = map_event(
        {"type": "step_verification", "step_id": "step1", "command": "npm test",
         "status": "failed", "output_tail": "1 failing"},
        "run-1", 2,
    )
    assert verified is not None
    assert verified[0] == "execution.step.verification"
    assert verified[3]["verification_status"] == "failed"

    diff = map_event(
        {"type": "step_diff", "step_id": "step1", "path": "notes.md",
         "undo_basis": "backup", "hunks": [{"before": "a", "after": "b"}]},
        "run-1", 3,
    )
    assert diff is not None
    assert diff[0] == "execution.step.diff"
    assert diff[3]["hunks"][0]["after"] == "b"
