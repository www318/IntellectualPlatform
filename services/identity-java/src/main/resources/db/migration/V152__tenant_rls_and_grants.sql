-- V152：为遗漏的 3 张租户表补齐 RLS（context_snapshots / context_snapshot_items /
-- agent_skill_bindings），并补齐 V100/V102 缺失的 ipx_app 授权。
-- internal_request_nonces 是全局防重放表（PK=nonce、跨租户清理），保持无 RLS，
-- 仅补 GRANT 与说明。
--
-- 上线前核对（超级用户只读执行，应为 0）：
--   SELECT count(*) FROM context_snapshot_items i
--   JOIN context_snapshots s ON s.id = i.snapshot_id
--   WHERE i.tenant_id <> s.tenant_id;

DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY[
    'context_snapshots', 'context_snapshot_items', 'agent_skill_bindings'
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

GRANT SELECT, INSERT, DELETE ON internal_request_nonces TO ipx_app;

COMMENT ON TABLE internal_request_nonces IS
    '内部 HMAC 签名请求防重放 nonce 登记（认领即拒绝二次使用）。全局特权表：PK=nonce 跨租户唯一，'
    '过期行由消费方跨租户清理，故不启用 RLS；ipx_app 只获认领与清理所需的最小权限。';

-- 保留期清理（scripts/purge_context_snapshots.py）用不带租户上下文的连接运行。
-- FORCE RLS 之后，以 ipx_app 身份直接读写 context_snapshot_items 只能看到本租户
-- 的行（不带上下文时一行都看不到），清理会静默变成 0 行。跨租户清理因此收进一个
-- 由迁移用户（Flyway 用的超级用户，旁路 RLS）持有的 SECURITY DEFINER 函数，写法与
-- V020 的 ipx_feishu_poll_chats 一致；ipx_app 只拿 EXECUTE。
-- 语义与 Python 侧保持一致：只把到期正文置空，不删行、不改 content_hash；
-- p_apply=false 时只统计，不改数据。
-- row_security=off：属主是超级用户时旁路 RLS；若将来换成非超级用户做属主，
-- 函数会直接报错，而不是静默地"清理 0 行"。
CREATE OR REPLACE FUNCTION ipx_purge_expired_context_snapshot_contents(p_apply boolean DEFAULT false)
RETURNS TABLE(expired integer, purged integer)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=public SET row_security=off AS $$
DECLARE
  v_expired integer := 0;
  v_purged integer := 0;
BEGIN
  SELECT count(*)::integer INTO v_expired
    FROM context_snapshot_items
   WHERE content IS NOT NULL
     AND content_retained_until IS NOT NULL
     AND content_retained_until <= now();
  IF p_apply AND v_expired > 0 THEN
    UPDATE context_snapshot_items SET content = NULL
     WHERE content IS NOT NULL
       AND content_retained_until IS NOT NULL
       AND content_retained_until <= now();
    GET DIAGNOSTICS v_purged = ROW_COUNT;
  END IF;
  RETURN QUERY SELECT v_expired, v_purged;
END;
$$;

REVOKE ALL ON FUNCTION ipx_purge_expired_context_snapshot_contents(boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ipx_purge_expired_context_snapshot_contents(boolean) TO ipx_app;
