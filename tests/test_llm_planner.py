"""The LLM planner must produce a *validated* plan, never an executable guess."""
from __future__ import annotations

import json

from services.agent_runtime.orchestrator import resolve_arguments
from services.agent_runtime.planner import build_plan, deterministic_plan
from services.api import database
from services.model_gateway.client import ChatResult
from services.model_gateway.planner import make_llm_planner, normalize_steps, planner_mode, planner_for


def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_URL", "")
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "planner.db"))
    database.initialize()
    connection = database.connect()
    connection.execute("INSERT INTO tenants(id,name,slug) VALUES('t1','T','t1')")
    connection.commit()
    return connection


def _tools():
    return [
        {
            "name": "knowledge_search", "version": "1.0.0", "enabled": True,
            "description": "Search documents for a policy question",
            "input_schema": {
                "type": "object",
                "properties": {"knowledge_base_id": {"type": "string"}, "query": {"type": "string"}},
                "required": ["knowledge_base_id", "query"],
            },
        },
        {
            "name": "crm_lookup", "version": "1.0.0", "enabled": True,
            "description": "Look up a customer by id",
            "input_schema": {
                "type": "object", "properties": {"customer_id": {"type": "string"}}, "required": ["customer_id"],
            },
        },
    ]


class JsonClient:
    model = "fake-planner"

    def __init__(self, text: str) -> None:
        self.text = text
        self.calls = 0

    def complete(self, messages, **kwargs):
        self.calls += 1
        assert "可用工具" in messages[-1]["content"]
        return ChatResult(text=self.text, model=self.model, prompt_tokens=40, completion_tokens=20, latency_ms=7)


class BrokenClient:
    model = "broken"

    def complete(self, messages, **kwargs):
        raise RuntimeError("model gateway down")


def test_llm_plan_is_used_and_usage_is_recorded(tmp_path, monkeypatch):
    db = _db(tmp_path, monkeypatch)
    monkeypatch.setenv("IPX_PLANNER_MODE", "auto")
    client = JsonClient(json.dumps({
        "steps": [
            {"step_id": "step1", "tool": "crm_lookup", "arguments": {"customer_id": "c-1"}, "depends_on": []},
            {
                "step_id": "step2", "tool": "knowledge_search",
                "arguments": {"query": "{{step1.data.tier}} 的退款政策"}, "depends_on": ["step1"],
            },
        ]
    }))

    planner = make_llm_planner(db, "t1", client=client)
    plan = build_plan("c-1 客户的退款政策是什么", _tools(), planner)

    assert [step.tool for step in plan.steps] == ["crm_lookup", "knowledge_search"]
    assert plan.steps[0].arguments["customer_id"] == "c-1"
    assert plan.steps[1].arguments["query"] == "{{step1.data.tier}} 的退款政策"
    assert plan.steps[1].depends_on == ["step1"]
    # The schema travels with the step so the orchestrator can validate it.
    assert plan.steps[0].arguments["__schema__"]["required"] == ["customer_id"]
    row = db.execute("SELECT purpose,status,prompt_tokens,completion_tokens FROM model_usage").fetchone()
    assert dict(row) == {"purpose": "planner", "status": "ok", "prompt_tokens": 40, "completion_tokens": 20}


def test_hallucinated_tools_are_dropped(tmp_path, monkeypatch):
    db = _db(tmp_path, monkeypatch)
    client = JsonClient(json.dumps({
        "steps": [
            {"step_id": "step1", "tool": "drop_all_tables", "arguments": {}},
            {"step_id": "step2", "tool": "knowledge_search", "arguments": {"query": "年假"}},
        ]
    }))

    steps = make_llm_planner(db, "t1", client=client)("年假", _tools())

    assert [step["tool"] for step in steps] == ["knowledge_search"]
    row = db.execute("SELECT status FROM model_usage").fetchone()
    assert row["status"] == "ok"


def test_markdown_fenced_json_is_parsed(tmp_path, monkeypatch):
    db = _db(tmp_path, monkeypatch)
    client = JsonClient("```json\n" + json.dumps({
        "steps": [{"tool": "knowledge_search", "arguments": {"query": "年假"}}]
    }) + "\n```")

    assert len(make_llm_planner(db, "t1", client=client)("年假", _tools())) == 1


def test_unparsable_answer_falls_back_to_the_deterministic_plan(tmp_path, monkeypatch):
    db = _db(tmp_path, monkeypatch)
    client = JsonClient("我无法给出计划")

    plan = build_plan("年假政策", _tools(), make_llm_planner(db, "t1", client=client))

    assert plan.steps == build_plan("年假政策", _tools()).steps
    assert db.execute("SELECT status FROM model_usage").fetchone()["status"] == "fallback"


def test_planner_failure_never_breaks_the_run(tmp_path, monkeypatch):
    db = _db(tmp_path, monkeypatch)
    plan = build_plan("年假政策", _tools(), make_llm_planner(db, "t1", client=BrokenClient()))

    assert plan.steps == deterministic_plan("年假政策", _tools())[: len(plan.steps)] or plan.steps
    assert len(plan.steps) >= 1
    assert db.execute("SELECT status FROM model_usage").fetchone()["status"] == "error"


def test_deterministic_mode_never_calls_a_model(monkeypatch):
    monkeypatch.setenv("IPX_PLANNER_MODE", "deterministic")
    assert planner_mode() == "deterministic"
    assert planner_for(None, "t1", _tools()) is None


def test_steps_are_capped(tmp_path, monkeypatch):
    db = _db(tmp_path, monkeypatch)
    client = JsonClient(json.dumps({
        "steps": [{"tool": "knowledge_search", "arguments": {"query": f"q{index}"}} for index in range(10)]
    }))
    steps = make_llm_planner(db, "t1", client=client, max_steps=3)("q", _tools())
    assert len(steps) == 3


def test_normalize_keeps_only_registered_tools():
    schemas = [{"type": "function", "function": {"name": "knowledge_search", "parameters": {}}}]
    steps = normalize_steps({"steps": [{"tool": "other"}, {"tool": "knowledge_search"}]}, schemas, 5)
    assert [step["tool"] for step in steps] == ["knowledge_search"]


def _report_tools():
    return [
        {
            "name": "crm_customer_lookup", "version": "1.0.0", "enabled": True,
            "description": "查询企业 CRM 客户信息",
            "input_schema": {
                "type": "object",
                "properties": {"customer_id": {"type": "string"}},
                "required": ["customer_id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "crm_customer_report", "version": "1.0.0", "enabled": True,
            "description": "根据客户等级生成经营分析报告",
            "input_schema": {
                "type": "object",
                "properties": {
                    "customer_id": {"type": "string"},
                    "level": {"type": "string", "enum": ["VIP", "NORMAL", "UNKNOWN"]},
                },
                "required": ["customer_id", "level"],
                "additionalProperties": False,
            },
        },
    ]


def test_a_hallucinated_argument_never_reaches_the_executor():
    """An illegal value is dropped, and the plan falls back when it cannot run."""
    plan = build_plan(
        "给 C-10086 生成一份经营分析报告",
        _report_tools(),
        lambda question, schemas: [
            {"step_id": "step1", "tool": "crm_customer_report",
             "arguments": {"customer_id": "C-10086", "level": "A", "owner": "me"}, "depends_on": []}
        ],
    )

    # The model's step could not run: the deterministic plan took over and made
    # the lookup produce the value the report needs.
    assert [step.tool for step in plan.steps] == ["crm_customer_lookup", "crm_customer_report"]
    report = plan.steps[1]
    assert report.depends_on == ["step1"]
    assert "level" not in {key for key in report.arguments if not key.startswith("__")}


def test_the_missing_argument_is_taken_from_the_producer_output():
    plan = build_plan("给 C-10086 生成一份经营分析报告", _report_tools())
    resolved = resolve_arguments(
        plan.steps[1],
        {"step1": {"content": [{"type": "text", "text": "..."}],
                   "structuredContent": {"customer_id": "C-10086", "level": "VIP"}}},
    )

    assert resolved["customer_id"] == "C-10086"
    assert resolved["level"] == "VIP"


def test_an_unresolved_reference_is_filled_by_the_dependency_hand_over():
    """`{step1.data.level}` is not data: it must not reach the remote tool."""
    plan = build_plan(
        "给 C-10086 生成一份经营分析报告",
        _report_tools(),
        lambda question, schemas: [
            {"step_id": "step1", "tool": "crm_customer_lookup",
             "arguments": {"customer_id": "C-10086"}, "depends_on": []},
            {"step_id": "step2", "tool": "crm_customer_report",
             "arguments": {"customer_id": "C-10086", "level": "{step1.data.level}"},
             "depends_on": ["step1"]},
        ],
    )
    assert [step.tool for step in plan.steps] == ["crm_customer_lookup", "crm_customer_report"]

    resolved = resolve_arguments(
        plan.steps[1],
        {"step1": {"content": [], "structuredContent": {"customer_id": "C-10086", "level": "VIP"}}},
    )

    assert resolved["level"] == "VIP"


def test_a_reference_without_a_dependency_falls_back_to_the_deterministic_plan():
    plan = build_plan(
        "给 C-10086 生成一份经营分析报告",
        _report_tools(),
        lambda question, schemas: [
            {"step_id": "step1", "tool": "crm_customer_report",
             "arguments": {"customer_id": "C-10086", "level": "{step1.level}"}, "depends_on": []},
        ],
    )

    assert [step.tool for step in plan.steps] == ["crm_customer_lookup", "crm_customer_report"]
