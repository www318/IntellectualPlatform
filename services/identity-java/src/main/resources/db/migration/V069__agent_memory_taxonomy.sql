-- Expand long-term memory taxonomy while keeping legacy API values accepted.
ALTER TABLE agent_memories DROP CONSTRAINT IF EXISTS agent_memories_kind_check;
UPDATE agent_memories
SET kind = CASE kind
    WHEN 'preference' THEN 'user'
    WHEN 'instruction' THEN 'user'
    WHEN 'fact' THEN 'project'
    ELSE kind
END
WHERE kind IN ('preference', 'instruction', 'fact');
ALTER TABLE agent_memories
    ADD CONSTRAINT agent_memories_kind_check
    CHECK (kind IN ('user', 'feedback', 'project', 'reference', 'preference', 'instruction', 'fact'));
