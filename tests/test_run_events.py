"""Durable execution events and the unified run view.

The workbench is allowed to disconnect. These tests pin down the contract that
makes that safe: every event has a per-run sequence, the index row reaches a
terminal status, and reconnecting with ``after`` (or ``Last-Event-ID``) returns
exactly the missing events.
"""
from __future__ import annotations

import json


def _account(name: str = "Events Tenant", email: str = "events@example.test") -> dict:
    from conftest import register_account

    return register_account(tenant_name=name, name="Events User", email=email)


def _bearer(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _run(client, account: dict, question: str = "How is deployment done?") -> str:
    bearer = _bearer(account)
    kb = client.post("/api/knowledge-bases", headers=bearer, json={"name": "Handbook", "description": ""})
    assert kb.status_code == 201, kb.text
    response = client.post(
        f"/api/knowledge-bases/{kb.json()['id']}/agent",
        headers=bearer,
        json={"question": question},
    )
    assert response.status_code == 200, response.text
    return response.json()["run_id"]


def _parse_sse(text: str) -> list[tuple[int | None, str, dict]]:
    events: list[tuple[int | None, str, dict]] = []
    for block in text.split("\n\n"):
        event_id = None
        name = None
        data = None
        for line in block.splitlines():
            if line.startswith("id:"):
                event_id = int(line[3:].strip())
            elif line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())
        if name and data is not None:
            events.append((event_id, name, data))
    return events


def test_agent_run_events_are_persisted_and_replayable():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        account = _account()
        run_id = _run(client, account)
        bearer = _bearer(account)

        page = client.get(f"/api/runs/{run_id}/events?format=json", headers=bearer)
        assert page.status_code == 200, page.text
        body = page.json()
        assert body["terminal"] is True
        assert body["status"] == "succeeded"
        events = body["events"]
        sequences = [event["aggregate_version"] for event in events]
        assert sequences == list(range(1, len(events) + 1))
        types = [event["event_type"] for event in events]
        assert types[0] == "execution.run.started"
        assert "execution.plan.created" in types
        assert "execution.step.started" in types
        assert "execution.step.succeeded" in types
        assert "execution.answer.ready" in types
        assert types[-1] == "execution.run.succeeded"
        assert all(event["aggregate_id"] == run_id for event in events)
        assert all(event["payload"]["run_id"] == run_id for event in events)

        missing = client.get(
            f"/api/runs/{run_id}/events?format=json&after=2", headers=bearer,
        ).json()
        assert missing["events"]
        assert all(event["aggregate_version"] > 2 for event in missing["events"])


def test_sse_replays_from_sequence_and_honours_last_event_id():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        account = _account(name="Replay Tenant", email="replay@example.test")
        run_id = _run(client, account)
        bearer = _bearer(account)

        full = client.get(f"/api/runs/{run_id}/events?format=sse", headers=bearer)
        assert full.status_code == 200
        assert full.headers["content-type"].startswith("text/event-stream")
        events = _parse_sse(full.text)
        assert events
        assert [item[0] for item in events] == list(range(1, len(events) + 1))
        last_id = events[-1][0]
        assert last_id is not None

        resumed = client.get(
            f"/api/runs/{run_id}/events?format=sse",
            headers={**bearer, "Last-Event-ID": str(last_id - 1)},
        )
        resumed_events = _parse_sse(resumed.text)
        assert resumed_events
        assert {item[0] for item in resumed_events} == {last_id}


def test_run_events_are_not_visible_to_another_tenant():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        owner = _account(name="Owner Tenant", email="owner@example.test")
        run_id = _run(client, owner)
        stranger = _account(name="Stranger Tenant", email="stranger@example.test")

        response = client.get(f"/api/runs/{run_id}/events?format=json", headers=_bearer(stranger))
        assert response.status_code in {403, 404}


def test_model_usage_can_be_attributed_to_a_run():
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app
    from services.model_gateway.usage import record_usage

    with TestClient(app) as client:
        account = _account(name="Usage Tenant", email="usage@example.test")
        run_id = _run(client, account, question="What is the leave policy?")
        tenant_id = account["user"]["tenant_id"]
        db = connect(tenant_id)
        try:
            record_usage(
                db, tenant_id, "answer", model="test-model",
                prompt_tokens=11, completion_tokens=7, run_id=run_id,
            )
            row = db.execute(
                "SELECT run_id,prompt_tokens,completion_tokens FROM model_usage WHERE run_id=?",
                (run_id,),
            ).fetchone()
            assert row and row["run_id"] == run_id
            assert row["prompt_tokens"] == 11 and row["completion_tokens"] == 7
        finally:
            db.close()


def test_projects_are_tenant_scoped():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        account = _account(name="Project Tenant", email="project@example.test")
        bearer = _bearer(account)
        created = client.post(
            "/api/projects",
            headers=bearer,
            json={"name": "Architecture", "slug": "architecture", "description": ""},
        )
        assert created.status_code == 201, created.text
        project_id = created.json()["id"]

        listed = client.get("/api/projects", headers=bearer)
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()] == [project_id]

        stranger = _account(name="Other Project Tenant", email="project-other@example.test")
        denied = client.get(f"/api/projects/{project_id}", headers=_bearer(stranger))
        assert denied.status_code == 404
