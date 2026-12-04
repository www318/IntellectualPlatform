"""Document-provenance authorization for tenant-scoped entities and aliases."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from uuid import UUID

from services.api.document_acl import visible_document_ids


def _entity_source_rows(db, tenant_id: str, entity_ids: Iterable[str] | None = None):
    """Return entity/document provenance from graph mentions and fact evidence."""
    clauses = ""
    entity_filter: str | None = None
    if entity_ids is not None:
        try:
            ids = list(dict.fromkeys(str(UUID(str(value))) for value in entity_ids if value))
        except (TypeError, ValueError, AttributeError):
            return []
        if not ids:
            return []
        entity_filter = ",".join(ids)
        clauses = " AND {column} = ANY(string_to_array(?, ',')::uuid[])"
    return db.execute(
        "SELECT DISTINCT entity_id,document_id FROM ("
        "SELECT de.entity_id,de.document_id FROM document_entities de "
        "WHERE de.tenant_id=?" + clauses.format(column="de.entity_id") + " UNION "
        "SELECT f.subject_entity_id AS entity_id,fe.document_id "
        "FROM facts f JOIN fact_evidence fe ON fe.tenant_id=f.tenant_id AND fe.fact_id=f.id "
        "WHERE f.tenant_id=?" + clauses.format(column="f.subject_entity_id") + " UNION "
        "SELECT f.object_entity_id AS entity_id,fe.document_id "
        "FROM facts f JOIN fact_evidence fe ON fe.tenant_id=f.tenant_id AND fe.fact_id=f.id "
        "WHERE f.tenant_id=? AND f.object_entity_id IS NOT NULL"
        + clauses.format(column="f.object_entity_id") + ") sources",
        (tenant_id, *((entity_filter,) if entity_filter is not None else ()),
         tenant_id, *((entity_filter,) if entity_filter is not None else ()),
         tenant_id, *((entity_filter,) if entity_filter is not None else ())),
    ).fetchall()


def entity_source_document_ids(db, tenant_id: str, entity_id: str) -> set[str]:
    """Get the source documents needed to preserve provenance during a merge."""
    return {
        str(row["document_id"])
        for row in _entity_source_rows(db, tenant_id, [entity_id])
    }


def visible_entity_ids(
    db,
    tenant_id: str,
    user_id: str | None,
    entity_ids: Iterable[str] | None = None,
    *,
    admin: bool = False,
) -> set[str]:
    """Resolve visible entity IDs before the API applies search/order/pagination.

    Administrators remain restricted to this tenant. For ordinary users, an
    entity needs at least one source document visible under Document ACL. Any
    ACL evaluation failure returns an empty set.
    """
    if entity_ids is None:
        requested = None
    else:
        try:
            requested = list(dict.fromkeys(str(UUID(str(x))) for x in entity_ids if x))
        except (TypeError, ValueError, AttributeError):
            return set()
    if requested == []:
        return set()
    try:
        if admin:
            sql = "SELECT id FROM entities WHERE tenant_id=?"
            params: list[str] = [tenant_id]
            if requested is not None:
                sql += " AND id = ANY(string_to_array(?, ',')::uuid[])"
                params.append(",".join(requested))
            return {str(row["id"]) for row in db.execute(sql, params).fetchall()}

        source_rows = _entity_source_rows(db, tenant_id, requested)
        documents = {str(row["document_id"]) for row in source_rows}
        visible_docs = visible_document_ids(db, tenant_id, user_id, documents)
        return {
            str(row["entity_id"])
            for row in source_rows
            if str(row["document_id"]) in visible_docs
        }
    except Exception:
        # ACL failures must never widen a response. Do not reveal whether an
        # entity existed while its authorization could not be evaluated.
        return set()


def visible_alias_ids(
    db,
    tenant_id: str,
    user_id: str | None,
    entity_ids: Iterable[str],
    *,
    admin: bool = False,
) -> set[str]:
    """Return alias strings with a visible source (or all tenant aliases for admin)."""
    ids = list(dict.fromkeys(str(value) for value in entity_ids if value))
    if not ids:
        return set()
    aliases = db.execute(
        "SELECT a.alias FROM entity_aliases a WHERE a.tenant_id=? "
        "AND a.entity_id = ANY(string_to_array(?, ',')::uuid[])",
        (tenant_id, ",".join(ids)),
    ).fetchall()
    if admin:
        return {str(row["alias"]) for row in aliases}
    try:
        evidence = db.execute(
            "SELECT e.alias,e.document_id FROM entity_alias_evidence e "
            "JOIN entity_aliases a ON a.tenant_id=e.tenant_id AND a.alias=e.alias "
            "WHERE e.tenant_id=? AND a.entity_id = ANY(string_to_array(?, ',')::uuid[])",
            (tenant_id, ",".join(ids)),
        ).fetchall()
        visible_docs = visible_document_ids(
            db, tenant_id, user_id, {str(row["document_id"]) for row in evidence},
        )
        return {
            str(row["alias"])
            for row in evidence
            if str(row["document_id"]) in visible_docs
        }
    except Exception:
        return set()


def visible_aliases_by_entity(
    db,
    tenant_id: str,
    user_id: str | None,
    entity_ids: Iterable[str],
    *,
    admin: bool = False,
) -> dict[str, list[str]]:
    """Project authorized alias strings grouped by their tenant-scoped entity."""
    ids = list(dict.fromkeys(str(value) for value in entity_ids if value))
    if not ids:
        return {}
    visible_aliases = visible_alias_ids(db, tenant_id, user_id, ids, admin=admin)
    if not visible_aliases:
        return {}
    rows = db.execute(
        "SELECT entity_id,alias FROM entity_aliases WHERE tenant_id=? "
        "AND entity_id = ANY(string_to_array(?, ',')::uuid[]) ORDER BY alias",
        (tenant_id, ",".join(ids)),
    ).fetchall()
    result: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        if str(row["alias"]) in visible_aliases:
            result[str(row["entity_id"])].append(str(row["alias"]))
    return dict(result)

