"""Keeps track of documents whose indexed state is uncertain.

A sync sends documents as it goes, but its checkpoint only counts if it
succeeds. After a sync that didn't, the checkpoint no longer describes how the
documents it sent are indexed, so their ids are kept as connector state.
"""

from collections.abc import Iterable
from typing import Any

from omni_connector import SyncContext

# Instead of a fingerprint, for a document to be sent again or removed.
UNKNOWN_ACCESS = ""


class PendingChanges:
    def __init__(self, ctx: SyncContext, ids: set[str]) -> None:
        self._ctx = ctx
        self._ids = ids

    @classmethod
    async def load(
        cls, ctx: SyncContext, checkpoint_run_id: str | None, indexed: dict[str, str]
    ) -> "PendingChanges":
        """Mark the documents in `indexed` that unfinished syncs left behind.

        `checkpoint_run_id` is the sync that saved the checkpoint.
        """
        saved: dict[str, Any] | None = ctx.connector_state.get("pending")
        if saved is None:
            return cls(ctx, set())
        ids = set(saved["document_ids"])
        if saved["sync_run_id"] != checkpoint_run_id:
            indexed.update(dict.fromkeys(ids, UNKNOWN_ACCESS))
        elif checkpoint_run_id != ctx.sync_run_id:
            ids = set()
        pending = cls(ctx, ids)
        await pending._save()
        return pending

    async def add(self, ids: Iterable[str], indexed: dict[str, str]) -> None:
        """Call this before sending the changes."""
        ids = set(ids)
        indexed.update(dict.fromkeys(ids, UNKNOWN_ACCESS))
        if not ids <= self._ids:
            self._ids |= ids
            await self._save()

    async def _save(self) -> None:
        pending = {
            "sync_run_id": self._ctx.sync_run_id,
            "document_ids": sorted(self._ids),
        }
        await self._ctx.save_connector_state(
            {**self._ctx.connector_state, "pending": pending if self._ids else None}
        )
