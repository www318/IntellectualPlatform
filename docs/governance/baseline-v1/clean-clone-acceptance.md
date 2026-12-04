# IPX Clean Clone 验收报告（实际执行）

> 结论：**Clean Clone 可复现性验收通过**。这不等于 FREEZE-03 人工审批通过，也不等于 IPX Baseline v1 正式冻结。
> 唯一输入：`origin/main` 的 `d360f73 测试git`。未使用当前工作区文件，未复制开发库，未手工写入 Flyway 历史，未执行 `flyway repair`，未修改迁移或代码。

## 1. 输入与隔离环境

| 项目 | 值 |
| --- | --- |
| Git 基线 | `d360f737bb7e3e67b2b0a0ef17799cf32ad1142c` |
| Clone 目录 | `/tmp/ipx-clean-clone-d360f73`（从 GitHub 远端克隆） |
| Clone HEAD | `d360f73`，`git status --short` 无输出 |
| 原工作区 | `d360f73`，工作区干净，暂存区为空 |
| 迁移文件 | PostgreSQL 目录 126，Java 镜像目录 126，SHA256 不一致 0 |
| 数据库 | 独立容器 `ipx-cc-pg17-r2`，`postgres:17-alpine`，PostgreSQL 17.12，端口 55434 |
| 应用角色 | `ipx_app`，`rolsuper=false`、`rolcanlogin=true`，由 Clone 中的 `deployments/postgres/init/01-create-app-role.sh` 在初始化时创建 |
| Flyway | `flyway/flyway:10.20-alpine`（Flyway 10.20.1），迁移只读挂载自 Clone |
| 开发库 | 未连接、未修改 |
| Git 写操作 | 未执行 |

## 2. 验收流程结果

| 步骤 | 结果 | 判定 |
| --- | --- | --- |
| 1. 从 `origin/main` 克隆并 checkout `d360f73` | HEAD 正确 | 通过 |
| 2. 验证 HEAD 与 Git 状态 | Clone 与原工作区均干净 | 通过 |
| 3. 验证 126 个迁移文件 | 两个目录各 126 | 通过 |
| 4. 验证 Python / Java 迁移一致性 | 126/126 SHA256 一致 | 通过 |
| 5. 创建空 PostgreSQL 17 | 独立卷、独立端口、无历史表 | 通过 |
| 6. Flyway 从空库迁移 | 126 个迁移全部成功，最终 `v134` | 通过 |
| 7. 验证最终版本与历史 | 126 行、rank 1～126、max=134、失败 0 | 通过 |
| 8. 验证 checksum | 与开发库登记值 126/126 一致，不一致 0 | 通过 |
| 9. 验证外键 / 索引 | 复合外键、唯一索引、transport 约束、关键索引全部存在 | 通过 |
| 10. 验证 RLS / FORCE RLS / GRANT | 6 张关键表均为 `t/t`，`ipx_app` 均有 SELECT/INSERT/UPDATE/DELETE | 通过 |
| 11. 核心模块测试 | 336 passed，1 warning，0 failed | 通过 |

## 3. 关键验证数据

Flyway 历史：`126 | 1 | 126 | 134 | 0`（行数 / 最小 rank / 最大 rank / 最大版本 / 失败行数）。

V130～V134 checksum 与开发库一致：

| 版本 | checksum | 结果 |
| --- | --- | --- |
| V130 | 831233024 | 一致 |
| V131 | -221644176 | 一致 |
| V132 | 1807899072 | 一致 |
| V133 | 1268711331 | 一致 |
| V134 | 1621970027 | 一致 |

RLS：`memory_provenance`、`plugin_config_versions`、`plugin_runtime_instances`、`plugin_listings`、`plugin_submissions`、`plugin_reviews` 六张表 `rowsecurity=t` 且 `forcerowsecurity=t`。

外键与约束：`memory_provenance_tenant_id_memory_id_fkey` 引用 `agent_memories(tenant_id, id)`；`uq_agent_memories_tenant_id` 唯一索引存在；`tool_definitions_transport_check` 含 `builtin/mcp/device/plugin`；`uq_plugin_runtime_active` 存在。

Marketplace 公开策略：`tenant_isolation` 的 USING 表达式包含 `(published AND visibility='public')` 分支，已验证存在；其业务边界仍属安全负责人审批项，本次验证不代替审批。

## 4. 测试说明

测试命令在 Clone 目录执行，连接指向隔离实例上的独立测试库 `ipx_test_cc`：

```text
python3 -m pytest tests/test_schema_version.py tests/test_kg13_provenance.py \
  tests/change_review tests/test_a2a_identity_trust.py \
  tests/test_plugin_marketplace_api.py tests/test_plugin_*.py -q
```

- 首次运行：`301 passed, 35 errors`。35 个错误均为沙箱拦截 pytest 临时目录创建（`EEXIST`），不是业务断言失败；原始日志保留。
- 第二次运行：使用独立 `--basetemp`，结果 `336 passed, 1 warning in 117.74s`。唯一 warning 是 pytest 关闭事件循环时的 asyncio `RuntimeError`，不影响测试结果。
- 未为了让测试通过而修改代码、迁移或测试文件。

## 5. 首次失败尝试（保留现场）

第一次在 `ipx-cc-pg17` / 端口 55433 上执行时，V017 失败：

```text
SQL State  : 42704
Message    : ERROR: role "ipx_app" does not exist
```

根因是隔离容器未挂载 `deployments/postgres/init`，导致应用角色未创建；不是迁移 SQL 缺陷。按指示未修复该现场：

- 容器 `ipx-cc-pg17`（55433）与数据卷 `ipx-cc-pgdata17` 保留，含 V001～V016 的部分迁移结果。
- 失败报告：`/tmp/ipx-baseline-freeze/v3/clean-clone-failure-report-V017.md`。
- 重试使用全新容器与数据卷，两者日志并列保留。

## 6. 证据目录

日志：`/tmp/ipx-baseline-freeze/v3/cc-logs-20261204T143000Z/`

- `01-clone.log`、`02-git-verify.log`
- `03-postgres.log`、`03b-postgres-r2.log`
- `05-migrate.log`、`05b-migrate-r2.log`
- `06-history.log`、`06b-history-r2.log`、`07-checksum.log`、`07b-checksum-r2.log`
- `08-verification.log`、`08-verification-r2.log`
- `09-tests.log`（首次，含沙箱临时目录错误）、`09b-tests-r2.log`（336 passed）

## 7. 状态判定

| 维度 | 状态 |
| --- | --- |
| Git 提交完整性 | 已有提交 `d360f73` |
| 迁移静态完整性 | 通过 |
| Clean Clone 可复现性 | **通过** |
| FREEZE-03 人工审批 | 待完成（KG / Plugin / Migration / Security） |
| IPX Baseline v1 正式冻结 | 未批准 |

本报告只确认"全新环境仅凭 `origin/main` 可重建数据库并通过核心验证"。人工审批、Errata 裁决与正式冻结仍需单独完成。
