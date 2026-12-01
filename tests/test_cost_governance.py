"""成本治理：账本完整性状态与预算执行。

预算曾经只是配置记录：写进去、显示出来，但没有任何执行路径读它。这些测试
固定两件事——用量是否被定价必须可查询，预算策略必须在模型调用前生效。
"""
from __future__ import annotations

import uuid

import pytest

from services.api.database import connect


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _seed_usage(
    account: dict,
    *,
    purpose: str = "answer",
    provider: str = "openai",
    model: str = "gpt-test",
    prompt_tokens: int = 120,
    completion_tokens: int = 80,
    cost_status: str = "unknown",
    status: str = "ok",
) -> str:
    usage_id = str(uuid.uuid4())
    db = connect(account["user"]["tenant_id"])
    try:
        db.execute(
            "INSERT INTO model_usage"
            "(id,tenant_id,purpose,model,provider,prompt_tokens,completion_tokens,cost_status,status) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (
                usage_id, account["user"]["tenant_id"], purpose, model, provider,
                prompt_tokens, completion_tokens, cost_status, status,
            ),
        )
        db.commit()
    finally:
        db.close()
    return usage_id


def _seed_price(account: dict, *, provider: str = "openai", model: str = "gpt-test") -> None:
    db = connect(account["user"]["tenant_id"])
    try:
        db.execute(
            "INSERT INTO model_prices"
            "(id,tenant_id,provider,model,price_version,currency,"
            "input_price_per_million,output_price_per_million) "
            "VALUES(?,?,?,?,1,'USD',1,2)",
            (str(uuid.uuid4()), account["user"]["tenant_id"], provider, model),
        )
        db.commit()
    finally:
        db.close()


def _seed_budget(
    account: dict,
    *,
    budget_type: str = "tokens",
    limit_amount: float = 100,
    policy: str = "pause",
    period: str = "monthly",
    warning_threshold: float = 0.8,
) -> str:
    budget_id = str(uuid.uuid4())
    db = connect(account["user"]["tenant_id"])
    try:
        db.execute(
            "INSERT INTO budgets"
            "(id,tenant_id,budget_type,limit_amount,currency,period,warning_threshold,policy) "
            "VALUES(?,?,?,?,'USD',?,?,?)",
            (
                budget_id, account["user"]["tenant_id"], budget_type, limit_amount,
                period, warning_threshold, policy,
            ),
        )
        db.commit()
    finally:
        db.close()
    return budget_id


def test_recording_usage_marks_whether_it_could_be_priced():
    from conftest import register_account
    from services.model_gateway.usage import record_usage

    account = register_account("Cost Pricing Status")
    tenant_id = account["user"]["tenant_id"]
    db = connect(tenant_id)
    try:
        record_usage(
            db, tenant_id, "answer", model="gpt-test", provider="openai",
            prompt_tokens=10, completion_tokens=5,
        )
        unpriced = db.execute(
            "SELECT cost_status FROM model_usage WHERE tenant_id=? ORDER BY created_at DESC LIMIT 1",
            (tenant_id,),
        ).fetchone()
        assert unpriced["cost_status"] == "unpriced"

        _seed_price(account)
        record_usage(
            db, tenant_id, "answer", model="gpt-test", provider="openai",
            prompt_tokens=10, completion_tokens=5,
        )
        priced = db.execute(
            "SELECT cost_status,cost_usd FROM model_usage WHERE tenant_id=? "
            "ORDER BY created_at DESC, cost_status LIMIT 1",
            (tenant_id,),
        ).fetchone()
        assert priced["cost_status"] == "priced"
        assert float(priced["cost_usd"]) > 0
        entries = db.execute(
            "SELECT COUNT(*) AS n FROM cost_entries WHERE tenant_id=?", (tenant_id,),
        ).fetchone()
        assert int(entries["n"]) > 0
    finally:
        db.close()


def test_cost_integrity_names_the_gaps():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Cost Integrity Report")
    _seed_usage(account, prompt_tokens=100, completion_tokens=20, cost_status="priced")
    _seed_usage(
        account, provider="unknown-vendor", model="mystery", prompt_tokens=50,
        completion_tokens=10, cost_status="unpriced",
    )
    _seed_usage(account, prompt_tokens=0, completion_tokens=0, cost_status="priced")

    with TestClient(app) as client:
        response = client.get("/api/costs/integrity?days=7", headers=_headers(account))
        assert response.status_code == 200, response.text
        body = response.json()

    assert body["state"] == "partial"
    assert body["complete"] is False
    assert body["usage_calls"] == 3
    assert body["usage_priced"] == 2
    assert body["usage_unpriced"] == 1
    assert body["usage_unmetered"] == 1
    assert body["missing_prices"] == [
        {"provider": "unknown-vendor", "model": "mystery", "calls": 1},
    ]


def test_token_budget_policy_blocks_only_when_configured():
    from conftest import register_account
    from services.model_gateway.budget import BudgetExceeded, check_budget

    account = register_account("Token Budget Policy")
    tenant_id = account["user"]["tenant_id"]
    budget_id = _seed_budget(account, budget_type="tokens", limit_amount=100, policy="warn")
    _seed_usage(account, prompt_tokens=80, completion_tokens=40)

    db = connect(tenant_id)
    try:
        # warn never blocks: adding a budget must not change existing behaviour.
        check_budget(db, tenant_id)

        db.execute("UPDATE budgets SET policy='pause' WHERE id=?", (budget_id,))
        db.commit()
        with pytest.raises(BudgetExceeded) as exceeded:
            check_budget(db, tenant_id)
        assert "预算已用尽" in str(exceeded.value)

        db.execute("UPDATE budgets SET policy='approval' WHERE id=?", (budget_id,))
        db.commit()
        with pytest.raises(BudgetExceeded) as approval:
            check_budget(db, tenant_id)
        assert "审批" in str(approval.value)
    finally:
        db.close()


def test_cost_budget_counts_priced_entries_and_exposes_state():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app
    from services.model_gateway.budget import BudgetExceeded, check_budget
    from services.model_gateway.usage import record_usage

    account = register_account("Cost Budget Spend")
    tenant_id = account["user"]["tenant_id"]
    _seed_price(account)
    _seed_budget(account, budget_type="cost", limit_amount=0.000001, policy="pause")

    db = connect(tenant_id)
    try:
        record_usage(
            db, tenant_id, "answer", model="gpt-test", provider="openai",
            prompt_tokens=1000, completion_tokens=1000,
        )
        with pytest.raises(BudgetExceeded):
            check_budget(db, tenant_id)
    finally:
        db.close()

    with TestClient(app) as client:
        listed = client.get("/api/budgets", headers=_headers(account))
        assert listed.status_code == 200, listed.text
        budget = listed.json()[0]

    assert budget["policy"] == "pause"
    assert budget["state"] == "exceeded"
    assert budget["spent"] > 0
    assert budget["ratio"] >= 1


def test_budget_policy_update_returns_derived_state():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Budget Policy Update")
    budget_id = _seed_budget(account, policy="warn")

    with TestClient(app) as client:
        patched = client.patch(
            f"/api/budgets/{budget_id}", headers=_headers(account), json={"policy": "pause"},
        )
        assert patched.status_code == 200, patched.text
        body = patched.json()

    assert body["policy"] == "pause"
    assert body["state"] == "ok"


def test_generate_answer_refuses_before_calling_the_model():
    from conftest import register_account
    from services.model_gateway.answer import generate_answer
    from services.model_gateway.budget import BudgetExceeded

    class FakeClient:
        model = "fake-model"
        calls = 0

        def complete(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
            FakeClient.calls += 1
            raise AssertionError("the model must not be called once the budget is exhausted")

    account = register_account("Budgeted Answer")
    tenant_id = account["user"]["tenant_id"]
    _seed_budget(account, budget_type="tokens", limit_amount=10, policy="pause")
    _seed_usage(account, prompt_tokens=50, completion_tokens=50)
    hits = [{"filename": "policy.pdf", "text": "季度预算由财务部核定。", "score": 0.9}]

    db = connect(tenant_id)
    try:
        with pytest.raises(BudgetExceeded):
            generate_answer(db, tenant_id, "季度预算怎么定？", hits, client=FakeClient())
    finally:
        db.close()
    assert FakeClient.calls == 0
