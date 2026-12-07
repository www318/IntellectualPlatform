# E2E-06-09：双轮学习闭环验收

> 基线：`b29ac86`（E2E-06-09-00 只读审计）。
> Schema V147，迁移 139 个，本阶段未新增迁移。
> 日期：2026-12-06。

## 1. 本阶段交付

| 编号 | 交付 | 说明 |
| --- | --- | --- |
| 06-09-01 | `POST /api/context/candidates/extract` | 经验候选提取有了服务入口，与技能提取对称；管理员鉴权、审计、重复调用幂等 |
| 06-09-02 | 确定性 Run 路径 | 验收使用 `IPX_PLANNER_MODE=deterministic` + 最小聊天客户端替身；生产代码不新增假分支 |
| 06-09-03 | `tests/test_two_round_learning.py` | 双轮闭环验收：Task A 产出 → Task B 注入 → 隔离反证 → 效果观察 |

OpenAPI 契约已重新导出（`contracts/openapi/ipx-api-v1.json`），`--check` 通过。

## 2. 双轮验收断言

环境：真实 PostgreSQL 测试库（迁移自动应用）、真实 FastAPI 路由（`TestClient`）、
真实上下文装配与快照，仅模型调用被确定性替身替代。

**Round 1 — Task A**

1. 同项目写入两条完整 `apply→commit→ci→merge` 事件；
2. `POST /api/learning/candidates/extract`：1 个候选、2 条来源；
3. 候选评测一次通过，`decision=publish` 生成 `scope=project` 技能；
4. `POST /api/context/candidates/extract`：写入 pending 经验候选；
5. 审批“受控交付操作流程”后，`context_conventions` 出现一条
   `scope=project, trust_level=low, source_ref=memory:<id>`。

**Round 2 — Task B（同项目）**

1. 新 Run 的能力快照包含刚发布的技能与版本；
2. 上下文快照条目 `item_ref` 含 Task A 的 convention id；
3. 运行状态 `completed`。

**隔离反证（同租户另一项目）**

4. 能力快照没有该技能；
5. 上下文快照没有该 convention id。

**观察**

6. `GET /api/skills/effectiveness` 对该项目返回 `exposures=1`；
7. 响应仍声明 `attribution.causal_claim=false`、`exposure_is_not_usage=true`；
8. 另一项目的聚合结果为空。

## 3. 验证结果

| 检查 | 结果 |
| --- | --- |
| `tests/test_two_round_learning.py` | PASS |
| 学习闭环相关回归（13 个文件，67 项） | PASS |
| `python3 scripts/export_openapi.py --check` | PASS（snapshot up to date） |

回归范围：experience candidates / events / extraction / governance / injection、
learning loop、skill candidates / effectiveness / engine / evaluation / versions / skills。

## 4. 边界

- 验收不调用外部模型；聊天替身只实现 `complete`，规划走确定性模式；
- 事件通过 `publisher.build_payload` + `experience_jobs.store_event` 写入，
  与 worker 落库路径一致，跨过 RabbitMQ 传输层；
- 经验一律低可信注入；“被采纳”以快照存在、运行完成与无违规为证据；
- 不新增自动发布、自动扩权或因果推断。
