# E2E-06-02a：规则优先的经验提取

> 验收对象：`30204f6`（E2E-06-01a 证据层）+ `6822842`（E2E-04b-GUI-02 闭环验收）
> 的**真实事件**。
> 本阶段只读：不写候选表、不调模型、不新增数据库表。

## 1. 目标与边界

把 `experience_events` 里的**已发生事实**归纳成可追溯的经验候选（`Lesson`），为
06-02b 的候选持久化与 06-03 的治理准备输入。

| 做什么 | 不做什么 |
| --- | --- |
| 用确定性规则判断成功 / 失败 / 恢复 / 约束 / 流程 | 不让模型决定"事实是否成立" |
| 每条结论带来源去重键、计数证据与指纹 | 不读 Prompt、Diff、文件内容与绝对路径 |
| 输出稳定、可复算、可重放 | 不生成任何权限语义（工具授权、审批规则） |

原则与用户任务书一致：**规则优先、来源可追溯、候选不自动生效、失败经验同样保留**。
需要"措辞归纳"的复杂经验留到后续阶段，且 LLM 只能改措辞、不能改结论。

## 2. 实现

| 位置 | 变更 |
| --- | --- |
| `services/experience/rules.py` | 五类确定性规则 + `Lesson` 契约（指纹、来源、证据） |
| `services/experience/extraction.py` | 只读加载 `experience_events`、按 session 聚合、提供 `--tenant` 只读 CLI |
| `tests/test_experience_extraction.py` | 10 个用例：五类规则、互斥终态取值、跨会话隔离、确定性、真实落库回读 |

没有改动任何现有端点、表结构或状态机。

## 3. 规则矩阵

| 输入（终态事件） | 输出类型 | 判定要点 | 置信度 |
| --- | --- | --- | --- |
| `delivery.applied` | `success_path` | 文件数与 applied 计数；前提是授权最新且指纹未漂移 | 0.85 |
| `delivery.apply_failed` | `failure_cause` | failed 计数（hunk 不匹配 / 内容变化 / scope 拒绝） | 0.95 |
| `delivery.committed` 且 `parent_matches_expected=false` | `failure_cause` | 基线漂移 | 0.90 |
| `delivery.ci_failed` | `failure_cause` | checks / failed 计数，Merge 被拒绝 | 0.95 |
| `delivery.ci_verified` | `success_path` | 逐文件哈希一致才允许 Merge | 0.90 |
| `delivery.merged` | `success_path` | `--no-ff` 合并到的目标分支与来源分支 | 0.90 |
| Apply → Commit → CI → Merge 全链 | `procedure_candidate` | 七步操作流程，引用四条证据 | 0.85 |
| `delivery.recovery_succeeded` | `recovery_method` | modified 还原 + added 删除 + 回读校验 | 0.90 |
| `delivery.recovery_*` 且 `blocked=true` | `constraint_candidate` | 预检条件与冲突代码 | 0.95 |
| `delivery.recovery_partial/failed`（非 blocked） | `failure_cause` | 未通过回读校验的文件数 | 0.90 |
| `delivery.cleanup_completed` | `constraint_candidate` | 已合并时目录+分支都可释放 | 0.90 |
| `delivery.cleanup_partial` | `constraint_candidate` | **未合并分支必须保留** | 0.95 |
| `delivery.cleanup_failed` | `failure_cause` | 目录移除未确认 | 0.90 |
| `review.completed` 且 `findings=0` | `success_path` | 明确写出"不等于代码正确"，置信度压低 | 0.60 |
| `review.completed` 且有 CRITICAL/HIGH | `failure_cause` | 阻断级 Finding 不许交付 | 0.90 |
| `review.completed` 且只有低级别 Finding | `success_path` | 非阻断问题 | 0.70 |
| `review.failed` | `failure_cause` | 会话不能作为交付依据 | 0.95 |

互斥终态取**时间最新的一条**：同一链路先失败后通过的 CI 只产出"通过"结论，重跑
不会让旧失败复活。

## 4. Lesson 契约

```json
{
  "kind": "constraint_candidate",
  "title": "未合并分支必须保留",
  "detail": "目录可以移除，但未合并分支不得强制删除；清理结果记为 partial 并保留失败原因",
  "confidence": 0.95,
  "session_id": "0f03a1c0-…",
  "sources": ["delivery_cleanup:a752f05c-…:delivery.cleanup_partial"],
  "evidence": {"path_removed": true, "branch_removed": false},
  "fingerprint": "c0f53605…"
}
```

* `sources` 是 `experience_events.dedupe_key`，可逐条回查证据行；
* `evidence` 只放计数、分支名、状态与冲突代码；
* `fingerprint = sha256(kind + title + sorted(sources) + session)`，同一批事件重复提取
  必须得到相同指纹，供 06-02b 幂等落库。

没有 `fingerprint` 之外的时间戳，也没有随机量——同一输入输出逐字稳定。

## 5. 真实数据只读检查

对本地真实租户（`245e2d1a-…`，含 E2E-06-01a 真实验收与 E2E-04b-GUI-02 闭环）：

```bash
IPX_DATABASE_URL=postgresql://ipx_app:***@127.0.0.1:55432/ipx \
python3 -m services.experience.extraction \
  --tenant 245e2d1a-5e79-4405-8655-0cf77ac81067 --limit 200
```

结果：**13 条事件 → 12 条经验**（3 个会话，未跨会话混算）：

| 类型 | 条数 | 示例 |
| --- | --- | --- |
| `success_path` | 7 | 受控 Apply 成功条件 / 本地 CI 通过判据 / 受控合并成功 / 审查未发现问题 |
| `constraint_candidate` | 3 | 未合并分支必须保留（0.95）、已合并 Worktree 的清理方式 |
| `procedure_candidate` | 1 | 受控交付操作流程（引用 apply/commit/ci/merge 四条证据） |
| `recovery_method` | 1 | 未提交 Apply 的回滚方法 |

其中一条真实输出：

```text
success_path | 受控合并成功 | 0.90
detail: 使用 --no-ff 把 ipx/e2e-04b-02-delivery 合并到 ipx/e2e-04b-02-target；
        合并前必须引用一条 verified 的 CI 记录
sources: delivery_ci_run:8ce743c4…, delivery_commit:6715641d…, delivery_merge:dbc27735…
```

这三条会话分别对应：E2E-06-01a 的 Apply→Commit→CI→Cleanup、回滚验收、以及
E2E-04b-GUI-02 的真实闭环——**规则在真实数据上不需要任何人工调参即可给出可读结论**。

## 6. 安全

| 风险 | 处理 |
| --- | --- |
| 持久化 Prompt Injection | 规则只读白名单字段（状态/计数/分支/代码），`prompt`/`diff`/`content` 永不进入结论；测试断言注入串不会出现在 detail |
| 模型输出冒充事实 | 本阶段完全不调模型；结论可由规则复算 |
| 跨租户 | 只读查询带 `tenant_id`，连接设置 `app.tenant_id`，受 RLS 约束 |
| 候选自动生效 | 本阶段不写任何表，`Lesson` 只是内存结构 |
| 权限放大 | 规则不生成任何 tool/审批语义 |

## 7. 测试与回归

```bash
python3 -m pytest tests/test_experience_extraction.py -q                 # 10 passed
python3 -m pytest tests/test_experience_extraction.py \
                 tests/test_experience_events.py \
                 tests/test_change_review_delivery_*.py \
                 tests/test_schema_version.py -q                         # 56 passed
```

## 8. 遗留

1. **持久化未做**：`Lesson` 只存在于内存；`memory_candidates` / `skill_candidates`
   的落库、去重与状态机属于 E2E-06-02b。
2. **未接入调度**：当前只有只读 CLI；周期扫描或事件驱动触发留给 06-02b 与 06-03。
3. **LLM 归纳未启用**：复杂经验（多链路共性）需要 LLM 汇总措辞，但必须建立在
   06-03 的候选治理之上，且不允许改变结论类型与置信度上限。
4. **Team Run 事件仍未采集**：本阶段规则只覆盖 Review 与 Delivery；Team 终态采集
   属于 06-01b 的剩余部分，规则层已为它预留 `review/team` 之外的扩展点。
