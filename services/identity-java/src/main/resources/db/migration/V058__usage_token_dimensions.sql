-- V058：扩展用量采集维度。
--
-- 支持缓存命中的输入、推理 token 与缓存写入 token 的事实记录。这些是「用量
-- 事实」，成本核算由 cost_ledger 在 model_prices 上完成：
--   * cached_input_tokens 是 prompt_tokens 的子集，按缓存输入价计（低于输入价）；
--   * reasoning_tokens 是 completion_tokens 的观测子集（OpenAI 语义），不重复计价；
--   * cache_write_tokens 按缓存写入价计。
--
-- 全部为可空语义 + 默认 0 的增量列，历史数据无需回填。

ALTER TABLE model_usage ADD COLUMN IF NOT EXISTS cached_input_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE model_usage ADD COLUMN IF NOT EXISTS reasoning_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE model_usage ADD COLUMN IF NOT EXISTS cache_write_tokens INTEGER NOT NULL DEFAULT 0;
