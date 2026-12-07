# E2E-05e：交付审计与失败恢复验收记录

> 环境：本地 Docker Compose（edge `:18000`、api、device-gateway、identity、postgres）。
> 数据库 schema：`V139 -> V140`（`V140__delivery_recovery_cleanup.sql`）。
> 输入：E2E-05c/05d 的真实交付（会话 `7d592051-...`，Worktree
> `05c00000-0000-4000-8000-000000000001`）与新建的回滚验收会话 `77a07bcc-...`。

## 1. 目标

收口交付链路最后一段：**审计要能发现断链，失败要能真实回滚，Worktree 要能安全释放**。

1. **审计**：把授权 → Apply → Commit → CI → Merge → 恢复/清理串成一条时间线，
   并在服务端记录之间做一致性校验，而不是只罗列单步成功。
2. **失败恢复**：撤销尚未 commit 的 Apply（modified 用备份还原、added 删除），
   还原单个文件；CI 可对同一 commit 真实重跑。
3. **清理**：移除 Worktree 目录并**安全**删除分支；分支未合并时保留并记为
   partial，绝不强删。

## 2. 实现

| 位置 | 变更 |
| --- | --- |
| `desktop/runtime/src/tools.rs` | 新增 `local_delete_file`（受 files_scope `delete_permissions` 控制）、`local_restore_backup`（复用内部 `revert_file`）、`local_git_cleanup`（校验注册关系、拒绝主 checkout、`worktree remove --force` + `branch -d`） |
| `desktop/runtime/src/tools.rs` / `client.rs` | 能力列表扩到 11/18 项；scoped 分发传递完整执行上下文 |
| `deployments/postgres/migrations/V140__delivery_recovery_cleanup.sql` | `change_review_delivery_recoveries`、`change_review_delivery_cleanups`（追加式、幂等、RLS） |
| `services/change_review/delivery/recovery.py` | 审计 / 恢复计划 / 回滚 / 单文件还原 / CI 重跑 / 清理 |
| `services/change_review/delivery/repository.py` | 恢复与清理记录的行映射与查询 |
| `services/change_review/delivery/commit.py` | `run_ci` 支持 `Idempotency-Key`：未提供时每次新建记录，**修复 05d 的 CI 重跑永远返回首次结果的缺陷** |
| `services/change_review/delivery/apply.py` | `load_target` 支持自定义允许状态与错误文案，供清理复用 |
| `services/api/change_review_contracts.py` | 审计、恢复、清理契约 |
| `services/api/routers/change_review_sessions.py` | 新增 4 个端点；CI 端点读取 `Idempotency-Key` |
| `services/api/database.py` | REQUIRED_SCHEMA_VERSION 140 |
| `contracts/openapi/ipx-api-v1.json` / `ipx-api.d.ts` | 重新导出（403 paths） |

新增端点：

| 方法 | 路径 |
| --- | --- |
| GET | `/api/change-reviews/sessions/{sid}/delivery-audit` |
| GET | `/api/change-reviews/sessions/{sid}/delivery-recovery-plan` |
| POST | `/api/change-reviews/sessions/{sid}/delivery-recover` |
| POST | `/api/change-reviews/sessions/{sid}/delivery-cleanup` |

## 3. 审计一致性规则

审计不调用模型、不写库，只在服务端记录之间做确定性校验：

| code | 规则 |
| --- | --- |
| `APPLY_PRESENT` | 会话至少有一条 Apply |
| `COMMIT_BINDS_APPLY` | Commit 引用的 Apply 属于本会话 |
| `COMMIT_FILE_COUNT` | Commit 的文件数与 Apply 计划的文件数一致 |
| `APPLY_NOT_ROLLED_BACK` | 已被回滚的 Apply 不能仍存在 Commit |
| `CI_PRESENT` / `CI_RESULT` | 已提交必须有 CI 记录，且最新结果为 `verified` |
| `CI_MATCHES_APPLY` | CI 校验的期望哈希与 Apply 计划的 `afterSha256` 一致 |
| `MERGE_BINDS_COMMIT` / `MERGE_FOLLOWS_CI` | Merge 引用的 Commit 与 CI 记录都属于本会话且一致 |
| `MERGE_HEAD_MOVED` | 合并后目标分支 HEAD 确实前进 |
| `WORKTREE_BASE_SYNCED` | Worktree `base_commit` 已同步到最新 Commit |

`recoverable` 只对**最新一条且未产生 commit** 的 Apply 提供 `ROLLBACK_APPLY`，
避免旧 Apply 的回滚撤销后续交付。

## 4. 恢复与清理契约

**ROLLBACK_APPLY**（需 `applyId`）：

1. Apply 必须 `status='applied'`、未被 commit 引用、且是会话最新一条；
2. **全量预检**：逐文件读设备内容，modified 必须有 backup 且当前 SHA-256 等于
   `afterSha256`，added 必须存在且内容一致，路径必须在 files_scope 内；
3. 预检任一失败 → 不写入任何文件，记一条 `failed` 恢复记录并返回 409；
4. 执行：modified → `local_restore_backup`，added → `local_delete_file`；
5. 执行后回读校验：modified 必须等于 `beforeSha256`，added 必须不存在；
6. 结果 `recovered` / `partial` / `failed`，逐文件留痕。

**RESTORE_FILE**（需 `applyId` + `path`）：同上预检与回读，只处理一个文件。

**RETRY_CI**（需 `commitId`）：对同一 commit 新建一条校验记录（不幂等），
用于设备瞬时故障或人工修复后重跑；显式传 `Idempotency-Key` 时仍可幂等重放。

**CLEANUP**（需 `worktreeId`）：

1. Worktree 必须在**本会话**有 Apply 或 Commit 记录（防止清理租户内任意目录）；
2. 状态不能是 `running` / `reserved`；
3. 设备执行 `git worktree remove --force`，再 `git branch -d`（未合并会失败）；
4. 目录移除成功但分支未合并 → `partial`，分支保留并返回失败原因。

## 5. 真实验收

设备 `27cacd73-...` 重建运行时后上线，声明 18 项能力（含三个新工具）。

### 5.1 审计（05d 真实交付）

```text
consistent = true
counts = {applies: 2, commits: 1, merges: 1, recoveries: 0, cleanups: 0}
stages = [authorization, apply, apply, commit, ci, merge]
一致性：COMMIT_FILE_COUNT / APPLY_NOT_ROLLED_BACK / CI_RESULT / CI_MATCHES_APPLY
        / MERGE_FOLLOWS_CI / MERGE_HEAD_MOVED / WORKTREE_BASE_SYNCED 全部 ok
recoverable = [CLEANUP_WORKTREE]
```

> 首次运行时 `recoverable` 错误地给出了 `ROLLBACK_APPLY`（指向 05c 的旧 Apply），
> 暴露出“旧 Apply 回滚会撤销后续交付”的真实风险；已收敛为只建议最新且未提交的
> Apply，并在服务层加了同样的拦截。

### 5.2 清理已合并 Worktree

```text
POST delivery-cleanup {worktreeId: 05c00000-...-000000000001}
→ status=removed, pathRemoved=true, branchRemoved=true
磁盘：目录消失；git branch --list ipx/e2e-05c-apply 为空；git worktree list 不再包含
Worktree：status=removed
```

### 5.3 回滚未提交的 Apply（modified + added）

新建 Worktree `05e00000-...-000000000002`（基于 HEAD `14cbac0`），会话
`77a07bcc-...`，真实 Digest 含两个文件：

| 文件 | 类型 |
| --- | --- |
| `services/change_review/delivery/exceptions.py` | modified（+2） |
| `services/change_review/delivery/e2e-05e-probe.md` | added（+1） |

```text
plan: 2 ready；apply: d3cfe141-... applied
写入后：probe.md 存在；exceptions.py 末尾出现 "# e2e-05e rollback probe"
rollback → status=recovered
  probe.md            deleted
  exceptions.py       reverted（beforeSha256 = c7130c00...）
回滚后：probe.md 不存在；exceptions.py 恢复；git status 完全干净
```

### 5.4 未合并分支的清理（partial）

额外在 `ipx/e2e-05e-unmerged` 上提交一个未合并 commit（`bde5046`）后清理：

```text
status=partial, pathRemoved=true, branchRemoved=false
branchError = "git branch failed: error: the branch 'ipx/e2e-05e-unmerged' is not fully merged"
磁盘：目录消失；git branch --list ipx/e2e-05e-unmerged 仍为 1
```

**行为符合预期：目录被释放，未合并分支保留，不存在数据丢失路径。**

### 5.5 其他观测

| 项 | 观测 |
| --- | --- |
| 回滚幂等重放 | 同请求返回同一恢复记录（`reused=true`），重复回滚被拒绝 |
| 已提交 Apply 回滚 | 409「已提交为 commit，不能用备份回滚；请使用 git revert」 |
| 内容被人工改动后回滚 | 预检 `CONTENT_CHANGED`，409，且未写入任何文件 |
| CI 重跑 | 首次失败记录与重跑记录 id 不同；修复内容后重跑变 `verified` |
| 审计日志 | `delivery_rollback_apply` / `delivery_cleanup` 均落 `audit_logs` |
| 数据库 | `recoveries` 1 行 recovered（2 文件）；`cleanups` 3 行（2 removed + 1 partial） |

## 6. 已知边界

1. **backup 存于系统临时目录**（`/tmp/ipx-file-history/<root-hash>`）：系统清理
   后旧 Apply 无法自动回滚，预检会报 `NO_BACKUP` 并拒绝，不会写入半成品。
2. 回滚只覆盖**未提交**的 Apply；已提交的交付必须走 `git revert`。
3. 未合并分支清理后保留分支，需要人工决定合并还是删除（本阶段不强删）。
4. 不做远端 push、不触发 GitHub Actions；CI 仍是本地受控校验。
5. 清理只删目录与分支，不删除 `agent_worktrees` 行（保留 `removed` 作为审计证据）。

## 7. 回归

```bash
python3 -m pytest tests/change_review tests/test_change_review_*.py -q   # 250 passed
python3 -m pytest tests/test_schema_version.py tests/test_contracts.py -q # 10 passed
python3 scripts/export_openapi.py --check                                # up to date
npm run api:types:check                                                  # 生成类型一致
cd desktop && npm run typecheck                                          # tsc 通过
cd desktop/runtime && cargo test                                          # 87 passed
```

迁移完整性检查在提交前会因 V140 尚未纳入 Git 报一次预期失败，提交后通过。
