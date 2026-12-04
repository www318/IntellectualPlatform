"""AI Change Digest：覆盖率聚合、成本预估与审阅接口。

覆盖分批审阅的两个关键语义：失败批次不算覆盖，重试会留下独立记录；模型输出
只允许引用快照里真实存在的文件。
"""
from __future__ import annotations

import pytest

from conftest import register_account
from services.model_gateway.client import ChatResult

FILES = [
    {"path": "src/a.ts", "status": "modified", "additions": 5, "deletions": 1, "diff": "-old\n+new"},
    {"path": "src/b.ts", "status": "modified", "additions": 2, "deletions": 0, "diff": "-x\n+y"},
    {"path": ".env", "status": "untracked", "additions": 1, "deletions": 0, "diff": ""},
]


def _digest(files=FILES):
    return {
        "files": files,
        "batches": [
            {"index": 1, "files": files[:2]},
            {"index": 2, "files": files[2:]},
        ],
        "batchCount": 2,
    }


def _review(batch_index, status="ok", paths=("src/a.ts",), groups=None):
    return {
        "batchIndex": batch_index,
        "status": status,
        "result": {
            "groups": groups
            or [{"title": "分组", "summary": "", "files": list(paths)}],
            "ungrouped": [],
        },
    }


def test_coverage_counts_only_successful_batches():
    from services.api.routers.change_reviews import build_coverage

    coverage = build_coverage(_digest(), [_review(1), _review(2, status="failed")])
    assert coverage["totalFiles"] == 3
    assert coverage["coveredFiles"] == 1
    assert coverage["missingBatches"] == [2]
    assert coverage["completedBatches"] == 1
    assert coverage["percent"] == 33.3
    missing = next(row for row in coverage["files"] if row["path"] == "src/b.ts")
    assert missing["status"] == "missing"


def test_coverage_marks_every_file_in_a_batch():
    from services.api.routers.change_reviews import build_coverage

    coverage = build_coverage(_digest(), [_review(1, paths=("src/a.ts", "src/b.ts"))])
    assert coverage["coveredFiles"] == 2
    assert coverage["missingFiles"] == 1
    assert coverage["files"][0]["batches"] == [1]


def test_unknown_model_is_unpriced_without_blocking():
    from services.api.routers.change_reviews import estimate_cost

    class _DB:
        def execute(self, *args, **kwargs):
            class _Result:
                def fetchone(self):
                    return None

            return _Result()

    estimate = estimate_cost(_DB(), "tenant", "unknown", "unknown-model", 4000)
    assert estimate["method"] == "unpriced"
    assert estimate["promptTokens"] == 1000
    assert estimate["costUsd"] == 0


class _FakeClient:
    model = "fake-digest-model"

    def __init__(self, text):
        self.text = text
        self.calls = 0

    def complete(self, messages, *, temperature=None, max_tokens=None):
        self.calls += 1
        assert messages[0]["role"] == "system"
        return ChatResult(
            text=self.text,
            model=self.model,
            prompt_tokens=12,
            completion_tokens=6,
            latency_ms=4,
        )


def _account():
    return register_account(
        tenant_name="Change Digest Tenant",
        name="Change Digest User",
        email="change-digest@example.test",
    )


def _create_digest(client, headers):
    return client.post(
        "/api/change-reviews/digests",
        headers=headers,
        json={"branch": "feat/digest", "signature": "sig-1", "stats": {"total": 3}, **_digest()},
    )


def test_digest_lifecycle_analyze_retry_and_coverage(monkeypatch):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    fake = _FakeClient(
        '{"groups":[{"title":"核心逻辑","summary":"调整实现。","files":["src/a.ts","ghost.ts"]}]}'
    )
    monkeypatch.setattr(routers.change_reviews, "get_chat_client", lambda: fake)

    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {_account()['access_token']}"}
        created = _create_digest(client, headers)
        assert created.status_code == 200, created.text
        digest_id = created.json()["id"]
        assert created.json()["batchCount"] == 2

        listing = client.get("/api/change-reviews/digests", headers=headers)
        assert listing.status_code == 200
        assert listing.json()[0]["id"] == digest_id

        analyzed = client.post(
            f"/api/change-reviews/digests/{digest_id}/batches/1/analyze",
            headers=headers,
            json={},
        )
        assert analyzed.status_code == 200, analyzed.text
        record = analyzed.json()
        assert record["status"] == "ok"
        assert record["result"]["totals"]["files"] == 2
        assert record["result"]["groups"][0]["files"] == ["src/a.ts"]

        # 已成功的记录重试是幂等的：不新建执行、不重复计费。
        retried = client.post(
            f"/api/change-reviews/reviews/{record['id']}/retry",
            headers=headers,
            json={},
        )
        assert retried.status_code == 200, retried.text
        assert retried.json()["id"] == record["id"]
        assert retried.json()["retryOf"] is None

        detail = client.get(f"/api/change-reviews/digests/{digest_id}", headers=headers)
        assert detail.status_code == 200
        assert len(detail.json()["reviews"]) == 1
        assert detail.json()["coverage"]["completedBatches"] == 1
        assert detail.json()["coverage"]["missingBatches"] == [2]

        coverage = client.get(
            f"/api/change-reviews/digests/{digest_id}/coverage", headers=headers
        )
        assert coverage.status_code == 200
        # 未被模型分组的文件仍属于已审阅，覆盖率不能把「未分组」当成漏审。
        assert coverage.json()["coveredFiles"] == 2
        assert fake.calls == 1

        deleted = client.delete(f"/api/change-reviews/digests/{digest_id}", headers=headers)
        assert deleted.status_code == 200
        assert client.get(f"/api/change-reviews/digests/{digest_id}", headers=headers).status_code == 404


def test_unusable_model_output_is_persisted_as_failed(monkeypatch):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    monkeypatch.setattr(
        routers.change_reviews, "get_chat_client", lambda: _FakeClient("not json at all")
    )

    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {_account()['access_token']}"}
        digest_id = _create_digest(client, headers).json()["id"]
        response = client.post(
            f"/api/change-reviews/digests/{digest_id}/batches/1/analyze",
            headers=headers,
            json={},
        )
        assert response.status_code == 502
        detail = client.get(f"/api/change-reviews/digests/{digest_id}", headers=headers).json()
        assert detail["reviews"][0]["status"] == "failed"
        assert detail["coverage"]["completedBatches"] == 0


def test_analyze_reports_missing_model(monkeypatch):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    monkeypatch.setattr(routers.change_reviews, "get_chat_client", lambda: None)

    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {_account()['access_token']}"}
        digest_id = _create_digest(client, headers).json()["id"]
        response = client.post(
            f"/api/change-reviews/digests/{digest_id}/batches/1/analyze",
            headers=headers,
            json={},
        )
        assert response.status_code == 503
        assert "模型" in response.json()["detail"]


class _SwitchClient:
    """按批次返回不同结果，用来构造 SUCCESS / FAILED / SUCCESS 场景。"""

    model = "switch-review-model"

    def __init__(self, outputs):
        self.outputs = outputs
        self.calls = 0

    def complete(self, messages, *, temperature=None, max_tokens=None):
        self.calls += 1
        prompt = messages[1]["content"]
        match = next((line for line in prompt.splitlines() if line.startswith("批次：")), "")
        index = int(match.split("：", 1)[-1] or 0)
        text = self.outputs.get(index, '{"groups":[]}')
        if isinstance(text, Exception):
            raise text
        return ChatResult(text=text, model=self.model, prompt_tokens=12, completion_tokens=6, latency_ms=4)


def _three_batches():
    files = [
        {"path": f"src/f{index}.ts", "status": "modified", "additions": 1, "deletions": 0, "diff": "-a\n+b"}
        for index in range(3)
    ]
    return {
        "branch": "feat/three",
        "signature": "sig-three",
        "stats": {},
        "files": files,
        "batches": [{"index": index + 1, "files": [files[index]]} for index in range(3)],
    }


_OK = '{"groups":[{"title":"分组","summary":"","files":["%s"]}]}'


def test_retry_is_idempotent_and_keeps_original(monkeypatch, db_rows):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    files = _three_batches()["files"]
    fake = _SwitchClient({
        1: _OK % files[0]["path"],
        2: "not json at all",
        3: _OK % files[2]["path"],
    })
    monkeypatch.setattr(routers.change_reviews, "get_chat_client", lambda: fake)

    with TestClient(app) as client:
        account = _account()
        headers = {"Authorization": f"Bearer {account['access_token']}"}
        digest_id = client.post(
            "/api/change-reviews/digests", headers=headers, json=_three_batches()
        ).json()["id"]
        base = f"/api/change-reviews/digests/{digest_id}/batches"
        first = client.post(f"{base}/1/analyze", headers=headers, json={}).json()
        failed = client.post(f"{base}/2/analyze", headers=headers, json={})
        assert failed.status_code == 502
        failed_id = client.get(
            f"/api/change-reviews/digests/{digest_id}", headers=headers
        ).json()["reviews"][-1]["id"]
        client.post(f"{base}/3/analyze", headers=headers, json={})

        fake.outputs[2] = _OK % files[1]["path"]
        retried = client.post(
            f"/api/change-reviews/reviews/{failed_id}/retry", headers=headers, json={}
        )
        assert retried.status_code == 200, retried.text
        retry_id = retried.json()["id"]
        assert retried.json()["retryOf"] == failed_id
        assert retried.json()["status"] == "ok"

        calls_before = fake.calls
        again = client.post(
            f"/api/change-reviews/reviews/{failed_id}/retry", headers=headers, json={}
        )
        assert again.json()["id"] == retry_id
        assert fake.calls == calls_before
        again = client.post(
            f"/api/change-reviews/reviews/{first['id']}/retry", headers=headers, json={}
        )
        assert again.json()["id"] == first["id"]
        assert fake.calls == calls_before

        detail = client.get(f"/api/change-reviews/digests/{digest_id}", headers=headers).json()
        reviews = detail["reviews"]
        assert len(reviews) == 4
        original = next(row for row in reviews if row["id"] == failed_id)
        assert original["status"] == "failed" and original["error"]
        coverage = detail["coverage"]
        assert coverage["missingBatches"] == []
        assert coverage["completedBatches"] == 3
        assert coverage["completeFiles"] == 3
        assert coverage["completePercent"] == 100.0

        tenant = account["user"]["tenant_id"]
        rows = db_rows.execute(
            "SELECT status, prompt_tokens, completion_tokens FROM model_usage "
            "WHERE tenant_id=? AND purpose='change_digest'",
            (tenant,),
        ).fetchall()
        assert len(rows) == 4
        assert sum(1 for row in rows if row["status"] == "error") == 1
        assert all(row["prompt_tokens"] == 12 for row in rows)


def test_cost_uses_actual_tokens_and_respects_price_versions(monkeypatch, db_rows):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app
    from services.api.routers.change_reviews import estimate_cost

    account = _account()
    tenant = account["user"]["tenant_id"]
    db_rows.execute(
        "INSERT INTO model_prices(tenant_id, provider, model, price_version, currency, "
        "input_price_per_million, output_price_per_million) VALUES(?,?,?,?,?,?,?)",
        (tenant, "", "priced-model", 1, "USD", "1.00000000", "1.00000000"),
    )
    db_rows.commit()
    cheap = estimate_cost(db_rows, tenant, "", "priced-model", 4000)
    db_rows.execute(
        "INSERT INTO model_prices(tenant_id, provider, model, price_version, currency, "
        "input_price_per_million, output_price_per_million, effective_from) VALUES(?,?,?,?,?,?,?,now())",
        (tenant, "", "priced-model", 2, "USD", "2.00000000", "2.00000000"),
    )
    db_rows.commit()
    expensive = estimate_cost(db_rows, tenant, "", "priced-model", 4000)
    assert cheap["method"] == "chars_per_model_4"
    assert expensive["costUsd"] > cheap["costUsd"]

    class _PricedClient:
        model = "priced-model"

        def complete(self, messages, *, temperature=None, max_tokens=None):
            return ChatResult(
                text=_OK % "src/a.ts", model=self.model,
                prompt_tokens=3, completion_tokens=77, latency_ms=1,
            )

    monkeypatch.setattr(routers.change_reviews, "get_chat_client", lambda: _PricedClient())
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {account['access_token']}"}
        digest_id = _create_digest(client, headers).json()["id"]
        record = client.post(
            f"/api/change-reviews/digests/{digest_id}/batches/1/analyze", headers=headers, json={}
        ).json()
        assert record["estimatedCostUsd"] > 0
    entries = db_rows.execute(
        "SELECT cost_type, quantity FROM cost_entries WHERE tenant_id=?", (tenant,)
    ).fetchall()
    output = next(row for row in entries if row["cost_type"] == "output_tokens")
    assert output["quantity"] == 77


def test_timeout_does_not_fabricate_token_usage(monkeypatch, db_rows):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    class _TimeoutClient:
        model = "timeout-model"

        def complete(self, messages, *, temperature=None, max_tokens=None):
            raise TimeoutError("model timed out")

    monkeypatch.setattr(routers.change_reviews, "get_chat_client", lambda: _TimeoutClient())
    with TestClient(app) as client:
        account = _account()
        headers = {"Authorization": f"Bearer {account['access_token']}"}
        digest_id = _create_digest(client, headers).json()["id"]
        response = client.post(
            f"/api/change-reviews/digests/{digest_id}/batches/1/analyze", headers=headers, json={}
        )
        assert response.status_code == 503
    row = db_rows.execute(
        "SELECT status, prompt_tokens, completion_tokens FROM model_usage "
        "WHERE tenant_id=? AND purpose='change_digest'",
        (account["user"]["tenant_id"],),
    ).fetchone()
    assert row["status"] == "error"
    assert row["prompt_tokens"] == 0
    assert row["completion_tokens"] == 0


def test_sse_resume_only_sends_new_sequences(monkeypatch):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    files = _three_batches()["files"]
    fake = _SwitchClient({index + 1: _OK % item["path"] for index, item in enumerate(files)})
    monkeypatch.setattr(routers.change_reviews, "get_chat_client", lambda: fake)

    def _read(client, url, headers):
        with client.stream("GET", url, headers=headers) as response:
            assert response.status_code == 200
            return "".join(response.iter_text())

    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {_account()['access_token']}"}
        digest_id = client.post(
            "/api/change-reviews/digests", headers=headers, json=_three_batches()
        ).json()["id"]
        base = f"/api/change-reviews/digests/{digest_id}/batches"
        first = client.post(f"{base}/1/analyze", headers=headers, json={}).json()
        assert first["sequence"] == 1

        assert '"sequence": 1' in _read(
            client, f"/api/change-reviews/digests/{digest_id}/events?after=0&timeout=1", headers
        )
        client.post(f"{base}/2/analyze", headers=headers, json={})
        client.post(f"{base}/3/analyze", headers=headers, json={})
        resumed = _read(
            client, f"/api/change-reviews/digests/{digest_id}/events?after=1&timeout=1", headers
        )
        assert '"sequence": 1' not in resumed
        assert '"sequence": 2' in resumed
        assert '"sequence": 3' in resumed
        assert 'event: done' in resumed


def test_model_payload_contains_only_redacted_secret(monkeypatch):
    from fastapi.testclient import TestClient
    from services.api import routers
    from services.api.main import app

    secret = "sk-proj-abcdefghijklmnopqrst"
    payload = {
        "branch": "feat/privacy",
        "signature": "sig-privacy",
        "stats": {"redacted": 1},
        "files": [
            {
                "path": "src/config.ts",
                "status": "modified",
                "additions": 1,
                "deletions": 0,
                "diff": f"--- a/src/config.ts\n+++ b/src/config.ts\n+token: {secret}\n",
            }
        ],
        "batches": [],
    }

    class _CaptureClient:
        model = "capture-model"
        prompts = []

        def complete(self, messages, *, temperature=None, max_tokens=None):
            self.prompts.append(messages[1]["content"])
            return ChatResult(
                text=_OK % "src/config.ts",
                model=self.model,
                prompt_tokens=1,
                completion_tokens=1,
                latency_ms=1,
            )

    fake = _CaptureClient()
    monkeypatch.setattr(routers.change_reviews, "get_chat_client", lambda: fake)

    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {_account()['access_token']}"}
        digest_id = client.post(
            "/api/change-reviews/digests", headers=headers, json=payload
        ).json()["id"]
        response = client.post(
            f"/api/change-reviews/digests/{digest_id}/batches/1/analyze",
            headers=headers,
            json={},
        )
        assert response.status_code == 200, response.text

    assert fake.prompts
    assert secret not in fake.prompts[0]
    assert "REDACTED" in fake.prompts[0]
