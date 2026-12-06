#!/usr/bin/env python3
"""UX-31 测试租户生命周期工具（仅限本地开发环境）。

子命令：

    create   创建测试租户并登记到本地注册表
    seed     为测试租户创建知识库、上传文档并等待索引完成
    run      执行 API 与业务闭环验收
    cleanup  预览或删除测试租户（默认只预览，需 --confirm <slug> 才执行）
    verify   校验数据库、对象存储、缓存与向量库是否还有残留
    list     列出本地注册表中的测试租户

安全约束：

- 只允许本地 API（localhost / 127.0.0.1 / ::1）与本地 Docker 数据面；
- 拒绝在 IPX_ENV=production/production 下运行；
- cleanup 只接受注册表中 kind=ux31-test 且邮箱为 @example.test 的租户；
- cleanup 默认只做删除预览，必须显式传入 --confirm <slug>；
- cleanup 会等待 seed 文档离开处理中状态，再对 S3/Qdrant/ES/Redis 做有限重试；
- 数据库删除在单个事务中执行，任一步失败即整体回滚；
- 只有跨存储复核无残留后才写入 status=cleaned；失败写入 cleanup_failed；
- 生命周期命令通过注册表文件锁串行化，注册表原子写入并限制为 0600；
- --ui-command 的凭证通过 IPX_TEST_* 环境变量传递，不进入命令行；
- 注册表位于 data/test-tenants/registry.json（data/ 已被 .gitignore 忽略）。

示例：

    python3 scripts/test_tenant.py create
    python3 scripts/test_tenant.py seed --tenant ux31-test-xxxxxxxx
    python3 scripts/test_tenant.py run --tenant ux31-test-xxxxxxxx \
        --ui-command "node desktop/e2e/browser/product-acceptance.mjs"
    python3 scripts/test_tenant.py cleanup --tenant ux31-test-xxxxxxxx
    python3 scripts/test_tenant.py cleanup --tenant ux31-test-xxxxxxxx --confirm ux31-test-xxxxxxxx
    python3 scripts/test_tenant.py verify --tenant ux31-test-xxxxxxxx
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = ROOT / "data" / "test-tenants" / "registry.json"

API_BASE = os.getenv("IPX_TEST_API_BASE", "http://127.0.0.1:18000").rstrip("/")
QDRANT_URL = os.getenv("IPX_TEST_QDRANT_URL", "http://127.0.0.1:6333").rstrip("/")
QDRANT_FAMILIES = ("ipx_chunks", "ipx_memories")
ES_URL = os.getenv("IPX_TEST_ES_URL", "http://127.0.0.1:9200").rstrip("/")
ES_INDEX = os.getenv("IPX_TEST_ES_INDEX", "ipx_chunks")
S3_ENDPOINT = os.getenv("IPX_TEST_S3_ENDPOINT", "http://127.0.0.1:9000").rstrip("/")
S3_BUCKET = os.getenv("IPX_TEST_S3_BUCKET", "ipx-documents")
REDIS_URL = os.getenv("IPX_TEST_REDIS_URL", "redis://127.0.0.1:6379/0")
PG_CONTAINER = os.getenv("IPX_TEST_PG_CONTAINER", "ipx-postgres-1")
PG_USER = os.getenv("IPX_TEST_PG_USER", "ipx")
PG_DB = os.getenv("IPX_TEST_PG_DB", "ipx")

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
TEST_EMAIL_SUFFIX = "@example.test"
TEST_KIND = "ux31-test"
API_CONTAINER = os.getenv("IPX_TEST_API_CONTAINER", "ipx-api-1")
LOCK_PATH = REGISTRY_PATH.with_name(REGISTRY_PATH.name + ".lock")

STATUS_ACTIVE = "active"
STATUS_SEEDED = "seeded"
STATUS_CLEANED = "cleaned"
STATUS_CLEANUP_FAILED = "cleanup_failed"

TERMINAL_DOCUMENT_STATUSES = {"indexed", "failed", "deleted"}
ACTIVE_DOCUMENT_STATUSES = {
    "pending",
    "queued",
    "uploaded",
    "parsing",
    "chunking",
    "embedding",
    "indexing",
    "processing",
    "running",
}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def container_env(name: str, key: str) -> str | None:
    """读取本地容器环境变量；容器不存在时返回 None。"""
    completed = subprocess.run(
        ["docker", "exec", name, "printenv", key],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def running_containers(name: str) -> list[str]:
    return subprocess.run(
        ["docker", "ps", "--filter", f"name={name}", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()


def ensure_local() -> None:
    """拒绝非本地环境，避免把测试租户工具指向共享或生产数据面。

    仅检查 host 名不足以识别端口转发，因此额外校验：
    - API 服务身份（``/api/health``）；
    - 本地 API 容器的 ``IPX_ENV``（存在容器时）；
    - Postgres 实际连接库名。
    """
    env = os.getenv("IPX_ENV", "").strip().lower()
    if env in {"production", "prod"}:
        raise SystemExit("refusing to run: IPX_ENV indicates production")
    for label, url in (
        ("API", API_BASE),
        ("Qdrant", QDRANT_URL),
        ("Elasticsearch", ES_URL),
        ("S3", S3_ENDPOINT),
    ):
        host = (urlparse(url).hostname or "").strip()
        if host not in LOCAL_HOSTS:
            raise SystemExit(f"refusing to run: {label} is not local ({url})")
    redis_host = urlparse(REDIS_URL).hostname or ""
    if redis_host not in LOCAL_HOSTS:
        raise SystemExit(f"refusing to run: Redis is not local ({REDIS_URL})")

    if PG_CONTAINER not in running_containers(PG_CONTAINER):
        raise SystemExit(f"refusing to run: Docker container {PG_CONTAINER} is not running")

    try:
        health = httpx.get(f"{API_BASE}/api/health", timeout=10.0)
        health.raise_for_status()
        payload = health.json()
    except Exception as error:
        raise SystemExit(f"refusing to run: cannot verify API identity at {API_BASE}: {error}")
    if payload.get("service") != "ipx-api":
        raise SystemExit(f"refusing to run: {API_BASE} is not ipx-api ({payload})")

    # 本地 Compose 栈存在时，容器内的 IPX_ENV 比宿主环境变量更可信。
    if API_CONTAINER in running_containers(API_CONTAINER):
        api_env = (container_env(API_CONTAINER, "IPX_ENV") or "").strip().lower()
        if api_env in {"production", "prod"}:
            raise SystemExit(f"refusing to run: {API_CONTAINER} IPX_ENV is production")

    database = psql("SELECT current_database();")[0][0]
    if database != PG_DB:
        raise SystemExit(f"refusing to run: connected database {database!r} != {PG_DB!r}")


def sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def sql_ident(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ValueError(f"unsafe identifier: {value!r}")
    return '"' + value + '"'


def psql(sql: str) -> list[list[str]]:
    """在本地 Postgres 容器里执行 SQL，返回按 | 分隔的行。"""
    completed = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            PG_CONTAINER,
            "psql",
            "-U",
            PG_USER,
            "-d",
            PG_DB,
            "-X",
            "-A",
            "-t",
            "-F",
            "|",
            "-v",
            "ON_ERROR_STOP=1",
            "-f",
            "-",
        ],
        input=sql,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError((completed.stderr or completed.stdout).strip() or "psql failed")
    return [line.split("|") for line in completed.stdout.splitlines() if line.strip()]


def http_client() -> httpx.Client:
    return httpx.Client(base_url=API_BASE, timeout=120.0)


def request(client: httpx.Client, method: str, path: str, **kwargs):
    response = client.request(method, path, **kwargs)
    if response.status_code >= 400:
        raise RuntimeError(f"{method} {path} → HTTP {response.status_code}: {response.text[:500]}")
    return response.json() if response.content else {}


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------
def load_registry() -> dict:
    if not REGISTRY_PATH.exists():
        return {"version": 1, "tenants": []}
    try:
        with REGISTRY_PATH.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        raise SystemExit(f"cannot read registry {REGISTRY_PATH}: {error}")
    data.setdefault("tenants", [])
    return data


@contextlib.contextmanager
def registry_lock():
    """串行化生命周期命令，避免并发 create/seed/cleanup 互相覆盖注册表。"""
    REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(LOCK_PATH, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def save_registry(registry: dict) -> None:
    """原子写入：同目录临时文件 + fsync + replace，权限收紧到 0600。"""
    REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        dir=str(REGISTRY_PATH.parent), prefix=REGISTRY_PATH.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(registry, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, REGISTRY_PATH)
        directory = os.open(str(REGISTRY_PATH.parent), os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def redact(text: str, entry: dict | None = None) -> str:
    """避免测试密码出现在错误输出或日志里。"""
    secrets: list[str] = []
    if entry and entry.get("password"):
        secrets.append(str(entry["password"]))
    try:
        secrets.extend(
            str(item["password"])
            for item in load_registry().get("tenants", [])
            if item.get("password")
        )
    except SystemExit:
        pass
    output = str(text)
    for secret in secrets:
        if secret:
            output = output.replace(secret, "***")
    return output


def retry(operation, label: str, attempts: int = 3, delay: float = 1.0):
    """幂等存储删除的有限重试。"""
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except Exception as error:  # noqa: BLE001 - 需要保留最后一次错误
            last_error = error
            if attempt < attempts:
                print(f"warning: {label} failed (attempt {attempt}/{attempts}): {error}", file=sys.stderr)
                time.sleep(delay * attempt)
    raise RuntimeError(f"{label} failed after {attempts} attempts: {last_error}")


def find_entry(registry: dict, slug: str) -> dict | None:
    return next((item for item in registry["tenants"] if item.get("slug") == slug), None)


def require_entry(slug: str) -> tuple[dict, dict]:
    registry = load_registry()
    entry = find_entry(registry, slug)
    if not entry:
        raise SystemExit(f"tenant {slug!r} is not registered; run create/seed first")
    if entry.get("kind") != TEST_KIND:
        raise SystemExit(f"tenant {slug!r} is not a {TEST_KIND} tenant")
    if not str(entry.get("email", "")).endswith(TEST_EMAIL_SUFFIX):
        raise SystemExit(f"tenant {slug!r} email is not a test address")
    return registry, entry


def upsert_entry(registry: dict, entry: dict) -> None:
    for index, item in enumerate(registry["tenants"]):
        if item.get("slug") == entry["slug"]:
            registry["tenants"][index] = entry
            return
    registry["tenants"].append(entry)


# ---------------------------------------------------------------------------
# 会话
# ---------------------------------------------------------------------------
def login(entry: dict) -> tuple[str, dict]:
    with http_client() as client:
        session = request(
            client,
            "POST",
            "/api/auth/login",
            json={
                "tenant_slug": entry["slug"],
                "email": entry["email"],
                "password": entry["password"],
            },
        )
    token = session.get("access_token")
    if not token:
        raise RuntimeError(f"login returned no access_token: {session}")
    return token, session


def headers_for(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# 数据库统计与删除
# ---------------------------------------------------------------------------
def tenant_tables() -> list[str]:
    rows = psql(
        "SELECT c.table_name FROM information_schema.columns c "
        "JOIN information_schema.tables t ON t.table_schema=c.table_schema AND t.table_name=c.table_name "
        "WHERE c.table_schema='public' AND c.column_name='tenant_id' "
        "AND t.table_type='BASE TABLE' ORDER BY c.table_name;"
    )
    return [row[0] for row in rows]


def deletion_order(tables: list[str]) -> list[str]:
    """按 child → parent 的顺序返回删除顺序，避免外键阻塞。"""
    table_set = set(tables)
    children: dict[str, set[str]] = defaultdict(set)
    rows = psql(
        "SELECT tc.table_name AS child, ccu.table_name AS parent "
        "FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu "
        "  ON tc.constraint_name=kcu.constraint_name AND tc.constraint_schema=kcu.constraint_schema "
        "JOIN information_schema.constraint_column_usage ccu "
        "  ON ccu.constraint_name=tc.constraint_name AND ccu.constraint_schema=tc.constraint_schema "
        "WHERE tc.constraint_type='FOREIGN KEY' AND tc.table_schema='public' "
        "AND ccu.table_schema='public' AND ccu.column_name='id';"
    )
    for row in rows:
        child, parent = row[0], row[1]
        if child in table_set and parent in table_set and child != parent:
            children[parent].add(child)

    order: list[str] = []
    visited: set[str] = set()
    visiting: set[str] = set()

    def visit(table: str) -> None:
        if table in visited or table in visiting:
            return
        visiting.add(table)
        for child in sorted(children.get(table, ())):
            visit(child)
        visiting.discard(table)
        visited.add(table)
        order.append(table)

    for table in sorted(tables):
        visit(table)
    # V146 的 append-only 触发器只允许 skill_versions 随 skill_definitions 级联删除
    # （直接 DELETE 版本会 RAISE），而两者的外键都是 ON DELETE CASCADE。
    # 因此父表必须排在版本表之前，让级联完成删除。
    if "skill_definitions" in order and "skill_versions" in order:
        order.remove("skill_definitions")
        order.insert(order.index("skill_versions"), "skill_definitions")
    return order


def db_counts(tenant_id: str, slug: str) -> dict[str, int]:
    tables = tenant_tables()
    parts = [
        f"SELECT {sql_literal(table)} AS tbl, count(*) AS n FROM {sql_ident(table)} "
        f"WHERE tenant_id::text = {sql_literal(tenant_id)}"
        for table in tables
    ]
    counts: dict[str, int] = {}
    rows = psql(" UNION ALL ".join(parts) + " ORDER BY tbl;")
    for name, count in rows:
        if int(count) > 0:
            counts[name] = int(count)
    counts["login_attempts"] = int(
        psql(f"SELECT count(*) FROM login_attempts WHERE tenant_slug = {sql_literal(slug)};")[0][0]
    )
    counts["tenants"] = int(
        psql(f"SELECT count(*) FROM tenants WHERE id = {sql_literal(tenant_id)}::uuid;")[0][0]
    )
    counts["users"] = int(
        psql(f"SELECT count(*) FROM users WHERE tenant_id::text = {sql_literal(tenant_id)};")[0][0]
    )
    return counts


def db_total(counts: dict[str, int]) -> int:
    return sum(counts.values())


def db_delete(tenant_id: str, slug: str) -> None:
    tables = deletion_order(tenant_tables())
    statements = ["BEGIN;"]
    statements.append(f"DELETE FROM login_attempts WHERE tenant_slug = {sql_literal(slug)};")
    for table in tables:
        statements.append(
            f"DELETE FROM {sql_ident(table)} WHERE tenant_id::text = {sql_literal(tenant_id)};"
        )
    statements.append(f"DELETE FROM tenants WHERE id = {sql_literal(tenant_id)}::uuid;")
    statements.append("COMMIT;")
    psql("\n".join(statements))


# ---------------------------------------------------------------------------
# 存储面统计与删除
# ---------------------------------------------------------------------------
def qdrant_collections() -> list[str]:
    response = httpx.get(f"{QDRANT_URL}/collections", timeout=10.0)
    response.raise_for_status()
    return [item["name"] for item in (response.json().get("result", {}).get("collections") or [])]


def qdrant_targets() -> list[str]:
    """向量集合按 embedding 维度分片，例如 ipx_chunks_1024。"""
    return [
        name
        for name in qdrant_collections()
        if any(name == family or name.startswith(f"{family}_") for family in QDRANT_FAMILIES)
    ]


def qdrant_count(collection: str, tenant_id: str) -> int:
    if collection not in qdrant_collections():
        return 0
    response = httpx.post(
        f"{QDRANT_URL}/collections/{collection}/points/count",
        json={
            "filter": {"must": [{"key": "tenant_id", "match": {"value": tenant_id}}]},
            "exact": True,
        },
        timeout=30.0,
    )
    if response.status_code == 404:
        return 0
    response.raise_for_status()
    return int((response.json().get("result") or {}).get("count") or 0)


def qdrant_delete(collection: str, tenant_id: str) -> None:
    if collection not in qdrant_collections():
        return
    response = httpx.post(
        f"{QDRANT_URL}/collections/{collection}/points/delete",
        params={"wait": "true"},
        json={"filter": {"must": [{"key": "tenant_id", "match": {"value": tenant_id}}]}},
        timeout=60.0,
    )
    if response.status_code not in (200, 404):
        response.raise_for_status()


def es_count(tenant_id: str) -> int:
    response = httpx.post(
        f"{ES_URL}/{ES_INDEX}/_count",
        json={"query": {"term": {"tenant_id": tenant_id}}},
        timeout=30.0,
    )
    if response.status_code == 404:
        return 0
    response.raise_for_status()
    return int(response.json().get("count") or 0)


def es_delete(tenant_id: str) -> None:
    response = httpx.post(
        f"{ES_URL}/{ES_INDEX}/_delete_by_query",
        params={"refresh": "true", "conflicts": "proceed"},
        json={"query": {"term": {"tenant_id": tenant_id}}},
        timeout=120.0,
    )
    if response.status_code not in (200, 404):
        response.raise_for_status()


def s3_client():
    import boto3

    access = (
        subprocess.run(
            ["docker", "exec", "ipx-api-1", "printenv", "RUSTFS_ACCESS_KEY"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        or "ipx-local"
    )
    secret = (
        subprocess.run(
            ["docker", "exec", "ipx-api-1", "printenv", "RUSTFS_SECRET_KEY"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        or "local-development-only-change-me"
    )
    return boto3.client(
        "s3",
        endpoint_url=S3_ENDPOINT,
        aws_access_key_id=access,
        aws_secret_access_key=secret,
        region_name="us-east-1",
    )


def s3_prefixes(entry: dict) -> list[str]:
    """对象键以租户 UUID 开头；slug 前缀作为兼容兜底一并检查。"""
    return [f"{entry['tenant_id']}/", f"{entry['slug']}/"]


def s3_objects(prefix: str) -> list[dict]:
    from botocore.exceptions import ClientError

    client = s3_client()
    objects: list[dict] = []
    token = None
    while True:
        kwargs = {"Bucket": S3_BUCKET, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        try:
            response = client.list_objects_v2(**kwargs)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"NoSuchBucket", "404"}:
                return []
            raise
        objects.extend(response.get("Contents") or [])
        if not response.get("IsTruncated"):
            return objects
        token = response.get("NextContinuationToken")


def s3_objects_for(entry: dict) -> list[dict]:
    merged: dict[str, dict] = {}
    for prefix in s3_prefixes(entry):
        for item in s3_objects(prefix):
            merged[item["Key"]] = item
    return list(merged.values())


def s3_delete(entry: dict) -> None:
    objects = s3_objects_for(entry)
    if not objects:
        return
    client = s3_client()
    for start in range(0, len(objects), 1000):
        batch = objects[start : start + 1000]
        client.delete_objects(
            Bucket=S3_BUCKET,
            Delete={"Objects": [{"Key": item["Key"]} for item in batch], "Quiet": True},
        )


def redis_keys(slug: str, tenant_id: str) -> list[str]:
    import redis

    client = redis.Redis.from_url(REDIS_URL, decode_responses=True)
    found: set[str] = set()
    for pattern in (f"*{slug}*", f"*{tenant_id}*"):
        found.update(client.scan_iter(match=pattern, count=500))
    return sorted(found)


def redis_delete(slug: str, tenant_id: str) -> None:
    import redis

    keys = redis_keys(slug, tenant_id)
    if keys:
        redis.Redis.from_url(REDIS_URL, decode_responses=True).delete(*keys)


def wait_for_documents_settled(entry: dict, timeout: float = 120.0) -> None:
    """清理前等待 seed 文档离开处理中状态，避免 Worker 在删除后重新写入。

    Agent 运行等其它异步任务不在本工具的删除范围，也不在此等待；本轮只覆盖
    test_tenant 自己创建的文档。
    """
    seed = entry.get("seed") or {}
    knowledge_base_id = seed.get("knowledge_base_id")
    if not knowledge_base_id:
        return
    token, _ = login(entry)
    headers = headers_for(token)
    deadline = time.time() + timeout
    pending: list[str] = []
    with http_client() as client:
        while time.time() < deadline:
            documents = request(
                client,
                "GET",
                f"/api/knowledge-bases/{knowledge_base_id}/documents",
                headers=headers,
            )
            pending = [
                str(item.get("filename") or item.get("id"))
                for item in documents
                if str(item.get("status") or "").lower() in ACTIVE_DOCUMENT_STATUSES
            ]
            if not pending:
                return
            time.sleep(2.0)
    raise RuntimeError(
        "documents still processing after "
        f"{int(timeout)}s; refusing to delete: {', '.join(pending)}"
    )


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
def collect_status(entry: dict) -> dict:
    slug, tenant_id = entry["slug"], entry["tenant_id"]
    counts = db_counts(tenant_id, slug)
    objects = s3_objects_for(entry)
    return {
        "db_rows": db_total(counts),
        "db_detail": counts,
        "s3_objects": len(objects),
        "s3_bytes": sum(int(item.get("Size") or 0) for item in objects),
        "qdrant": {
            collection: qdrant_count(collection, tenant_id) for collection in qdrant_targets()
        },
        "elasticsearch": es_count(tenant_id),
        "redis_keys": len(redis_keys(slug, tenant_id)),
    }


def print_status(status: dict) -> None:
    print(f"  DB rows            {status['db_rows']}")
    print(f"  S3 objects         {status['s3_objects']} ({status['s3_bytes']} bytes)")
    for collection, count in status["qdrant"].items():
        print(f"  Qdrant {collection:<14} {count}")
    print(f"  Elasticsearch docs {status['elasticsearch']}")
    print(f"  Redis keys         {status['redis_keys']}")
    detail = {name: count for name, count in status["db_detail"].items() if count}
    if detail:
        print(
            "  DB detail          "
            + ", ".join(f"{name}={count}" for name, count in sorted(detail.items()))
        )


def status_is_clean(status: dict) -> bool:
    return (
        status["db_rows"] == 0
        and status["s3_objects"] == 0
        and all(count == 0 for count in status["qdrant"].values())
        and status["elasticsearch"] == 0
        and status["redis_keys"] == 0
    )


# ---------------------------------------------------------------------------
# 命令
# ---------------------------------------------------------------------------
def cmd_create(args: argparse.Namespace) -> int:
    ensure_local()
    run_id = datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]
    name = args.name or f"UX31 Test {run_id}"
    email = args.email or f"ux31.{run_id}{TEST_EMAIL_SUFFIX}"
    password = f"Ux31-{uuid.uuid4().hex[:16]}"
    with http_client() as client:
        session = request(
            client,
            "POST",
            "/api/auth/register",
            json={
                "tenant_name": name,
                "name": "UX31 Admin",
                "email": email,
                "password": password,
            },
        )
    slug = session.get("tenant_slug")
    user = session.get("user") or {}
    tenant_id = user.get("tenant_id")
    if not slug or not tenant_id:
        raise RuntimeError(f"registration response missing tenant metadata: {session}")
    entry = {
        "slug": slug,
        "tenant_id": tenant_id,
        "name": name,
        "email": email,
        "password": password,
        "kind": TEST_KIND,
        "status": STATUS_ACTIVE,
        "created_at": now(),
        "seed": {},
    }
    registry = load_registry()
    upsert_entry(registry, entry)
    save_registry(registry)
    print(f"created tenant {slug}")
    print(f"  tenant_id {tenant_id}")
    print(f"  email     {email}")
    print(f"  registry  {REGISTRY_PATH}")
    return 0


def cmd_seed(args: argparse.Namespace) -> int:
    ensure_local()
    registry, entry = require_entry(args.tenant)
    token, _ = login(entry)
    headers = headers_for(token)
    run_id = datetime.now().strftime("%Y%m%d%H%M%S")
    marker = f"UX31-SEED-{run_id}"
    filename = f"ux31-seed-{run_id}.md"
    content = (
        "# UX31 测试文档\n\n"
        f"标记：{marker}\n\n"
        "本文件由测试租户生命周期工具生成，用于验证上传、索引、检索与清理闭环。\n\n"
        "## 验收问题\n\n"
        f"UX31 的测试标记是什么？答案是 {marker}。\n"
    )
    with http_client() as client:
        knowledge_base = request(
            client,
            "POST",
            "/api/knowledge-bases",
            headers=headers,
            json={
                "name": f"UX31 Seed {run_id}",
                "description": "test tenant lifecycle seed",
            },
        )
        kb_id = knowledge_base.get("id") or (knowledge_base.get("knowledge_base") or {}).get("id")
        if not kb_id:
            raise RuntimeError(f"knowledge base creation returned no id: {knowledge_base}")
        document = request(
            client,
            "POST",
            f"/api/knowledge-bases/{kb_id}/documents",
            headers=headers,
            files={"file": (filename, content.encode("utf-8"), "text/markdown")},
        )
        doc_id = document.get("id")
        if not doc_id:
            raise RuntimeError(f"document upload returned no id: {document}")
        deadline = time.time() + 180
        indexed = None
        while time.time() < deadline:
            documents = request(
                client, "GET", f"/api/knowledge-bases/{kb_id}/documents", headers=headers
            )
            indexed = next((item for item in documents if item.get("id") == doc_id), None)
            if indexed and indexed.get("status") == "indexed":
                break
            if indexed and indexed.get("status") == "failed":
                raise RuntimeError(f"document indexing failed: {indexed.get('index_error')}")
            time.sleep(2.0)
        if not indexed or indexed.get("status") != "indexed":
            raise RuntimeError(f"document did not finish indexing: {indexed}")
    entry["seed"] = {
        "run_id": run_id,
        "marker": marker,
        "filename": filename,
        "knowledge_base_id": kb_id,
        "document_id": doc_id,
        "seeded_at": now(),
    }
    entry["status"] = STATUS_SEEDED
    upsert_entry(registry, entry)
    save_registry(registry)
    print(f"seeded tenant {entry['slug']}")
    print(f"  knowledge_base {kb_id}")
    print(f"  document       {doc_id} ({filename})")
    print(f"  marker         {marker}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    ensure_local()
    registry, entry = require_entry(args.tenant)
    seed = entry.get("seed") or {}
    if not seed.get("knowledge_base_id"):
        raise SystemExit("tenant has no seeded knowledge base; run seed first")
    token, _ = login(entry)
    headers = headers_for(token)
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, function) -> None:
        try:
            checks.append((name, True, str(function())))
        except Exception as error:
            checks.append((name, False, str(error)))

    def auth_me():
        profile = request_raw("GET", "/api/auth/me", headers=headers)
        if str(profile.get("tenant_id")) != str(entry["tenant_id"]):
            raise AssertionError("tenant_id mismatch")
        return profile.get("email")

    def list_kbs():
        items = request_raw("GET", "/api/knowledge-bases", headers=headers)
        if not any(str(item.get("id")) == str(seed["knowledge_base_id"]) for item in items):
            raise AssertionError("seeded knowledge base missing")
        return f"{len(items)} knowledge bases"

    def document_indexed():
        items = request_raw(
            "GET", f"/api/knowledge-bases/{seed['knowledge_base_id']}/documents", headers=headers
        )
        document = next(
            (item for item in items if str(item.get("id")) == str(seed["document_id"])), None
        )
        if not document or document.get("status") != "indexed":
            raise AssertionError(f"document status is {document and document.get('status')}")
        return f"status={document['status']} chunks={document.get('chunk_count')}"

    def query_citations():
        result = request_raw(
            "POST",
            f"/api/knowledge-bases/{seed['knowledge_base_id']}/query",
            headers=headers,
            json={
                "question": "UX31 的测试标记是什么？",
                "limit": 5,
            },
        )
        citations = result.get("citations") or []
        if not citations:
            raise AssertionError("query returned no citations")
        if not any(str(item.get("filename")) == seed["filename"] for item in citations):
            raise AssertionError("seeded filename not cited")
        return f"mode={result.get('mode')} citations={len(citations)}"

    def storage_propagation():
        qdrant = sum(
            qdrant_count(collection, entry["tenant_id"]) for collection in qdrant_targets()
        )
        es = es_count(entry["tenant_id"])
        objects = len(s3_objects_for(entry))
        if qdrant <= 0 or es <= 0 or objects <= 0:
            raise AssertionError(f"qdrant={qdrant} es={es} s3={objects}")
        return f"qdrant={qdrant} es={es} s3={objects}"

    def ui_suite():
        # 凭证通过环境变量传递，不拼进命令行，避免进入进程列表与 shell 历史。
        environment = os.environ.copy()
        environment.update(
            {
                "IPX_TEST_API_BASE": API_BASE,
                "IPX_TEST_TENANT": entry["slug"],
                "IPX_TEST_TENANT_ID": entry["tenant_id"],
                "IPX_TEST_EMAIL": entry["email"],
                "IPX_TEST_PASSWORD": entry["password"],
                "IPX_TEST_TOKEN": token,
                "IPX_TEST_KNOWLEDGE_BASE_ID": str(seed.get("knowledge_base_id") or ""),
                "IPX_TEST_DOCUMENT_ID": str(seed.get("document_id") or ""),
                "IPX_TEST_SEED_MARKER": str(seed.get("marker") or ""),
            }
        )
        completed = subprocess.run(
            args.ui_command,
            shell=True,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=args.ui_timeout,
            check=False,
            env=environment,
        )
        if completed.returncode != 0:
            tail = (completed.stdout or completed.stderr or "").strip()[-800:]
            raise AssertionError(redact(tail or f"exit {completed.returncode}", entry))
        return "exit 0"

    def request_raw(method: str, path: str, **kwargs):
        with http_client() as client:
            return request(client, method, path, **kwargs)

    checks_to_run = [
        ("GET /auth/me", auth_me),
        ("GET /knowledge-bases", list_kbs),
        ("GET /knowledge-bases/{id}/documents", document_indexed),
        ("POST /knowledge-bases/{id}/query", query_citations),
        ("storage propagation", storage_propagation),
    ]
    if args.ui_command:
        checks_to_run.append(("UI suite", ui_suite))
    for name, function in checks_to_run:
        check(name, function)

    failed = 0
    print(f"acceptance for {entry['slug']}")
    for name, passed, detail in checks:
        print(f"  [{'PASS' if passed else 'FAIL'}] {name}: {detail}")
        failed += 0 if passed else 1
    entry["last_run"] = {"at": now(), "passed": len(checks) - failed, "failed": failed}
    upsert_entry(registry, entry)
    save_registry(registry)
    print(f"{'PASSED' if not failed else 'FAILED'}: {len(checks) - failed}/{len(checks)} checks")
    return 0 if failed == 0 else 1


def cmd_cleanup(args: argparse.Namespace) -> int:
    ensure_local()
    registry, entry = require_entry(args.tenant)
    if entry.get("status") == STATUS_CLEANED:
        print(f"tenant {entry['slug']} is already marked cleaned; running verify only")
        return cmd_verify(args)
    print(f"cleanup preview for {entry['slug']} ({entry['tenant_id']})")
    status = collect_status(entry)
    print_status(status)
    if args.confirm != entry["slug"]:
        print("\npreview only. Re-run with --confirm " + entry["slug"] + " to delete.")
        return 0

    def mark_failed(payload: dict) -> None:
        entry["status"] = STATUS_CLEANUP_FAILED
        entry["cleanup"] = {
            "at": now(),
            "before": status,
            "by": "scripts/test_tenant.py",
            "confirm": args.confirm,
            **payload,
        }
        upsert_entry(registry, entry)
        save_registry(registry)

    try:
        print("\nwaiting for seeded documents to settle...")
        wait_for_documents_settled(entry)

        print("deleting storage data (with retry)...")
        retry(lambda: redis_delete(entry["slug"], entry["tenant_id"]), "redis cleanup")
        retry(lambda: s3_delete(entry), "s3 cleanup")
        retry(lambda: es_delete(entry["tenant_id"]), "elasticsearch cleanup")
        for collection in qdrant_targets():
            retry(
                lambda name=collection: qdrant_delete(name, entry["tenant_id"]),
                f"qdrant {collection} cleanup",
            )

        print("deleting database rows in one transaction...")
        db_delete(entry["tenant_id"], entry["slug"])
    except Exception as error:
        message = redact(str(error), entry)
        mark_failed({"error": message})
        print(f"cleanup failed: {message}", file=sys.stderr)
        print("fix the error and re-run cleanup; the operation is idempotent.", file=sys.stderr)
        return 1

    print("\nverifying residue...")
    final = collect_status(entry)
    print_status(final)
    if not status_is_clean(final):
        mark_failed({"residue": final})
        print("RESIDUE DETECTED", file=sys.stderr)
        return 1

    entry["status"] = STATUS_CLEANED
    entry["cleanup"] = {
        "at": now(),
        "before": status,
        "after": final,
        "by": "scripts/test_tenant.py",
        "confirm": args.confirm,
    }
    upsert_entry(registry, entry)
    save_registry(registry)
    print("cleanup verified: no residue")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    ensure_local()
    _, entry = require_entry(args.tenant)
    status = collect_status(entry)
    print(f"verification for {entry['slug']} ({entry['tenant_id']})")
    print_status(status)
    if status_is_clean(status):
        print("VERIFIED: no residue")
        return 0
    print("RESIDUE DETECTED", file=sys.stderr)
    return 1


def cmd_list(args: argparse.Namespace) -> int:
    registry = load_registry()
    if not registry["tenants"]:
        print("no registered test tenants")
        return 0
    for entry in registry["tenants"]:
        print(
            f"{entry.get('slug')}\t{entry.get('status')}\t{entry.get('tenant_id')}\t"
            f"{entry.get('email')}\t{entry.get('created_at')}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="UX-31 test tenant lifecycle tool (local only)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    create = subparsers.add_parser(
        "create", aliases=["create_test_tenant"], help="create a test tenant"
    )
    create.add_argument("--name")
    create.add_argument("--email")
    create.set_defaults(func=cmd_create)

    seed = subparsers.add_parser(
        "seed", aliases=["seed_test_data"], help="seed a knowledge base and document"
    )
    seed.add_argument("--tenant", required=True)
    seed.set_defaults(func=cmd_seed)

    run = subparsers.add_parser(
        "run", aliases=["run_acceptance"], help="run API and business acceptance"
    )
    run.add_argument("--tenant", required=True)
    run.add_argument("--ui-command", default="", help="optional shell command for UI acceptance")
    run.add_argument(
        "--ui-timeout",
        type=int,
        default=900,
        help="seconds allowed for --ui-command (default 900)",
    )
    run.set_defaults(func=cmd_run)

    cleanup = subparsers.add_parser(
        "cleanup", aliases=["cleanup_test_tenant"], help="preview or delete a test tenant"
    )
    cleanup.add_argument("--tenant", required=True)
    cleanup.add_argument("--confirm", default="")
    cleanup.set_defaults(func=cmd_cleanup)

    verify = subparsers.add_parser(
        "verify", aliases=["verify_cleanup"], help="verify no residue remains"
    )
    verify.add_argument("--tenant", required=True)
    verify.set_defaults(func=cmd_verify)

    listing = subparsers.add_parser("list", help="list registered test tenants")
    listing.set_defaults(func=cmd_list)

    args = parser.parse_args(argv)
    mutating = {
        "create",
        "create_test_tenant",
        "seed",
        "seed_test_data",
        "run",
        "run_acceptance",
        "cleanup",
        "cleanup_test_tenant",
    }
    try:
        if args.command in mutating:
            with registry_lock():
                return args.func(args)
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        print(f"{args.command} FAILED: {redact(str(error))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
