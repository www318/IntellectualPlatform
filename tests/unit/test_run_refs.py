"""run/refs.py 的步骤引用改写与越界引用检查（拆分方案 PR 3）。

这两个函数原来在再规划循环里每轮定义一次，只靠闭包读 ``id_map`` 与
``current_step_ids``；外提后这里是它们的直接测试。
"""
from __future__ import annotations

from services.agent_runtime.run.refs import has_external_step_reference, rename_step_refs


def test_rename_step_refs_rewrites_braced_placeholders_everywhere():
    id_map = {"step1": "round2_step1", "step2": "round2_step2"}
    arguments = {
        "path": "{{step1.path}}",
        "copies": ["{step2.body}", "plain"],
        "nested": {"value": "prefix {{step1.value}} suffix"},
        "count": 3,
    }

    assert rename_step_refs(arguments, id_map) == {
        "path": "{{round2_step1.path}}",
        "copies": ["{round2_step2.body}", "plain"],
        "nested": {"value": "prefix {{round2_step1.value}} suffix"},
        "count": 3,
    }


def test_rename_step_refs_leaves_unrelated_values_alone():
    assert rename_step_refs("no placeholder", {"step1": "renamed"}) == "no placeholder"
    assert rename_step_refs(None, {"step1": "renamed"}) is None
    assert rename_step_refs(7, {"step1": "renamed"}) == 7


def test_has_external_step_reference_flags_only_out_of_round_references():
    step_ids = {"round2_step1"}

    assert has_external_step_reference("{{round2_step1.value}}", step_ids) is False
    assert has_external_step_reference("{round2_step1.value}", step_ids) is False
    assert has_external_step_reference({"a": ["{{round2_step1.value}}"]}, step_ids) is False

    assert has_external_step_reference("{{step1.value}}", step_ids) is True
    assert has_external_step_reference({"a": ["{{step9.value}}"]}, step_ids) is True
    assert has_external_step_reference("not a placeholder", step_ids) is False
    assert has_external_step_reference({"a": [1, True]}, step_ids) is False
