"""把 Connector 变更写入 IPX 知识库。

Sink 负责三件事：内容解析、文档行 upsert、索引触发。它位于 ``services`` 层，
因为需要访问数据库与既有摄取管线；``packages/connector_hub`` 保持纯逻辑。
"""
from __future__ import annotations

import json
import logging
import os
import uuid

from fastapi import HTTPException

from packages.connector_hub.models import Change, ConnectorError, SyncState, UnsupportedContent
from services.api.document_acl import replace_document_acl
from services.connector_hub import repository
from services.connector_hub.events import ConnectorEventPublisher, get_event_publisher
from services.ingestion_worker.pipeline import index_document

logger = logging.getLogger("ipx.connector_hub.sink")

TEXT_TYPES = {"text/plain", "text/markdown"}
TEXT_SUFFIXES = {"txt", "md", "markdown"}


def ingestion_mode() -> str:
    return (os.getenv("IPX_CONNECTOR_INGEST", "inline").strip().lower() or "inline")


def _extract_text(media_type: str, filename: str, payload: bytes, max_bytes: int) -> str:
    suffix = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if media_type in TEXT_TYPES or suffix in TEXT_SUFFIXES:
        try:
            text = payload.decode("utf-8-sig").strip()
        except UnicodeDecodeError as error:
            raise ConnectorError(f"{filename}: text files must be UTF-8") from error
        if not text:
            raise UnsupportedContent(f"{filename}: file has no searchable text")
        return text
    from services.api.ingestion import extract_payload

    try:
        text, _ = extract_payload(filename, media_type, payload, max_bytes)
        return text
    except HTTPException as error:
        raise UnsupportedContent(f"{filename}: {error.detail}") from error


def _merge_metadata(raw, incoming: dict | None) -> str:
    try:
        base = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        base = {}
    if isinstance(base, dict) and incoming:
        base.update(incoming)
    return json.dumps(base if isinstance(base, dict) else {}, ensure_ascii=False)


class DatabaseSink:
    """按 (data_source_id, external_id) 幂等的知识库写入器。"""

    def __init__(
        self,
        db,
        tenant_id: str,
        data_source: dict,
        *,
        ingest: str | None = None,
        publisher: ConnectorEventPublisher | None = None,
    ) -> None:
        self.db = db
        self.tenant_id = tenant_id
        self.data_source = data_source
        self.data_source_id = str(data_source["id"])
        self.knowledge_base_id = str(data_source["knowledge_base_id"])
        self.created_by = str(data_source.get("created_by") or "")
        self.ingest = (ingest or ingestion_mode()).lower()
        if self.ingest not in {"inline", "dispatch", "off"}:
            raise ConnectorError(f"unsupported IPX_CONNECTOR_INGEST={self.ingest}")
        self.max_bytes = int(os.getenv("IPX_CONNECTOR_MAX_BYTES", str(20 * 1024 * 1024)))
        self.events = publisher or get_event_publisher()

    def apply(self, change: Change) -> None:
        resource = change.resource
        content = change.content if change.content is not None else b""
        text = _extract_text(resource.media_type, resource.name, content, self.max_bytes)
        record = repository.record_document(self.db, self.tenant_id, self.data_source_id, resource.external_id)
        document_id = str(record["document_id"]) if record and record.get("document_id") else str(uuid.uuid4())
        existing = self.db.execute(
            "SELECT version, metadata FROM documents WHERE id=? AND tenant_id=?",
            (document_id, self.tenant_id),
        ).fetchone()
        version = int(existing["version"]) + 1 if existing else 1
        metadata_json = _merge_metadata(
            existing["metadata"] if existing else None, resource.metadata,
        )
        if existing:
            self.db.execute(
                "UPDATE documents SET filename=?,media_type=?,content=?,byte_size=?,version=?,status='queued',"
                "checksum=?,metadata=?,object_key=NULL,index_error='',chunk_count=0 "
                "WHERE id=? AND tenant_id=?",
                (
                    resource.name, resource.media_type or "application/octet-stream", text, len(content),
                    version, change.checksum, metadata_json, document_id, self.tenant_id,
                ),
            )
        else:
            self.db.execute(
                "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
                "version,status,checksum,metadata,object_key,created_by) "
                "VALUES(?,?,?,?,?,?,?,?,'queued',?,?,NULL,?)",
                (
                    document_id, self.tenant_id, self.knowledge_base_id, resource.name,
                    resource.media_type or "application/octet-stream", text, len(content),
                    version, change.checksum, metadata_json, self.created_by or None,
                ),
            )
        if self.ingest == "dispatch":
            # 与文档行同一事务写入 outbox；同步请求只负责发现变更和落库，
            # 解析/embedding 由 ingestion-worker 异步完成，避免大目录同步超时。
            self._enqueue_uploaded(document_id, version, change)
        self.db.commit()
        repository.upsert_record(
            self.db, self.tenant_id, self.data_source_id,
            external_id=resource.external_id,
            document_id=document_id,
            checksum=change.checksum,
            size=resource.size,
            modified_at=resource.modified_at,
            acl=[entry.to_dict() for entry in change.acl],
        )
        replace_document_acl(self.db, self.tenant_id, document_id, change.acl)
        if self.ingest in {"dispatch", "off"}:
            if self.ingest == "off":
                logger.info("queued without indexing data_source=%s resource=%s", self.data_source_id, resource.external_id)
            self._publish(change, document_id)
            return
        index_document(self.db, self.tenant_id, document_id, version)
        self._publish(change, document_id)

    def _enqueue_uploaded(self, document_id: str, version: int, change: Change) -> None:
        """写入 document.uploaded outbox 事件，由 relay 投递给 ingestion-worker。"""
        payload = {
            "document_id": document_id,
            "knowledge_base_id": self.knowledge_base_id,
            "object_key": "",
            "sha256": change.checksum or "",
            "version": int(version),
        }
        self.db.execute(
            "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload) "
            "VALUES(?,?,?,?,?,?)",
            (str(uuid.uuid4()), self.tenant_id, "document", document_id,
             "ipx.document.uploaded.v1", payload),
        )

    def _publish(self, change: Change, document_id: str) -> None:
        self.events.publish(
            tenant_id=self.tenant_id,
            data_source_id=self.data_source_id,
            change_type=change.type.value,
            external_id=change.resource.external_id,
            document_id=document_id,
            checksum=change.checksum,
        )

    def delete(self, change: Change) -> None:
        record = repository.record_document(self.db, self.tenant_id, self.data_source_id, change.resource.external_id)
        document_id = str(record["document_id"]) if record and record.get("document_id") else ""
        if document_id:
            try:
                from services.api.vector_store import get_vector_store

                get_vector_store().delete_document(self.tenant_id, document_id)
            except Exception as error:
                logger.warning("vector cleanup failed document=%s: %s", document_id, error)
            try:
                from services.api.lexical_store import get_lexical_store

                get_lexical_store().delete_document(self.tenant_id, document_id)
            except Exception as error:
                logger.warning("lexical cleanup failed document=%s: %s", document_id, error)
            self.db.execute("DELETE FROM documents WHERE id=? AND tenant_id=?", (document_id, self.tenant_id))
            self.db.commit()
            replace_document_acl(self.db, self.tenant_id, document_id, [])
        repository.mark_record_deleted(self.db, self.tenant_id, self.data_source_id, change.resource.external_id)
        self._publish(change, document_id)


class DatabaseStateStore:
    def __init__(self, db, tenant_id: str, data_source_id: str) -> None:
        self.db = db
        self.tenant_id = tenant_id
        self.data_source_id = data_source_id

    def load(self) -> SyncState:
        return repository.load_state(self.db, self.tenant_id, self.data_source_id)

    def save(self, state: SyncState) -> None:
        repository.save_state(self.db, self.tenant_id, self.data_source_id, state)
