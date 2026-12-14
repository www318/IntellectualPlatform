"""连接器注册表：配置里的 ``kind`` 只映射到白名单实现。"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable

from packages.connector_hub.base import Connector
from packages.connector_hub.models import ConnectorError

if TYPE_CHECKING:
    from packages.connector_hub.connectors.web.models import WebFetcher

Factory = Callable[[dict, dict], Connector]


class ConnectorRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, Factory] = {}

    def register(self, kind: str, factory: Factory) -> None:
        key = kind.strip().lower()
        if not key:
            raise ValueError("connector kind is required")
        self._factories[key] = factory

    def create(self, kind: str, config: dict, credentials: dict | None = None) -> Connector:
        key = (kind or "").strip().lower()
        factory = self._factories.get(key)
        if factory is None:
            raise ConnectorError(f"unsupported connector kind: {kind}")
        connector = factory(config or {}, credentials or {})
        connector.validate()
        return connector

    def kinds(self) -> list[str]:
        return sorted(self._factories)


def builtin_registry(*, web_fetcher: "WebFetcher | None" = None) -> ConnectorRegistry:
    """装配内置连接器；Web Connector 的异步抓取器由调用方（services 层）注入。"""
    from packages.connector_hub.connectors.database import DatabaseConnector
    from packages.connector_hub.connectors.feishu_wiki import FeishuWikiConnector
    from packages.connector_hub.connectors.filesystem import FilesystemConnector
    from packages.connector_hub.connectors.github import GithubConnector
    from packages.connector_hub.connectors.s3 import S3Connector
    from packages.connector_hub.connectors.web import WebConnector
    from packages.connector_hub.connectors.webdav import WebdavConnector

    registry = ConnectorRegistry()
    registry.register("filesystem", lambda config, credentials: FilesystemConnector(config))
    registry.register("s3", lambda config, credentials: S3Connector(config))
    registry.register("webdav", lambda config, credentials: WebdavConnector(config))
    registry.register("web", lambda config, credentials: WebConnector(config, fetcher=web_fetcher))
    registry.register("postgres", lambda config, credentials: DatabaseConnector(config))
    registry.register("github", lambda config, credentials: GithubConnector(
        config, token=(credentials or {}).get("access_token", ""),
    ))
    registry.register("feishu_wiki", lambda config, credentials: FeishuWikiConnector(config))
    return registry
