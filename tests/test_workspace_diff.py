"""Unified diff previews for workspace_write approvals."""
from __future__ import annotations


def _diff(path: str, old: str, new: str, **kwargs):
    # Import inside the test: importing the router at collection time can open a
    # database connection before the session fixture recreates the test schema.
    from services.api.routers.agent import _workspace_write_diff

    return _workspace_write_diff(path, old, new, **kwargs)


def test_modified_file_diff_has_added_and_removed_lines():
    result = _diff("notes.txt", "a\nb\n", "a\nc\n")

    assert result["path"] == "notes.txt"
    assert result["created"] is False
    assert result["added"] == 1
    assert result["removed"] == 1
    assert "+c" in result["diff"]
    assert "-b" in result["diff"]


def test_new_file_diff_is_marked_created():
    result = _diff("notes.txt", "", "hello\n", created=True)

    assert result["created"] is True
    assert result["added"] == 1
    assert result["removed"] == 0
    assert "+hello" in result["diff"]


def test_append_compares_against_existing_content():
    result = _diff("notes.txt", "a\n", "b\n", append=True)

    assert result["created"] is False
    assert result["added"] == 1
    assert result["removed"] == 0
    assert "+b" in result["diff"]


def test_diff_is_truncated_at_the_preview_limit():
    from services.api.routers.agent import _WORKSPACE_DIFF_LIMIT

    result = _diff("big.txt", "", "x" * (_WORKSPACE_DIFF_LIMIT + 100))

    assert result["truncated"] is True
    assert len(result["diff"]) <= _WORKSPACE_DIFF_LIMIT
