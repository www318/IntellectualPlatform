-- E2E-06-02b：经验候选落库所需的最小扩展。
--
-- 复用现有 memory_candidates，不新建第二套候选表：
-- 1) kind 词表增加经验语义（experience / failure / constraint / procedure）；
-- 2) 增加 project_id / source_session_id / scope，让"项目级经验"有作用域可放，
--    而不是被迫记成某个人的偏好；
-- 3) agent_memories.kind 同步扩展：审批通过后的晋升路径必须能写入新词表，
--    否则候选永远无法生效。
--
-- 加列与扩词表都是向后兼容的：旧数据不变，旧 kind 仍然可用。

ALTER TABLE memory_candidates DROP CONSTRAINT IF EXISTS memory_candidates_kind_check;
ALTER TABLE memory_candidates ADD CONSTRAINT memory_candidates_kind_check
  CHECK (kind IN (
    'user', 'feedback', 'project', 'reference', 'preference', 'instruction', 'fact',
    'experience', 'failure', 'constraint', 'procedure'
  ));

ALTER TABLE memory_candidates ADD COLUMN IF NOT EXISTS project_id UUID;
ALTER TABLE memory_candidates ADD COLUMN IF NOT EXISTS source_session_id UUID;
ALTER TABLE memory_candidates ADD COLUMN IF NOT EXISTS scope VARCHAR(16) NOT NULL DEFAULT 'user';

ALTER TABLE memory_candidates DROP CONSTRAINT IF EXISTS memory_candidates_scope_check;
ALTER TABLE memory_candidates ADD CONSTRAINT memory_candidates_scope_check
  CHECK (scope IN ('user', 'agent', 'project', 'tenant'));

CREATE INDEX IF NOT EXISTS idx_memory_candidates_project
  ON memory_candidates (tenant_id, project_id, status, created_at DESC);

ALTER TABLE agent_memories DROP CONSTRAINT IF EXISTS agent_memories_kind_check;
ALTER TABLE agent_memories ADD CONSTRAINT agent_memories_kind_check
  CHECK (kind IN (
    'user', 'feedback', 'project', 'reference', 'preference', 'instruction', 'fact',
    'experience', 'failure', 'constraint', 'procedure'
  ));
