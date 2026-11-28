"""模型网关：OpenAI 兼容、LiteLLM 路由与主备降级。"""
from __future__ import annotations

import json

import httpx
import pytest

from services.model_gateway.client import (
    FallbackChatClient,
    OpenAIChatClient,
    get_chat_client,
    is_configured,
    provider_chain,
    reset_chat_client,
)

MESSAGES = [{"role": "user", "content": "你好"}]


@pytest.fixture(autouse=True)
def _clean_client():
    reset_chat_client()
    yield
    reset_chat_client()


def _transport(seen: list[tuple[str, str]], fail_models: set[str] | None = None) -> httpx.MockTransport:
    fail_models = fail_models or set()

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        model = body["model"]
        seen.append((str(request.url), model))
        if model in fail_models:
            return httpx.Response(503, json={"error": "unavailable"}, request=request)
        return httpx.Response(
            200,
            json={
                "model": model,
                "choices": [{"message": {"content": f"来自 {model}"}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2},
            },
            request=request,
        )

    return httpx.MockTransport(handler)


def test_openai_compatible_client_returns_text_and_usage():
    seen: list[tuple[str, str]] = []
    client = OpenAIChatClient("http://gateway/v1", "k", "primary", max_retries=0, transport=_transport(seen))

    result = client.complete(MESSAGES)

    assert result.text == "来自 primary"
    assert (result.prompt_tokens, result.completion_tokens) == (3, 2)
    assert seen == [("http://gateway/v1/chat/completions", "primary")]


def test_fallback_client_switches_model_on_failure():
    seen: list[tuple[str, str]] = []
    transport = _transport(seen, fail_models={"primary"})
    client = FallbackChatClient([
        OpenAIChatClient("http://gateway/v1", "k", "primary", max_retries=0, transport=transport),
        OpenAIChatClient("http://gateway/v1", "k", "backup", max_retries=0, transport=transport),
    ])

    result = client.complete(MESSAGES)

    assert result.text == "来自 backup"
    assert [model for _, model in seen] == ["primary", "backup"]


def test_fallback_client_reports_when_every_provider_fails():
    transport = _transport([], fail_models={"primary", "backup"})
    client = FallbackChatClient([
        OpenAIChatClient("http://gateway/v1", "k", "primary", max_retries=0, transport=transport),
        OpenAIChatClient("http://gateway/v1", "k", "backup", max_retries=0, transport=transport),
    ])
    with pytest.raises(RuntimeError, match="all model gateway providers failed"):
        client.complete(MESSAGES)


def test_litellm_provider_selects_its_own_endpoint_and_fallback_models(monkeypatch):
    for name in ("IPX_CHAT_BASE_URL", "IPX_CHAT_API_KEY", "IPX_CHAT_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("IPX_LLM_PROVIDER", "litellm")
    monkeypatch.setenv("IPX_LITELLM_BASE_URL", "http://litellm:4000/v1")
    monkeypatch.setenv("IPX_LITELLM_API_KEY", "litellm-key")
    monkeypatch.setenv("IPX_LITELLM_MODEL", "ipx-primary")
    monkeypatch.setenv("IPX_LLM_FALLBACK_MODELS", "ipx-backup, ipx-cheap")

    chain = provider_chain()
    assert [item["model"] for item in chain] == ["ipx-primary", "ipx-backup", "ipx-cheap"]
    assert {item["base_url"] for item in chain} == {"http://litellm:4000/v1"}

    client = get_chat_client()
    assert isinstance(client, FallbackChatClient)
    assert client.model == "ipx-primary"
    assert is_configured()


def test_litellm_has_a_sensible_default_base_url(monkeypatch):
    for name in ("IPX_CHAT_BASE_URL", "IPX_CHAT_MODEL", "IPX_LITELLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("IPX_LLM_PROVIDER", "litellm")
    monkeypatch.setenv("IPX_LITELLM_MODEL", "ipx-primary")

    assert provider_chain() == [
        {"base_url": "http://litellm:4000/v1", "api_key": "", "model": "ipx-primary"}
    ]


def test_client_is_none_when_nothing_is_configured(monkeypatch):
    for name in (
        "IPX_CHAT_BASE_URL", "IPX_CHAT_MODEL", "IPX_LITELLM_BASE_URL",
        "IPX_LITELLM_MODEL", "IPX_LLM_PROVIDER",
    ):
        monkeypatch.delenv(name, raising=False)
    assert provider_chain() == []
    assert not is_configured()
    assert get_chat_client() is None
