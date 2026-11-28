"""内置连接器。"""
from __future__ import annotations

from packages.connector_hub.connectors.database import DatabaseConnector
from packages.connector_hub.connectors.feishu_wiki import FeishuWikiConnector
from packages.connector_hub.connectors.filesystem import FilesystemConnector
from packages.connector_hub.connectors.github import GithubConnector
from packages.connector_hub.connectors.s3 import S3Connector
from packages.connector_hub.connectors.webdav import WebdavConnector

__all__ = [
    "DatabaseConnector",
    "FeishuWikiConnector",
    "FilesystemConnector",
    "GithubConnector",
    "S3Connector",
    "WebdavConnector",
]
