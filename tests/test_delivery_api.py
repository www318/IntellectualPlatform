"""IPX chat contract used by the single-page delivery command."""
from types import SimpleNamespace

from fastapi.testclient import TestClient

from conftest import register_account


def test_chat_accepts_delivery_feedback_and_previous_html(monkeypatch):
    from services.api.main import app
    from services.api.routers import agent

    previous = "<html><body>previous-42</body></html>"
    repaired = "<html><body>corrected-43</body></html>"
    prompts = []

    class Model:
        model = "fixture"

        def complete(self, messages, **kwargs):
            prompts.append(str(messages))
            return SimpleNamespace(text=repaired, model=self.model, prompt_tokens=1,
                                   completion_tokens=1, latency_ms=1, reasoning="")

    monkeypatch.setenv("IPX_PLANNER_MODE", "off")
    monkeypatch.setattr(agent, "get_chat_client", lambda: Model())
    account = register_account("Delivery")
    with TestClient(app) as client:
        response = client.post("/api/agent/chat", headers={
            "Authorization": f"Bearer {account['access_token']}",
        }, json={
            "question": "生成完整 HTML 文件，修复附件中的上一版，浏览器失败记录 FAIL increment。只输出 HTML。",
            "permission_mode": "read_only", "text_only": True,
            "context": {"attachments": [
                {"id": "previous", "kind": "file", "label": "index.html", "content": previous},
            ]},
        })
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "completed"
        assert response.json()["steps"] == []
        assert response.json()["answer"] == repaired
        assert any("previous-42" in p and "increment" in p for p in prompts)
