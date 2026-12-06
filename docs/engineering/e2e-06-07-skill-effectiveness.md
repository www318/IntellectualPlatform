# E2E-06-07：Skill 效果观察指标与归因边界

> 基线：E2E-06-06（Schema V147，提交 `9adaabd`）。
> 本阶段不新增表；迁移仍为 139 个。
> 日期：2026-12-06。

## 1. 目标与非目标

**目标**：在不夸大因果的前提下，回答“曝光了某个技能版本的 Run，后来表现如何”，
并为 06-08 的管理界面提供稳定数据。

**非目标**：

- 不计算单一“技能效果分”，不做技能排名；
- 不把使用技能后成功的任务直接归因给技能；
- 不自动晋升、下架或停用技能；
- 不评价个人或团队绩效；
- 不在缺少证据时用 0 填充。

## 2. 可用信号（只读审计结论）

| 信号 | 来源 | 可靠性 |
| --- | --- | --- |
| 技能曝光 | `agent_runs.capability_snapshot_json.skills[]` | 高：运行开始时写入，含 `id/version/content_digest/pinned` |
| 运行结果 | `agent_runs.status` | 高：终态 `completed/failed/error/cancelled` |
| 耗时 | `created_at → updated_at` | 中：`updated_at` 是代理值，少数失败路径可能未刷新 |
| Token | `model_usage.run_id` | 中：仅覆盖成功记账的调用；缺失单列，不补 0 |
| 工具错误 | `agent_run_steps.status` | 中：步骤状态由执行器写入 |
| 审批/恢复 | `approval_count` / `resume_count` | 高 |

**关键限制**：平台没有“技能被调用”的事件。技能是上下文注入，不是工具调用，
因此本阶段只有 **曝光（exposure）**，没有 **调用（usage）**。

## 3. 冻结的指标口径

### 3.1 曝光单位

- 单位：`run_exposure`，一次 Run 的能力快照中出现某技能版本即计 1 次；
- 同一 Run 中同名技能只计 1 次；
- 曝光不等于使用，也不等于影响结果。

### 3.2 结果指标

- 仅统计终态 Run；`running` / `waiting_approval` 不进入完成率分母；
- 终态样本 `< 5` 时，`completed_rate` / `failure_rate` 返回 `null`，
  同时 `sufficient_sample=false`；
- 计数始终返回，不用 0 代替缺失。

### 3.3 成本与过程指标

| 指标 | 口径 |
| --- | --- |
| `avg_tokens` | 终态且存在 `model_usage` 的 Run，`prompt+completion` 均值 |
| `tokens_covered_runs` | 有多少 Run 真正有 Token 记录 |
| `avg_duration_ms` / `duration_ms_p50` | 终态 Run 的 `updated_at-created_at` |
| `tool_error_rate` | 非 `completed/succeeded` 步骤数 / 总步骤数 |
| `avg_approvals` | 终态 Run 的 `approval_count` 均值 |

### 3.4 基线

- 基线：同一时间窗、有快照但**没有选择任何技能**的 Run；
- 差异字段 `deltas_vs_baseline` 只是描述性差值；
- 任一侧样本不足或指标缺失时，差异返回 `null`。

### 3.5 未计数项

| 字段 | 含义 |
| --- | --- |
| `runs_without_snapshot` | 有 Run 但没有能力快照，无法判断曝光 |
| `invalid_snapshots` | 快照存在但不是合法 JSON 对象 |
| `runs_without_usage` | 没有 Token 记录 |
| `non_terminal_runs` | 未进入终态，不能参与结果比较 |

## 4. 归因边界（冻结）

1. **曝光不是使用**：技能被注入上下文，不证明模型采用了它。
2. **相关不是因果**：未控制任务难度、Agent、模型、项目、时间、工具策略。
3. **不做单指标结论**：完成率、Token、耗时的差异必须同时看样本量和未计数项。
4. **不做自动动作**：这些指标不驱动技能晋升、下架或权限变化。
5. **不隐藏缺失**：缺快照、缺 Token、非终态都单列，不按 0 处理。
6. **不评价人**：指标只以技能版本为观察维度，不落到个人。

## 5. API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/skills/effectiveness` | 技能×版本观察摘要 + 基线 + 未计数 |
| GET | `/api/skills/effectiveness/runs` | Run 级曝光与结果追溯 |

查询参数：`days`（1–365）、`project_id`、`agent_id`、`skill_id`、
`limit_runs` / `limit`。

响应固定包含：

```json
{
  "attribution": {
    "mode": "observational",
    "causal_claim": false,
    "exposure_is_not_usage": true,
    "min_sample": 5,
    "notes": ["..."]
  },
  "baseline": {"definition": "...", "completed_rate": null},
  "skills": [{"skill_id": "...", "version": 1, "exposures": 0, "terminal_runs": 0}],
  "uncounted": {"runs_without_snapshot": 0, "runs_without_usage": 0}
}
```

## 6. 验证记录

| 检查项 | 结果 |
| --- | --- |
| Schema | V147（本阶段无新表） |
| 迁移数量 | 139 |
| 相关回归 | 44 passed |
| OpenAPI | 410 paths，契约校验通过 |
| Web / Desktop `tsc` | 均通过 |
| 曝光与终态分离 | 测试覆盖：running 计入曝光、不计入完成率 |
| 小样本抑制 | 2 次运行返回 `completed_rate=null` |
| 基线差值 | 测试覆盖 |
| 跨租户/项目过滤 | 测试覆盖 |
| 无效果总分 | 测试断言不存在 `effectiveness_score` |

测试文件：`tests/test_skill_effectiveness.py`。

## 7. 后续

06-08 管理界面可以直接消费上述两个只读接口；界面必须展示归因声明和
`uncounted`，不得把差异渲染成“技能提升 / 降低”因果结论。
