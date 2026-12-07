# G-01：零 Finding 的审查可以直接交付

> 发现：`docs/engineering/e2e-04b-gui-02-integrated-loop.md` 第 8 节 G-01。
> 修复范围：`services/change_review/delivery/gate.py`（无 schema 变更）。

## 1. 问题

`NO_DECISIONS` 阻断项的条件是「会话没有任何 Decision」。但一次**干净审查**
（`completed` + 0 Finding）本来就没有可裁决对象，于是永远拿不到 Decision，
门禁永远不 ready —— 干净变更反而无法交付，只能人工插入 fixture Decision
绕过，这会让"审查通过"与"可以交付"两件事脱节。

## 2. 修复

`NO_DECISIONS` 只在**真的有问题需要裁决**时成立：

```python
findings_total = count(change_review_findings where tenant_id, session_id)
_collect_blocker(blockers, "NO_DECISIONS", [], force=not decisions and findings_total > 0)
```

同时把 Finding 总数加入门禁摘要：`summary.reviewFindings`（既有 `summary.findings`
仍表示"有裁决的 Finding 数"，语义未变）。

| 场景 | 修复前 | 修复后 |
| --- | --- | --- |
| completed，0 Finding，0 Decision | `NO_DECISIONS` 阻断 | **ready**（仍需人工 APPROVE） |
| completed，N Finding，0 Decision | `NO_DECISIONS` 阻断 | 仍然阻断（这条约束不能放宽） |
| prepared，0 Finding | `SESSION_NOT_FINISHED` | 仍然阻断 |
| 有失败 Agent | `AGENTS_FAILED` | 仍然阻断（可 WAIVE） |

门禁只负责**不制造死锁**；是否交付仍由 `APPROVE / WAIVE / REJECT` 决定，
人工放行理由会成为审计记录。

## 3. 实机验收

### 3.1 正例：真实审查 0 Finding 直接交付

会话 `0f03a1c0-0211-4350-8e8d-ef5f59ba40b0`（真实 4 Agent 审查、0 Finding）。
修复前为了交付曾插入两条 fixture Decision；本次先删除这两条 fixture（以及对应
Finding / Decision Run），把会话恢复成真实的"零 Finding、零 Decision"状态：

```text
GET  delivery-gate
     ready=true, blockers=[]
     summary={files:2, decisions:0, reviewFindings:0, agents:4}
POST delivery-gate/authorizations  {APPROVE, "零 Finding 人工确认可交付"}
     → 200，fingerprint 88681da3…
POST delivery-apply/plan           → 2 文件 ready，planHash 10dbfd6b…
POST delivery-apply                → status=applied, applied=2, failed=0
POST delivery-commit               → commit 54096daa…
POST delivery-ci                   → verified，2/2 文件哈希一致
POST delivery-cleanup              → partial（目录移除，未合并分支保留）
```

新增经验事件（同一会话）：`delivery.applied` / `delivery.committed` /
`delivery.ci_verified` / `delivery.cleanup_partial`。

### 3.2 反例：有 Finding 未裁决仍然阻断

另一次真实审查 `56b628a7-8ac1-4920-b712-dcf6ed6edb67` 产出了 3 条
`TEST_COVERAGE` Finding（证据校验为 `EVIDENCE_INVALID`），没有任何 Decision：

```text
GET delivery-gate → ready=false
blockers=[{code: NO_DECISIONS, count: 1}]
summary.reviewFindings=3, summary.decisions=0
```

说明修复没有放宽「有 Finding 必须有裁决」这条约束。

> 附带观察：同一个 Digest 在不同时间跑真实审查，Finding 数量会变化
> （0 / 3 / 3），因此"零 Finding"不能用重试来制造，必须由门禁语义本身允许它。

## 4. 测试

新增到 `tests/test_change_review_delivery_gate.py`：

| 用例 | 断言 |
| --- | --- |
| `test_zero_finding_review_is_ready_without_fixture_decisions` | completed + 0 Finding + 0 Decision → ready，可 APPROVE |
| `test_findings_without_decisions_still_block_delivery` | 1 Finding + 0 Decision → 仅 `NO_DECISIONS` |
| `test_unfinished_zero_finding_session_still_blocks` | prepared + 0 Finding → 仅 `SESSION_NOT_FINISHED` |

```bash
python3 -m pytest tests/test_change_review_delivery_gate.py -q    # 9 passed
python3 -m pytest tests/test_change_review_delivery_*.py \
                 tests/test_change_review_sessions.py -q          # 回归
```

## 5. 边界与遗留

1. **移除 fixture 只影响验收数据**：`0f03a1c0` 的两次 fixture Decision 与
   `zero-finding session fixture` Finding 已删除；该会话的历史 Apply / Commit / Merge
   记录仍在（属于 06-04b-02 的真实交付）。
2. **`summary.findings` 语义未变**（= 有裁决的 Finding 数）；新增的
   `reviewFindings` 才是审查产出的总数。前端若需要"Finding 总数"应改用后者。
3. **零 Finding 不等于正确**：E2E-06-02a 的规则层对这类会话给 0.6 置信度的
   `success_path` 经验，并明确写了"仍需 CI 与测试"。
4. 文档 `docs/engineering/e2e-05b-human-approval-delivery-authorization.md`
   的 `NO_DECISIONS` 说明已同步更新。
