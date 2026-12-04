# Reviewer B3-04 开始前审计（2026-12-04）

结论先行：
1. **最新迁移仍是 V110**（`V110__reviewer_llm_executions.sql`，与
   `REQUIRED_SCHEMA_VERSION = 110` 一致），B3-04 新迁移编号 **V111**。
2. 冲突链路已有确定性地基（V104 检测 + 建议式 resolver），但**没有**
   冲突裁决的专用存储与裁决引擎——V104 的 `resolution` 列只是检测期
   写死的建议文案，不能承载 B3-04 的追加式裁决产物。
3. B3-03 的 PROPOSED 建议是只读输入；B3-04 **不写、不改**
   `change_review_decisions` 任何行，裁决产物进独立新表。
   Reviewer 建议 / 冲突裁决 / 最终验证三层分别保留。

## 1. 迁移版本

| 位置 | 最新文件 |
| --- | --- |
| `deployments/postgres/migrations/` | `V110__reviewer_llm_executions.sql` |
| `services/identity-java/.../db/migration/` | 镜像一致 |

B3-03 时的「并行轨道会推进版本」预警本轮未触发：V110 之后无新迁移。
仍按惯例不假设——编码前实测，V111 编号安全。

## 2. 冲突链路现状（V104 + `services/change_review/conflict/`）

| 模块 | 职责 | B3-04 评估 |
| --- | --- | --- |
| `models.py` | `ConflictGroup/ConflictMember`；`CONFLICT_TYPES` 五值：DUPLICATE / SEVERITY_CONFLICT / VERDICT_CONFLICT / EVIDENCE_CONFLICT / CATEGORY_CONFLICT | 词表沿用，不扩展 |
| `matcher.py` | `title_similarity`（词面 Jaccard）、`categories_differ`、`severity_gap`、`evidence_conflict`（引文不同）、`verdict_conflict`（VALID↔INVALID） | 基础信号可复用；语义相似度/证据交叉验证**缺**——B3-04-02 补 |
| `normalizer.py` | `normalize_location` / `intervals_overlap` | 复用（位置重叠信号） |
| `detector.py` | Union-Fist 聚簇（canonical_key 或 位置重叠 + 标题相似 ≥0.5）→ 簇内派生最多 5 类冲突组；lead/member/disputed 角色 | **不动**（检测语义稳定）；B3-04 消费其产物 |
| `resolver.py` | 确定性**建议**：DUPLICATE→merge/resolved，其余→needs_review/open | **不是**裁决引擎（注释明确「不做语义裁决」）；B3-04-03 新建真正的 Conflict Resolver，不覆盖此文件 |
| `persistence.py` | `persist_groups` / `load_groups`（dict 形态，含 members/role） | 直接复用 `load_groups` 作为上下文数据源 |

V104 表结构要点：
- `change_review_conflict_groups`：`resolution VARCHAR(32)` /
  `resolution_reason` / `resolved_at` —— 检测期写入的建议文案，
  **不承载**追加式裁决历史；B3-04 不回写这些列（避免覆盖检测产物）。
- `change_review_conflict_members`：`role` ∈ lead/member/disputed，
  `UNIQUE(tenant_id, conflict_group_id, finding_id)`。
- 同一对 Finding 可同时在 DUPLICATE 与 SEVERITY_CONFLICT 组——
  **每个组独立裁决、独立留痕**，不合并。

## 3. Decision Persistence 现状（V105 + V110）

| 接口 | 现状 | B3-04 评估 |
| --- | --- | --- |
| `create_decision` | 写 `change_review_decisions`；**无 `stage` 参数**，V110 列默认 `'PROPOSED'` | B3-04 **不调用**（见 §4 边界）；B3-05 需补 stage 参数 |
| `get_decisions` | 按 session/run/finding 查询 | 可读 |
| `append_human_decision` | 追加 `change_review_human_decisions`（HUMAN_ACTIONS：OVERRIDE/CONFIRM/REJECT/ESCALATE/NOTE）；不改写 Decision 行 | **复用**作为 B3-04-06 人工介入通道 |
| `get_decision_history` | Decision + 全部人工历史 | 复用 |
| `reviewer/persistence.get_proposed_decisions` | 读 `stage='PROPOSED'` 建议（verdict/confidence/rationale/sequence） | B3-04 的只读输入 ✅ |
| `reviewer/persistence.mark_succeeded` | 写 PROPOSED + `reviewer_execution_id`（部分唯一索引防重） | 只读引用其行 id，不改写 |

三层存储现状：

| 层 | 载体 | 状态 |
| --- | --- | --- |
| PROPOSED（B3-03 模型建议） | `change_review_decisions.stage='PROPOSED'` | ✅ 已有 |
| 冲突裁决（B3-04） | **无专用存储** | ❌ → V111 新表 |
| VALIDATED（B3-05） | `stage='VALIDATED'`（列已就位，尚无写入方） | 留待 B3-05 |
| HUMAN | `change_review_human_decisions` | ✅ 已有 |

## 4. Reviewer Engine 边界确认（B3-03）

- `run_reviewer_execution` → 只产 PROPOSED；`_finalize_run` 只统计
  CONFIRMED/REJECTED/NEEDS_HUMAN 计数，**不触碰冲突组** ✅。
- `ReviewerDecisionRun` 有 `decision_run_id / session_id /
  context_fingerprint / context_snapshot`（冻结快照）——B3-04 的证据
  真实性校验直接复用 `decode_stored_snapshot` + `evidence_ref_id` 同源
  合成规则（`{finding_id}#e{index}`），不重新发明 ID。
- **禁止事项确认**：B3-04 全程不 UPDATE/DELETE
  `change_review_decisions`、`change_review_reviewer_executions`、
  `change_review_findings` 的任何行。冲突裁决是**第三份独立产物**，
  审计回放时三份（建议/裁决/验证）+ 人工历史各自完整。

## 5. 缺口与 V111 方案

缺口：
1. 无冲突裁决存储（追加式、按组、带证据引用与幂等键）；
2. 无统一的「冲突上下文」模型（Conflict Group + Finding + PROPOSED
   建议 + 证据 + 匹配信号散落各处）；
3. 匹配信号只有词面相似/位置重叠，缺语义相似度细化与证据交叉验证；
4. 无人工复核队列 / 复核包（NEEDS_HUMAN 只是一个 verdict 值）。

V111（纯增量，两张新表）：

```sql
change_review_conflict_resolutions
  id, tenant_id, session_id, decision_run_id,
  conflict_group_id, conflict_type,
  resolution VARCHAR(32)      -- duplicate_merged / severity_adopted /
                              -- evidence_arbitrated / needs_human
  status VARCHAR(16)          -- RESOLVED / NEEDS_HUMAN
  canonical_finding_id, rationale TEXT,
  evidence_snapshot JSONB,    -- 引用的证据（evidenceId + quote + 状态）
  resolver_version VARCHAR(32),
  request_hash CHAR(64),      -- 幂等键：run+group+成员内容+建议+版本
  created_at ...
  UNIQUE(tenant_id, id)
  UNIQUE(tenant_id, request_hash)   -- 同输入幂等复用，并发防重

change_review_conflict_resolution_members
  id, tenant_id, resolution_id → resolutions(tenant_id,id),
  finding_id, suggested_verdict   -- DecisionType 五枚举 or NULL
  suggested_severity              -- or NULL
  reason TEXT
```

幂等语义（对齐 B3-03 风格）：
- 同 `request_hash` 重复执行 → 复用既有裁决行，不重复写；
- 同组不同输入（PROPOSED 变化/成员变化/版本变化）→ 新 `request_hash`，
  **追加**新裁决行，旧行保留（历史不覆盖）；
- 并发插入同 hash → 唯一索引兜底，输家重读复用；
- 无长时间 RUNNING 态（纯函数 + 写入），无恢复点问题。

## 6. 决策策略边界（B3-04-04）

- `suggested_verdict` 只用 B3-01 `DecisionType` 五枚举，不扩展。
- 确定性映射（诚实原则——不能证明 ≠ 证伪）：
  - DUPLICATE 组：确定性选 canonical（证据状态 → 严重度 → 跨 Agent
    佐证 → Reviewer confidence → finding_id 平局定序）；非 canonical →
    `DUPLICATE`；canonical 保留 Reviewer 建议，缺省按证据 VALID→
    `CONFIRMED` / 否则 `NEEDS_HUMAN`；
  - SEVERITY_CONFLICT：唯一 VALID 证据方的严重度胜出
    （`severity_adopted`）；证据不对称不足 → `needs_human`，
    **不**默认取最高严重度（那是语义判断）；
  - VERDICT/EVIDENCE_CONFLICT：证据不对称可裁决（VALID 方保留建议 /
    INVALID 方 → `INSUFFICIENT_EVIDENCE`）；对称 → `needs_human`；
  - CATEGORY_CONFLICT / 未识别 → `needs_human`；
  - `REJECTED` 不由 Resolver 产出（证伪是语义判断），保留 Reviewer /
    人工的 REJECTED 建议原样传递。
- 同一对 Finding 的多个冲突组各自独立裁决（字段范围互不覆盖：
  DUPLICATE 定 verdict、SEVERITY 定 severity），B3-05 负责合并。

## 7. 人工介入通道（B3-04-06）

复用 `append_human_decision`（追加式、不改写 Decision 行）：
- NEEDS_HUMAN 裁决行的成员 PROPOSED decision 可被人工
  OVERRIDE/CONFIRM/REJECT/ESCALATE/NOTE；
- 人工动作写 `change_review_human_decisions`（独立表），
  满足「Reviewer 输出不被修改」约束；
- 新增：人工复核队列（列出 status=NEEDS_HUMAN 且无人工记录的裁决）+
  复核包（冲突上下文 + 建议 + 证据 + 信号一次性给全）。

## 8. 测试验收要点（B3-04-07）

幂等（同输入复用/异输入追加）、并发（唯一索引防重）、租户隔离（RLS）、
证据真实性（引用必须存在于冻结快照的 evidenceId 集合）、
PROPOSED 行不被修改（前后快照对比）、多组冲突独立留痕、
NEEDS_HUMAN 人工闭环（队列→复核包→人工动作→历史查询）。

## 9. 明确不做

Decision Validator 与 VALIDATED 写入（B3-05）、HTTP API（B3-06）、
Desktop（B3-07）、LLM 参与冲突裁决（本轮全确定性，语义裁决留给
Reviewer 建议 + 人工）、service.py 管线整体接线（入口函数先行，
管线编排归 B3-05/06）。
