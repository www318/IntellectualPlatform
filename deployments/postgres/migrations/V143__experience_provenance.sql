-- E2E-06-03：经验治理需要的来源类型。
--
-- 经验候选晋升为 Memory 后要能回答"它来自哪次执行"。现有的
-- memory_provenance.source_type 只覆盖 MEMORY / CONVERSATION / RUN / DOCUMENT /
-- GRAPH_EVIDENCE；经验链路的来源是 Change Review / Delivery 会话，不是单次 Run。
--
-- 这里只扩词表，不改关系语义：EXPERIENCE_SESSION 表示来源是一段
-- experience_events 会话（source_id 即 session_id）。

ALTER TABLE memory_provenance
  DROP CONSTRAINT IF EXISTS memory_provenance_source_type_check;
ALTER TABLE memory_provenance
  ADD CONSTRAINT memory_provenance_source_type_check
  CHECK (source_type IN (
    'MEMORY', 'CONVERSATION', 'RUN', 'DOCUMENT', 'GRAPH_EVIDENCE', 'EXPERIENCE_SESSION'
  ));
