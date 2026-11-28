from __future__ import annotations

from services.model_gateway.answer import _replacement_policy_answer, generate_answer


def _db(tmp_path, monkeypatch):
    from services.api import database

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "model.db"))
    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES('t1','T','t')")
    db.commit()
    return db


def _hits():
    return [{"document_id": "d1", "filename": "handbook.md", "version": 2, "chunk_index": 0, "text": "员工年假二十天", "score": 0.5}]


class FakeClient:
    model = "fake-model"

    def complete(self, messages, **kwargs):
        from services.model_gateway.client import ChatResult
        assert "资料" in messages[-1]["content"]
        return ChatResult(text="年假为二十天 [1]", model=self.model, prompt_tokens=12, completion_tokens=4, latency_ms=5)


class FailingClient:
    model = "fake-model"

    def complete(self, messages, **kwargs):
        raise RuntimeError("boom")


def test_llm_answer_records_usage(tmp_path, monkeypatch):
    db = _db(tmp_path, monkeypatch)
    monkeypatch.setenv("IPX_ANSWER_MODE", "auto")
    result = generate_answer(db, "t1", "年假几天", _hits(), client=FakeClient())
    assert result["mode"] == "llm"
    assert result["answer"].startswith("年假为二十天")
    assert result["citations"][0]["citation_index"] == 1
    row = db.execute("SELECT purpose,status,prompt_tokens FROM model_usage").fetchone()
    assert dict(row) == {"purpose": "answer", "status": "ok", "prompt_tokens": 12}


def test_extractive_mode_bypasses_client(tmp_path, monkeypatch):
    db = _db(tmp_path, monkeypatch)
    monkeypatch.setenv("IPX_ANSWER_MODE", "extractive")
    result = generate_answer(db, "t1", "年假几天", _hits(), client=FakeClient())
    assert result["mode"] == "extractive"
    assert "根据知识库检索到的内容" in result["answer"]


def test_client_failure_falls_back_to_extractive(tmp_path, monkeypatch):
    db = _db(tmp_path, monkeypatch)
    monkeypatch.setenv("IPX_ANSWER_MODE", "auto")
    result = generate_answer(db, "t1", "年假几天", _hits(), client=FailingClient())
    assert result["mode"] == "extractive"
    row = db.execute("SELECT status FROM model_usage").fetchone()
    assert row["status"] == "error"


def test_empty_hits_never_call_model(tmp_path, monkeypatch):
    db = _db(tmp_path, monkeypatch)
    result = generate_answer(db, "t1", "q", [], client=FailingClient())
    assert result["mode"] == "extractive" and "没有找到" in result["answer"]


def test_replacement_policy_uses_adjacent_table_rows_and_page():
    content = (
        "11/13\n三、置换/报废车置换政策\n"
        "12/13\n系列 车型 动总/版型 置换政策（元/台） 备注本品 非本品\n"
        "艾瑞泽8 征服版 智、睿 15000 10000\n"
        "劲、御 20000 14000\n（三）相关说明\n"
    )

    class DB:
        def execute(self, sql, params):
            assert params == ("d1", "t1")
            return self

        def fetchone(self):
            return {"content": content, "filename": "policy.pdf"}

    result = _replacement_policy_answer(DB(), "t1", "艾瑞泽8征服版的置换政策是什么", [{"document_id": "d1"}])
    assert "智、睿：本品置换 15000 元/台；非本品置换 10000 元/台" in result
    assert "劲、御：本品置换 20000 元/台；非本品置换 14000 元/台" in result
    assert "第 12 页" in result
    assert "瑞虎" not in result


def test_replacement_policy_handles_pdf_merged_rows():
    content = (
        "11/13\n三、置换/报废车置换政策\n12/13\n"
        "艾瑞泽8 征服版 智、睿 15000 10000劲、御 20000 14000\n（三）相关说明"
    )

    class DB:
        def execute(self, sql, params):
            return self

        def fetchone(self):
            return {"content": content, "filename": "policy.pdf"}

    result = _replacement_policy_answer(DB(), "t1", "艾瑞泽8征服版的置换政策是什么", [{"document_id": "d1"}])
    assert "智、睿：本品置换 15000 元/台；非本品置换 10000 元/台" in result
    assert "劲、御：本品置换 20000 元/台；非本品置换 14000 元/台" in result
