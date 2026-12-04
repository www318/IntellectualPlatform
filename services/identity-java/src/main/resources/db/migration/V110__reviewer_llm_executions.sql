-- B3-03：Reviewer LLM 执行审计与 Proposed/Validated 裁决分层。
--
-- 原则：LLM 只提出裁决建议（PROPOSED），最终裁决必须经 B3-05 确定性验证
-- 后才进 VALIDATED；人工裁决（change_review_human_decisions）优先级最高。
-- 全部追加式，不改写历史行。
--
-- 1) change_review_decisions 追加 stage / reviewer_execution_id：
--    * stage 默认 'PROPOSED'——历史行回填语义诚实：B3-05 尚不存在，
--      没有任何裁决经过确定性验证；
--    * reviewer_execution_id 关联 LLM 执行审计行（可空，人工/旧裁决为 NULL）。
-- 2) change_review_reviewer_executions：一次 LLM 调用一行审计，
--    承载幂等指纹、脱敏原始响应、结构化结果、真实 Token 用量与错误。
--    * 部分唯一索引保证同一 Decision Run 只有一个「未终结」执行者；
--    * request_hash 捕捉同键不同输入（bug 而非重试），冲突即拒绝；
--    * RESPONDED = 模型成功且 raw/usage 已落库、建议未落库——恢复点，
--      重试不重新调模型、不重复计费。

ALTER TABLE change_review_decisions
  ADD COLUMN IF NOT EXISTS stage VARCHAR(16) NOT NULL DEFAULT 'PROPOSED'
    CHECK (stage IN ('PROPOSED','VALIDATED')),
  ADD COLUMN IF NOT EXISTS reviewer_execution_id UUID;

COMMENT ON COLUMN change_review_decisions.stage IS
  'PROPOSED=模型建议（B3-03）；VALIDATED=确定性验证通过（B3-05）。历史行默认 PROPOSED。';
COMMENT ON COLUMN change_review_decisions.reviewer_execution_id IS
  '产生该建议的 LLM 执行审计行；NULL 表示非 LLM 产物。';

-- 单次执行对单 Finding 只允许一条建议（追加历史不受影响）。
CREATE UNIQUE INDEX IF NOT EXISTS idx_change_review_decisions_exec_finding
  ON change_review_decisions (tenant_id, reviewer_execution_id, finding_id)
  WHERE reviewer_execution_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS change_review_reviewer_executions (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  decision_run_id UUID NOT NULL,
  session_id UUID NOT NULL,
  attempt INTEGER NOT NULL DEFAULT 1,
  -- 执行幂等键：context_fingerprint + agent_version + model_profile + prompt_version
  request_hash CHAR(64) NOT NULL,
  status VARCHAR(24) NOT NULL DEFAULT 'RUNNING'
    CHECK (status IN ('RUNNING','RESPONDED','SUCCEEDED','PARSE_FAILED',
                      'INVALID_OUTPUT','FAILED','TIMEOUT')),
  provider VARCHAR(80) NOT NULL DEFAULT '',
  model VARCHAR(160) NOT NULL DEFAULT '',
  context_fingerprint TEXT NOT NULL DEFAULT '',
  reviewer_agent_version_id UUID,
  model_profile_id UUID,
  prompt_version VARCHAR(64) NOT NULL DEFAULT '',
  -- 模型原始响应（脱敏后）与输出完整性哈希；审计必需。
  raw_response TEXT NOT NULL DEFAULT '',
  response_hash CHAR(64) NOT NULL DEFAULT '',
  parsed_output JSONB NOT NULL DEFAULT '{}'::jsonb,
  prompt_tokens INTEGER NOT NULL DEFAULT 0,
  completion_tokens INTEGER NOT NULL DEFAULT 0,
  cached_input_tokens INTEGER NOT NULL DEFAULT 0,
  reasoning_tokens INTEGER NOT NULL DEFAULT 0,
  cache_write_tokens INTEGER NOT NULL DEFAULT 0,
  latency_ms INTEGER NOT NULL DEFAULT 0,
  usage_record_id UUID,
  cost_usd NUMERIC(18, 8) NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT '',
  started_at TIMESTAMPTZ,
  completed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  FOREIGN KEY (tenant_id, decision_run_id)
    REFERENCES change_review_decision_runs(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, session_id)
    REFERENCES change_review_sessions(tenant_id, id) ON DELETE CASCADE
);

-- 同一 Decision Run 只允许一个有效执行者（RUNNING/RESPONDED 未终结）。
CREATE UNIQUE INDEX IF NOT EXISTS idx_reviewer_executions_active
  ON change_review_reviewer_executions (tenant_id, decision_run_id)
  WHERE status IN ('RUNNING','RESPONDED');

-- 同幂等键（request_hash）在同 Run 下只保留一条成功执行：重复执行命中复用。
CREATE UNIQUE INDEX IF NOT EXISTS idx_reviewer_executions_request
  ON change_review_reviewer_executions (tenant_id, decision_run_id, request_hash)
  WHERE status = 'SUCCEEDED';

CREATE INDEX IF NOT EXISTS idx_reviewer_executions_run
  ON change_review_reviewer_executions (tenant_id, decision_run_id, created_at DESC);

DO $$
BEGIN
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', 'change_review_reviewer_executions');
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', 'change_review_reviewer_executions');
    EXECUTE format(
        'CREATE POLICY tenant_isolation ON %I '
        'USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) '
        'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
        'change_review_reviewer_executions'
    );
END $$;

GRANT SELECT, INSERT, UPDATE ON change_review_reviewer_executions TO ipx_app;
