-- Page intervals are derived from the exact source PDF text. NULL means the
-- source did not provide a verified page mapping; never guess a page number.
ALTER TABLE document_chunks ADD COLUMN page_start INTEGER;
ALTER TABLE document_chunks ADD COLUMN page_end INTEGER;
ALTER TABLE document_chunks ADD CONSTRAINT ck_document_chunk_pages
 CHECK ((page_start IS NULL AND page_end IS NULL) OR
        (page_start >= 1 AND page_end >= page_start));
