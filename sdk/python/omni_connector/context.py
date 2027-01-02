import asyncio
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .client import SdkClient
from .models import (
    ConnectorEvent,
    Document,
    DocumentEvent,
    EventType,
    GroupMembershipSyncEvent,
    PersonDeletedEvent,
    PersonSyncEvent,
    PersonSyncRecord,
    SyncMode,
    UnseenDecision,
    UserFilterMode,
)
from .storage import ContentStorage

logger = logging.getLogger(__name__)

_UNSEEN_PAGE_SIZE = 1_000


def _thresholds_for(sync_mode: SyncMode) -> tuple[int, float | None]:
    """Buffer thresholds (size, time_secs) per sync mode.

    - Full: batch aggressively, generous wait
    - Incremental: balanced
    - Realtime: flush on every emit (size=1, no time bound)
    """
    if sync_mode == SyncMode.FULL:
        return (500, 300.0)
    if sync_mode == SyncMode.REALTIME:
        return (1, None)
    return (100, 60.0)  # Incremental (default)


@dataclass
class UnseenRemoval:
    """What `SyncContext.remove_unseen()` did."""

    removed: list[str] = field(default_factory=list)
    # Whether nothing is waiting for a later sync. If False, documents of items that
    # are gone from the app can still be in Omni.
    complete: bool = False


class SyncContext:
    """Context provided to sync() method with utilities for emitting documents."""

    def __init__(
        self,
        sdk_client: SdkClient,
        sync_run_id: str,
        source_id: str,
        source_type: str | None = None,
        checkpoint: dict[str, Any] | None = None,
        connector_state: dict[str, Any] | None = None,
        user_filter_mode: UserFilterMode = UserFilterMode.ALL,
        user_whitelist: list[str] | None = None,
        user_blacklist: list[str] | None = None,
        sync_mode: SyncMode = SyncMode.INCREMENTAL,
        documents_scanned: int = 0,
        documents_updated: int = 0,
        is_resume: bool = False,
    ):
        self._client = sdk_client
        self._sync_run_id = sync_run_id
        self._source_id = source_id
        self._source_type = source_type
        # checkpoint is the run/source cursor used for resumability.
        self._checkpoint = checkpoint or {}
        # connector_state is durable source-level metadata, not a resume cursor.
        self._connector_state = connector_state or {}
        self._cancelled = asyncio.Event()
        # Counters report seed (from the dispatch payload) plus everything
        # incremented during this run, so resume picks up where the previous
        # attempt left off rather than restarting at zero.
        self._documents_emitted = documents_updated
        self._documents_scanned = documents_scanned
        self._content_storage = ContentStorage(sdk_client, sync_run_id)
        self._user_filter_mode = user_filter_mode
        self._user_whitelist = {e.lower() for e in (user_whitelist or [])}
        self._user_blacklist = {e.lower() for e in (user_blacklist or [])}
        self._sync_mode = sync_mode
        self._is_resume = is_resume
        self._buffer_size_threshold, self._buffer_time_threshold = _thresholds_for(
            sync_mode
        )
        self._event_buffer: list[ConnectorEvent] = []
        self._oldest_event_at: float | None = None
        self._seen: set[str] = set()
        self._deleted: set[str] = set()

    @property
    def sync_run_id(self) -> str:
        return self._sync_run_id

    @property
    def source_id(self) -> str:
        return self._source_id

    @property
    def source_type(self) -> str | None:
        return self._source_type

    @property
    def checkpoint(self) -> dict[str, Any]:
        return self._checkpoint

    @property
    def connector_state(self) -> dict[str, Any]:
        return self._connector_state

    @property
    def content_storage(self) -> ContentStorage:
        return self._content_storage

    @property
    def documents_emitted(self) -> int:
        return self._documents_emitted

    @property
    def documents_scanned(self) -> int:
        return self._documents_scanned

    @property
    def sync_mode(self) -> SyncMode:
        return self._sync_mode

    @property
    def is_resume(self) -> bool:
        return self._is_resume

    def should_index_user(self, user_email: str) -> bool:
        """Check if a user should be indexed based on filter settings."""
        if self._user_filter_mode == UserFilterMode.ALL:
            return True
        email = user_email.lower()
        if not email:
            return False
        if self._user_filter_mode == UserFilterMode.WHITELIST:
            return email in self._user_whitelist
        if self._user_filter_mode == UserFilterMode.BLACKLIST:
            return email not in self._user_blacklist
        return True

    async def _buffer_event(self, event: ConnectorEvent) -> None:
        """Append an event to the buffer and flush if size/time threshold is hit.

        Auto-flush errors propagate to the caller so the connector knows an
        event was not persisted before it checkpoints past it.
        """
        self._event_buffer.append(event)
        if self._oldest_event_at is None:
            self._oldest_event_at = time.monotonic()

        size_hit = len(self._event_buffer) >= self._buffer_size_threshold
        time_hit = (
            self._buffer_time_threshold is not None
            and self._oldest_event_at is not None
            and (time.monotonic() - self._oldest_event_at)
            >= self._buffer_time_threshold
        )
        if size_hit or time_hit:
            await self.flush()

    async def flush(self) -> None:
        """Flush all buffered events to the connector manager."""
        if not self._event_buffer:
            return
        batch = self._event_buffer
        try:
            await self._client.emit_event_batch(
                self._sync_run_id, self._source_id, batch
            )
            self._event_buffer = []
            self._oldest_event_at = None
        except Exception:
            logger.exception("Failed to flush event batch, retained for retry")
            self._event_buffer = batch
            if self._oldest_event_at is None:
                self._oldest_event_at = time.monotonic()
            raise

    async def emit(self, doc: Document) -> None:
        """Push document to queue. Implicitly heartbeats (updates last_activity_at)."""
        if doc.metadata and not doc.metadata.title:
            doc.metadata.title = doc.title
        event = DocumentEvent(
            type=EventType.DOCUMENT_CREATED,
            sync_run_id=self._sync_run_id,
            source_id=self._source_id,
            document_id=doc.external_id,
            content_id=doc.content_id,
            metadata=doc.metadata,
            permissions=doc.permissions,
            attributes=doc.attributes,
        )
        self.mark_seen([doc.external_id])
        await self._buffer_event(event)
        self._documents_emitted += 1

    async def emit_updated(self, doc: Document) -> None:
        """Push document update to queue."""
        if doc.metadata and not doc.metadata.title:
            doc.metadata.title = doc.title
        event = DocumentEvent(
            type=EventType.DOCUMENT_UPDATED,
            sync_run_id=self._sync_run_id,
            source_id=self._source_id,
            document_id=doc.external_id,
            content_id=doc.content_id,
            metadata=doc.metadata,
            permissions=doc.permissions,
            attributes=doc.attributes,
        )
        self.mark_seen([doc.external_id])
        await self._buffer_event(event)
        self._documents_emitted += 1

    async def emit_deleted(self, external_id: str) -> None:
        """Mark document as deleted in source."""
        event = DocumentEvent(
            type=EventType.DOCUMENT_DELETED,
            sync_run_id=self._sync_run_id,
            source_id=self._source_id,
            document_id=external_id,
        )
        if self._can_remove_unseen():
            self._seen.discard(external_id)
            self._deleted.add(external_id)
        await self._buffer_event(event)

    def mark_seen(self, external_ids: Iterable[str]) -> None:
        """Note documents that are in the app but that this sync doesn't emit.

        Such as unchanged ones and ones it couldn't read. Only needed before
        `remove_unseen()`. Emitted documents count by themselves.
        """
        if self._can_remove_unseen():
            self._seen.update(external_ids)

    def _can_remove_unseen(self) -> bool:
        """Whether this sync can have listed everything on its own.

        Others don't need to remember the documents they dealt with, and a realtime
        sync can run for weeks.
        """
        return not self._is_resume and self._sync_mode != SyncMode.REALTIME

    async def remove_unseen(self) -> UnseenRemoval:
        """Remove the source's documents that this sync neither emitted nor marked as seen.

        Call it once, at the end of a sync that listed everything in the app. Don't
        call it when any listing failed or was cut short, or when the sync only asked
        for changes.

        Nothing is removed in a resumed, cancelled or realtime sync. If very many
        documents are gone, or all of them, they wait for a later sync to confirm it. So
        forget the version of every item that is gone from the app, also of those whose
        documents stay for now. An Omni version that is too old for this removes nothing.
        """
        result = UnseenRemoval()
        if not self._can_remove_unseen() or self.is_cancelled():
            return result
        await self.flush()

        run = self._sync_run_id
        unseen: list[str] = []
        after: str | None = None
        while True:
            page = await self._client.list_documents(run, after)
            if page is None:
                logger.warning(
                    "This Omni version can't remove unseen documents, so they stay"
                )
                return result
            unseen += [
                id
                for id in page.document_ids
                if id not in self._seen and id not in self._deleted
            ]
            if page.done:
                break
            after = page.document_ids[-1]
        for start in range(0, len(unseen), _UNSEEN_PAGE_SIZE):
            await self._client.add_unseen_documents(
                run, unseen[start : start + _UNSEEN_PAGE_SIZE]
            )

        response = await self._client.decide_unseen_documents(
            run, len(self._seen), len(unseen)
        )
        if response.decision != UnseenDecision.REMOVE:
            return result
        while not self.is_cancelled():
            page = await self._client.remove_unseen_documents(run)
            result.removed += page.document_ids
            if page.done:
                result.complete = not response.waiting
                break
        return result

    async def emit_group_membership(
        self,
        group_email: str,
        member_emails: list[str],
        group_name: str | None = None,
    ) -> None:
        """Emit a group membership sync event."""
        event = GroupMembershipSyncEvent(
            sync_run_id=self._sync_run_id,
            source_id=self._source_id,
            group_email=group_email,
            group_name=group_name,
            member_emails=member_emails,
        )
        await self._buffer_event(event)

    async def emit_person_sync(self, person: PersonSyncRecord) -> None:
        """Emit one idempotent source-provenanced person upsert."""
        await self._buffer_event(
            PersonSyncEvent(
                sync_run_id=self._sync_run_id,
                source_id=self._source_id,
                person=person,
            )
        )

    async def emit_person_deleted(self, email: str) -> None:
        """Remove this source's current entry for one canonical email."""
        await self._buffer_event(
            PersonDeletedEvent(
                sync_run_id=self._sync_run_id,
                source_id=self._source_id,
                email=email,
            )
        )

    async def emit_error(self, external_id: str, error: str) -> None:
        """Report non-fatal error for a specific document. Sync continues."""
        logger.warning("Document error for %s: %s", external_id, error)

    async def increment_scanned(self) -> None:
        """Increment scanned counter and send heartbeat."""
        self._documents_scanned += 1
        await self._client.increment_scanned(self._sync_run_id)

    async def heartbeat(self) -> None:
        """Show that the sync is still working during long steps that emit nothing."""
        await self._client.heartbeat(self._sync_run_id)

    async def save_checkpoint(self, checkpoint: dict[str, Any]) -> None:
        """Checkpoint progress for resumability. Call periodically for long syncs.

        Persists `checkpoint` to the manager so an interrupted sync can resume
        from this point. Flushes buffered events first — without this, a crash
        right after checkpointing would lose events that the connector
        considered emitted (the next run resumes past them).
        """
        await self.flush()
        self._checkpoint = checkpoint
        await self._client.update_checkpoint(self._sync_run_id, checkpoint)
        await self._client.heartbeat(self._sync_run_id)

    async def save_connector_state(self, connector_state: dict[str, Any]) -> None:
        """Persist source-level connector state outside the sync checkpoint."""
        self._connector_state = connector_state
        await self._client.update_connector_state(self._source_id, connector_state)

    async def complete(self, checkpoint: dict[str, Any] | None = None) -> None:
        """Mark sync as successfully completed. Saves final checkpoint first."""
        await self.flush()
        if checkpoint is not None:
            self._checkpoint = checkpoint
            await self._client.update_checkpoint(self._sync_run_id, checkpoint)
        await self._client.complete(
            self._sync_run_id,
            self._documents_scanned,
            self._documents_emitted,
            None,
        )

    async def fail(self, error: str) -> None:
        """Mark sync as failed with error message.

        Best-effort flush of buffered events first — a flush failure is
        logged and swallowed so we always mark the sync as failed.
        """
        try:
            await self.flush()
        except Exception as e:
            logger.warning(
                "flush before fail() failed (continuing): sync_run=%s: %s",
                self._sync_run_id,
                e,
            )
        await self._client.fail(self._sync_run_id, error)

    def is_cancelled(self) -> bool:
        """Check if sync was cancelled. Connector should poll this periodically."""
        return self._cancelled.is_set()

    def _set_cancelled(self) -> None:
        """Internal method to signal cancellation."""
        self._cancelled.set()
