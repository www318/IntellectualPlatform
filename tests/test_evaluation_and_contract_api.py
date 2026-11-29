"""IPX Eval 门禁与工具契约校验的 HTTP 表面。"""
from __future__ import annotations


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _sample(sample_id: str, *, retrieved=("a",), relevant=("a",), claims=(True,),
            expected_tool: str = "", actual_tool: str = "", latency_ms: float = 100.0) -> dict:
    return {
        "id": sample_id,
        "retrieved": list(retrieved),
        "relevant": list(relevant),
        "claims_supported": list(claims),
        "expected_tool": expected_tool,
        "actual_tool": actual_tool,
        "latency_ms": latency_ms,
    }


def _contract(**overrides) -> dict:
    body = {
        "name": "erp.update",
        "input_schema": {
            "type": "object",
            "properties": {"amount": {"type": "number"}},
            "additionalProperties": False,
        },
        "side_effects": True,
        "risk_level": 2,
        "max_memory_mb": 128,
        "mounts": [{"path": "/data/contracts", "read_only": True}],
    }
    body.update(overrides)
    return body


def test_evaluation_run_reports_metrics_and_threshold_failures():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Eval Tenant")
    headers = _headers(account)

    with TestClient(app) as client:
        perfect = client.post("/api/evaluations/run", headers=headers, json={
            "samples": [_sample("s1"), _sample("s2")],
            "k": 3,
        })
        assert perfect.status_code == 200, perfect.text
        report = perfect.json()
        assert report["passed"] is True
        assert report["metrics"]["recall"] == 1.0

        weak = client.post("/api/evaluations/run", headers=headers, json={
            "samples": [_sample("s1", retrieved=("z",), claims=(False,))],
        })
        assert weak.status_code == 200
        assert weak.json()["passed"] is False
        assert weak.json()["failures"]


def test_comparison_blocks_quality_regressions():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Compare Tenant")
    headers = _headers(account)

    with TestClient(app) as client:
        blocked = client.post("/api/evaluations/compare", headers=headers, json={
            "baseline": {"metrics": {"recall": 0.9}, "sample_count": 10},
            "candidate": {"metrics": {"recall": 0.5}, "sample_count": 10},
        })
        assert blocked.status_code == 409
        assert blocked.json()["detail"]["regressions"] == {"recall": -0.4}

        passed = client.post("/api/evaluations/compare", headers=headers, json={
            "baseline": {"metrics": {"recall": 0.9}, "sample_count": 10},
            "candidate": {"metrics": {"recall": 0.91}, "sample_count": 10},
        })
        assert passed.status_code == 200
        assert passed.json()["deltas"] == {"recall": 0.01}


def test_tool_contract_validation_returns_the_sandbox_plan():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Contract Tenant")
    headers = _headers(account)

    with TestClient(app) as client:
        accepted = client.post("/api/tools/contracts/validate", headers=headers, json=_contract())
        assert accepted.status_code == 200, accepted.text
        payload = accepted.json()
        assert payload["requires_approval"] is True
        assert payload["sandbox"]["read_only_root"] is True
        assert payload["sandbox"]["memory_mb"] == 128
        assert payload["sandbox"]["mounts"][0]["path"] == "/data/contracts"

        open_schema = client.post("/api/tools/contracts/validate", headers=headers, json=_contract(
            input_schema={"type": "object", "properties": {}},
        ))
        assert open_schema.status_code == 422
        assert "additionalProperties" in open_schema.json()["detail"]

        host_mount = client.post("/api/tools/contracts/validate", headers=headers, json=_contract(
            mounts=[{"path": "/etc/passwd"}],
        ))
        assert host_mount.status_code == 422

        wasm_egress = client.post("/api/tools/contracts/validate", headers=headers, json=_contract(
            network="egress_allowlist", allowed_hosts=["api.example.com"], backend="wasm",
        ))
        assert wasm_egress.status_code == 422
        assert "wasm" in wasm_egress.json()["detail"]
