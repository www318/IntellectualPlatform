"""生产配置下不公开 /docs、/redoc 与 /openapi.json（修复清单 P0-8）。

``app`` 在导入时按当时的 strict 状态决定 URL，所以这里测决定 URL 的函数，
再单独确认导出的 OpenAPI 仍然可用（CI 的快照导出依赖它）。
"""
from __future__ import annotations


def _reload_main():
    import importlib

    import services.api.main as main

    return importlib.reload(main)


def test_docs_urls_are_public_in_development(monkeypatch):
    monkeypatch.delenv("IPX_ENV", raising=False)
    monkeypatch.delenv("IPX_STRICT_SECRETS", raising=False)
    from services.api.main import _docs_urls

    assert _docs_urls() == {
        "docs_url": "/docs",
        "redoc_url": "/redoc",
        "openapi_url": "/openapi.json",
    }


def test_docs_urls_are_disabled_in_production(monkeypatch):
    monkeypatch.setenv("IPX_ENV", "prod")
    monkeypatch.delenv("IPX_STRICT_SECRETS", raising=False)
    from services.api.main import _docs_urls

    assert _docs_urls() == {"docs_url": None, "redoc_url": None, "openapi_url": None}


def test_strict_secrets_flag_also_disables_docs(monkeypatch):
    monkeypatch.delenv("IPX_ENV", raising=False)
    monkeypatch.setenv("IPX_STRICT_SECRETS", "true")
    from services.api.main import _docs_urls

    assert _docs_urls()["openapi_url"] is None


def test_openapi_export_still_works_when_docs_are_disabled(monkeypatch):
    monkeypatch.setenv("IPX_ENV", "prod")
    try:
        main = _reload_main()
        assert main.app.docs_url is None and main.app.openapi_url is None
        spec = main.app.openapi()
        assert spec["info"]["title"] == "IPX API"
        assert spec["paths"], "OpenAPI 导出不应因关闭 URL 而为空"
    finally:
        monkeypatch.delenv("IPX_ENV", raising=False)
        _reload_main()
