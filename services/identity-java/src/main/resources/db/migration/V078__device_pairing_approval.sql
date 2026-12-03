-- 设备配对需要人工批准：注册只产生一条"待批准"的设备记录，批准之前网关拒绝握手。
--
-- 这样"注册设备"不再是"立刻可以在某台机器上执行工具"：令牌即使已经发出，也必须
-- 由管理员核对工作区与能力清单并显式批准，设备才进入 active。已有设备保持 active，
-- 不需要重新配对。

ALTER TABLE devices DROP CONSTRAINT IF EXISTS devices_status_check;
ALTER TABLE devices ADD CONSTRAINT devices_status_check
    CHECK (status IN ('active', 'pending', 'revoked'));
