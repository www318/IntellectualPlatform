# IPX Connector Hub 设计

更新日期：2026-11-29
状态：Phase 1 已实现（SDK、文件连接器、同步引擎、数据库、管理 API）
研究依据：[企业数据接入项目研究](../research/connector-projects-study.md)

## 1. 目标

让企业数据从「人工上传」升级为「配置数据源后持续同步」：

- 统一 Connector SDK：新增数据源只实现 `discover/read/acl`；
- 增量同步：状态/检查点可恢复，未变化不重复索引；
- 删除同步：源端删除后清理 IPX 文档与索引；
- 权限同步：源端 ACL 随记录落库，为后续检索鉴权提供依据；
- 连接器管理：数据源、同步运行、失败记录、暂停/恢复、删除；
- 不整体部署 Onyx/Airbyte/Nango，只吸收机制并原生实现。

非目标（本阶段）：不实现 OAuth 授权服务器、不接 Debezium、不做 Web 拖拽 UI、
不在检索时强制执行 ACL。

## 2. 分层

```text
packages/connector_hub/          纯逻辑，可单测
  models.py                      资源、状态、变更、ACL、报告
  base.py                        Connector / Sink / StateStore 协议
  engine.py                      发现 → 比较 → 读取 → 写入 → 检查点 → 删除
  registry.py                    kind → 白名单工厂
  connectors/filesystem.py       本地目录 / NAS 挂载点
  connectors/s3.py               S3 / RustFS / MinIO
  connectors/github.py           GitHub 仓库（Trees + Contents API）
  connectors/feishu_wiki.py      飞书 Wiki（tenant_access_token + docx raw_content）
  connectors/webdav.py           WebDAV（PROPFIND 递归 + GET）
  connectors/database.py         PostgreSQL 查询 → 文档行
  oauth.py                       OAuth 2.0/PKCE、令牌加密、刷新

services/connector_hub/          持久化与业务编排
  repository.py                  data_sources / runs / records
  sinks.py                       DatabaseSink、DatabaseStateStore
  service.py                     create/update/delete/run_sync
  events.py                      Kafka 变更事件（可选）
  oauth_service.py               授权 URL、回调、token 存取
  workflow.py                    ConnectorSyncWorkflow
  activities.py                  sync_connector_data_source
  worker.py                      Temporal Worker（ipx-connector-sync）
  temporal.py                    启动一次性 / cron 工作流

services/api/document_acl.py     数据源 ACL → 检索结果过滤
services/api/routers/data_sources.py   管理 API
services/api/routers/oauth.py          OAuth 管理 API + 回调
services/api/pages/data-sources.html  管理页面（独立于前端构建产物）
deployments/postgres/migrations/V026__connector_hub.sql
deployments/postgres/migrations/V027__oauth_connections.sql
```

规则：`packages` 不依赖 `services`；连接器不直接写数据库；Sink 不决定同步
顺序。这样新增连接器（GitHub、S3、Feishu Wiki、WebDAV）不需要改同步引擎。

## 3. Connector 契约

```python
class Connector(Protocol):
    kind: str
    def validate(self) -> None: ...
    def discover(self, state: SyncState) -> DiscoveryResult: ...
    def read(self, resource: SourceResource) -> bytes: ...
    def acl(self, resource: SourceResource) -> list[AclEntry]: ...
```

- `discover` 只列举元数据，不读取内容；
- `DiscoveryResult.complete` 表示本次列举是否完整；只有完整时才判定删除；
- `SourceResource.version` = `mtime+size`（无 mtime 时用 checksum/size），
  用于快速跳过；
- `read` 返回原始字节，由引擎计算 SHA-256；
- `acl` 返回 `user/group + read/write/admin`，未映射的源主体原样保留。

文件连接器配置：

```json
{
  "root": "/data/company-wiki",
  "include": ["*.md", "*.txt", "*.pdf", "docs/**"],
  "exclude": ["*.tmp", "node_modules/**"],
  "max_bytes": 20971520,
  "follow_symlinks": false,
  "default_groups": ["engineering"]
}
```

`root` 会在构造时 resolve；`read` 再次校验路径必须位于 root 内，阻止 `..`
逃逸。符号链接默认不跟随。

对象存储（kind=`s3`）：

```json
{
  "bucket": "company-kb",
  "prefix": "wiki",
  "region": "us-east-1",
  "endpoint_url": "http://rustfs:9000",
  "access_key_env": "RUSTFS_ACCESS_KEY",
  "secret_key_env": "RUSTFS_SECRET_KEY",
  "default_groups": ["all-staff"]
}
```

GitHub（kind=`github`）：

```json
{
  "owner": "acme",
  "repo": "handbook",
  "ref": "main",
  "path": "docs",
  "include": ["*.md", "*.txt", "*.pdf"],
  "token_env": "GITHUB_TOKEN",
  "default_groups": ["engineering"]
}
```

Token 只从 `token_env` 指向的环境变量读取。Git Trees API 返回 `truncated=true`
时同步直接失败，避免漏文件后误判删除；大仓库应缩小 `path` 或换更小的 ref。

飞书 Wiki（kind=`feishu_wiki`）：

```json
{
  "space_id": "700000000000000000",
  "app_id_env": "FEISHU_APP_ID",
  "app_secret_env": "FEISHU_APP_SECRET",
  "include": ["*.md"],
  "default_groups": ["all-staff"]
}
```

只同步 `obj_type=docx` 的节点；sheet/bitable 跳过。节点 `obj_edit_time` 作为
版本，文档内容通过 `raw_content` 读取。

可选权限同步：

```json
{
  "space_id": "700000000000000000",
  "sync_permissions": true,
  "user_map": {"ou_xxx": "<IPX user uuid>"},
  "group_map": {"og_xxx": "engineering"}
}
```

开启后调用 Drive 协作者接口，把 Feishu 用户/组映射为 IPX ACL；未映射的条目
被忽略。如果最终没有任何 ACL，会写入 `__unmapped__` 占位组（fail closed），
不会因为权限接口异常而把文档变成公开。

WebDAV（kind=`webdav`）：

```json
{
  "url": "https://cloud.example.com/remote.php/dav/files/team/kb/",
  "username_env": "WEBDAV_USERNAME",
  "password_env": "WEBDAV_PASSWORD",
  "include": ["*.md", "*.txt", "*.pdf"],
  "default_groups": ["engineering"]
}
```

使用 `PROPFIND Depth: 1` 递归列举，ETag/Last-Modified 作为版本；凭证只从
环境变量读取。只接受与 `url` 同主机的 href，避免被重定向到外部域。

PostgreSQL 查询（kind=`postgres`）：

```json
{
  "dsn_env": "SOURCE_DATABASE_URL",
  "query": "SELECT id, title, content, updated_at, acl FROM knowledge_articles WHERE deleted_at IS NULL",
  "id_column": "id",
  "content_column": "content",
  "title_column": "title",
  "updated_at_column": "updated_at",
  "acl_column": "acl",
  "limit": 1000,
  "default_groups": ["engineering"]
}
```

查询必须是 `SELECT`/`WITH`；连接器只读取结果并按状态差分同步。它是**轮询**，
不是日志 CDC——需要实时捕获任意表变更时使用 Debezium（下方 profile `cdc`）。
`acl` 列可返回 `[{"subject_type":"group","subject_id":"hr","permission":"read"}]`。

## 4. 同步语义

```text
load state
  → discover
  → for each resource:
       version 未变            → skipped
       内容 SHA-256 未变       → 更新 version，skipped
       新资源                  → ADDED
       内容变化                → MODIFIED
       读取/写入失败            → failed（不推进该资源状态）
       每 N 条成功变更          → save(state)
  → 完整列举时，状态中多余的资源 → DELETED
  → save(state)
```

- 这是 at-least-once：崩溃会重放最后一批，Sink 按 `(data_source_id,
  external_id)` 幂等。
- 失败资源不写入状态，下一次同步自动重试；不会永久跳过。
- 只改 mtime、内容不变时不会重新索引（rclone 两段式比较）。
- 一次同步的 `failed > 0` 记为 `partial`；全部失败记为 `failed`；
  数据源状态置 `error`，但允许再次触发同步。

## 5. 数据模型（V026）

| 表 | 作用 |
|---|---|
| `data_sources` | 名称、kind、config、目标知识库、同步模式、计划、状态、`state_json` 检查点 |
| `data_source_sync_runs` | 每次同步的 discovered/added/modified/deleted/skipped/failed/duration/error |
| `data_source_records` | 源对象 → 文档映射、checksum、size、mtime、`acl_json`、deleted_at |

三张表均启用 RLS（`app.tenant_id`）。`config_json` 只允许放非敏感配置；
凭证必须通过环境变量名引用（沿用 MCP 的 `auth_env` 约定）。

删除数据源只删配置、运行记录与映射，不删除已经进入知识库的文档；文档由
源端删除或用户单独删除。这是刻意的：避免误删数据源配置导致知识丢失。

## 6. 管理 API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/data-sources` | 列表，含资源数与最近错误 |
| POST | `/api/data-sources` | 创建，校验 kind 与目标知识库 |
| GET | `/api/data-sources/{id}` | 详情 |
| PATCH | `/api/data-sources/{id}` | 改名、改配置、暂停/恢复 |
| DELETE | `/api/data-sources/{id}` | 删除配置 |
| POST | `/api/data-sources/{id}/sync` | 立即同步，返回 run + 报告 |
| POST | `/api/data-sources/{id}/sync-async` | 交给 Temporal，返回 workflow_id |
| GET | `/api/data-sources/{id}/runs` | 同步历史 |
| GET | `/api/data-sources/{id}/records` | 已同步对象、ACL、删除状态 |
| GET/POST | `/api/oauth/connections` | OAuth 连接列表 / 创建 |
| GET | `/api/oauth/connections/{id}/authorize-url` | 获取授权 URL（PKCE） |
| POST | `/api/oauth/connections/{id}/refresh` | 主动刷新 token |
| GET | `/api/oauth/callback` | provider 回调（公开，state 验签） |

全部要求租户管理员。创建与同步都会写 `audit_logs`。

管理页面：`GET /data-sources`（`services/api/pages/data-sources.html`），
可保存管理员令牌、创建数据源、同步、暂停/恢复、查看运行与对象、删除，
并管理 OAuth 连接。页面只调用上述 API，不引入新的后端逻辑。

`POST /{id}/sync` 默认模式由 `IPX_CONNECTOR_SYNC_MODE` 决定（默认 `inline`）；
设置为 `async` 或传 `?mode=async` 时提交 Temporal 并返回 202。`inline` 保留给
调试与小数据源，`/sync-async` 始终走 Temporal。

示例响应（资源数来自实际同步，不是预设值）：

```json
{
  "id": "...",
  "name": "Company Wiki",
  "kind": "filesystem",
  "status": "active",
  "resource_count": 12500,
  "last_sync_at": "2026-11-29T10:30:00+08:00",
  "last_error": ""
}
```

## 7. 摄取落库

`DatabaseSink`：

1. 文本（TXT/Markdown）直接 UTF-8 解码；PDF 复用现有
   `services/api/ingestion.extract_payload`（含安全校验与可选外部解析）；
2. 按 `data_source_records.document_id` 复用文档 id，修改时版本 +1；
3. 写 `documents`（`status='queued'`）与映射记录（含 ACL）；
4. `IPX_CONNECTOR_INGEST`：
   - `dispatch`（Compose 默认）：与文档行同一事务写 `outbox_events`，由 relay
     投递 `document.uploaded`，ingestion-worker 异步索引；批量同步不再阻塞 HTTP；
   - `inline`：立即调用 `index_document`，适合没有独立 Worker 的单进程开发；
   - `off`：只入队不索引，供测试或外部调度使用。
5. 删除：清理向量/词法索引，删除文档行，映射记录标记 `deleted_at`。

`IPX_CONNECTOR_MAX_BYTES` 限制单文件大小，默认 20MB。

## 7.1 OAuth 凭证管理（V027）

参考 Nango 的连接记录，但独立实现：

- `oauth_connections` 保存 provider、客户端环境变量名、加密后的 token；
- 授权码 + PKCE（S256）；state 使用 HMAC 签名并绑定租户/连接，回调无需登录；
- token 使用 `IPX_SECRET_KEY` 派生的 Fernet 密钥加密，数据库中没有明文；
- `access_token()` 在过期前 60 秒自动 refresh；
- 数据源配置写 `oauth_connection_id` 时，`run_sync` 会换取 access token 并
  注入连接器（GitHub 已支持），不再要求长期 `GITHUB_TOKEN`。

API：`/api/oauth/connections`（创建/列表/删除）、
`/{id}/authorize-url`、`/{id}/refresh`、公开回调 `/api/oauth/callback`。

## 7.2 变更事件

配置 `IPX_KAFKA_BROKERS` 后，每次成功同步会发布
`ipx.connector.document.changed.v1`：

```json
{
  "type": "ipx.connector.document.changed.v1",
  "tenant_id": "...",
  "data": {
    "data_source_id": "...",
    "external_id": "docs/a.md",
    "change_type": "added",
    "document_id": "...",
    "checksum": "..."
  }
}
```

契约：`contracts/events/connector.document.changed.schema.json`。发布失败只
记录日志，不回滚同步；事件是二级一致性。消费示例：

```bash
python3 scripts/connector_event_consumer.py --group my-consumer --limit 100
```

## 7.3 Debezium CDC（可选）

`docker compose --profile events --profile cdc up -d debezium` 启动 Kafka Connect。
默认不注册任何 connector；需要时向 `http://localhost:8083/connectors` POST 一个
`io.debezium.connector.postgresql.PostgresConnector` 配置，显式限定
`table.include.list`，不要把 IPX 业务库全部表暴露给 Kafka。

Debezium 与 `postgres` 连接器的区别：前者是日志 CDC、近实时、需要数据库复制
权限与 Kafka Connect；后者是轮询查询、部署简单、适合分钟级同步。

## 8. ACL 强制执行

`services/api/document_acl.py` 在检索结果进入 LLM 之前过滤：

- 人工上传文档（无 data source 记录）租户内可见；
- 数据源记录 ACL 为空 → 视为公开；
- ACL 非空：用户 id 命中 `user`，或角色名/部门名/部门 id 命中 `group` 才可见；
- 没有用户身份的内部调用不能读取非空 ACL 文档。

接入点：知识库问答、MCP 工具、MCP Server 的 `knowledge_search`、内置检索
工具。查询失败时返回空结果，宁可少答也不泄露。

## 9. 后续阶段

| 阶段 | 内容 |
|---|---|
| Phase 2 | 飞书源端权限映射与数据库连接器已实现；OAuth 已完成（GitHub 可直接使用） |
| Phase 3 | Temporal 周期同步已可用（`scripts/schedule_connector_sync.py --cron`）；后续补多租户并发与限流 |
| Phase 4 | ACL 已强制执行；后续补 ACL 管理 API 与同步差异告警 |
| Phase 5 | Kafka 变更事件与消费示例已可用；后续补幂等键约定 |
| Phase 6 | 管理页（含 OAuth 入口）已可用；后续并入主 SPA 导航 |
| Phase 7 | Debezium CDC 提供可选 `cdc` profile；默认不注册 connector，避免暴露业务库 |

## 10. 许可与来源

- Onyx：MIT（`ee/` 为企业许可），只参考接口设计；
- Airbyte CDK：MIT；Meltano SDK：Apache-2.0；rclone：MIT；
- Nango：Elastic License 2.0，未接入；Debezium：Apache-2.0，未接入；
- 未复制任何上游代码；来源与 commit 见研究文档。

## 11. 当前验证

```bash
pytest -q tests/test_connector_hub.py tests/test_data_sources.py tests/test_document_acl.py tests/test_oauth.py tests/test_connector_event_consumer.py
```

覆盖：首次全量、未变化跳过、内容修改、mtime-only、删除、失败不推进状态、
路径逃逸拒绝、未知 kind 拒绝、状态文件往返、S3 列举/读取/删除、GitHub
Trees+Contents 与 Token 头、飞书 Wiki 分页与 raw_content、WebDAV 递归与读取、
服务层文档创建/删除、暂停拦截、Temporal activity、异步触发、管理页、
Kafka 变更事件、OAuth PKCE/加密/回调/刷新、ACL 的 user/role/department
命中与拒绝、API 创建/同步/列表/记录/跨租户隔离/删除。
