"""Main PaperlessConnector class."""

import logging
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any

from omni_connector import Connector, SyncContext, SourceTypeAliases
from omni_connector.models import SearchOperator, SyncMode

from .access import AccessMapper, fingerprint
from .client import (
    AuthenticationError,
    PaperlessClient,
    PaperlessError,
    parse_document_access,
)
from .config import CHECKPOINT_INTERVAL
from .mappers import (
    document_external_id,
    generate_document_content,
    map_document_to_omni,
)
from .pending import UNKNOWN_ACCESS, PendingChanges

logger = logging.getLogger(__name__)


class PaperlessConnector(Connector):
    """Paperless-ngx connector for Omni — read-only document indexing."""

    @property
    def name(self) -> str:
        return "paperless_ngx"

    @property
    def display_name(self) -> str:
        return "Paperless-ngx"

    @property
    def version(self) -> str:
        return "1.0.0"

    @property
    def source_types(self) -> list[str]:
        return ["paperless_ngx"]

    @property
    def source_type_aliases(self) -> list[SourceTypeAliases]:
        return [
            SourceTypeAliases(source_type="paperless_ngx", aliases=["paperless"]),
        ]

    @property
    def description(self) -> str:
        return "Index documents and their OCR content from paperless-ngx"

    @property
    def sync_modes(self) -> list[str]:
        return ["full", "incremental"]

    @property
    def search_operators(self) -> list[SearchOperator]:
        return [
            SearchOperator(
                operator="correspondent",
                attribute_key="correspondent",
                value_type="text",
            ),
            SearchOperator(
                operator="doctype", attribute_key="document_type", value_type="text"
            ),
            SearchOperator(operator="tag", attribute_key="tags", value_type="text"),
        ]

    async def sync(
        self,
        source_config: dict[str, Any],
        credentials: dict[str, Any],
        checkpoint: dict[str, Any] | None,
        ctx: SyncContext,
    ) -> None:
        base_url = source_config.get("base_url", "").strip().rstrip("/")
        if not base_url:
            await ctx.fail("Missing 'base_url' in source config")
            return

        api_key = credentials.get("api_key", "").strip()
        if not api_key:
            await ctx.fail("Missing 'api_key' in credentials")
            return

        client = PaperlessClient(base_url=base_url, api_key=api_key)

        try:
            try:
                await client.validate()
            except AuthenticationError as e:
                await ctx.fail(f"Authentication failed: {e}")
                return
            except PaperlessError as e:
                await ctx.fail(f"Connection to paperless-ngx failed: {e}")
                return

            # Permission fingerprints of the indexed documents, by id. Older
            # releases didn't save them, so all documents are sent once more.
            indexed: dict[str, str] = {}
            last_sync_ts: str | None = None
            checkpoint_run_id: str | None = None
            if checkpoint:
                indexed = dict(checkpoint.get("documents", {}))
                last_sync_ts = checkpoint.get("last_sync_at")
                checkpoint_run_id = checkpoint.get("sync_run_id")
                if checkpoint.get("base_url", base_url) != base_url:
                    # The ids now belong to other documents.
                    indexed = dict.fromkeys(indexed, UNKNOWN_ACCESS)
                    last_sync_ts = None
            pending = await PendingChanges.load(ctx, checkpoint_run_id, indexed)

            # Incremental sync: if we have a checkpoint with a last_sync_at timestamp,
            # only fetch documents modified after that time.
            modified_after: datetime | None = None
            if last_sync_ts and ctx.sync_mode != SyncMode.FULL:
                try:
                    modified_after = datetime.fromisoformat(last_sync_ts)
                except ValueError:
                    logger.warning("Could not parse last_sync_at: %r", last_sync_ts)

            sync_started_at = datetime.now(tz=timezone.utc)

            logger.info(
                "Fetching paperless-ngx documents (modified_after=%s)",
                modified_after,
            )

            users = await client.list_users()
            listed = await client.list_document_access()
            await client.load_lookups()
            group_ids = {
                group_id
                for access in listed.values()
                for group_id in access.view_group_ids
            }
            mapper = AccessMapper(ctx.source_id, users)
            for group in mapper.groups(group_ids):
                await ctx.emit_group_membership(
                    group_email=group.name,
                    group_name=group.display_name,
                    member_emails=group.member_emails,
                )
            await self._remove_missing(client, ctx, pending, indexed, set(listed))
            await pending.add(
                (
                    str(doc_id)
                    for doc_id, access in listed.items()
                    if indexed.get(str(doc_id))
                    != fingerprint(mapper.permissions(access))
                ),
                indexed,
            )

            docs_since_checkpoint = 0
            seen: set[int] = set()

            async def documents() -> AsyncIterator[dict[str, Any]]:
                async for raw in client.list_documents(modified_after=modified_after):
                    yield raw
                # Sharing a document doesn't always count as modifying it.
                changed = [
                    doc_id
                    for doc_id, access in listed.items()
                    if doc_id not in seen
                    and indexed.get(str(doc_id))
                    != fingerprint(mapper.permissions(access))
                ]
                async for raw in client.get_documents(changed):
                    yield raw

            async for raw in documents():
                if ctx.is_cancelled():
                    await ctx.fail("Cancelled by user")
                    return

                await ctx.increment_scanned()
                doc_id = raw["id"]
                seen.add(doc_id)

                try:
                    doc = await client.parse_document(raw)
                    permissions = mapper.permissions(parse_document_access(raw))
                    content = generate_document_content(doc)
                    content_id = await ctx.content_storage.save(content, "text/plain")
                    omni_doc = map_document_to_omni(
                        doc, content_id, ctx.source_id, base_url, permissions
                    )
                    access_fingerprint = fingerprint(permissions)
                    if indexed.get(str(doc_id)) != access_fingerprint:
                        await pending.add([str(doc_id)], indexed)
                    await ctx.emit(omni_doc)
                    indexed[str(doc_id)] = access_fingerprint
                    docs_since_checkpoint += 1
                except Exception as e:
                    eid = document_external_id(ctx.source_id, doc_id)
                    logger.warning("Error processing document %s: %s", eid, e)
                    await ctx.emit_error(eid, str(e))
                    # Without a matching fingerprint the next sync tries again.
                    if str(doc_id) in indexed:
                        indexed[str(doc_id)] = UNKNOWN_ACCESS
                    continue

                if docs_since_checkpoint >= CHECKPOINT_INTERVAL:
                    # A resumed sync has to look for the same changes again.
                    await ctx.save_checkpoint(
                        {
                            "last_sync_at": last_sync_ts,
                            "sync_run_id": ctx.sync_run_id,
                            "base_url": base_url,
                            "documents": dict(indexed),
                        }
                    )
                    docs_since_checkpoint = 0

            await ctx.complete(
                checkpoint={
                    "last_sync_at": sync_started_at.isoformat(),
                    "sync_run_id": ctx.sync_run_id,
                    "base_url": base_url,
                    "documents": indexed,
                }
            )
            logger.info(
                "Sync completed: %d scanned, %d emitted",
                ctx.documents_scanned,
                ctx.documents_emitted,
            )

        except AuthenticationError as e:
            logger.error("Authentication error during sync: %s", e)
            await ctx.fail(f"Authentication failed: {e}")
        except Exception as e:
            logger.exception("Sync failed with unexpected error")
            await ctx.fail(str(e))
        finally:
            await client.close()

    async def _remove_missing(
        self,
        client: PaperlessClient,
        ctx: SyncContext,
        pending: PendingChanges,
        indexed: dict[str, str],
        listed_ids: set[int],
    ) -> None:
        """Remove documents that were deleted or that the token can't see anymore."""
        missing = [int(doc_id) for doc_id in indexed if int(doc_id) not in listed_ids]
        if not missing:
            return
        if not listed_ids:
            raise PaperlessError(
                f"paperless-ngx returned no documents, keeping the {len(missing)} "
                "indexed ones. Check what the API token's user can see."
            )
        # A document can slip between two pages while others are deleted.
        still_there = await client.list_document_access(missing)
        gone = [doc_id for doc_id in missing if doc_id not in still_there]
        await pending.add(map(str, gone), indexed)
        for doc_id in gone:
            await ctx.emit_deleted(document_external_id(ctx.source_id, doc_id))
            del indexed[str(doc_id)]
