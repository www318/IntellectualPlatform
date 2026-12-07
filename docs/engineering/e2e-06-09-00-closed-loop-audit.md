# E2E-06-09-00：双轮闭环只读审计

> 只读审计，不修改业务代码。
> 审计基线：`c06c64e`（E2E-06-08），Schema V147，迁移 139 个。
> 日期：2026-12-06。

## 1. 结论

两条学习闭环的“后半段”（候选 → 发布 → 注入 → 快照 → 观察）都已真实接线，
不需要再造一套机制。缺的是把两轮串起来的可重复验收，以及三个接缝：

1. **经验候选提取没有服务入口**：只有 CLI
   `python3 -m services.experience.candidates --tenant <id> --apply`；
   技能提取已有 `POST /api/learning/candidates/extract`。
2. **本地没有确定性模型客户端**：`get_chat_client()` 依赖真实 provider 链
   （`services/model_gateway/client.py`），Run 级验收需要测试替身或假的
   OpenAI 兼容服务。
3. **没有双轮验收脚本**：单点契约各有测试，但“Task A 产出 → Task B 实际注入”
   的端到端断言尚不存在。

## 2. 链路与证据点

```text
Task A（真实或受控模拟交付）
  delivery.applied / committed / ci_verified / merged
    → outbox_events（事务内 emit，SAVEPOINT 隔离）
    → RabbitMQ → experience_events（worker 幂等落库，dedupe_key 唯一）

  ├─ 技能环
  │   → skill_candidates（POST /learning/candidates/extract）
  │      ≥2 条完整链 = 0.85；1 条 = 0.5（低于发布门槛）
  │   → evaluate（PASS_SCORE = 0.6）
  │   → decision=publish（confidence + preflight + 版本快照）
  │   → skill_definitions / skill_versions（scope=project）
  │
  └─ 经验环
      → memory_candidates（规则提取，pending；当前仅 CLI）
      → POST /api/context/candidates/memories/{id}/decision（approve）
      → agent_memories + context_conventions
         （scope=project, trust_level=low, source_ref=memory:<id>）

Task B（同项目的新 Run）
  → resolve_capabilities(project_id)        # 技能按 project 过滤
     → agent_runs.capability_snapshot_json.skills[]
  → build_context(project_id)               # 项目经验常驻注入
     → context_snapshots / context_snapshot_items(item_ref=convention id)
  → agent_runs.status / model_usage / agent_run_steps
     → GET /api/skills/effectiveness、/runs（观察值，不做因果归因）
```

| 证据 | 存放位置 | 能回答什么 |
| --- | --- | --- |
| 交付事件 | `experience_events`（`dedupe_key` 唯一） | 候选来自哪些真实链路 |
| 候选来源 | `skill_candidate_sources` | 多个 Run / 会话共同贡献一个候选 |
| 发布结果 | `skill_candidates.published_skill_id / published_version_id` | 候选发布成了哪个技能版本 |
| 技能注入 | `agent_runs.capability_snapshot_json.skills[]` | Task B 曝光了哪个技能版本 |
| 经验注入 | `context_snapshot_items.item_ref` | Task B 实际用了哪条经验（convention id） |
| 运行结果 | `agent_runs.status`、`model_usage`、`agent_run_steps` | 06-07 的观察指标 |

## 3. 能力矩阵

图例：`EXISTING` 已实现且接线 / `PARTIAL` 实现不全 / `MISSING` 缺失。

| 能力 | 判定 | 证据 |
| --- | --- | --- |
| 交付终态写经验事件 | EXISTING | `services/experience/publisher.py:121`；`services/change_review/delivery/commit.py:476` |
| 事件消费落证据 | EXISTING | `services/ingestion_worker/experience_jobs.py:33`（幂等） |
| 经验规则提取 | EXISTING | `services/experience/extraction.py:25`、`rules.py` |
| 经验候选持久化 | **PARTIAL** | `services/experience/candidates.py:92`，仅 CLI，无 API/worker |
| 经验审批 → 项目注入 | EXISTING | `services/api/memory_governance.py:456`（`trust_level=low`） |
| 项目级经验可见性 | EXISTING | `services/context_engine/bundle.py:312`（project 严格匹配） |
| 经验注入留痕 | EXISTING | `services/api/routers/agent.py:2073`、`services/context_engine/snapshots.py:224` |
| 技能候选提取（多来源） | EXISTING | `services/skill_learning/extraction.py:167`；`routers/learning.py:71` |
| 技能评测 / 发布门禁 | EXISTING | `services/agent_runtime/learning.py:185`；`routers/learning.py:188` |
| 发布为新版本 | EXISTING | `routers/learning.py:208-228` |
| 技能项目作用域 | EXISTING | `services/agent_runtime/skills.py:66-96` |
| Task B 技能快照 | EXISTING | `services/api/routers/agent.py:2790-2805` |
| 效果观察 API / UI | EXISTING | `services/skill_learning/effectiveness.py`；06-08 管理界面 |
| 双轮闭环验收脚本 | **MISSING** | 无 |
| 本地确定性模型客户端 | **MISSING** | `services/model_gateway/client.py:354` 依赖 provider 链 |
| 管理端查看候选/效果 | EXISTING | 06-08 Web / Desktop SkillsPage |

## 4. 可复用测试设施

- `tests/conftest.py`：真实 PostgreSQL（默认 `127.0.0.1:55432`），每个 pytest
  会话独立建库、逐测试清表、自动应用迁移；`issue_token` / `register_account`
  直接构造租户与令牌。
- `tests/test_skill_effectiveness.py`：Run 快照 → 指标聚合的口径与边界。
- `tests/test_experience_injection.py`：项目经验 → `build_context` 与会话快照。
- `tests/test_experience_candidates.py`：规则提取 → 候选 → 审批。
- `tests/test_skill_*`：候选来源、版本、评估与发布门禁。
- `scripts/e2e_plugin_flow.py`：可借用的 HTTP 端到端脚本结构。
- 运行时开关：`IPX_SKILLS_ENABLED`、`IPX_LEARNING_ENABLED` 默认都是关闭，
  验收环境必须显式置为 true（本次已如此运行）。

## 5. 06-09 最小验收路径（建议）

**Round 1 — Task A（同项目 P）**

1. 写入两条完整 `apply→commit→ci→merge` 事件（真实交付或 `publisher.emit`）；
2. 技能：`POST /api/learning/candidates/extract`；
   经验：CLI 提取或（建议）新增服务入口；
3. 技能候选 `evaluate` → `decision=publish`；
   经验候选 `decision approve`；
4. 断言：
   - `skill_definitions` 出现 `scope=project, project_id=P, enabled, published`；
   - `context_conventions` 出现一条 `scope=project, project_id=P, trust_level=low`；
   - 候选来源数 ≥2。

**Round 2 — Task B（同项目 P）**

5. 用确定性 stub 模型执行一次 Run（问题命中技能名/描述）；
6. 断言 `capability_snapshot_json.skills[]` 含 Task A 的技能与版本；
7. 断言 `context_snapshot_items.item_ref` 含 Task A 的 convention id；
8. 断言效果接口 `exposures ≥ 1`，且响应仍带 `attribution.causal_claim=false`。

**隔离反证（可选）**

9. 同租户另一个项目 P2 的 Run 不得注入 P 的经验与技能。

## 6. 缺口与实施建议

| 序号 | 事项 | 说明 |
| --- | --- | --- |
| 06-09-01 | 经验候选提取入口 | 新增 admin API（与技能提取对称）或 worker 定时任务；返回 `events/lessons/inserted/duplicates/skipped_no_owner` |
| 06-09-02 | Run 级确定性执行 | 测试/脚本内 monkeypatch `get_chat_client`，不做生产假分支 |
| 06-09-03 | 双轮验收脚本 | `scripts/e2e_06_09_two_rounds.py`：建租户/项目 → 事件 → 提取 → 发布 → Task B → 快照与效果断言 |
| 06-09-04 | 验收记录 | 汇总证据、隔离反证与已知边界 |

门禁保持不变：候选发布仍需评测得分与置信度均 ≥ 0.6；经验一律低可信注入；
不新增自动发布或自动扩权。

## 7. 边界

- 本审计不修改代码；
- “Task B 采纳经验”以快照存在、运行结果与无违规为证据，不声称模型一定采用了它；
- 不评价个人或团队，不把观察差值写成因果结论。
