# IPX 数据库统一实施记录

## 目标

PostgreSQL 是 IPX 所有业务元数据和权限数据的唯一权威数据库。对象正文存放在 RustFS；Qdrant 与 Elasticsearch 是可重建的检索索引；Redis 用于缓存和短期协调；RabbitMQ/Kafka 传递事件；Temporal 保存工作流历史。以上服务不替代 PostgreSQL 的业务记录。

## 本轮已完成

- Python 数据访问层新增 PostgreSQL/psycopg 适配器，复用现有 SQL 服务代码，同时保留 SQLite 作为本地单测适配器。
- Python 与 Java 共享标准 HS256 JWT 声明（`sub`、`tenant_id`、`exp`）和 BCrypt 密码哈希格式；保留旧 scrypt token/password 的兼容读取。
- 新增 Flyway V017，补齐 Python API、Agent、工作流、MCP、飞书功能在 PostgreSQL 上缺少的表/字段、JSONB 兼容字段、RLS 策略与最小化 Feishu 身份解析函数。
- API 请求按 JWT tenant 设置 RLS 上下文；Temporal Activities 和 MCP 工具查询也携带 tenant 上下文。
- 新增 SQLite → PostgreSQL 幂等导入脚本：默认 dry-run，执行模式先生成 SQLite 备份；按表依赖导入，并校验 Flyway 至少为 V017。
- 修复审批 Temporal smoke 脚本的缩进错误。

## 当前实测状态

- Python 针对性回归：26 项通过。
- Python 编译检查：通过（包含上述 smoke 脚本修复后）。
- PostgreSQL V001–V016 已在当前 Docker 数据卷执行。
- 当前 SQLite 数据库包含 13 个租户、16 个用户、7 个知识库、3 个文档以及 Agent/工作流执行记录；不能删除或覆盖。
- 这些 SQLite 租户均为 `agent-smoke`、`approval-smoke`、`dag-smoke` 验证数据；导入工具默认排除此类租户，避免把测试账号和运行记录混进正式业务数据。确需保留时需显式使用 `--include-smoke-data`。
- 当前 PostgreSQL 中已有 3 个不同的集成测试租户；其余 SQLite 数据尚未导入。
- V017 在数据库上尝试时因当前持久化数据卷缺少 `ipx_app` 登录角色而事务回滚，V017 尚未应用。当前 Compose 的 Python 服务仍使用 SQLite，因此尚未切换数据库，也没有宣称统一切换完成。

## 阻塞项

此工作区的 PostgreSQL 数据卷是在 `deployments/postgres/init/01-create-app-role.sh` 加入前初始化的。新建数据卷会由该初始化脚本建立非超级用户应用角色；已经存在的数据卷不会重新运行初始化脚本。

为执行生产式租户 RLS，API/Worker 必须使用 `ipx_app` 非超级用户登录。当前自动审批审查拒绝了在现有 PostgreSQL 上持久创建数据库登录并向 public schema 当前及未来所有表授予 CRUD 的命令，因为权限范围过宽。没有绕过该拒绝。数据库角色与权限变更仍需得到明确授权，或由管理员在受控数据库维护流程中执行更窄的逐表授权。

## 安全切换步骤

1. 由数据库管理员建立/确认非超级用户运行角色，并按服务所需表清单授予最小权限；确认角色不能绕过 RLS。不要让业务服务使用 PostgreSQL 超级用户。
2. 运行 `docker compose --profile core -f deployments/compose/compose.yaml up -d db-migrate`，确认 Flyway 到 V017。
3. 先用导入脚本 dry-run：

   ```sh
   docker compose --profile core -f deployments/compose/compose.yaml exec api \
     python /app/scripts/migrate_sqlite_to_postgres.py \
     --source /app/data/ipx.db \
     --target-url "$IPX_MIGRATION_DATABASE_URL"
   ```

4. 确认源租户 slug 无冲突、目标外键与角色权限均可导入后，加 `--apply`。脚本会在 SQLite 同目录创建 `.pre-postgres.bak` 备份，使用事务导入；不清空任何目标表。
5. 在 Compose 中将 API、MCP Server、Feishu Worker、Approval Worker、Agent Worker、Workflow Worker 的 `IPX_DATABASE_URL` 统一指向 `postgresql://ipx_app:...@postgres:5432/ipx`，并让它们等待 `db-migrate` 成功后启动。
6. 验证登录、租户 A/B 隔离、知识库/文档、Agent 执行、审批、飞书回调、DAG 工作流；再从应用表计数确认导入数量。确认备份和索引重建策略后，才决定是否归档旧 SQLite 卷。

## 不在统一范围内

- Temporal 自身的 PostgreSQL persistence database 是 Temporal 内部状态库，与 IPX 业务 PostgreSQL 分开；不是第二套 IPX 业务数据库。
- RustFS、Qdrant、Elasticsearch、Redis 和消息系统继续各自存储对象、派生索引、缓存和事件。业务权限、租户关系和任务状态的权威仍在 IPX PostgreSQL。
