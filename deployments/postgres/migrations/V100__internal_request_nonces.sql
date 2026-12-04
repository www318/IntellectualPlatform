-- V100: 内部 HMAC 签名请求的 nonce 防重放登记表。
-- 参与签名的六元组：Method/Path/Timestamp/Nonce/BodyHash/Tenant。
-- 签名相同 + nonce 相同即重放；nonce 以 INSERT ... ON CONFLICT DO NOTHING
-- 原子认领（并发下只有一个请求能占坑），过期行由消费方顺带清理。

CREATE TABLE IF NOT EXISTS internal_request_nonces (
    nonce       text PRIMARY KEY,
    tenant_id   uuid NOT NULL,
    method      text NOT NULL,
    path        text NOT NULL,
    seen_at     timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_internal_request_nonces_seen_at
    ON internal_request_nonces (seen_at);

COMMENT ON TABLE internal_request_nonces IS
    '内部 HMAC 签名请求防重放 nonce 登记（认领即拒绝二次使用）';
