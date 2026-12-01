-- 桌面 Agent 对话允许不绑定知识库。
--
-- 桌面工作区的 Computer Use / 本地工具场景不需要知识库：服务端在 kb 为空时
-- 过滤 knowledge_search 与 compare_versions，其余已绑定工具照常规划与审批。
-- agent_runs.knowledge_base_id 早已可空；这里放开会话表的非空约束。

ALTER TABLE agent_conversations ALTER COLUMN knowledge_base_id DROP NOT NULL;

COMMENT ON COLUMN agent_conversations.knowledge_base_id IS
 'NULL 表示不绑定知识库的桌面 Agent 对话';
