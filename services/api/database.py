"""PostgreSQL access for every IPX Python service.

There is exactly one backend. Service SQL keeps ``?`` placeholders for
readability and :class:`_PostgresConnection` translates them for psycopg, so no
query has to know about the driver. Schema management belongs to the Flyway
migrations under ``deployments/postgres/migrations``; nothing is created or
altered at runtime.
"""
from __future__ import annotations

import json
import os
import uuid
from typing import Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb, set_json_loads
from psycopg.types.uuid import UUIDLoader

from fastapi import Request

#: Minimum Flyway version this code understands. ``initialize`` refuses to run
#: against an older schema instead of failing later on a missing column.
REQUIRED_SCHEMA_VERSION = 44


def database_url() -> str:
    """The configured PostgreSQL DSN; there is no fallback database."""
    url = os.getenv("IPX_DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "IPX_DATABASE_URL must point at PostgreSQL; the SQLite fallback no longer exists"
        )
    if not url.startswith(("postgresql://", "postgres://")):
        raise RuntimeError("IPX_DATABASE_URL must be a postgresql:// URL")
    return url


class _HybridRow(dict):
    """Mapping row that also answers integer indexes (legacy ``row[0]``)."""

    def __getitem__(self, key):
        if isinstance(key, int):
            key = tuple(self.keys())[key]
        return super().__getitem__(key)


def _postgres_row(cursor):
    mapping_factory = dict_row(cursor)
    return lambda values: _HybridRow(mapping_factory(values)) if values is not None else None


class _TextUUIDLoader(UUIDLoader):
    """Load ``uuid`` columns as text.

    Service code (and JSON responses) treat identifiers as strings; returning
    ``uuid.UUID`` objects would leak into every payload that is serialised.
    """

    def load(self, data):
        return str(super().load(data))


psycopg.adapters.register_loader("uuid", _TextUUIDLoader)


def _to_pyformat(sql: str, has_parameters: bool) -> str:
    """Rewrite ``?`` placeholders to ``%s`` outside quoted literals.

    With parameters present psycopg consumes ``%`` sequences, so literal
    percent signs are doubled; without parameters the statement is sent as-is.
    """
    output: list[str] = []
    quote = None
    index = 0
    while index < len(sql):
        char = sql[index]
        if quote:
            output.append("%%" if has_parameters and char == "%" else char)
            if char == quote:
                if index + 1 < len(sql) and sql[index + 1] == quote:
                    output.append(quote)
                    index += 1
                else:
                    quote = None
        elif char in ("'", '"'):
            quote = char
            output.append(char)
        elif char == "?":
            output.append("%s")
        elif char == "%" and has_parameters:
            output.append("%%")
        else:
            output.append(char)
        index += 1
    return "".join(output)


class _PostgresConnection:
    """DB-API compatibility layer so service SQL stays driver-agnostic."""

    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql, parameters=()):
        values = tuple(_json_value(value) for value in parameters)
        return self._connection.execute(_to_pyformat(sql, bool(values)), values)

    def set_tenant_context(self, tenant_id: str) -> None:
        self._connection.execute("SELECT set_config('app.tenant_id', %s::text, false)", (str(tenant_id),))
        self._connection.commit()

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, exc_type, exc, traceback):
        return self._connection.__exit__(exc_type, exc, traceback)

    def __getattr__(self, name):
        return getattr(self._connection, name)


def _json_value(value):
    """Dict/list parameters are JSON documents for the jsonb columns."""
    if isinstance(value, (dict, list)) and not isinstance(value, Jsonb):
        return Jsonb(value)
    return value


def set_tenant_context(connection, tenant_id: str) -> None:
    connection.set_tenant_context(tenant_id)


def is_integrity_error(error: Exception) -> bool:
    return isinstance(error, psycopg.IntegrityError)


def connect(tenant_id: str | None = None) -> _PostgresConnection:
    connection = psycopg.connect(database_url(), row_factory=_postgres_row)
    set_json_loads(lambda raw: raw.decode("utf-8") if isinstance(raw, bytes) else raw, connection)
    # Every service connection is short-lived. A session-scoped setting keeps
    # tenant RLS active across the route's explicit transaction commits.
    wrapped = _PostgresConnection(connection)
    if tenant_id:
        wrapped.set_tenant_context(tenant_id)
    return wrapped


def seed_agent_platform(db, tenant_id: str, user_id: str) -> str:
    agent = db.execute("SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant'", (tenant_id,)).fetchone()
    if agent is None:
        agent_id = str(uuid.uuid4())
        db.execute("INSERT INTO agent_definitions(id,tenant_id,created_by,name,description) VALUES(?,?,?,'Knowledge Assistant','Default tenant knowledge assistant')", (agent_id, tenant_id, user_id))
    else:
        agent_id = agent["id"]
    tool = db.execute("SELECT id FROM tool_definitions WHERE tenant_id=? AND name='knowledge_search' AND version='1.0.0'", (tenant_id,)).fetchone()
    if tool is None:
        tool_id = str(uuid.uuid4())
        schema = {"type": "object", "properties": {"knowledge_base_id": {"type": "string"}, "query": {"type": "string", "minLength": 2}, "limit": {"type": "integer", "minimum": 1, "maximum": 20}}, "required": ["knowledge_base_id", "query"], "additionalProperties": False}
        db.execute("INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level) VALUES(?,?,'knowledge_search','1.0.0','Search documents accessible in the authenticated tenant knowledge base',?,'builtin','LOW')", (tool_id, tenant_id, json.dumps(schema)))
    else:
        tool_id = tool["id"]
    db.execute(
        "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled) VALUES(?,?,?,?,TRUE) ON CONFLICT DO NOTHING",
        (str(uuid.uuid4()), tenant_id, agent_id, tool_id),
    )
    # 文档版本对比：默认绑定，让「这份文档有什么变化」无需配置即可用。
    # 与 V041 迁移里的定义保持一致。
    compare = db.execute(
        "SELECT id FROM tool_definitions WHERE tenant_id=? AND name='compare_versions' AND version='1.0.0'",
        (tenant_id,),
    ).fetchone()
    if compare is None:
        compare_id = str(uuid.uuid4())
        compare_schema = {
            "type": "object",
            "properties": {
                "document_id": {"type": "string"},
                "filename": {"type": "string"},
                "from_version": {"type": "integer", "minimum": 1},
                "to_version": {"type": "integer", "minimum": 1},
            },
            "additionalProperties": False,
        }
        db.execute(
            "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level) "
            "VALUES(?,?,'compare_versions','1.0.0',"
            "'Compare two versions of the same document and summarise what changed "
            "(added, removed, modified sections). 版本对比：主要变化、修订差异',?,'builtin','LOW') "
            "ON CONFLICT (tenant_id,name,version) DO NOTHING",
            (compare_id, tenant_id, json.dumps(compare_schema)),
        )
    else:
        compare_id = compare["id"]
    db.execute(
        "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled) VALUES(?,?,?,?,TRUE) ON CONFLICT DO NOTHING",
        (str(uuid.uuid4()), tenant_id, agent_id, compare_id),
    )
    # Web Intelligence：定义常驻，是否可用由运行时开关决定；与 V043 保持一致。
    web_tools = (
        ("web_search", "Search the public web and return ranked results (title, url, snippet). 互联网搜索：返回网页列表与摘要",
         {"type": "object", "properties": {"query": {"type": "string", "minLength": 2},
                                           "limit": {"type": "integer", "minimum": 1, "maximum": 10}},
          "required": ["query"], "additionalProperties": False}),
        ("web_fetch", "Fetch a public web page and extract its main text. 网页读取：抓取正文（SSRF 防护、大小与超时限制）",
         {"type": "object", "properties": {"url": {"type": "string", "minLength": 8, "maxLength": 2048}},
          "required": ["url"], "additionalProperties": False}),
        ("web_research", "Research a question on the public web: rewrite queries, fetch pages, answer with verified citations. 深度检索：多轮搜索 + 证据引用",
         {"type": "object", "properties": {"question": {"type": "string", "minLength": 4, "maxLength": 2000}},
          "required": ["question"], "additionalProperties": False}),
    )
    for name, description, schema in web_tools:
        row = db.execute(
            "SELECT id FROM tool_definitions WHERE tenant_id=? AND name=? AND version='1.0.0'",
            (tenant_id, name),
        ).fetchone()
        if row is None:
            tool_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level) "
                "VALUES(?,?,?,'1.0.0',?,?,'builtin','MEDIUM') ON CONFLICT (tenant_id,name,version) DO NOTHING",
                (tool_id, tenant_id, name, description, json.dumps(schema)),
            )
        else:
            tool_id = row["id"]
        db.execute(
            "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled) VALUES(?,?,?,?,TRUE) ON CONFLICT DO NOTHING",
            (str(uuid.uuid4()), tenant_id, agent_id, tool_id),
        )
    # Workspace 与 Artifact：定义常驻，但不默认绑定——写入文件与发布交付物是
    # "动作"，由管理员按数字员工的职责授权，避免普通问答被规划成写操作。
    workspace_tools = (
        ("workspace_write", "Write or append a file inside the Agent workspace. 工作区写入：中间结果、草稿与产物文件",
         {"type": "object", "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 240},
                                           "content": {"type": "string"},
                                           "encoding": {"type": "string", "enum": ["utf8", "base64"]},
                                           "append": {"type": "boolean"}},
          "required": ["path", "content"], "additionalProperties": False}),
        ("workspace_read", "Read a file from the Agent workspace. 工作区读取：按相对路径取回内容",
         {"type": "object", "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 240},
                                           "max_bytes": {"type": "integer", "minimum": 1, "maximum": 1048576}},
          "required": ["path"], "additionalProperties": False}),
        ("workspace_list", "List files in the Agent workspace. 工作区目录：查看已有文件与用量",
         {"type": "object", "properties": {"path": {"type": "string", "maxLength": 240}},
          "additionalProperties": False}),
        ("publish_artifact", "Publish a deliverable (report, spreadsheet, deck) as a versioned artifact with a download link. 交付物发布：生成带版本与校验和的成果",
         {"type": "object", "properties": {"name": {"type": "string", "minLength": 2, "maxLength": 200},
                                           "filename": {"type": "string", "maxLength": 255},
                                           "media_type": {"type": "string", "maxLength": 160},
                                           "path": {"type": "string", "maxLength": 240},
                                           "content": {"type": "string"}},
          "required": ["name"], "additionalProperties": False}),
    )
    for name, description, schema in workspace_tools:
        row = db.execute(
            "SELECT id FROM tool_definitions WHERE tenant_id=? AND name=? AND version='1.0.0'",
            (tenant_id, name),
        ).fetchone()
        if row is None:
            db.execute(
                "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level) "
                "VALUES(?,?,?,'1.0.0',?,?,'builtin','LOW') ON CONFLICT (tenant_id,name,version) DO NOTHING",
                (str(uuid.uuid4()), tenant_id, name, description, json.dumps(schema)),
            )
    return agent_id


def initialize() -> None:
    """Fail fast unless Flyway has applied a schema version this code needs."""
    with connect() as db:
        try:
            row = db.execute(
                "SELECT max(version::int) AS version FROM flyway_schema_history WHERE success=TRUE"
            ).fetchone()
        except psycopg.Error as error:
            raise RuntimeError(
                "PostgreSQL is not migrated: apply deployments/postgres/migrations with Flyway first"
            ) from error
        if not row or int(row["version"] or 0) < REQUIRED_SCHEMA_VERSION:
            raise RuntimeError(
                f"PostgreSQL schema V{REQUIRED_SCHEMA_VERSION} or newer is required; "
                "run the Flyway migrations before starting IPX services"
            )


def get_db(request: Request) -> Iterator[_PostgresConnection]:
    tenant_id = None
    if request is not None:
        authorization = request.headers.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            from services.api.security import decode_token
            tenant_id = decode_token(authorization[7:].strip()).get("tenant")
    db = connect(tenant_id)
    try:
        yield db
    finally:
        db.close()
