-- B3-02：Reviewer 输入上下文快照与内容指纹。
--
-- 与 V105 的边界：V105 已有 input_fingerprint（执行幂等指纹）与
-- decision 级 evidence_snapshot；本迁移补的是「一次性构建、之后只读」的
-- Reviewer 输入上下文快照（Finding 归一化视图、冲突组、证据链、Diff 摘录）。
-- * context_fingerprint —— 规范化 JSON 的 SHA-256，排除时间戳与随机 UUID；
-- * context_snapshot    —— 完整上下文 JSON，写入一次后不可改写；
-- * 内容变化必须新建 Decision Run（与 logical_execution_id 幂等模型一致），
--   不允许原地覆盖快照。

ALTER TABLE change_review_decision_runs
  ADD COLUMN IF NOT EXISTS context_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS context_fingerprint TEXT NOT NULL DEFAULT '';

COMMENT ON COLUMN change_review_decision_runs.context_snapshot IS
  'Reviewer 输入上下文不可变快照；仅允许一次性写入，变更走新 Run。';
COMMENT ON COLUMN change_review_decision_runs.context_fingerprint IS
  'context_snapshot 规范化 JSON 的 SHA-256；空串表示尚未写入。';
