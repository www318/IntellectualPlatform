# E2E-05d：受控 Commit / CI 门禁 / Merge 验收记录

> 环境：本地 Docker Compose（edge `:18000`、api、device-gateway、identity、postgres）。
> 数据库 schema：`V138 -> V139`（`V139__delivery_commit_merge.sql`）。
> 输入：E2E-05c 的真实 Apply（会话 `7d592051-fcb2-4114-bbab-be5d19555650`，
> Worktree `05c00000-0000-4000-8000-000000000001`，分支 `ipx/e2e-05c-apply`）。

## 1. 目标

在 05c「受控 Apply」之上补齐交付链路的最后三步，全程由人工授权驱动：

1. **Commit**：把 Apply 写入的文件提交为 Worktree commit（设备端受控 git，
   不经过 shell）；
2. **CI 门禁**：本地受控校验——commit 后服务端通过设备只读工具逐文件比对
   HEAD 内容 SHA-256 与 Apply 计划的 `afterSha256`，merge 必须引用一条
   `verified` 记录；
3. **Merge**：目标分支由请求显式指定，设备端复核目标 checkout 干净、当前
   分支一致后执行 `git merge --no-ff`；冲突时设备端自动 abort。

不 push 远端、不触发外部 CI（GitHub Actions 语义留给后续迭代）；
Worktree cleanup 与失败恢复留给 E2E-05e。

## 2. 实现

| 位置 | 变更 |
| --- | --- |
| `desktop/runtime/src/tools.rs` | 新增 `local_git_commit` / `local_git_merge` 设备工具：git 参数数组执行、逐路径 files_scope 写检查、拒绝 `.git`、`expected_head` 校验、已有暂存拒绝、合并冲突自动 abort；能力列表同步 |
| `desktop/runtime/src/client.rs` | scoped 分发改传完整 execution_context（git 工具需要 git_root） |
| `deployments/postgres/migrations/V139__delivery_commit_merge.sql` | `change_review_delivery_commits` / `..._ci_runs` / `..._merges`（追加式、幂等、RLS） |
| `services/change_review/delivery/commit.py` | commit / ci / merge 服务层：授权链复检、门禁指纹复核、幂等、base_commit 回写 |
| `services/change_review/delivery/repository.py` | 三类记录的行映射与查询 |
| `services/api/change_review_contracts.py` | DeliveryCommit/Ci/Merge 契约 |
| `services/api/routers/change_review_sessions.py` | 新增 4 个端点 |
| `services/api/database.py` | REQUIRED_SCHEMA_VERSION 139 |
| `contracts/openapi/ipx-api-v1.json` / `ipx-api.d.ts` | 重新导出（399 paths） |

新增端点：

| 方法 | 路径 |
| --- | --- |
| POST | `/api/change-reviews/sessions/{sid}/delivery-commit` |
| POST | `/api/change-reviews/sessions/{sid}/delivery-ci` |
| POST | `/api/change-reviews/sessions/{sid}/delivery-merge` |
| GET | `/api/change-reviews/sessions/{sid}/delivery-commits` |

设备能力：`device_capabilities` 为该设备追加 `local_git_commit` /
`local_git_merge`；运行时配置 `local-runtime.json` 同步声明。

## 3. 执行契约

**Commit**（`POST .../delivery-commit {applyId, message}`）：

1. Apply 必须 `status='applied'` 且属于当前会话；
2. Apply 的授权必须仍是**最新放行记录**且门禁指纹未漂移（授权后新增
   Decision 会让 commit 失效，必须重新走授权 → Apply → Commit）；
3. 设备端校验 `expected_head == HEAD`、逐路径 files_scope 写检查、拒绝 `.git`
   路径与已有暂存内容；
4. 成功后回写 `agent_worktrees.base_commit = commit_hash`，让后续受控设备
   调用的 HEAD 校验继续成立。

**CI**（`POST .../delivery-ci {commitId}`）：逐文件 `local_read_file` →
SHA-256 与 Apply 计划 `afterSha256` 比对；全部一致 → `verified`，否则
`failed`（含每个文件的实际/期望哈希），记录追加式保存。

**Merge**（`POST .../delivery-merge {commitId, targetBranch, message}`）：

1. commit 必须已提交，且最新 CI 记录 `result='verified'`；
2. `targetBranch` 服务端与设备端双重校验（拒绝 `HEAD`、`-flag`、`..`、`.git`）；
3. 设备端在 git_root 校验：已跟踪文件无改动（untracked 不阻断）、当前分支
   等于 targetBranch、worktree 分支 HEAD 等于 commit hash；
4. `git merge --no-ff <branch> -m <message>`；失败立即 `merge --abort` 恢复
   干净 checkout，服务端以 409 留痕。

## 4. 真实验收

设备 `27cacd73-...`（macOS），运行时 `ipx-local-runtime` 重建并重新上线，
声明 15 项能力（含两个新 git 工具）。

验收 Worktree 基线：为避免把验收探针文件带进开发分支，在 `ipx/e2e-05c-apply`
上重建了不含探针的旧基线 `5c48b84`（`9d8ab83` + 反向 05a + 基线标记），
`base_commit` 同步为该提交。

### 4.1 全链路（真实设备 git）

| 步骤 | 结果 |
| --- | --- |
| plan（设备读取） | 5 文件 ready，planHash `8cb32b55…` |
| apply（05b WAIVE 授权） | `a065cee3-…`，`applied=5`，`reused=false`（真实写盘） |
| commit（设备 `local_git_commit`） | `a775ad18afd61df14c5825b22fd2f6a91e6e3385`，parent `5c48b845…`，5 files |
| ci | `verified`，5/5 文件哈希一致 |
| merge（设备 `local_git_merge`） | 目标 `codex/e2e-04b-desktop-orchestration`，headAfter `3314460…` |

开发分支产生真实 merge 提交：

```text
3314460 e2e-05d: merge reviewed delivery from worktree ipx/e2e-05c-apply
Merge: 1eadae9 a775ad1   (--no-ff，双亲)
内容增量：services/api/project_context.py +2（基线标记；05a 五文件净差为零，
与预期一致——这些改动本就在开发分支历史中）
```

### 4.2 安全边界实测

| 场景 | 观测 |
| --- | --- |
| 目标 checkout 有未提交的 05d 代码改动 | 设备拒绝：`target checkout has uncommitted changes; merge refused`（409；stash 后重试成功） |
| planHash 相同的重复 apply | 幂等重放 `reused=true`——同时暴露真实边界：**重放不代表磁盘状态**（worktree 被 reset 后重放不再写盘），失败恢复留给 05e |
| merge 重放 | `reused=true`，返回同一记录，不产生第二次合并 |
| commit 后 worktree 状态 | `status='completed'`，`base_commit=commit_hash` |
| 审计 | `change_review.delivery_commit` / `delivery_ci` / `delivery_merge` 均落 `audit_logs` |
| 数据库 | commits 1 行（committed, 5 files）；ci_runs 1 行（verified, 5 checks）；merges 1 行（merged） |

### 4.3 单元测试

`tests/test_change_review_delivery_commit.py`（mock 设备）覆盖：全链路 +
三段幂等重放、未知 apply 409、无 CI 拒绝合并、CI 篡改失败阻断合并、非法
目标分支拒绝。

## 5. 与 05e 的边界

05d 只做成功路径的 commit / ci / merge。以下留给 E2E-05e：

* Worktree cleanup（删除分支与工作目录、解除绑定）；
* 失败恢复：merge 冲突 / commit 中断 / 设备离线的重试与回滚
  （backup 文件已在 05c 的 `apply_files.backup` 留痕）；
* CI 失败后的重跑语义（当前 commit 内容固定，重跑同结果）。

## 6. 回归

```bash
python3 -m pytest tests/change_review tests/test_change_review_*.py -q   # 241 passed
python3 -m pytest tests/test_schema_version.py tests/test_contracts.py -q # 10 passed
python3 scripts/export_openapi.py --check                                # up to date
npm run api:types:check                                                  # 生成类型一致
cd desktop/runtime && cargo test                                          # 85 passed
```

迁移完整性检查在提交前会因 V139 尚未纳入 Git 报一次预期失败，提交后通过。
