# 迁移版本登记表

版本号是全局共享资源：**先登记，再写迁移**。登记的目的是让并行工作流能看到
某个版本已被占用，而不是等两个文件都写完才发现撞号。

规则见 [migration-governance.md](migration-governance.md)。完整性由
`scripts/check_migration_integrity.py` 强制检查。

## 下一个可用版本

取磁盘上的最大版本号 + 1。登记之后这一行就是「已占用」，其他人必须取更大的号。

## 已占用版本

| 版本 | 归属 | 迁移文件 | 状态 |
| --- | --- | --- | --- |
| V134 | （待申请） | — | 可用 |

## 已发布版本

磁盘上已存在的迁移不在上表逐条列出，用下面的命令查看：

```bash
ls deployments/postgres/migrations | sort -V | tail -20
python scripts/check_migration_integrity.py
```

## 登记模板

```markdown
| V135 | <工作流 / 模块> | V135__<描述>.sql | 编写中 |
```

状态取值：`编写中` → `已提交`。提交之后把这一行删掉即可：文件本身已经纳入
Git，不再需要登记表提醒别人。
