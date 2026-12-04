-- V124: A2A Server — 入站任务、状态迁移审计、请求级防重放与对外发布的 Agent Card。
--
-- 协议服务端落地后，外部 Agent 才能真正调用 IPX 内部 Agent。本迁移只放
-- 「A2A Task 与内部 Run 的映射 + 状态机 + 审计 + 防重放」：
--   * a2a_tasks        外部 A2A Task 与内部 agent_runs 的映射，以及 IPX 自己的
--                      生命周期状态机（授权重新检查的节点都在这里）。
--   * a2a_task_events  每一次状态迁移与协议事件的审计序列，同时是 SSE 重放与
--                      去重的依据。
--   * a2a_request_nonces 请求级防重放：与任务幂等键分开，Bearer Token 在有效期内
--                      可以重复使用，但同一个 nonce 不能被重放。
--   * a2a_published_cards IPX 对外发布的 Agent Card 版本与实质性指纹。
--
-- 授权与撤销之间存在时间窗：提交时通过不代表执行时仍然成立。因此状态机显式
-- 建模 submitted → authenticated → trust_checked → queued → execution_check →
-- running，并在入队、领取、恢复、高风险能力四个节点重新评估信任；撤销后的
-- 处理结果落成独立状态 revoked，并写明 terminal_reason。paused 是「停在内部
-- 审批或内部提问上」的活跃状态，恢复执行必须重新过一次 execution_check。

CREATE TABLE IF NOT EXISTS a2a_tasks (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL,
    external_agent_id UUID,
    context_id TEXT NOT NULL DEFAULT '',
    state VARCHAR(24) NOT NULL DEFAULT 'submitted'
        CHECK (state IN (
            'submitted', 'authenticated', 'trust_checked', 'queued', 'execution_check', 'running',
            'paused', 'completed', 'failed', 'canceled', 'rejected', 'revoked'
        )),
    protocol_state VARCHAR(40) NOT NULL DEFAULT 'TASK_STATE_SUBMITTED',
    protocol_task JSONB NOT NULL DEFAULT '{}'::jsonb,
    internal_run_id UUID,
    trust_policy_id UUID,
    skill_id TEXT NOT NULL DEFAULT '',
    data_classification VARCHAR(16) NOT NULL DEFAULT 'public'
        CHECK (data_classification IN ('public', 'internal', 'restricted')),
    idempotency_key TEXT,
    request_nonce TEXT NOT NULL DEFAULT '',
    correlation_id TEXT NOT NULL DEFAULT '',
    terminal_reason TEXT NOT NULL DEFAULT '',
    event_sequence INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, organization_id)
        REFERENCES a2a_organizations(tenant_id, id) ON DELETE CASCADE,
    -- 复合外键不能 SET NULL（会连带把非空的 tenant_id 置空），因此 Agent 与策略
    -- 被引用时不允许删除：任务记录是跨组织执行的审计凭据，不能被级联抹掉。
    FOREIGN KEY (tenant_id, external_agent_id)
        REFERENCES a2a_agents(tenant_id, id),
    FOREIGN KEY (tenant_id, trust_policy_id)
        REFERENCES a2a_trust_policies(tenant_id, id)
);

-- 幂等键在一个组织内唯一：同一个键重复提交只能对应一个任务。
CREATE UNIQUE INDEX IF NOT EXISTS idx_a2a_tasks_idempotency
    ON a2a_tasks(tenant_id, organization_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL AND idempotency_key <> '';
-- 并发上限与「哪些任务还在执行」都按组织 + 状态统计。
CREATE INDEX IF NOT EXISTS idx_a2a_tasks_active
    ON a2a_tasks(tenant_id, organization_id, state);
CREATE INDEX IF NOT EXISTS idx_a2a_tasks_run
    ON a2a_tasks(tenant_id, internal_run_id) WHERE internal_run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_a2a_tasks_context
    ON a2a_tasks(tenant_id, context_id);

CREATE TABLE IF NOT EXISTS a2a_task_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    task_id UUID NOT NULL,
    sequence INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (task_id, sequence),
    FOREIGN KEY (tenant_id, task_id) REFERENCES a2a_tasks(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_a2a_task_events_replay
    ON a2a_task_events(tenant_id, task_id, sequence);

CREATE TABLE IF NOT EXISTS a2a_request_nonces (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL,
    nonce TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, organization_id, nonce),
    FOREIGN KEY (tenant_id, organization_id)
        REFERENCES a2a_organizations(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_a2a_request_nonces_expiry
    ON a2a_request_nonces(expires_at);

CREATE TABLE IF NOT EXISTS a2a_published_cards (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    card_hash CHAR(64) NOT NULL,
    material_fingerprint CHAR(64) NOT NULL,
    card_json JSONB NOT NULL,
    published_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, card_hash)
);
CREATE INDEX IF NOT EXISTS idx_a2a_published_cards_latest
    ON a2a_published_cards(tenant_id, published_at DESC);

-- 外部身份到内部身份的桥接用户：内部 Run 必须有归属用户，否则 Run / Trace /
-- Cost Ledger 无法回答「这次执行是谁的」。桥接用户没有任何角色与权限，它只是
-- 外部组织在 IPX 内部的记账主体。
ALTER TABLE a2a_organizations
    ADD COLUMN IF NOT EXISTS bridge_user_id UUID;
DO $$ BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'fk_a2a_organizations_bridge_user'
  ) THEN
    ALTER TABLE a2a_organizations
      ADD CONSTRAINT fk_a2a_organizations_bridge_user
      FOREIGN KEY (tenant_id, bridge_user_id) REFERENCES users(tenant_id, id);
  END IF;
END $$;

DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY[
    'a2a_tasks', 'a2a_task_events', 'a2a_request_nonces', 'a2a_published_cards'
  ] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING '
      '(tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid) '
      'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid)',
      t
    );
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO ipx_app', t);
  END LOOP;
END $$;
