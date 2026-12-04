# 数据库迁移治理

并行工作流同时改迁移是 IPX 目前最容易造成不可逆损坏的地方：版本号撞车会让
Flyway 应用一份与生产不同的历史，改写已应用的迁移会让「已应用」与「磁盘」永久
分叉，而镜像目录不同步会让 Java 身份服务与 Python 服务看到不同的结构。

本文的规则由 `scripts/check_migration_integrity.py` 强制执行，CI 不通过即失败。

## 规则

1. **版本号必须申请，不能自行决定。** 写迁移之前先在
   [database-migration-registry.md](database-migration-registry.md) 登记一行，
   取「磁盘最大版本 + 1」。登记之后其他工作流能看到这个版本已被占用。
2. **版本号全局唯一。** 同一个目录内不允许两个文件共用一个版本号。
3. **双迁移目录必须一致。** `deployments/postgres/migrations` 是源，
   `services/identity-java/src/main/resources/db/migration` 是镜像：文件集合与
   字节内容都要一致。
4. **已提交的历史迁移不可修改、不可删除、不可重编号。** 需要修正就新增迁移。
5. **迁移文件必须纳入 Git。** 未提交的迁移对其他工作流不可见，等于不存在。
6. **`REQUIRED_SCHEMA_VERSION` 必须等于磁盘上的最大版本号。**
7. **数据库结构与迁移历史必须一致。** 已应用的版本必须在磁盘上存在；磁盘上不比
   最大已应用版本更新的迁移必须全部已应用。

## 流程

```
1. 在 database-migration-registry.md 登记版本与归属
2. 写 deployments/postgres/migrations/V<版本>__<描述>.sql
3. 复制到 services/identity-java/src/main/resources/db/migration/
4. 更新 services/api/database.py 的 REQUIRED_SCHEMA_VERSION
5. python scripts/check_migration_integrity.py
6. 提交（迁移文件必须与代码在同一个提交里）
```

## CI 强制检查

`.github/workflows/ci.yml` 在跑测试前后各执行一次：

- 测试前：文件名、版本唯一、双目录一致、`REQUIRED_SCHEMA_VERSION`、Git 纳入与
  历史不可修改。
- 测试后：加上 `--database-url`，对照 `flyway_schema_history` 检查结构与历史
  一致。

## 常见违规与后果

| 违规 | 后果 |
| --- | --- |
| 两个工作流都写 V124 | Flyway 只应用其中一个，另一个结构永远缺失 |
| 改写已应用的 V046 | 测试库与生产库结构分叉，问题无法复现 |
| 只改 PostgreSQL 目录 | Java 身份服务启动时结构不匹配 |
| 迁移未提交 | 其他工作流申请版本时看不到它，直接撞号 |
| 收窄枚举值但不改种子数据 | 每次注册租户都失败，全量测试红 |

最后一行是真实发生过的：某个迁移把 `tool_definitions.transport` 的取值收窄为
`builtin/mcp/plugin`，但 `seed_agent_platform` 仍然插入 `device`，结果所有调用
`register_account` 的测试全部失败。**改约束时必须同时检查种子数据与既有写入路径。**
