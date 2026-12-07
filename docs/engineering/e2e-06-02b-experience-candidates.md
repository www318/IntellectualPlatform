# E2E-06-02b：经验候选落库与人工晋升

> 前置：`ea257d6`（E2E-06-02a 规则提取）、`30204f6`（V141 证据层）。
> 数据库：V141 → **V142**（`V142__experience_candidates.sql`）。
> 本阶段只写**候选**，不自动生效。

## 1. 目标

把规则产出的 `Lesson` 变成可治理的候选行：`memory_candidates.status='pending'`。
审批与晋升仍走现有 `decide_memory_candidate` → `agent_memories` 路径，不新建第二套
Memory 系统、不新增审批模型。

## 2. 数据模型（V142，双目录同步）

| 变更 | 目的 |
| --- | --- |
| `memory_candidates.kind` 词表增加 `experience / failure / constraint / procedure` | 经验类型不再被塞进 `project`/`reference` 之类的旧词表 |
| 新增 `project_id`、`source_session_id`、`scope`（`user/agent/project/tenant`） | 项目级经验有作用域可放，不被记成某个人的偏好 |
| 新增索引 `(tenant_id, project_id, status, created_at DESC)` | 按项目审阅候选 |
| `agent_memories.kind` 同步扩词表 | 审批通过后晋升不会撞旧 CHECK 约束 |

全部是加列 / 扩词表，旧数据与旧取值不变。

## 3. 落库契约

| Lesson 类型 | `memory_candidates.kind` |
| --- | --- |
| `success_path` | `experience` |
| `failure_cause` | `failure` |
| `recovery_method` | `procedure` |
| `constraint_candidate` | `constraint` |
| `procedure_candidate` | `procedure` |

| 字段 | 取值 |
| --- | --- |
| `user_id` | 事件的 `actor_user_id`（必须有归属人才能被审批） |
| `status` | `pending`（本模块从不 approve） |
| `extractor` | `experience-rules-v1` |
| `dedupe_hash` | 规则的 `Lesson.fingerprint`（`UNIQUE(tenant_id, dedupe_hash)`） |
| `scope` | 有 project/session 时为 `project`，否则 `user` |
| `confidence` | 规则置信度（0.60–0.95） |
| `content` | `标题：说明`，上限 2000 字符 |

没有 actor 的经验**不落候选**，只保留在 `experience_events` 证据层——候选必须有
可归属的人来审核，不能凭空产生"系统经验"。

## 4. 实现

| 位置 | 变更 |
| --- | --- |
| `deployments/postgres/migrations/V142__experience_candidates.sql` + Java 副本 | 上述 schema 扩展 |
| `services/experience/candidates.py` | `persist_lessons` / `extract_and_persist` / 只读 CLI（`--apply` 才写库） |
| `services/experience/rules.py` | `Lesson` 增加 `actor_user_id`，由事件带入 |
| `services/experience/extraction.py` | 只读加载时带上 `actor_user_id` |
| `services/api/database.py` | `REQUIRED_SCHEMA_VERSION = 142` |
| `tests/test_experience_candidates.py` | 4 个用例：落库、幂等、无归属跳过、审批晋升 |

## 5. 实机验收

真实租户 `245e2d1a-…`（包含 E2E-06-01a 与 E2E-04b-GUI-02 的真实事件）：

```text
事件 13 → 经验 12 → 写入候选 12（inserted=12, duplicates=0, skipped_no_owner=0）
```

候选分布（全部 `pending` / `scope=project` / `extractor=experience-rules-v1`）：

| kind | 条数 | 示例 |
| --- | --- | --- |
| `experience` | 7 | 受控 Apply 成功条件、本地 CI 通过判据、受控合并成功、审查未发现问题 |
| `constraint` | 3 | 未合并分支必须保留（0.95）、已合并 Worktree 的清理方式 |
| `procedure` | 2 | 受控交付操作流程、未提交 Apply 的回滚方法 |

幂等重放：

```text
第二次 --apply：inserted=0, duplicates=12
```

人工晋升（真实调用现有治理入口）：

```text
candidate c95abceb（procedure，受控交付操作流程）
→ decide_memory_candidate(approve=True, note="E2E-06-02b 实机验收：人工审核通过")
→ status=approved, promoted_memory_id=8fe32e7a
→ agent_memories: kind=procedure, status=active
```

这验证了 V142 的两半都成立：候选能写入新词表，**晋升路径也能真正落地**，
而候选本身在审批前不会进入任何注入通道。

## 6. 安全与治理

| 风险 | 处理 |
| --- | --- |
| 候选自动生效 | 本模块只写 `pending`；晋升必须显式 `approve` |
| 无主经验污染记忆 | 缺 `actor_user_id` 直接跳过，只留证据层 |
| 重复提取 | `dedupe_hash = fingerprint` + `UNIQUE(tenant_id, dedupe_hash)` |
| 跨租户 | 连接设置 `app.tenant_id`，候选表 RLS |
| 内容注入 | 候选内容来自规则模板，不包含原始 Prompt/Diff；未来 LLM 归纳只能改写措辞 |
| 权限放大 | 候选不携带任何工具/审批语义 |

## 7. 回归

```bash
python3 -m pytest tests/test_experience_candidates.py tests/test_experience_extraction.py \
                 tests/test_experience_events.py tests/test_memory_governance.py \
                 tests/test_memory_governance_api.py tests/test_memory_pipeline.py \
                 tests/test_agent_memory.py tests/test_schema_version.py -q   # 53 passed
python3 -m pytest tests/change_review tests/test_change_review_delivery_*.py \
                 tests/test_contracts.py -q                                   # 215 passed
python3 scripts/check_migration_integrity.py   # 需随提交入库后通过
```

## 8. 遗留

1. **Skill Candidate 延后到 06-05**（已与用户确认）：`skill_candidates` 是 run 级
   （`run_id NOT NULL` + `UNIQUE(tenant, run_id)`），把会话级流程硬塞进去会破坏
   Learning Loop v1 的不变量。procedure 经验当前以 `kind='procedure'` 的 Memory
   候选存在，06-05 再决定 Skill 的映射与版本化。
2. **没有调度**：目前只有 CLI；事件驱动或周期任务留给 06-03（治理）一起接。
3. **没有 UI**：候选列表与审批入口复用现有治理页面，Desktop 的 Memory 治理视图
   在 06-03 补齐。
4. 真实租户里已有一条 `approved` 的 procedure 记忆，属于本次验收产物；06-03 的
   撤销/失效路径需要能覆盖它。
