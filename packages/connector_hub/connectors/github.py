"""GitHub 仓库连接器。

使用 Git Trees API 一次列举仓库文件，按 blob SHA 判断变化；内容通过 Contents
API 读取。Token 只从环境变量读取（``token_env`` 指向变量名），配置里不落密钥。
"""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field

import httpx

from packages.connector_hub.models import AclEntry, ConnectorError, DiscoveryResult, SourceResource, SyncState


@dataclass
class GithubConfig:
    owner: str
    repo: str
    ref: str = "HEAD"
    path: str = ""
    token_env: str = "GITHUB_TOKEN"
    api_url: str = "https://api.github.com"
    include: tuple[str, ...] = ("*",)
    exclude: tuple[str, ...] = ()
    max_bytes: int = 20 * 1024 * 1024
    default_users: tuple[str, ...] = ()
    default_groups: tuple[str, ...] = ()
    metadata: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict) -> "GithubConfig":
        if not isinstance(payload, dict):
            raise ConnectorError("github config must be an object")
        owner = str(payload.get("owner") or "").strip()
        repo = str(payload.get("repo") or "").strip()
        if not owner or not repo:
            raise ConnectorError("github connector requires config.owner and config.repo")
        return cls(
            owner=owner,
            repo=repo,
            ref=str(payload.get("ref") or "HEAD"),
            path=str(payload.get("path") or "").strip("/"),
            token_env=str(payload.get("token_env") or "GITHUB_TOKEN"),
            api_url=str(payload.get("api_url") or "https://api.github.com").rstrip("/"),
            include=tuple(payload.get("include") or ("*",)),
            exclude=tuple(payload.get("exclude") or ()),
            max_bytes=max(1, int(payload.get("max_bytes", 20 * 1024 * 1024))),
            default_users=tuple(payload.get("default_users") or ()),
            default_groups=tuple(payload.get("default_groups") or ()),
            metadata=dict(payload.get("metadata") or {}),
        )


def _matches(relative: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(relative, pattern) for pattern in patterns)


class GithubConnector:
    kind = "github"

    def __init__(self, config: dict, client: httpx.Client | None = None, token: str = "") -> None:
        self.config = GithubConfig.from_dict(config)
        self._client = client
        self._token = token.strip()

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        token = self._token or os.getenv(self.config.token_env, "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=20.0, follow_redirects=True)
        return self._client

    def validate(self) -> None:
        if self.config.ref == "HEAD":
            return
        response = self._http().get(
            f"{self.config.api_url}/repos/{self.config.owner}/{self.config.repo}/git/ref/heads/{self.config.ref}",
            headers=self._headers(),
        )
        if response.status_code == 404:
            raise ConnectorError(f"github ref not found: {self.config.ref}")
        if response.status_code >= 400:
            raise ConnectorError(f"github validation failed: HTTP {response.status_code}")

    def discover(self, state: SyncState) -> DiscoveryResult:
        response = self._http().get(
            f"{self.config.api_url}/repos/{self.config.owner}/{self.config.repo}/git/trees/{self.config.ref}",
            params={"recursive": "1"},
            headers=self._headers(),
        )
        if response.status_code >= 400:
            raise ConnectorError(f"github tree request failed: HTTP {response.status_code} {response.text[:200]}")
        payload = response.json()
        if payload.get("truncated"):
            # 大仓库需要分树列举；宁可报错也不要漏掉文件后误判删除。
            raise ConnectorError("github tree response is truncated; narrow config.path or use a smaller ref")
        resources: list[SourceResource] = []
        for item in payload.get("tree") or []:
            if item.get("type") != "blob":
                continue
            path = str(item.get("path") or "")
            if self.config.path and not (path == self.config.path or path.startswith(self.config.path + "/")):
                continue
            relative = path[len(self.config.path):].lstrip("/") if self.config.path else path
            if not _matches(relative, self.config.include) or _matches(relative, self.config.exclude):
                continue
            resources.append(SourceResource(
                external_id=path,
                name=path.rsplit("/", 1)[-1],
                uri=f"https://github.com/{self.config.owner}/{self.config.repo}/blob/{self.config.ref}/{path}",
                media_type=_media_type(path),
                size=int(item.get("size") or 0),
                checksum=str(item.get("sha") or ""),
                metadata={"repo": f"{self.config.owner}/{self.config.repo}", "ref": self.config.ref},
            ))
        return DiscoveryResult(resources=resources, cursor="", complete=True)

    def read(self, resource: SourceResource) -> bytes:
        response = self._http().get(
            f"{self.config.api_url}/repos/{self.config.owner}/{self.config.repo}/contents/{resource.external_id}",
            params={"ref": self.config.ref},
            headers={**self._headers(), "Accept": "application/vnd.github.raw"},
        )
        if response.status_code >= 400:
            raise ConnectorError(f"github content request failed: HTTP {response.status_code}")
        content = response.content
        if len(content) > self.config.max_bytes:
            raise ConnectorError(f"file exceeds {self.config.max_bytes} bytes: {resource.external_id}")
        return content

    def acl(self, resource: SourceResource) -> list[AclEntry]:
        entries = [AclEntry("user", user) for user in self.config.default_users]
        entries.extend(AclEntry("group", group) for group in self.config.default_groups)
        return entries


def _media_type(path: str) -> str:
    import mimetypes

    if path.lower().endswith(".md"):
        return "text/markdown"
    guessed, _ = mimetypes.guess_type(path)
    return guessed or "application/octet-stream"
