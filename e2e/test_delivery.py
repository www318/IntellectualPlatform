import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from cli import ipx

SPEC = Path(__file__).resolve().parents[1] / "examples/delivery/counter.json"
PAGE = """<!doctype html><html lang="zh"><meta charset="utf-8"><title>计数器</title>
<style>body{background:#eef3f2;text-align:center;font:20px system-ui;color:#153f43}
main{margin:15vh auto;padding:48px;width:280px;border-radius:24px;background:white}
output{display:block;font-size:88px;margin:20px}button{padding:12px 48px;border:0;
border-radius:24px;background:#096b63;color:white;font-size:18px}</style>
<main>计数器<output id="count">0</output><button id="add"
onclick="document.querySelector('#count').textContent++">加一</button></main></html>"""


@pytest.mark.parametrize("repair", [True, False])
def test_delivery(tmp_path, monkeypatch, repair):
    calls = []

    def agent(method, path, *, body, **kwargs):
        assert (method, path) == ("POST", "/api/agent/chat")
        calls.append(body)
        if len(calls) > 1:
            assert "increment" in body["question"] and "FAIL" in body["question"]
            assert body["context"]["attachments"][0]["content"] == PAGE.replace("++", "--")
        answer = PAGE if repair and len(calls) == 2 else PAGE.replace("++", "--")
        return {"run_id": str(len(calls)), "status": "completed", "answer": answer}

    monkeypatch.setattr(ipx, "_request", agent)
    out = tmp_path / "counter"
    status = ipx.main(["deliver", str(SPEC), "--out", str(out), "--repairs", "1"])
    assert len(calls) == 2
    first = json.loads((out / "round-0/qa-verdict.json").read_text())
    assert [c["verdict"] for c in first["checks"]] == ["PASS", "FAIL"]
    package = out / "delivery.zip"
    if not repair:
        assert status == 1 and not package.exists()
        return
    assert status == 0
    with ZipFile(package) as archive:
        report = json.loads(archive.read("qa-verdict.json"))
        assert [c["verdict"] for c in report["checks"]] == ["PASS", "PASS"]
        assert report["sha256"] == hashlib.sha256(archive.read("index.html")).hexdigest()
        assert archive.read("1.png").startswith(b"\x89PNG")


def test_extract_single_document():
    from cli.deliver import extract_html

    wrapped = f"说明\n```html\n{PAGE}\n```\n使用方法"
    assert extract_html(wrapped) == PAGE
    for invalid in [None, PAGE + PAGE, wrapped + "\n" + wrapped, "<html>partial"]:
        with pytest.raises(ValueError):
            extract_html(invalid)
