"""Web Intelligence：供应商适配、RRF 融合、SSRF 防护、正文提取与引用校验。"""
from __future__ import annotations

import asyncio

import httpx
import pytest

import services.metrics as metrics
from services.web_search import security
from services.web_search.evidence import build_evidence, validate_citations
from services.web_search.extract import extract_article
from services.web_search.fetch import FetchError, fetch_document
from services.web_search.gateway import normalize_url, reciprocal_rank_fusion, search
from services.web_search.models import SearchRequest, SearchResult, WebDocument
from services.web_search.providers import ProviderError, SearXNGProvider
from services.web_search.tools import web_fetch, web_research


def fake_dns(monkeypatch, address: str = "93.184.216.34"):
    monkeypatch.setattr(security.socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(2, 1, 6, "", (address, 0))])


def test_searxng_adapter_maps_results_and_rank():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["format"] == "json"
        return httpx.Response(200, json={"results": [
            {"title": "Tokio runtime", "url": "https://tokio.rs/", "content": "async runtime"},
            {"title": "Scheduler", "url": "https://docs.rs/tokio", "content": "work stealing",
             "publishedDate": "2026-01-02T00:00:00"},
        ]})

    provider = SearXNGProvider("http://searxng:8080", transport=httpx.MockTransport(handler))
    results = asyncio.run(provider.search(SearchRequest(query="tokio", limit=5), timeout=5))
    assert [item.rank for item in results] == [1, 2]
    assert results[1].published_at is not None
    assert all(item.provider == "searxng" for item in results)


def test_searxng_unresponsive_engines_are_counted_without_reason_labels():
    metrics.reset()
    provider = SearXNGProvider("http://searxng:8080", transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={
            "results": [],
            "unresponsive_engines": [["duckduckgo", "request timed out"]],
        }),
    ))
    asyncio.run(provider.search(SearchRequest(query="query"), timeout=5))
    rendered = metrics.render()
    assert 'ipx_web_search_engine_failures_total{engine="duckduckgo",provider="searxng"} 1' in rendered
    assert "request timed out" not in rendered


def test_searxng_settings_disable_unreachable_engines():
    from pathlib import Path

    import yaml

    settings_path = Path(__file__).resolve().parents[2] / "deployments/searxng/settings.yml"
    settings = yaml.safe_load(settings_path.read_text(encoding="utf-8"))
    disabled = {item["name"]: item.get("disabled", False) for item in settings["engines"]}
    assert disabled == {
        "baidu": False,
        "bing": False,
        "google": True,
        "google cse": True,
        "duckduckgo": True,
    }


def test_searxng_rejects_non_json_response():
    provider = SearXNGProvider("http://searxng:8080",
                               transport=httpx.MockTransport(lambda _: httpx.Response(200, text="<html>")))
    with pytest.raises(ProviderError):
        asyncio.run(provider.search(SearchRequest(query="tokio"), timeout=5))


def test_rrf_fuses_by_rank_and_dedupes_normalised_urls():
    left = [SearchResult("A", "https://Example.com/doc/?x=1", "short", "searxng", 1),
            SearchResult("B", "https://b.example.com", "b", "searxng", 2)]
    right = [SearchResult("A2", "https://example.com/doc?x=1", "a much longer snippet", "tavily", 1)]
    fused = reciprocal_rank_fusion([left, right], k=60)
    assert normalize_url("https://Example.com/doc/?x=1") == normalize_url("https://example.com/doc?x=1")
    assert [item.url.split("/")[2] for item in fused] == ["example.com", "b.example.com"]
    assert fused[0].provider == "searxng+tavily"
    assert fused[0].snippet == "a much longer snippet"


def test_gateway_isolates_provider_failures():
    class Broken:
        name = "broken"

        async def search(self, request, *, timeout):
            raise ProviderError("down")

    class Healthy:
        name = "healthy"

        async def search(self, request, *, timeout):
            return [SearchResult("ok", "https://ok.example.com", "ok", "healthy", 1)]

    outcome = asyncio.run(search("q", providers=[Broken(), Healthy()], limit=5, timeout=5))
    assert outcome.failures == {"broken": "down"}
    assert [normalize_url(item.url) for item in outcome.results] == ["https://ok.example.com/"]


def test_gateway_records_provider_timeout_empty_and_latency_metrics():
    class Empty:
        name = "empty"

        async def search(self, request, *, timeout):
            return []

    class Slow:
        name = "slow"

        async def search(self, request, *, timeout):
            await asyncio.sleep(0.05)
            return []

    metrics.reset()
    outcome = asyncio.run(search("query", providers=[Empty(), Slow()], limit=5, timeout=0.01))
    rendered = metrics.render()
    assert outcome.failures == {"slow": "timeout"}
    assert 'ipx_web_search_provider_requests_total{provider="empty",status="empty"} 1' in rendered
    assert 'ipx_web_search_provider_requests_total{provider="slow",status="timeout"} 1' in rendered
    assert 'ipx_web_search_provider_seconds_count{provider="empty"} 1' in rendered


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/admin",
    "http://169.254.169.254/latest/meta-data",
    "file:///etc/passwd",
    "http://user:pass@example.com/",
    "http://example.com:22/",
])
def test_ssrf_guard_rejects_unsafe_urls(monkeypatch, url):
    fake_dns(monkeypatch)
    with pytest.raises(security.UnsafeURLError):
        security.validate_url(url)


def test_ssrf_guard_rejects_private_dns_even_when_hostname_looks_public(monkeypatch):
    fake_dns(monkeypatch, "10.0.0.7")
    with pytest.raises(security.UnsafeURLError, match="内网"):
        security.validate_url("https://intranet.example.com/")


def test_fetch_follows_redirect_but_revalidates_target(monkeypatch):
    fake_dns(monkeypatch, "93.184.216.34")
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(302, headers={"location": "https://docs.example.com/page"})
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"},
                              text="<html><head><title>Tokio</title></head><body><nav>menu</nav>"
                                   "<article><p>" + "Tokio 使用 work stealing 调度任务。" * 6 + "</p></article></body></html>")

    document = asyncio.run(fetch_document("https://example.com/start", transport=httpx.MockTransport(handler)))
    assert document.title == "Tokio"
    assert "menu" not in document.content
    assert document.url == "https://docs.example.com/page"


def test_fetch_refuses_redirect_into_private_network(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).startswith("https://example.com"):
            return httpx.Response(302, headers={"location": "http://127.0.0.1:9200/"})
        return httpx.Response(200, text="secret")

    fake_dns(monkeypatch, "93.184.216.34")
    with pytest.raises(security.UnsafeURLError):
        asyncio.run(fetch_document("https://example.com/", transport=httpx.MockTransport(handler)))


def test_fetch_rejects_oversized_pages(monkeypatch):
    fake_dns(monkeypatch)
    body = "x" * 5000
    with pytest.raises(FetchError, match="上限"):
        asyncio.run(fetch_document(
            "https://example.com/big", max_bytes=4000,
            transport=httpx.MockTransport(lambda _: httpx.Response(
                200, headers={"content-type": "text/plain"}, text=body)),
        ))


def test_extract_keeps_article_text_and_drops_navigation():
    title, text = extract_article(
        "<html><head><title>Doc</title></head><body><nav>nav</nav><script>bad()</script>"
        "<article><h1>标题</h1><p>" + "正文内容。" * 30 + "</p></article><footer>foot</footer></body></html>"
    )
    assert title == "Doc"
    assert "正文内容" in text
    assert "nav" not in text and "foot" not in text and "bad()" not in text


def test_citation_validation_drops_unknown_evidence_ids():
    document = WebDocument.build(url="https://a.example.com", title="A", content="证据正文",
                                 content_hash="h" * 8)
    evidence = build_evidence([(document, 0.9, ["searxng"])], limit=3)
    assert evidence[0].evidence_id == "web-001"
    citations, dropped = validate_citations("结论一 [web-001]，结论二 [web-009]。", evidence)
    assert [item["evidence_id"] for item in citations] == ["web-001"]
    assert dropped == ["web-009"]


def test_research_returns_extractive_answer_with_verified_citation(monkeypatch):
    monkeypatch.setenv("IPX_WEB_SEARCH_ENABLED", "true")
    monkeypatch.setenv("IPX_WEB_SEARCH_MAX_PAGES", "2")
    monkeypatch.setattr(security.socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])

    page = ("<html><head><title>Tokio Runtime</title></head><body><article><p>"
            "Tokio 的调度器使用 work stealing 队列在多个 worker 之间分配任务。" * 8
            + "</p></article></body></html>")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/search":
            return httpx.Response(200, json={"results": [
                {"title": "Tokio Runtime", "url": "https://docs.example.com/tokio", "content": "scheduler"},
            ]})
        return httpx.Response(200, headers={"content-type": "text/html"}, text=page)

    class Provider(SearXNGProvider):
        pass

    provider = Provider("http://searxng", transport=httpx.MockTransport(handler))
    from services.web_search import tools as tools_module
    monkeypatch.setattr(tools_module, "_safe_client", lambda: None)

    result = asyncio.run(web_research(
        "Tokio 调度器如何工作", transport=httpx.MockTransport(handler), providers=[provider],
    ))
    assert result["evidence_count"] == 1
    assert result["answer"]
    assert [item["evidence_id"] for item in result["citations"]] == ["web-001"]
    assert result["citations"][0]["citation_status"] == "cited"
    assert result["citations"][0]["fetched_at"]
    assert result["citations"][0]["url"] == "https://docs.example.com/tokio"
    assert result["dropped_citations"] == []


def test_research_exposes_fetched_source_when_answer_omits_marker(monkeypatch):
    monkeypatch.setenv("IPX_WEB_SEARCH_ENABLED", "true")
    monkeypatch.setenv("IPX_WEB_SEARCH_MAX_PAGES", "2")
    monkeypatch.setattr(security.socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    page = "<html><head><title>Source</title></head><body><article>" + "抓取后的网页正文。" * 12 + "</article></body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/search":
            return httpx.Response(200, json={"results": [
                {"title": "Source", "url": "https://docs.example.com/source", "content": "网页正文"},
            ]})
        return httpx.Response(200, headers={"content-type": "text/html"}, text=page)

    provider = SearXNGProvider("http://searxng", transport=httpx.MockTransport(handler))

    class NoMarkerClient:
        def complete(self, *_args, **_kwargs):
            from services.model_gateway.client import ChatResult
            return ChatResult(text="模型回答没有显式引用标记。", model="test")

    result = asyncio.run(web_research(
        "网页正文是什么", transport=httpx.MockTransport(handler), providers=[provider], client=NoMarkerClient(),
    ))
    assert len(result["citations"]) == 1
    assert result["citations"][0]["citation_status"] == "retrieved"
    assert result["citations"][0]["fetched_at"]
    assert result["citations"][0]["source_url"] == "https://docs.example.com/source"


def test_web_fetch_returns_structured_source_citation(monkeypatch):
    monkeypatch.setenv("IPX_WEB_SEARCH_ENABLED", "true")
    monkeypatch.setattr(security.socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    transport = httpx.MockTransport(lambda _: httpx.Response(
        200, headers={"content-type": "text/html"},
        text="<html><head><title>Policy</title></head><body><article>" + "政策正文。" * 12 + "</article></body></html>",
    ))
    result = asyncio.run(web_fetch("https://docs.example.com/policy", transport=transport))
    assert result["citations"][0]["source_type"] == "web"
    assert result["citations"][0]["title"] == "Policy"
    assert result["citations"][0]["fetched_at"] == result["fetched_at"]
    assert result["citations"][0]["url"] == "https://docs.example.com/policy"


def test_research_runs_queries_and_fetches_concurrently_with_a_bound(monkeypatch):
    monkeypatch.setenv("IPX_WEB_SEARCH_ENABLED", "true")
    monkeypatch.setenv("IPX_WEB_SEARCH_MAX_QUERIES", "3")
    monkeypatch.setenv("IPX_WEB_SEARCH_MAX_PAGES", "4")
    monkeypatch.setenv("IPX_WEB_SEARCH_CONCURRENCY", "2")

    class ResearchClient:
        model = "test"

        def complete(self, messages, **_kwargs):
            from services.model_gateway.client import ChatResult
            if "查询改写器" in messages[0]["content"]:
                return ChatResult(text='{"queries":["query one","query two","query three"]}', model="test")
            return ChatResult(text="基于资料的回答 [web-001]", model="test")

    class TrackingProvider:
        name = "tracking"

        def __init__(self):
            self.active = 0
            self.max_active = 0

        async def search(self, request, *, timeout):
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            try:
                await asyncio.sleep(0.02)
                return [SearchResult(
                    title=f"Result {request.query}",
                    url=f"https://example.com/{request.query.replace(' ', '-')}",
                    snippet="relevant content",
                    provider=self.name,
                    rank=1,
                )]
            finally:
                self.active -= 1

    provider = TrackingProvider()
    fetch_active = 0
    fetch_max_active = 0

    async def fake_fetch(url, **_kwargs):
        nonlocal fetch_active, fetch_max_active
        fetch_active += 1
        fetch_max_active = max(fetch_max_active, fetch_active)
        try:
            await asyncio.sleep(0.02)
            return WebDocument.build(
                url=url, title=url.rsplit("/", 1)[-1], content="relevant content " * 10,
                content_hash=url.rsplit("/", 1)[-1],
            )
        finally:
            fetch_active -= 1

    from services.web_search import tools as tools_module
    monkeypatch.setattr(tools_module, "fetch_document", fake_fetch)
    result = asyncio.run(web_research("relevant content topic", providers=[provider], client=ResearchClient()))
    assert provider.max_active == 2
    assert fetch_max_active == 2
    assert result["evidence_count"] == 3


def test_extract_falls_back_when_noise_filter_would_drop_the_page():
    """有些站点把整页包在 class="header" 里，过滤后过短就必须回退。"""
    body = "".join(f"<p>第{index}段：Tokio 调度器相关说明。</p>" for index in range(6))
    title, text = extract_article(
        '<html><head><title>Wrapped</title></head><body><div class="header">'
        f"{body}</div></body></html>"
    )
    assert title == "Wrapped"
    assert "Tokio 调度器相关说明" in text
