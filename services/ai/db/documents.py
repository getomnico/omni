"""Repository for document-related database operations."""

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Optional

from asyncpg import Pool, Record

from .connection import get_db_pool

logger = logging.getLogger(__name__)

_COLUMNS = (
    "d.id, d.content_id, d.source_id, d.external_id, d.title, d.content_type, "
    "d.url, s.source_type, d.metadata, d.attributes"
)


_DELETED_FILTER = "AND s.is_deleted = false"
_SOURCE_JOIN = "JOIN sources s ON d.source_id = s.id"


def _quote_permission_value(value: str) -> str:
    """Quote a value for use in a ParadeDB permissions BM25 query.

    Matches the Rust quote_permission_query_value helper:
    wraps in double quotes, escapes backslashes and double quotes.
    """
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _permission_filter(user_email: str, user_groups: list[str] | None = None) -> str:
    terms = [
        "public:true",
        f"users:{_quote_permission_value(user_email)}",
    ]

    # Domain-wide access: any group entry matching the email's domain
    if "@" in user_email:
        domain = user_email.split("@", 1)[1]
        if domain:
            terms.append(f"groups:{_quote_permission_value(domain)}")

    # Resolved group membership
    if user_groups:
        for g in user_groups:
            terms.append(f"groups:{_quote_permission_value(g)}")

    joined = " OR ".join(terms)
    return joined


def document_content_date(
    metadata: Mapping[str, object] | None,
    attributes: Mapping[str, object] | None,
) -> datetime | None:
    """When a document's content last changed, as recorded by its connector.

    Prefers metadata updated_at/created_at (ISO strings) over the unix timestamps
    some connectors store in attributes.
    """
    raw_date = (metadata or {}).get("updated_at") or (metadata or {}).get("created_at")
    if isinstance(raw_date, str):
        try:
            return datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
        except ValueError:
            pass
    raw_ts = (attributes or {}).get("updated_at") or (attributes or {}).get(
        "created_at"
    )
    if isinstance(raw_ts, (int, float)):
        try:
            return datetime.fromtimestamp(raw_ts, tz=UTC)
        except (OSError, OverflowError, ValueError):
            return None
    return None


@dataclass
class Document:
    """Document record from database"""

    id: str
    content_id: Optional[str]
    source_id: Optional[str] = None
    external_id: Optional[str] = None
    title: Optional[str] = None
    content_type: Optional[str] = None
    url: Optional[str] = None
    source_type: Optional[str] = None
    content_date: Optional[datetime] = None


def _parse_json_object(raw: str | None) -> dict | None:
    if raw is None:
        return None
    value = json.loads(raw)
    return value if isinstance(value, dict) else None


def _document_from_row(row: Record) -> Document:
    metadata = _parse_json_object(row["metadata"])
    attributes = _parse_json_object(row["attributes"])
    return Document(
        id=row["id"],
        content_id=row["content_id"],
        source_id=row["source_id"],
        external_id=row["external_id"],
        title=row["title"],
        content_type=row["content_type"],
        url=row["url"],
        source_type=row["source_type"],
        content_date=document_content_date(metadata, attributes),
    )


@dataclass
class ContentBlob:
    """Content blob record from database"""

    id: str
    content_type: Optional[str]
    storage_key: str
    storage_backend: str


class DocumentsRepository:
    """Repository for document-related database operations."""

    def __init__(self, pool: Optional[Pool] = None):
        self.pool = pool

    async def _get_pool(self) -> Pool:
        """Get database pool"""
        if self.pool:
            return self.pool
        return await get_db_pool()

    async def get_by_ids(self, document_ids: list[str]) -> dict[str, Document]:
        """Get documents by ID, keyed by document ID."""
        if not document_ids:
            return {}

        pool = await self._get_pool()
        rows = await pool.fetch(
            f"SELECT {_COLUMNS} FROM documents d LEFT JOIN sources s ON d.source_id = s.id WHERE d.id = ANY($1)",
            document_ids,
        )

        return {row["id"]: _document_from_row(row) for row in rows}

    async def get_readable_by_ids(
        self, document_ids: list[str], user_email: str, user_groups: list[str]
    ) -> dict[str, Document]:
        """Get the documents the user can read, keyed by document ID."""
        if not document_ids:
            return {}

        pool = await self._get_pool()
        rows = await pool.fetch(
            f"SELECT {_COLUMNS} FROM documents d {_SOURCE_JOIN} WHERE d.id = ANY($1) AND ( permissions @@@ $2 ) {_DELETED_FILTER}",
            document_ids,
            _permission_filter(user_email.lower(), user_groups),
        )
        return {row["id"]: _document_from_row(row) for row in rows}

    async def get_by_id(
        self,
        document_id: str,
        user_email: str | None = None,
        user_groups: list[str] | None = None,
    ) -> Optional[Document]:
        """Get a document by ID.

        When user_email is provided, the query enforces permission checks:
        the document is returned only if it is public, or the email appears
        in the document's users or groups list.  This mirrors the searcher's
        permission filter so the logic lives in one place (the DB query).
        """
        pool = await self._get_pool()

        if user_email:
            perm_value = _permission_filter(user_email.lower(), user_groups)
            query = f"SELECT {_COLUMNS} FROM documents d {_SOURCE_JOIN} WHERE d.id = $1 AND ( permissions @@@ $2 ) {_DELETED_FILTER}"
            row = await pool.fetchrow(query, document_id, perm_value)
        else:
            query = f"SELECT {_COLUMNS} FROM documents d {_SOURCE_JOIN} WHERE d.id = $1 {_DELETED_FILTER}"
            row = await pool.fetchrow(query, document_id)

        if row:
            return _document_from_row(row)
        return None

    async def get_by_external_id(
        self,
        external_id: str,
        user_email: str | None = None,
        user_groups: list[str] | None = None,
    ) -> Optional[Document]:
        """Get a document by its connector-native external_id.

        Mirrors get_by_id's permission filter. If multiple documents share the
        external_id (cross-source duplicates), returns the first match —
        acceptable for composite ids like Gmail's `{thread}:att:{msg}:{att}`
        which are practically unique.
        """
        pool = await self._get_pool()

        if user_email:
            perm_value = _permission_filter(user_email.lower(), user_groups)
            query = f"SELECT {_COLUMNS} FROM documents d {_SOURCE_JOIN} WHERE d.external_id = $1 AND ( permissions @@@ $2 ) {_DELETED_FILTER} LIMIT 1"
            row = await pool.fetchrow(query, external_id, perm_value)
        else:
            query = f"SELECT {_COLUMNS} FROM documents d {_SOURCE_JOIN} WHERE d.external_id = $1 {_DELETED_FILTER} LIMIT 1"
            row = await pool.fetchrow(query, external_id)

        if row:
            return _document_from_row(row)
        return None

    async def find_embedded_content_donors(
        self,
        content_ids: list[str],
        exclude_document_ids: list[str],
        model_name: str,
    ) -> dict[str, str]:
        """Find embedded donor documents for content IDs.

        Returns content_id -> donor_document_id for donors that already have embeddings for
        the current model. Donors with active embedding tasks, or dead-letter work newer
        than their embeddings, are excluded because their embeddings may be stale relative
        to their current content_id.
        """
        if not content_ids:
            return {}

        pool = await self._get_pool()
        rows = await pool.fetch(
            """
            WITH embedded_documents AS (
                SELECT document_id, max(created_at) AS latest_embedding_at
                FROM embeddings
                WHERE model_name = $3
                GROUP BY document_id
            )
            SELECT DISTINCT ON (d.content_id) d.content_id, d.id
            FROM documents d
            JOIN embedded_documents ed ON ed.document_id = d.id
            WHERE d.content_id = ANY($1)
              AND d.id <> ALL($2::text[])
              AND NOT EXISTS (
                  SELECT 1
                  FROM tasks q
                  WHERE q.task_type = 'document_embedding'
                    AND q.deduplication_key = d.id
                    AND q.status IN ('pending', 'running')
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM tasks q
                  WHERE q.task_type = 'document_embedding'
                    AND q.deduplication_key = d.id
                    AND q.status = 'dead_letter'
                    AND q.updated_at > ed.latest_embedding_at
              )
            ORDER BY d.content_id, d.id
            """,
            content_ids,
            exclude_document_ids,
            model_name,
        )
        return {row["content_id"]: row["id"] for row in rows}

    async def find_embedded_duplicate(
        self, external_id: str, exclude_document_id: str
    ) -> Optional[str]:
        """Find another document with the same external_id that already has embeddings.

        Used for cross-source dedup: IMAP threads from different accounts share
        the same external_id.  Instead of regenerating embeddings for a duplicate,
        we clone from the already-embedded document.

        Returns the donor document's ID if found, None otherwise.
        """
        pool = await self._get_pool()
        row = await pool.fetchrow(
            """
            SELECT d.id
            FROM documents d
            WHERE d.external_id = $1
              AND d.id != $2
              AND EXISTS (SELECT 1 FROM embeddings e WHERE e.document_id = d.id)
            LIMIT 1
            """,
            external_id,
            exclude_document_id,
        )
        return row["id"] if row else None

    async def get_content_blob(self, content_id: str) -> Optional[ContentBlob]:
        """Get content blob by ID"""
        pool = await self._get_pool()

        row = await pool.fetchrow(
            "SELECT id, content_type, storage_key, storage_backend FROM content_blobs WHERE id = $1",
            content_id,
        )

        if row:
            return ContentBlob(
                id=row["id"],
                content_type=row["content_type"],
                storage_key=row["storage_key"],
                storage_backend=row["storage_backend"],
            )
        return None
