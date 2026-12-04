-- §11 调用级上下文快照：每次真实模型调用一份可核对的装配清单。
--
-- 设计要点：
-- * 一个 Run 对应多个快照，按 (run_id, invocation_id) 归属，phase/attempt 解释预算；
-- * item 只保留元信息与内容摘要；正文仅在明确保留策略下写入 content 列，
--   为空表示「仅保留元信息，不支持正文恢复」，UI 不得用当前文件冒充；
-- * 快照不授予任何权限：读取时仍按 tenant + owner/admin 复核；
-- * 状态先写 assembled，派发/响应后更新 dispatched/failed/unknown，不假装严格一次发送。

CREATE TABLE IF NOT EXISTS context_snapshots (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  run_id UUID NOT NULL,
  user_id UUID REFERENCES users(id) ON DELETE SET NULL,
  invocation_id VARCHAR(64) NOT NULL DEFAULT '',
  phase VARCHAR(24) NOT NULL DEFAULT 'answer',
  attempt INTEGER NOT NULL DEFAULT 1,
  model VARCHAR(120) NOT NULL DEFAULT '',
  model_profile_id VARCHAR(64) NOT NULL DEFAULT '',
  status VARCHAR(24) NOT NULL DEFAULT 'assembled',
  coverage VARCHAR(24) NOT NULL DEFAULT 'model_request',
  estimate_method VARCHAR(40) NOT NULL DEFAULT 'chars_per_model',
  estimated_input_tokens INTEGER NOT NULL DEFAULT 0,
  budget_tokens INTEGER NOT NULL DEFAULT 0,
  context_window INTEGER NOT NULL DEFAULT 0,
  max_output_tokens INTEGER NOT NULL DEFAULT 0,
  safe_margin_tokens INTEGER NOT NULL DEFAULT 0,
  truncated BOOLEAN NOT NULL DEFAULT FALSE,
  included_count INTEGER NOT NULL DEFAULT 0,
  omitted_count INTEGER NOT NULL DEFAULT 0,
  policy_revision VARCHAR(40) NOT NULL DEFAULT '',
  provider_usage JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS context_snapshots_run_idx
  ON context_snapshots (tenant_id, run_id, created_at);

CREATE TABLE IF NOT EXISTS context_snapshot_items (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL,
  snapshot_id UUID NOT NULL REFERENCES context_snapshots(id) ON DELETE CASCADE,
  item_ref VARCHAR(120) NOT NULL DEFAULT '',
  kind VARCHAR(24) NOT NULL,
  label VARCHAR(200) NOT NULL DEFAULT '',
  status VARCHAR(16) NOT NULL DEFAULT 'included',
  reason_code VARCHAR(48) NOT NULL DEFAULT '',
  source_version VARCHAR(120) NOT NULL DEFAULT '',
  content_hash VARCHAR(100) NOT NULL DEFAULT '',
  estimated_tokens INTEGER NOT NULL DEFAULT 0,
  bytes INTEGER NOT NULL DEFAULT 0,
  chars INTEGER NOT NULL DEFAULT 0,
  line_start INTEGER,
  line_end INTEGER,
  -- 正文只在保留策略允许时写入；为空表示仅保留元信息。
  content TEXT,
  content_retained_until TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS context_snapshot_items_snapshot_idx
  ON context_snapshot_items (tenant_id, snapshot_id);

GRANT SELECT,INSERT,UPDATE,DELETE ON context_snapshots,context_snapshot_items TO ipx_app;
