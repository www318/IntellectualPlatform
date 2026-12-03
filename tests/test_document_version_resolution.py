from __future__ import annotations

import pytest

from services.api.document_versions import VersionNotFound, resolve_target


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class _TitleLookupDb:
    def __init__(self, filenames):
        self.filenames = filenames
        self.queries = []

    def execute(self, sql, parameters=()):
        self.queries.append((sql, parameters))
        if "SELECT DISTINCT d.filename" in sql:
            return _Result([{"filename": name} for name in self.filenames])
        if "SELECT DISTINCT filename" in sql:
            return _Result([])
        if "filename=?" in sql:
            if parameters[-1] == "采购制度":
                return _Result([])
            return _Result([{
                "id": "c1d4e8e4-9101-4cc7-a50d-456ffcb91a9a",
                "filename": parameters[-1],
                "knowledge_base_id": "kb-1",
            }])
        raise AssertionError(f"unexpected query: {sql}")


def test_human_document_title_resolves_to_unique_filename():
    db = _TitleLookupDb(["procurement-policy.txt"])

    result = resolve_target(db, "tenant-1", "kb-1", filename="采购制度")

    assert result["filename"] == "procurement-policy.txt"


def test_non_uuid_document_id_is_treated_as_a_title_query():
    db = _TitleLookupDb(["procurement-policy.txt"])

    result = resolve_target(db, "tenant-1", "kb-1", document_id="采购制度")

    assert result["filename"] == "procurement-policy.txt"
    assert all("WHERE id=?" not in sql for sql, _ in db.queries)


def test_ambiguous_human_title_is_rejected_instead_of_guessing():
    db = _TitleLookupDb(["procurement-policy.txt", "purchase-guide.txt"])

    with pytest.raises(VersionNotFound, match="matches multiple files"):
        resolve_target(db, "tenant-1", "kb-1", filename="采购制度")
