-- Feishu reply delivery retries: track attempts so a permanently failing
-- reply can be bounded instead of retried forever by the polling worker.
ALTER TABLE feishu_message_deliveries
 ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0;
