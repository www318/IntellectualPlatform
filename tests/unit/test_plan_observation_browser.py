import json

from services.agent_runtime.orchestrator import tool_result_for_planning


def test_browser_task_observation_keeps_final_snapshot_not_the_initial_one():
    initial = "## Latest page snapshot\n" + ("初始快照 " * 800)
    final = '## Latest page snapshot\n  uid=1_2 "计数："\n  uid=1_3 "1"\n'
    receipt = {
        "status": "completed",
        "error": None,
        "steps": [
            {
                "sequence": 1,
                "action": "read_page",
                "status": "completed",
                "lastError": None,
                "output": {"text": initial, "elements": [{"refId": "e1"}] * 100},
            },
            {
                "sequence": 2,
                "action": "click",
                "status": "completed",
                "output": {"status": "ok", "snapshot": {"text": "中间快照"}},
            },
            {
                "sequence": 8,
                "action": "verify",
                "status": "completed",
                "output": {"status": "verified", "snapshotId": "s_1"},
            },
            {
                "sequence": 9,
                "action": "read_page",
                "status": "completed",
                "output": {"text": final},
            },
        ],
        "result": {
            "status": "completed",
            "error": None,
            "completedSteps": 4,
            "totalSteps": 4,
            "failedSteps": 0,
            "currentStep": 4,
        },
    }

    summary = tool_result_for_planning("browser_task_get_result", receipt, limit=1600)
    digest = json.loads(summary)

    assert "计数：" in digest["last_page_snapshot"]["text"]
    assert '"1"' in digest["last_page_snapshot"]["text"]
    assert "初始快照" not in summary
    assert digest["task"]["failedSteps"] == 0
    assert digest["steps"][-2] == {
        "sequence": 8,
        "action": "verify",
        "status": "completed",
        "result": "verified",
    }
    assert len(summary) <= 1601


def test_non_browser_task_receipts_keep_ordinary_prefix_summary():
    value = {"a": "x" * 30, "b": "tail"}
    summary = tool_result_for_planning("artifact_list", value, limit=20)
    assert summary.startswith('{"a": "x')
    assert summary.endswith("…")
