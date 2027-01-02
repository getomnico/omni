import logging
import os
from typing import Any

import httpx
from pydantic import ValidationError

from .config import SdkConfig, read_connector_secret
from .exceptions import SdkClientError, ServiceOverloadedError
from .models import (
    ConnectorEvent,
    DocumentIdsPage,
    SdkSourceSyncData,
    UnseenDecisionResponse,
)

logger = logging.getLogger(__name__)

# Extraction can OCR a scanned file for minutes, and the AI service stops
# working on a file once its client gave up, so extraction waits longer than
# other requests: longer than the AI service's own limit per file
# (OCR_TIMEOUT_SECONDS plus 5 minutes, 15 minutes by default) plus time in
# its queue.
EXTRACT_TIMEOUT_SECONDS = 30 * 60


def _response_field(response: httpx.Response, field: str) -> str:
    payload = response.json()
    value = payload.get(field) if isinstance(payload, dict) else None
    if not isinstance(value, str):
        raise SdkClientError(f"Response did not contain a string {field!r}")
    return value


class SdkClient:
    """HTTP client for communicating with connector-manager SDK endpoints."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float = 30.0,
        *,
        config: SdkConfig | None = None,
    ):
        if config is not None and base_url is not None:
            raise ValueError("Pass either config or base_url, not both")
        if config is None:
            manager_url = base_url or os.environ.get("CONNECTOR_MANAGER_URL", "")
            config = SdkConfig(
                connector_manager_url=manager_url,
                connector_secret=read_connector_secret(),
                request_timeout=timeout,
            )
        self.config = config
        self.base_url = config.connector_manager_url
        self._timeout = config.request_timeout
        self._client: httpx.AsyncClient | None = None

    @classmethod
    def from_env(cls) -> "SdkClient":
        return cls(config=SdkConfig.from_env())

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                headers={"Omni-Caller-Secret": self.config.connector_secret},
            )
        return self._client

    async def fetch_source_sync_data(self, source_id: str) -> SdkSourceSyncData:
        """Fetch source sync data from connector-manager."""
        client = await self._get_client()
        response = await client.get(
            f"{self.base_url}/sdk/source/{source_id}/sync-config"
        )

        if not response.is_success:
            raise SdkClientError(
                f"Failed to fetch source sync data: {response.status_code} - {response.text}"
            )

        try:
            return SdkSourceSyncData.model_validate(response.json())
        except ValidationError as e:
            logger.error(
                "Failed to deserialize source sync data for %s: %s",
                source_id,
                e,
            )
            raise SdkClientError(f"Invalid source sync data response: {e}") from e

    async def emit_event(
        self,
        sync_run_id: str,
        source_id: str,
        event: ConnectorEvent,
    ) -> None:
        """Emit a connector event (document or group membership) to the queue."""
        logger.debug("SDK: Emitting event for sync_run=%s", sync_run_id)

        payload = {
            "sync_run_id": sync_run_id,
            "source_id": source_id,
            "event": event.to_dict(),
        }

        client = await self._get_client()
        response = await client.post(
            f"{self.base_url}/sdk/events",
            json=payload,
        )

        if not response.is_success:
            raise SdkClientError(
                f"Failed to emit event: {response.status_code} - {response.text}"
            )

    async def emit_event_batch(
        self,
        sync_run_id: str,
        source_id: str,
        events: list[ConnectorEvent],
    ) -> None:
        """Emit a batch of connector events to the queue in a single request."""
        if not events:
            return

        logger.debug(
            "SDK: Emitting batch of %d events for sync_run=%s",
            len(events),
            sync_run_id,
        )

        payload = {
            "sync_run_id": sync_run_id,
            "source_id": source_id,
            "events": [event.to_dict() for event in events],
        }

        client = await self._get_client()
        response = await client.post(
            f"{self.base_url}/sdk/events/batch",
            json=payload,
        )

        if not response.is_success:
            raise SdkClientError(
                f"Failed to emit event batch ({len(events)} events): "
                f"{response.status_code} - {response.text}"
            )

    async def extract_and_store_content(
        self,
        sync_run_id: str,
        data: bytes,
        mime_type: str,
        filename: str | None = None,
    ) -> str:
        """Extract text from binary file content and store it, returning content_id.

        The connector manager extracts text based on the MIME type (PDF, DOCX,
        XLSX, PPTX, HTML, etc.) and stores the result.
        """
        logger.debug(
            "SDK: Extracting content for sync_run=%s, mime=%s, size=%d",
            sync_run_id,
            mime_type,
            len(data),
        )

        files: dict[str, Any] = {
            "data": ("file", data, "application/octet-stream"),
        }
        form_data: dict[str, str] = {
            "sync_run_id": sync_run_id,
            "mime_type": mime_type,
        }
        if filename is not None:
            form_data["filename"] = filename

        client = await self._get_client()
        response = await client.post(
            f"{self.base_url}/sdk/extract-content",
            data=form_data,
            files=files,
            timeout=max(self._timeout, EXTRACT_TIMEOUT_SECONDS),
        )

        if response.status_code == 429:
            retry_after = int(response.headers.get("retry-after", "30"))
            raise ServiceOverloadedError(
                f"Extraction service overloaded: {response.text}",
                retry_after=retry_after,
            )

        if not response.is_success:
            raise SdkClientError(
                f"Failed to extract content: {response.status_code} - {response.text}"
            )

        return _response_field(response, "content_id")

    async def extract_text(
        self,
        sync_run_id: str,
        data: bytes,
        mime_type: str,
        filename: str | None = None,
    ) -> str:
        """Extract text from binary file content without storing.

        Same extraction as extract_and_store_content (uses Docling when
        enabled) but returns the extracted text instead of storing it.
        Use when the caller needs to post-process or combine text before
        storing.
        """
        logger.debug(
            "SDK: Extracting text for sync_run=%s, mime=%s, size=%d",
            sync_run_id,
            mime_type,
            len(data),
        )

        files: dict[str, Any] = {
            "data": ("file", data, "application/octet-stream"),
        }
        form_data: dict[str, str] = {
            "sync_run_id": sync_run_id,
            "mime_type": mime_type,
        }
        if filename is not None:
            form_data["filename"] = filename

        client = await self._get_client()
        response = await client.post(
            f"{self.base_url}/sdk/extract-text",
            data=form_data,
            files=files,
            timeout=max(self._timeout, EXTRACT_TIMEOUT_SECONDS),
        )

        if response.status_code == 429:
            retry_after = int(response.headers.get("retry-after", "30"))
            raise ServiceOverloadedError(
                f"Extraction service overloaded: {response.text}",
                retry_after=retry_after,
            )

        if not response.is_success:
            raise SdkClientError(
                f"Failed to extract text: {response.status_code} - {response.text}"
            )

        return _response_field(response, "text")

    async def store_content(
        self,
        sync_run_id: str,
        content: str,
        content_type: str | None = "text/plain",
    ) -> str:
        """Store content and return content_id."""
        logger.debug("SDK: Storing content for sync_run=%s", sync_run_id)

        payload = {
            "sync_run_id": sync_run_id,
            "content": content,
            "content_type": content_type,
        }

        client = await self._get_client()
        response = await client.post(
            f"{self.base_url}/sdk/content",
            json=payload,
        )

        if not response.is_success:
            raise SdkClientError(
                f"Failed to store content: {response.status_code} - {response.text}"
            )

        return _response_field(response, "content_id")

    async def update_checkpoint(
        self, sync_run_id: str, checkpoint: dict[str, Any]
    ) -> None:
        """Persist a run-scoped sync checkpoint to the manager."""
        logger.debug("SDK: Updating checkpoint for sync_run=%s", sync_run_id)

        client = await self._get_client()
        response = await client.put(
            f"{self.base_url}/sdk/sync/{sync_run_id}/checkpoint",
            json=checkpoint,
        )

        if not response.is_success:
            raise SdkClientError(
                f"Failed to update checkpoint: {response.status_code} - {response.text}"
            )

    async def update_connector_state(
        self, source_id: str, connector_state: dict[str, Any]
    ) -> None:
        """Persist non-checkpoint connector metadata to the manager."""
        logger.debug("SDK: Updating connector state for source=%s", source_id)

        client = await self._get_client()
        response = await client.put(
            f"{self.base_url}/sdk/source/{source_id}/connector-state",
            json=connector_state,
        )

        if not response.is_success:
            raise SdkClientError(
                f"Failed to update connector state: {response.status_code} - {response.text}"
            )

    async def heartbeat(self, sync_run_id: str) -> None:
        """Send heartbeat to update last_activity_at."""
        logger.debug("SDK: Heartbeat for sync_run=%s", sync_run_id)

        client = await self._get_client()
        response = await client.post(
            f"{self.base_url}/sdk/sync/{sync_run_id}/heartbeat"
        )

        if not response.is_success:
            raise SdkClientError(
                f"Failed to heartbeat: {response.status_code} - {response.text}"
            )

    async def list_documents(
        self, sync_run_id: str, after: str | None = None
    ) -> DocumentIdsPage | None:
        """One page of the ids Omni holds for the sync's source, after the id `after`.

        Leaves out documents indexed since the sync started. None if this Omni version is
        too old to know the request.
        """
        client = await self._get_client()
        response = await client.get(
            f"{self.base_url}/sdk/sync/{sync_run_id}/documents",
            params={"after": after} if after is not None else None,
        )
        # The connector manager's own 404, such as for an unknown sync, has a message.
        if response.status_code == 404 and not response.content:
            return None
        if not response.is_success:
            raise SdkClientError(
                f"Failed to list documents: {response.status_code} - {response.text}"
            )
        return DocumentIdsPage.model_validate_json(response.content)

    async def add_unseen_documents(
        self, sync_run_id: str, document_ids: list[str]
    ) -> None:
        """Report documents of the source that the sync didn't see."""
        client = await self._get_client()
        response = await client.post(
            f"{self.base_url}/sdk/sync/{sync_run_id}/unseen",
            json={"document_ids": document_ids},
        )
        if not response.is_success:
            raise SdkClientError(
                f"Failed to report unseen documents: "
                f"{response.status_code} - {response.text}"
            )

    async def decide_unseen_documents(
        self, sync_run_id: str, seen: int, unseen: int
    ) -> UnseenDecisionResponse:
        """Ask whether the reported documents can be removed."""
        client = await self._get_client()
        response = await client.post(
            f"{self.base_url}/sdk/sync/{sync_run_id}/unseen/decide",
            json={"seen": seen, "unseen": unseen},
        )
        if not response.is_success:
            raise SdkClientError(
                f"Failed to decide about unseen documents: "
                f"{response.status_code} - {response.text}"
            )
        return UnseenDecisionResponse.model_validate_json(response.content)

    async def remove_unseen_documents(self, sync_run_id: str) -> DocumentIdsPage:
        """Remove the next page of documents that the decision cleared."""
        client = await self._get_client()
        response = await client.post(
            f"{self.base_url}/sdk/sync/{sync_run_id}/unseen/remove"
        )
        if not response.is_success:
            raise SdkClientError(
                f"Failed to remove unseen documents: "
                f"{response.status_code} - {response.text}"
            )
        return DocumentIdsPage.model_validate_json(response.content)

    async def increment_scanned(self, sync_run_id: str) -> None:
        """Increment scanned count and update heartbeat."""
        logger.debug("SDK: Incrementing scanned for sync_run=%s", sync_run_id)

        client = await self._get_client()
        response = await client.post(
            f"{self.base_url}/sdk/sync/{sync_run_id}/scanned",
            json={"count": 1},
        )

        if not response.is_success:
            raise SdkClientError(
                f"Failed to increment scanned: {response.status_code} - {response.text}"
            )

    async def complete(
        self,
        sync_run_id: str,
        documents_scanned: int,
        documents_updated: int,
        checkpoint: dict[str, Any] | None = None,
    ) -> None:
        """Mark sync as completed."""
        logger.info("SDK: Completing sync_run=%s", sync_run_id)

        payload: dict[str, Any] = {
            "documents_scanned": documents_scanned,
            "documents_updated": documents_updated,
        }
        if checkpoint is not None:
            await self.update_checkpoint(sync_run_id, checkpoint)

        client = await self._get_client()
        response = await client.post(
            f"{self.base_url}/sdk/sync/{sync_run_id}/complete",
            json=payload,
        )

        if not response.is_success:
            raise SdkClientError(
                f"Failed to complete: {response.status_code} - {response.text}"
            )

    async def fail(self, sync_run_id: str, error: str) -> None:
        """Mark sync as failed."""
        logger.info("SDK: Failing sync_run=%s: %s", sync_run_id, error)

        client = await self._get_client()
        response = await client.post(
            f"{self.base_url}/sdk/sync/{sync_run_id}/fail",
            json={"error": error},
        )

        if not response.is_success:
            raise SdkClientError(
                f"Failed to mark as failed: {response.status_code} - {response.text}"
            )

    async def register(self, manifest: dict[str, Any]) -> None:
        """Register this connector with the connector manager."""
        logger.debug("SDK: Registering connector")

        client = await self._get_client()
        response = await client.post(
            f"{self.base_url}/sdk/register",
            json=manifest,
        )

        if not response.is_success:
            raise SdkClientError(
                f"Failed to register: {response.status_code} - {response.text}"
            )

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None
