"""Async HTTP client for the paperless-ngx API."""

import asyncio
import logging
from datetime import datetime, timezone
from collections.abc import AsyncIterator
from typing import Any

import httpx

from .config import (
    ACCESS_PAGE_SIZE,
    ACCESS_TIMEOUT_SECONDS,
    INITIAL_BACKOFF_SECONDS,
    MAX_RETRIES,
    PAGE_SIZE,
)
from .models import (
    PaperlessCustomField,
    PaperlessDocument,
    PaperlessDocumentAccess,
    PaperlessNote,
    PaperlessUser,
)

logger = logging.getLogger(__name__)


class PaperlessError(Exception):
    """Base exception for paperless-ngx API errors."""


class AuthenticationError(PaperlessError):
    """Invalid or missing API token (401/403)."""


class PaperlessClient:
    """Thin async wrapper around the paperless-ngx REST API."""

    def __init__(self, base_url: str, api_key: str) -> None:
        # Normalise: strip trailing slash so path concatenation is predictable.
        self._base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers={"Authorization": f"Token {api_key}"},
            timeout=30.0,
        )
        # In-memory caches for tag/correspondent/document-type/storage-path/
        # custom-field lookups so we don't re-fetch them per document.
        self._tags: dict[int, str] | None = None
        self._correspondents: dict[int, str] | None = None
        self._document_types: dict[int, str] | None = None
        self._storage_paths: dict[int, str] | None = None
        self._custom_field_defs: dict[int, str] | None = None

    # ── Internal helpers ────────────────────────────────────────────

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        """Send a request with retry on rate-limit and transient server errors."""
        backoff = INITIAL_BACKOFF_SECONDS
        for attempt in range(MAX_RETRIES + 1):
            try:
                resp = await self._client.request(method, path, **kwargs)
            except httpx.TransportError as exc:
                if attempt == MAX_RETRIES:
                    raise PaperlessError(
                        f"Request to {path} failed: {type(exc).__name__} {exc}"
                    ) from exc
                logger.warning("%s, retrying in %.1fs", type(exc).__name__, backoff)
                await asyncio.sleep(backoff)
                backoff *= 2
                continue

            if resp.status_code == 429:
                try:
                    wait = float(resp.headers.get("Retry-After", backoff))
                except (ValueError, TypeError):
                    wait = backoff
                logger.warning(
                    "Rate limited, waiting %.1fs (attempt %d)", wait, attempt + 1
                )
                await asyncio.sleep(wait)
                backoff *= 2
                continue

            if resp.status_code in (401, 403):
                raise AuthenticationError(
                    f"Authentication failed (HTTP {resp.status_code}): check your API key"
                )

            if resp.status_code >= 500:
                if attempt < MAX_RETRIES:
                    logger.warning(
                        "Server error %d, retrying in %.1fs", resp.status_code, backoff
                    )
                    await asyncio.sleep(backoff)
                    backoff *= 2
                    continue
                raise PaperlessError(
                    f"Server error (HTTP {resp.status_code}) after {MAX_RETRIES + 1} attempts"
                )

            try:
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise PaperlessError(str(exc)) from exc
            return resp.json()

        raise PaperlessError("Max retries exceeded")

    async def _iter_pages(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield individual items from a paginated endpoint, one page at a time."""
        page = 1
        query = dict(params) if params else {}
        query.setdefault("page_size", PAGE_SIZE)
        while True:
            query["page"] = page
            data = await self._request("GET", path, params=query, **kwargs)
            for item in data.get("results", []):
                yield item
            if not data.get("next"):
                break
            page += 1

    async def _list_all(
        self, path: str, params: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Collect all results from a paginated endpoint (for small lookup tables)."""
        return [item async for item in self._iter_pages(path, params)]

    # ── Caching lookups ─────────────────────────────────────────────

    async def get_tags(self) -> dict[int, str]:
        if self._tags is None:
            items = await self._list_all("/api/tags/")
            self._tags = {item["id"]: item["name"] for item in items}
        return self._tags

    async def get_correspondents(self) -> dict[int, str]:
        if self._correspondents is None:
            items = await self._list_all("/api/correspondents/")
            self._correspondents = {item["id"]: item["name"] for item in items}
        return self._correspondents

    async def get_document_types(self) -> dict[int, str]:
        if self._document_types is None:
            items = await self._list_all("/api/document_types/")
            self._document_types = {item["id"]: item["name"] for item in items}
        return self._document_types

    async def get_storage_paths(self) -> dict[int, str]:
        if self._storage_paths is None:
            items = await self._list_all("/api/storage_paths/")
            self._storage_paths = {item["id"]: item["name"] for item in items}
        return self._storage_paths

    async def get_custom_field_definitions(self) -> dict[int, str]:
        """Map custom field IDs to their human-readable names."""
        if self._custom_field_defs is None:
            items = await self._list_all("/api/custom_fields/")
            self._custom_field_defs = {item["id"]: item["name"] for item in items}
        return self._custom_field_defs

    async def load_lookups(self) -> None:
        """Load the names that documents refer to by id."""
        try:
            await self.get_tags()
            await self.get_correspondents()
            await self.get_document_types()
            await self.get_storage_paths()
            await self.get_custom_field_definitions()
        except AuthenticationError as exc:
            raise PaperlessError(
                "The API token's user needs the permissions to view tags, "
                "correspondents, document types, storage paths and custom fields."
            ) from exc

    # ── Document listing ────────────────────────────────────────────

    async def list_documents(
        self,
        *,
        modified_after: datetime | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield raw document dicts, optionally filtered by modification date.

        Documents are streamed page-by-page so that only one page is held in
        memory at a time — safe for instances with tens of thousands of documents.
        """
        params: dict[str, Any] = {"ordering": "modified", "full_perms": "true"}
        if modified_after is not None:
            params["modified__gt"] = modified_after.isoformat()
        async for item in self._iter_pages("/api/documents/", params):
            yield item

    async def get_documents(self, doc_ids: list[int]) -> AsyncIterator[dict[str, Any]]:
        """Yield the raw documents with these ids, leaving out those that are gone."""
        for start in range(0, len(doc_ids), PAGE_SIZE):
            batch = doc_ids[start : start + PAGE_SIZE]
            params = {"id__in": ",".join(map(str, batch)), "full_perms": "true"}
            async for item in self._iter_pages("/api/documents/", params):
                yield item

    # ── Access ──────────────────────────────────────────────────────

    async def list_users(self) -> list[PaperlessUser]:
        try:
            return [parse_user(raw) async for raw in self._iter_pages("/api/users/")]
        except AuthenticationError as exc:
            raise PaperlessError(
                "Can't read the paperless-ngx users, who decide who can find a "
                "document. The API token's user needs the permission to view users."
            ) from exc

    async def list_document_access(
        self, doc_ids: list[int] | None = None
    ) -> dict[int, PaperlessDocumentAccess]:
        """Return who can open each document, for all documents or the given ones."""
        params: dict[str, Any] = {
            "ordering": "id",
            "full_perms": "true",
            "fields": "id,owner,permissions",
            "page_size": ACCESS_PAGE_SIZE,
        }
        if doc_ids is None:
            pages = [params]
        else:
            pages = [
                {
                    **params,
                    "id__in": ",".join(map(str, doc_ids[start : start + PAGE_SIZE])),
                }
                for start in range(0, len(doc_ids), PAGE_SIZE)
            ]
        return {
            raw["id"]: parse_document_access(raw)
            for query in pages
            async for raw in self._iter_pages(
                "/api/documents/", query, timeout=ACCESS_TIMEOUT_SECONDS
            )
        }

    # ── Document parsing ────────────────────────────────────────────

    async def parse_document(self, raw: dict[str, Any]) -> PaperlessDocument:
        """Convert a raw API dict to a PaperlessDocument with resolved names."""
        tags_map = await self.get_tags()
        correspondents_map = await self.get_correspondents()
        doc_types_map = await self.get_document_types()
        storage_paths_map = await self.get_storage_paths()
        custom_field_defs = await self.get_custom_field_definitions()

        tag_ids: list[int] = raw.get("tags", [])
        correspondent_id: int | None = raw.get("correspondent")
        document_type_id: int | None = raw.get("document_type")
        storage_path_id: int | None = raw.get("storage_path")

        # Resolve custom field IDs to human-readable names
        custom_fields: list[PaperlessCustomField] = []
        for cf in raw.get("custom_fields", []):
            field_id = cf.get("field")
            value = cf.get("value")
            field_name = (
                custom_field_defs.get(field_id, str(field_id)) if field_id else ""
            )
            custom_fields.append(
                PaperlessCustomField(
                    name=field_name,
                    value=str(value) if value is not None else None,
                )
            )

        # Parse notes (user annotations on the document)
        notes: list[PaperlessNote] = []
        for n in raw.get("notes", []):
            user_info = n.get("user")
            # API v8+ returns a user object; older versions return an int ID.
            if isinstance(user_info, dict):
                username = user_info.get("username")
            elif user_info is not None:
                username = str(user_info)
            else:
                username = None
            notes.append(
                PaperlessNote(
                    note=n.get("note", ""),
                    created=_parse_dt(n.get("created")),
                    user=username,
                )
            )

        return PaperlessDocument(
            id=raw["id"],
            title=raw.get("title", "Untitled"),
            content=raw.get("content", ""),
            created=_parse_dt(raw.get("created")),
            added=_parse_dt(raw.get("added")),
            modified=_parse_dt(raw.get("modified")),
            original_file_name=raw.get("original_file_name"),
            custom_fields=custom_fields,
            notes=notes,
            correspondent_name=(
                correspondents_map.get(correspondent_id) if correspondent_id else None
            ),
            document_type_name=(
                doc_types_map.get(document_type_id) if document_type_id else None
            ),
            storage_path_name=(
                storage_paths_map.get(storage_path_id) if storage_path_id else None
            ),
            archive_serial_number=raw.get("archive_serial_number"),
            tag_names=[tags_map[t] for t in tag_ids if t in tags_map],
        )

    # ── Lifecycle ───────────────────────────────────────────────────

    async def close(self) -> None:
        await self._client.aclose()

    async def validate(self) -> None:
        """Validate connectivity and credentials. Raises AuthenticationError on failure."""
        # paperless-ngx redirects /api/ to its schema viewer without checking the token,
        # so probe an endpoint that requires authentication instead.
        await self._request(
            "GET", "/api/documents/", params={"page_size": 1, "fields": "id"}
        )


# ── Helpers ──────────────────────────────────────────────────────────


def parse_user(raw: dict[str, Any]) -> PaperlessUser:
    # Listed as "view_document" or "documents.view_document".
    codenames = {
        permission.rsplit(".", 1)[-1]
        for permission in [*raw["user_permissions"], *raw["inherited_permissions"]]
    }
    return PaperlessUser(
        id=raw["id"],
        email=raw["email"] or None,
        is_superuser=raw["is_superuser"],
        can_view_documents=raw["is_active"]
        and (raw["is_superuser"] or "view_document" in codenames),
        group_ids=frozenset(raw["groups"]),
    )


def parse_document_access(raw: dict[str, Any]) -> PaperlessDocumentAccess:
    """Fails if the owner or the permissions are missing, as a document without
    an owner is open to everyone."""
    view = raw["permissions"]["view"]
    return PaperlessDocumentAccess(
        owner_id=raw["owner"],
        view_user_ids=frozenset(view["users"]),
        view_group_ids=frozenset(view["groups"]),
    )


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    # Python 3.11+ fromisoformat handles 'Z', fractional seconds, offsets, and date-only strings.
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        logger.debug("Could not parse datetime: %r", value)
        return None
