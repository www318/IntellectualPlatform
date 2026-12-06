-- E2E-06-01a：经验采集的原始证据层。
--
-- 职责边界：
-- * 本表只保存「确实发生过什么」的结构化证据，不做归纳、不做置信度、不做检索；
--   归纳与治理在后续阶段写 memory_candidates / skill_candidates。
-- * 追加式：同一事件重复投递由 (tenant_id, dedupe_key) 唯一键吸收，不产生副本。
-- * project_id / session_id / worktree_id 故意不建外键：证据必须在业务行被删除后
--   仍然可审计；这不是业务关联表，而是事件存档。
-- * 不保存原始 Prompt、密钥、绝对路径；payload 由发布器裁剪为 ID 与统计。
-- * 事件由业务事务内的 outbox 行投递，消费失败可重放；本表不阻塞主执行路径。

CREATE TABLE IF NOT EXISTS experience_events (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  source_type VARCHAR(40) NOT NULL,
  source_id UUID NOT NULL,
  event VARCHAR(80) NOT NULL,
  dedupe_key VARCHAR(200) NOT NULL,
  project_id UUID,
  session_id UUID,
  worktree_id UUID,
  actor_user_id UUID,
  payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  ingested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, dedupe_key)
);

CREATE INDEX IF NOT EXISTS idx_experience_events_source
  ON experience_events (tenant_id, source_type, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_experience_events_project
  ON experience_events (tenant_id, project_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_experience_events_session
  ON experience_events (tenant_id, session_id, occurred_at DESC);

ALTER TABLE experience_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE experience_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON experience_events;
CREATE POLICY tenant_isolation ON experience_events
  USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
  WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

-- 证据层只允许追加与读取：没有 UPDATE/DELETE 权限，避免事后改写历史。
GRANT SELECT, INSERT ON experience_events TO ipx_app;
