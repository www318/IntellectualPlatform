-- V053：外部 Harness 运行配置。
--
-- config_json 保存 Harness 实例配置（可执行命令、线协议、超时、允许透传的
-- 环境变量名）。合法性由 API 校验，列保持 JSONB 以便不同 kind 扩展。

ALTER TABLE harnesses
    ADD COLUMN IF NOT EXISTS config_json JSONB NOT NULL DEFAULT '{}'::jsonb;
