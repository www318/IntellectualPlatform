from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from services.api.main import app
from testlib import register_account, runtime_app_connection


def _seed_decision(db, tenant_id: str, *, stage: str = "PROPOSED") -> tuple[str, str, str]:
    digest_id, session_id, run_id = (str(uuid.uuid4()) for _ in range(3))
    db.execute(
        "INSERT INTO change_digests(id,tenant_id,branch,signature,digest) VALUES(?,?,?,?,?)",
        (digest_id, tenant_id, "main", f"sig-{uuid.uuid4()}", {"files": []}),
    )
    db.execute(
        "INSERT INTO change_review_sessions(id,tenant_id,digest_id,strategy,status) "
        "VALUES(?,?,?,'full','completed')",
        (session_id, tenant_id, digest_id),
    )
    db.execute(
        "INSERT INTO change_review_decision_runs(id,tenant_id,session_id,logical_execution_id,"
        "input_fingerprint,configuration_hash,context_snapshot,context_fingerprint,status) "
        "VALUES(?,?,?,?,?,?, '{}',?,'SUCCEEDED')",
        (run_id, tenant_id, session_id, f"logical-{uuid.uuid4()}", "input", "config", "ctx"),
    )
    finding_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_findings(id,tenant_id,session_id,finding_key,category,severity,"
        "title,description,file_path,start_line,end_line,quote,confidence,verification_status,"
        "reasoning,recommendation) "
        "VALUES(?,?,?,'f-key','SECURITY','HIGH','Auth issue','Description','src/auth.py',1,1,"
        "'user.id','0.8','EVIDENCE_VALID','Reason','Fix')",
        (finding_id, tenant_id, session_id),
    )
    decision_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_decisions(id,tenant_id,session_id,decision_run_id,finding_id,"
        "decision,severity,confidence,reasoning_summary,stage) "
        "VALUES(?,?,?,?,?,'CONFIRMED','HIGH',0.8,'supported by diff',?)",
        (decision_id, tenant_id, session_id, run_id, finding_id, stage),
    )
    evidence_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_decision_evidence(id,tenant_id,decision_id,file_path,start_line,"
        "end_line,quote,evidence_type,validation_status,excerpt_hash,source_fingerprint) "
        "VALUES(?,?,?,'src/auth.py',1,1,'user.id','diff','VALID',?, 'source-v1')",
        (evidence_id, tenant_id, decision_id, "a" * 64),
    )
    db.commit()
    return session_id, run_id, decision_id


def _headers(account: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {account['access_token']}"}


def test_decision_list_and_detail_are_read_only_and_keep_stages_separate():
    account = register_account("Decision API", email=f"decision-{uuid.uuid4()}@example.test")
    tenant_id = account["user"]["tenant_id"]
    with runtime_app_connection() as db:
        db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
        session_id, run_id, proposed_id = _seed_decision(db, tenant_id, stage="PROPOSED")
        validated_id = str(uuid.uuid4())
        proposed = db.execute(
            "SELECT finding_id FROM change_review_decisions WHERE tenant_id=? AND id=?",
            (tenant_id, proposed_id),
        ).fetchone()
        db.execute(
            "INSERT INTO change_review_decisions(id,tenant_id,session_id,decision_run_id,finding_id,"
            "decision,severity,confidence,reasoning_summary,stage) "
            "VALUES(?,?,?,?,?,'CONFIRMED','HIGH',0.8,'validated copy','VALIDATED')",
            (validated_id, tenant_id, session_id, run_id, proposed["finding_id"]),
        )
        db.commit()

        with TestClient(app) as client:
            headers = _headers(account)
            endpoint = f"/api/change-reviews/sessions/{session_id}/decision-runs/{run_id}/decisions"
            before = db.execute(
                "SELECT COUNT(*) AS n FROM change_review_decisions WHERE tenant_id=?",
                (tenant_id,),
            ).fetchone()["n"]
            response = client.get(endpoint, headers=headers)
            assert response.status_code == 200, response.text
            rows = response.json()
            assert [item["stage"] for item in rows] == ["PROPOSED", "VALIDATED"]
            assert rows[0]["id"] == proposed_id and rows[1]["id"] == validated_id
            assert rows[0]["sequence"] < rows[1]["sequence"]

            detail = client.get(
                f"/api/change-reviews/sessions/{session_id}/decisions/{proposed_id}",
                headers=headers,
            )
            assert detail.status_code == 200, detail.text
            payload = detail.json()
            assert payload["decision"]["stage"] == "PROPOSED"
            assert payload["finding"]["filePath"] == "src/auth.py"
            assert payload["evidence"][0]["quote"] == "user.id"
            assert payload["reviewerExecution"] is None
            assert payload["validationHistory"] == []
            assert any(item["kind"] == "DECISION" for item in payload["history"])
            after = db.execute(
                "SELECT COUNT(*) AS n FROM change_review_decisions WHERE tenant_id=?",
                (tenant_id,),
            ).fetchone()["n"]
            assert after == before


def test_decision_reads_hide_foreign_tenant_and_forged_parent_ids():
    owner = register_account("Decision owner", email=f"owner-{uuid.uuid4()}@example.test")
    outsider = register_account("Decision outsider", email=f"outsider-{uuid.uuid4()}@example.test")
    tenant_id = owner["user"]["tenant_id"]
    with runtime_app_connection() as db:
        db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
        session_id, run_id, decision_id = _seed_decision(db, tenant_id)
    foreign_session = str(uuid.uuid4())
    with TestClient(app) as client:
        headers = _headers(owner)
        assert client.get(
            f"/api/change-reviews/sessions/{foreign_session}/decision-runs/{run_id}/decisions",
            headers=headers,
        ).status_code == 404
        assert client.get(
            f"/api/change-reviews/sessions/{foreign_session}/decisions/{decision_id}",
            headers=headers,
        ).status_code == 404
        assert client.get(
            f"/api/change-reviews/sessions/{session_id}/decisions/{decision_id}",
            headers=_headers(outsider),
        ).status_code == 404


def test_decision_list_rejects_run_from_another_session():
    account = register_account("Decision parents", email=f"parents-{uuid.uuid4()}@example.test")
    tenant_id = account["user"]["tenant_id"]
    with runtime_app_connection() as db:
        db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
        session_id, run_id, _ = _seed_decision(db, tenant_id)
        other_session = str(uuid.uuid4())
        other_digest = str(uuid.uuid4())
        db.execute(
            "INSERT INTO change_digests(id,tenant_id,branch,signature,digest) VALUES(?,?,?,?,?)",
            (other_digest, tenant_id, "main", f"other-{uuid.uuid4()}", {"files": []}),
        )
        db.execute(
            "INSERT INTO change_review_sessions(id,tenant_id,digest_id,strategy,status) "
            "VALUES(?,?,?,'full','completed')",
            (other_session, tenant_id, other_digest),
        )
        db.commit()
    with TestClient(app) as client:
        response = client.get(
            f"/api/change-reviews/sessions/{other_session}/decision-runs/{run_id}/decisions",
            headers=_headers(account),
        )
        assert response.status_code == 404


def _seed_validatable(db, tenant_id: str) -> tuple[str, str, str]:
    """带真实 Diff 的 Session/Run/Finding/PROPOSED，可跑确定性验证器。"""
    digest_id, session_id, run_id = (str(uuid.uuid4()) for _ in range(3))
    diff = (
        "@@ -1,3 +1,3 @@\n def auth(user):\n"
        "-    old()\n+    verify(user)\n     return 1\n"
    )
    db.execute(
        "INSERT INTO change_digests(id,tenant_id,branch,signature,digest) VALUES(?,?,?,?,?)",
        (digest_id, tenant_id, "main", f"val-{uuid.uuid4()}", {"files": [{"path": "src/auth.py", "diff": diff}]}),
    )
    db.execute(
        "INSERT INTO change_review_sessions(id,tenant_id,digest_id,strategy,status) "
        "VALUES(?,?,?,'full','completed')",
        (session_id, tenant_id, digest_id),
    )
    db.execute(
        "INSERT INTO change_review_decision_runs(id,tenant_id,session_id,logical_execution_id,"
        "input_fingerprint,configuration_hash,context_snapshot,context_fingerprint,status) "
        "VALUES(?,?,?,?,?,?,'{}',?,'SUCCEEDED')",
        (run_id, tenant_id, session_id, f"logical-{uuid.uuid4()}", "input", "config", "a" * 64),
    )
    finding_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_findings(id,tenant_id,session_id,finding_key,category,severity,"
        "title,description,file_path,start_line,end_line,quote,confidence,verification_status,"
        "reasoning,recommendation,evidence) "
        "VALUES(?,?,?,'f-key','SECURITY','HIGH','Missing authorization','d','src/auth.py',3,3,"
        "'verify(user)','0.9','EVIDENCE_VALID','r','Fix',?)",
        (finding_id, tenant_id, session_id, {}),
    )
    decision_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_review_decisions(id,tenant_id,session_id,decision_run_id,finding_id,"
        "decision,severity,confidence,reasoning_summary,stage) "
        "VALUES(?,?,?,?,?,'CONFIRMED','HIGH',0.9,'diff verified','PROPOSED')",
        (decision_id, tenant_id, session_id, run_id, finding_id),
    )
    db.commit()
    return session_id, run_id, decision_id


def test_decision_run_list_is_scoped_to_session_and_tenant():
    account = register_account("Run list", email=f"runs-{uuid.uuid4()}@example.test")
    tenant_id = account["user"]["tenant_id"]
    with runtime_app_connection() as db:
        db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
        session_id, run_id, _ = _seed_decision(db, tenant_id)
    outsider = register_account("Run outsider", email=f"runs-out-{uuid.uuid4()}@example.test")
    with TestClient(app) as client:
        headers = _headers(account)
        response = client.get(
            f"/api/change-reviews/sessions/{session_id}/decision-runs", headers=headers
        )
        assert response.status_code == 200, response.text
        rows = response.json()
        assert [item["id"] for item in rows] == [run_id]
        assert rows[0]["status"] == "SUCCEEDED"
        assert rows[0]["decisionCount"] == 1
        assert rows[0]["sessionId"] == session_id

        assert client.get(
            f"/api/change-reviews/sessions/{uuid.uuid4()}/decision-runs", headers=headers
        ).status_code == 404
        assert client.get(
            f"/api/change-reviews/sessions/{session_id}/decision-runs",
            headers=_headers(outsider),
        ).status_code == 404


def test_create_decision_persists_evidence_rows_for_detail_api():
    from services.change_review.reviewer.decision_persistence import create_decision
    from services.change_review.reviewer.models import ReviewerEvidence

    account = register_account("Evidence rows", email=f"ev-{uuid.uuid4()}@example.test")
    tenant_id = account["user"]["tenant_id"]
    with runtime_app_connection() as db:
        db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
        session_id, run_id, _ = _seed_decision(db, tenant_id)
        finding_id = str(
            db.execute(
                "SELECT id FROM change_review_findings WHERE tenant_id=? AND session_id=?",
                (tenant_id, session_id),
            ).fetchone()["id"]
        )
        decision = create_decision(
            db,
            tenant_id=tenant_id,
            session_id=session_id,
            decision_run_id=run_id,
            finding_id=finding_id,
            decision="CONFIRMED",
            severity="HIGH",
            confidence=0.8,
            evidence=[
                ReviewerEvidence(
                    file_path="src/auth.py",
                    start_line=3,
                    end_line=3,
                    quote="verify(user)",
                    evidence_type="diff",
                    validation_status="VALID",
                )
            ],
        )
        db.commit()
    with TestClient(app) as client:
        detail = client.get(
            f"/api/change-reviews/sessions/{session_id}/decisions/{decision.id}",
            headers=_headers(account),
        )
        assert detail.status_code == 200, detail.text
        evidence = detail.json()["evidence"]
        assert len(evidence) == 1
        assert evidence[0]["quote"] == "verify(user)"
        assert evidence[0]["validationStatus"] == "VALID"
        assert evidence[0]["filePath"] == "src/auth.py"


def test_validated_detail_links_back_to_source_decision():
    from services.change_review.validator import service as validator_service

    account = register_account("Validated link", email=f"link-{uuid.uuid4()}@example.test")
    tenant_id = account["user"]["tenant_id"]
    with runtime_app_connection() as db:
        db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
        session_id, _, proposed_id = _seed_validatable(db, tenant_id)
        result = validator_service.run_decision_validation(db, tenant_id, session_id, proposed_id)
        assert result["result"] == "VALIDATED", result
        validated_id = result["validatedDecisionId"]
        assert validated_id and validated_id != proposed_id

    with TestClient(app) as client:
        headers = _headers(account)
        detail = client.get(
            f"/api/change-reviews/sessions/{session_id}/decisions/{validated_id}",
            headers=headers,
        )
        assert detail.status_code == 200, detail.text
        payload = detail.json()
        assert payload["decision"]["stage"] == "VALIDATED"
        # 验证运行挂在源 PROPOSED 行上，VALIDATED 行因此没有自己的验证历史。
        assert payload["validationHistory"] == []
        # 但必须能精确指回源行，否则 UI 无法解释「Validator 为什么接受」。
        assert payload["sourceDecisionId"] == proposed_id
        # 证据现在会真正落到 change_review_decision_evidence。
        assert payload["evidence"], "VALIDATED 决策应带有验证时写入的证据"

        source = client.get(
            f"/api/change-reviews/sessions/{session_id}/decisions/{proposed_id}",
            headers=headers,
        )
        assert source.status_code == 200, source.text
        source_payload = source.json()
        assert source_payload["validationHistory"], "源 PROPOSED 行应能看到验证历史"
        assert source_payload["validationHistory"][0]["checks"]
        assert source_payload["sourceDecisionId"] is None


def test_digest_aggregates_only_own_tenant():
    account = register_account("Digest", email=f"digest-{uuid.uuid4()}@example.test")
    tenant_id = account["user"]["tenant_id"]
    with runtime_app_connection() as db:
        db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
        session_id, run_id, decision_id = _seed_decision(db, tenant_id)
    with TestClient(app) as client:
        payload = client.get(
            "/api/change-reviews/digest", headers=_headers(account)
        ).json()
        assert payload["sessions"] == 1
        assert payload["decisions"]["total"] == 1
        assert payload["decisions"]["proposed"] == 1
        assert payload["decisions"]["validated"] == 0
        assert payload["findings"] == 1
        assert payload["conflicts"] == 0
        assert payload["needsHuman"] == 0
        assert [item["id"] for item in payload["recentSessions"]] == [session_id]
        assert payload["recentSessions"][0]["id"] == session_id
        assert payload["recentSessions"][0]["id"] != run_id

        outsider = register_account("Digest out", email=f"digest-out-{uuid.uuid4()}@example.test")
        other = client.get("/api/change-reviews/digest", headers=_headers(outsider)).json()
        assert other["sessions"] == 0
        assert other["decisions"]["total"] == 0
        assert other["recentSessions"] == []


def test_human_review_queue_is_read_only_and_lists_needs_human():
    account = register_account("Human queue", email=f"hq-{uuid.uuid4()}@example.test")
    tenant_id = account["user"]["tenant_id"]
    with runtime_app_connection() as db:
        db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
        session_id, run_id, _ = _seed_decision(db, tenant_id)
        finding_id = str(
            db.execute(
                "SELECT id FROM change_review_findings WHERE tenant_id=? AND session_id=?",
                (tenant_id, session_id),
            ).fetchone()["id"]
        )
        needs_human = str(uuid.uuid4())
        db.execute(
            "INSERT INTO change_review_decisions(id,tenant_id,session_id,decision_run_id,"
            "finding_id,decision,severity,confidence,reasoning_summary,stage) "
            "VALUES(?,?,?,?,?,'NEEDS_HUMAN','HIGH',0.5,'ambiguous','PROPOSED')",
            (needs_human, tenant_id, session_id, run_id, finding_id),
        )
        db.commit()
    with TestClient(app) as client:
        response = client.get(
            f"/api/change-reviews/sessions/{session_id}/human-decisions",
            headers=_headers(account),
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["canSubmit"] is False
        assert [item["decisionId"] for item in payload["items"]] == [needs_human]
        assert payload["items"][0]["verdict"] == "NEEDS_HUMAN"
        assert payload["items"][0]["humanDecisions"] == []
        assert client.get(
            f"/api/change-reviews/sessions/{uuid.uuid4()}/human-decisions",
            headers=_headers(account),
        ).status_code == 404


def test_session_diff_returns_frozen_files_only():
    account = register_account("Session diff", email=f"diff-{uuid.uuid4()}@example.test")
    tenant_id = account["user"]["tenant_id"]
    with runtime_app_connection() as db:
        db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
        session_id, _, _ = _seed_validatable(db, tenant_id)
    with TestClient(app) as client:
        payload = client.get(
            f"/api/change-reviews/sessions/{session_id}/diff", headers=_headers(account)
        ).json()
        assert payload["sessionId"] == session_id
        assert len(payload["files"]) == 1
        assert payload["files"][0]["path"] == "src/auth.py"
        assert "verify(user)" in payload["files"][0]["diff"]
        assert set(payload["files"][0]) == {"path", "diff"}
        assert client.get(
            f"/api/change-reviews/sessions/{uuid.uuid4()}/diff", headers=_headers(account)
        ).status_code == 404


def test_validation_endpoint_appends_validated_and_is_idempotent():
    """POST .../validations 只能经 Validator 追加 VALIDATED，重复请求复用同一运行。"""
    account = register_account("Validation", email=f"val-{uuid.uuid4()}@example.test")
    tenant_id = account["user"]["tenant_id"]
    with runtime_app_connection() as db:
        db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
        session_id, _, proposed_id = _seed_validatable(db, tenant_id)

    with TestClient(app) as client:
        headers = _headers(account)
        endpoint = (
            f"/api/change-reviews/sessions/{session_id}/decisions/{proposed_id}/validations"
        )
        first = client.post(endpoint, headers=headers)
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["status"] == "SUCCEEDED"
        assert body["result"] == "VALIDATED"
        assert body["reused"] is False
        assert body["validatedDecisionId"] and body["validatedDecisionId"] != proposed_id
        assert body["checks"]

        # 领域幂等：同输入重复请求复用同一验证运行，不追加第二条 VALIDATED。
        second = client.post(endpoint, headers=headers)
        assert second.status_code == 200, second.text
        replay = second.json()
        assert replay["reused"] is True
        assert replay["validationRunId"] == body["validationRunId"]
        assert replay["validatedDecisionId"] == body["validatedDecisionId"]

        with runtime_app_connection() as db:
            db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
            stages = [
                row["stage"]
                for row in db.execute(
                    "SELECT stage FROM change_review_decisions "
                    "WHERE tenant_id=? AND session_id=? ORDER BY sequence",
                    (tenant_id, session_id),
                ).fetchall()
            ]
            runs = db.execute(
                "SELECT COUNT(*) AS n FROM change_review_validation_runs "
                "WHERE tenant_id=? AND decision_id=?",
                (tenant_id, proposed_id),
            ).fetchone()["n"]
        # 原 PROPOSED 行保留，VALIDATED 是追加的新行。
        assert stages == ["PROPOSED", "VALIDATED"]
        assert runs == 1


def test_validation_history_endpoint_returns_append_only_runs():
    account = register_account("Validation history", email=f"valhist-{uuid.uuid4()}@example.test")
    tenant_id = account["user"]["tenant_id"]
    with runtime_app_connection() as db:
        db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
        session_id, _, proposed_id = _seed_validatable(db, tenant_id)

    with TestClient(app) as client:
        headers = _headers(account)
        assert client.post(
            f"/api/change-reviews/sessions/{session_id}/decisions/{proposed_id}/validations",
            headers=headers,
        ).status_code == 200
        history = client.get(
            f"/api/change-reviews/sessions/{session_id}/decisions/{proposed_id}/validations",
            headers=headers,
        )
        assert history.status_code == 200, history.text
        payload = history.json()
        assert payload["decisionId"] == proposed_id
        assert len(payload["items"]) == 1
        assert payload["items"][0]["status"] == "SUCCEEDED"
        assert payload["items"][0]["result"] == "VALIDATED"
        assert payload["items"][0]["checks"]


def test_batch_validation_endpoint_validates_whole_run():
    account = register_account("Batch validation", email=f"batch-{uuid.uuid4()}@example.test")
    tenant_id = account["user"]["tenant_id"]
    with runtime_app_connection() as db:
        db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
        session_id, run_id, proposed_id = _seed_validatable(db, tenant_id)

    with TestClient(app) as client:
        response = client.post(
            f"/api/change-reviews/sessions/{session_id}/decision-runs/{run_id}/validations",
            headers=_headers(account),
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["decisionRunId"] == run_id
        assert payload["total"] == 1
        assert payload["counts"]["VALIDATED"] == 1
        assert payload["results"][0]["decisionId"] == proposed_id
        assert payload["results"][0]["result"] == "VALIDATED"


def test_validation_endpoints_reject_foreign_and_unknown_resources():
    owner = register_account("Validation owner", email=f"vowner-{uuid.uuid4()}@example.test")
    outsider = register_account("Validation outsider", email=f"vout-{uuid.uuid4()}@example.test")
    tenant_id = owner["user"]["tenant_id"]
    with runtime_app_connection() as db:
        db.execute("SELECT set_config('app.tenant_id', ?, false)", (str(tenant_id),))
        session_id, run_id, proposed_id = _seed_validatable(db, tenant_id)
    foreign_session = str(uuid.uuid4())

    with TestClient(app) as client:
        owner_headers = _headers(owner)
        # 跨会话引用：隐藏外部 ID，统一 404。
        assert client.post(
            f"/api/change-reviews/sessions/{foreign_session}/decisions/{proposed_id}/validations",
            headers=owner_headers,
        ).status_code == 404
        assert client.post(
            f"/api/change-reviews/sessions/{foreign_session}/decision-runs/{run_id}/validations",
            headers=owner_headers,
        ).status_code == 404
        assert client.get(
            f"/api/change-reviews/sessions/{foreign_session}/decisions/{proposed_id}/validations",
            headers=owner_headers,
        ).status_code == 404
        # 跨租户：外部租户看不到本租户对象。
        assert client.post(
            f"/api/change-reviews/sessions/{session_id}/decisions/{proposed_id}/validations",
            headers=_headers(outsider),
        ).status_code == 404
        # 未知 Decision / Run。
        assert client.post(
            f"/api/change-reviews/sessions/{session_id}/decisions/{uuid.uuid4()}/validations",
            headers=owner_headers,
        ).status_code == 404
        assert client.post(
            f"/api/change-reviews/sessions/{session_id}/decision-runs/{uuid.uuid4()}/validations",
            headers=owner_headers,
        ).status_code == 404
