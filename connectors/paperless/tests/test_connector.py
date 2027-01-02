"""Unit tests for the PaperlessConnector sync logic."""

from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from omni_connector.models import SyncMode
from paperless_connector.client import AuthenticationError, PaperlessError
from paperless_connector.connector import PaperlessConnector
from paperless_connector.models import PaperlessDocument

# ── Helpers ──────────────────────────────────────────────────────────────────


def _make_ctx(
    source_id: str = "src-1",
) -> MagicMock:
    """Return a mock SyncContext that records emitted documents and sync outcomes."""
    ctx = MagicMock(spec=[])  # spec=[] prevents auto-attribute creation
    ctx.source_id = source_id
    ctx.sync_mode = SyncMode.INCREMENTAL
    ctx.sync_run_id = "run-1"
    ctx.connector_state = {}
    ctx.save_connector_state = AsyncMock()
    ctx.documents_scanned = 0
    ctx.documents_emitted = 0
    ctx.is_cancelled = MagicMock(return_value=False)

    emitted: list[Any] = []
    errors: list[tuple[str, str]] = []
    ctx._emitted = emitted
    ctx._errors = errors
    ctx._failed: list[str] = []
    ctx._completed: list[dict | None] = []
    ctx._saved_checkpoints: list[dict] = []

    async def _emit(doc: Any) -> None:
        emitted.append(doc)
        ctx.documents_emitted += 1

    async def _increment_scanned() -> None:
        ctx.documents_scanned += 1

    async def _emit_error(eid: str, msg: str) -> None:
        errors.append((eid, msg))

    async def _fail(msg: str) -> None:
        ctx._failed.append(msg)

    async def _complete(checkpoint: dict | None = None) -> None:
        ctx._completed.append(checkpoint)

    async def _save_checkpoint(checkpoint: dict) -> None:
        ctx._saved_checkpoints.append(checkpoint)

    # Content storage returns a predictable content_id
    ctx.content_storage = MagicMock()
    ctx.content_storage.save = AsyncMock(return_value="content-id-123")

    ctx.emit_group_membership = AsyncMock()
    ctx.emit_deleted = AsyncMock()
    ctx.emit = AsyncMock(side_effect=_emit)
    ctx.increment_scanned = AsyncMock(side_effect=_increment_scanned)
    ctx.emit_error = AsyncMock(side_effect=_emit_error)
    ctx.fail = AsyncMock(side_effect=_fail)
    ctx.complete = AsyncMock(side_effect=_complete)
    ctx.save_checkpoint = AsyncMock(side_effect=_save_checkpoint)

    return ctx


def _raw_doc(doc_id: int = 1, title: str = "Test Doc") -> dict[str, Any]:
    return {
        "id": doc_id,
        "title": title,
        "content": "OCR text content",
        "created": "2024-01-15T10:00:00Z",
        "added": "2024-01-16T08:00:00Z",
        "modified": "2024-01-17T09:00:00Z",
        "original_file_name": "test.pdf",
        "correspondent": None,
        "document_type": None,
        "tags": [],
        "custom_fields": [],
        "owner": None,
        "permissions": {"view": {"users": [], "groups": []}},
    }


def _parsed_doc(doc_id: int = 1, title: str = "Test Doc") -> PaperlessDocument:
    return PaperlessDocument(
        id=doc_id,
        title=title,
        content="OCR text content",
        created=datetime(2024, 1, 15, tzinfo=timezone.utc),
        added=datetime(2024, 1, 16, tzinfo=timezone.utc),
        modified=datetime(2024, 1, 17, tzinfo=timezone.utc),
        original_file_name="test.pdf",
    )


VALID_CONFIG = {"base_url": "http://paperless.local"}
VALID_CREDENTIALS = {"api_key": "token-abc"}


@pytest.fixture(autouse=True)
def _no_access_lookups():
    """These tests cover the document flow. test_access.py covers access."""
    client = "paperless_connector.connector.PaperlessClient"
    with (
        patch(f"{client}.list_users", new_callable=AsyncMock, return_value=[]),
        patch(f"{client}.load_lookups", new_callable=AsyncMock),
        patch(
            f"{client}.list_document_access", new_callable=AsyncMock, return_value={}
        ),
    ):
        yield


async def _async_iter(items: list):
    """Convert a list into an async generator (for mocking streaming APIs)."""
    for item in items:
        yield item


# ── Connector validation ─────────────────────────────────────────────────────


class TestConnectorProperties:
    def test_name(self) -> None:
        assert PaperlessConnector().name == "paperless_ngx"

    def test_source_types(self) -> None:
        assert PaperlessConnector().source_types == ["paperless_ngx"]

    def test_sync_modes(self) -> None:
        modes = PaperlessConnector().sync_modes
        assert "full" in modes
        assert "incremental" in modes

    def test_search_operators(self) -> None:
        operators = PaperlessConnector().search_operators
        op_map = {op.operator: op for op in operators}
        assert "correspondent" in op_map
        assert op_map["correspondent"].attribute_key == "correspondent"
        assert "type" not in op_map
        assert op_map["doctype"].attribute_key == "document_type"
        assert op_map["doctype"].value_type == "text"
        assert "tag" in op_map
        assert op_map["tag"].attribute_key == "tags"


class TestConnectorConfigValidation:
    async def test_missing_base_url_fails(self) -> None:
        connector = PaperlessConnector()
        ctx = _make_ctx()
        await connector.sync({}, VALID_CREDENTIALS, None, ctx)
        assert ctx._failed
        assert "base_url" in ctx._failed[0]

    async def test_empty_base_url_fails(self) -> None:
        connector = PaperlessConnector()
        ctx = _make_ctx()
        await connector.sync({"base_url": ""}, VALID_CREDENTIALS, None, ctx)
        assert ctx._failed
        assert "base_url" in ctx._failed[0]

    async def test_whitespace_only_base_url_fails(self) -> None:
        connector = PaperlessConnector()
        ctx = _make_ctx()
        await connector.sync({"base_url": "   "}, VALID_CREDENTIALS, None, ctx)
        assert ctx._failed
        assert "base_url" in ctx._failed[0]

    async def test_missing_api_key_fails(self) -> None:
        connector = PaperlessConnector()
        ctx = _make_ctx()
        await connector.sync(VALID_CONFIG, {}, None, ctx)
        assert ctx._failed
        assert "api_key" in ctx._failed[0]

    async def test_empty_api_key_fails(self) -> None:
        connector = PaperlessConnector()
        ctx = _make_ctx()
        await connector.sync(VALID_CONFIG, {"api_key": ""}, None, ctx)
        assert ctx._failed
        assert "api_key" in ctx._failed[0]


# ── Sync behaviour ───────────────────────────────────────────────────────────


class TestFullSync:
    async def test_full_sync_emits_documents(self) -> None:
        connector = PaperlessConnector()
        ctx = _make_ctx()
        raw_docs = [_raw_doc(1, "Doc A"), _raw_doc(2, "Doc B")]

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=lambda **kw: _async_iter(raw_docs),
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.parse_document",
                new_callable=AsyncMock,
                side_effect=lambda r: _parsed_doc(r["id"], r["title"]),
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        assert len(ctx._emitted) == 2
        assert ctx._completed, "sync should complete successfully"

    async def test_first_sync_without_checkpoint_fetches_all(self) -> None:
        """First sync (no prior checkpoint) should fetch all documents (modified_after=None)."""
        connector = PaperlessConnector()
        ctx = _make_ctx()

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=lambda **kw: _async_iter([]),
            ) as mock_list,
            patch(
                "paperless_connector.connector.PaperlessClient.parse_document",
                new_callable=AsyncMock,
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        # Without checkpoint, modified_after should be None
        mock_list.assert_called_once_with(modified_after=None)

    async def test_documents_scanned_count_incremented(self) -> None:
        connector = PaperlessConnector()
        ctx = _make_ctx()
        raw_docs = [_raw_doc(1), _raw_doc(2), _raw_doc(3)]

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=lambda **kw: _async_iter(raw_docs),
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.parse_document",
                new_callable=AsyncMock,
                side_effect=lambda r: _parsed_doc(r["id"]),
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        assert ctx.documents_scanned == 3

    async def test_checkpoint_saved_after_completion(self) -> None:
        connector = PaperlessConnector()
        ctx = _make_ctx()

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=lambda **kw: _async_iter([_raw_doc(1)]),
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.parse_document",
                new_callable=AsyncMock,
                return_value=_parsed_doc(1),
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        assert ctx._completed
        final_checkpoint = ctx._completed[0]
        assert final_checkpoint is not None
        assert "last_sync_at" in final_checkpoint

    async def test_document_processing_error_continues_sync(self) -> None:
        """A single bad document should not abort the entire sync."""
        connector = PaperlessConnector()
        ctx = _make_ctx()
        raw_docs = [_raw_doc(1, "Good"), _raw_doc(2, "Bad"), _raw_doc(3, "Also Good")]

        def _parse_side_effect(raw: dict[str, Any]) -> PaperlessDocument:
            if raw["id"] == 2:
                raise ValueError("Simulated parsing error")
            return _parsed_doc(raw["id"], raw["title"])

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=lambda **kw: _async_iter(raw_docs),
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.parse_document",
                new_callable=AsyncMock,
                side_effect=_parse_side_effect,
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        # 2 good documents emitted, 1 error reported
        assert len(ctx._emitted) == 2
        assert len(ctx._errors) == 1
        assert ctx._completed, "sync should complete despite one error"

    async def test_client_closed_after_successful_sync(self) -> None:
        """Client.close() must be called even after successful sync."""
        connector = PaperlessConnector()
        ctx = _make_ctx()

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=lambda **kw: _async_iter([]),
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.parse_document",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.close",
                new_callable=AsyncMock,
            ) as mock_close,
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        mock_close.assert_called_once()

    async def test_client_closed_after_failed_sync(self) -> None:
        """Client.close() must be called even when sync fails."""
        connector = PaperlessConnector()
        ctx = _make_ctx()

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
                side_effect=AuthenticationError("Invalid token"),
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.close",
                new_callable=AsyncMock,
            ) as mock_close,
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        mock_close.assert_called_once()


class TestIncrementalSync:
    async def test_checkpoint_driven_incremental_passes_modified_after(self) -> None:
        """When checkpoint has last_sync_at, list_documents is called with modified_after."""
        connector = PaperlessConnector()
        checkpoint = {"last_sync_at": "2024-06-01T00:00:00+00:00"}
        ctx = _make_ctx()

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=lambda **kw: _async_iter([]),
            ) as mock_list,
            patch(
                "paperless_connector.connector.PaperlessClient.parse_document",
                new_callable=AsyncMock,
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, checkpoint, ctx)

        call_kwargs = mock_list.call_args
        modified_after = call_kwargs.kwargs.get("modified_after")
        assert modified_after is not None
        assert modified_after.year == 2024
        assert modified_after.month == 6

    async def test_no_checkpoint_fetches_all(self) -> None:
        """Without prior checkpoint, all documents are fetched (modified_after=None)."""
        connector = PaperlessConnector()
        ctx = _make_ctx()

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=lambda **kw: _async_iter([]),
            ) as mock_list,
            patch(
                "paperless_connector.connector.PaperlessClient.parse_document",
                new_callable=AsyncMock,
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        mock_list.assert_called_once_with(modified_after=None)

    async def test_empty_checkpoint_fetches_all(self) -> None:
        """Empty checkpoint dict should also fetch all."""
        connector = PaperlessConnector()
        ctx = _make_ctx()

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=lambda **kw: _async_iter([]),
            ) as mock_list,
            patch(
                "paperless_connector.connector.PaperlessClient.parse_document",
                new_callable=AsyncMock,
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, {}, ctx)

        mock_list.assert_called_once_with(modified_after=None)

    async def test_malformed_last_sync_at_fetches_all(self) -> None:
        """Malformed timestamp in checkpoint should fall back to full sync."""
        connector = PaperlessConnector()
        checkpoint = {"last_sync_at": "not-a-timestamp"}
        ctx = _make_ctx()

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=lambda **kw: _async_iter([]),
            ) as mock_list,
            patch(
                "paperless_connector.connector.PaperlessClient.parse_document",
                new_callable=AsyncMock,
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, checkpoint, ctx)

        mock_list.assert_called_once_with(modified_after=None)

    async def test_incremental_updates_checkpoint_after_completion(self) -> None:
        """Incremental sync should save a new last_sync_at timestamp."""
        connector = PaperlessConnector()
        checkpoint = {"last_sync_at": "2024-01-01T00:00:00+00:00"}
        ctx = _make_ctx()

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=lambda **kw: _async_iter([_raw_doc(1)]),
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.parse_document",
                new_callable=AsyncMock,
                return_value=_parsed_doc(1),
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, checkpoint, ctx)

        assert ctx._completed
        checkpoint = ctx._completed[0]
        assert checkpoint is not None
        assert "last_sync_at" in checkpoint
        # New timestamp should be different from the old one
        assert checkpoint["last_sync_at"] != "2024-01-01T00:00:00+00:00"


class TestAuthFailures:
    async def test_authentication_error_during_validate(self) -> None:
        connector = PaperlessConnector()
        ctx = _make_ctx()

        with patch(
            "paperless_connector.connector.PaperlessClient.validate",
            new_callable=AsyncMock,
            side_effect=AuthenticationError("Invalid token"),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        assert ctx._failed
        assert "Authentication" in ctx._failed[0]

    async def test_connection_error_during_validate(self) -> None:
        connector = PaperlessConnector()
        ctx = _make_ctx()

        with patch(
            "paperless_connector.connector.PaperlessClient.validate",
            new_callable=AsyncMock,
            side_effect=PaperlessError("Connection refused"),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        assert ctx._failed
        assert "Connection" in ctx._failed[0]

    async def test_auth_error_during_document_listing(self) -> None:
        connector = PaperlessConnector()
        ctx = _make_ctx()

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=AuthenticationError("Token expired"),
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        assert ctx._failed

    async def test_unexpected_exception_handled(self) -> None:
        """Unexpected exceptions should be caught and reported via ctx.fail."""
        connector = PaperlessConnector()
        ctx = _make_ctx()

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=RuntimeError("Unexpected failure"),
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        assert ctx._failed


class TestCancellation:
    async def test_cancelled_mid_sync_stops_processing(self) -> None:
        connector = PaperlessConnector()
        ctx = _make_ctx()
        raw_docs = [_raw_doc(i) for i in range(1, 6)]

        call_count = 0

        def _cancel_after_first(v: bool = False) -> bool:
            nonlocal call_count
            call_count += 1
            return call_count > 1  # Cancel after first document

        ctx.is_cancelled = MagicMock(side_effect=_cancel_after_first)

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=lambda **kw: _async_iter(raw_docs),
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.parse_document",
                new_callable=AsyncMock,
                side_effect=lambda r: _parsed_doc(r["id"]),
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        # Should have processed fewer than all 5 documents
        assert ctx.documents_scanned < 5
        assert ctx._failed, "Cancelled sync should call ctx.fail"


class TestCheckpointing:
    async def test_checkpoint_interval_triggers_checkpoint_save(self) -> None:
        """Checkpoint should be saved every CHECKPOINT_INTERVAL documents."""
        from paperless_connector.config import CHECKPOINT_INTERVAL

        connector = PaperlessConnector()
        ctx = _make_ctx()
        # Generate more docs than the checkpoint interval
        raw_docs = [_raw_doc(i) for i in range(1, CHECKPOINT_INTERVAL + 5)]

        with (
            patch(
                "paperless_connector.connector.PaperlessClient.validate",
                new_callable=AsyncMock,
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.list_documents",
                side_effect=lambda **kw: _async_iter(raw_docs),
            ),
            patch(
                "paperless_connector.connector.PaperlessClient.parse_document",
                new_callable=AsyncMock,
                side_effect=lambda r: _parsed_doc(r["id"]),
            ),
        ):
            await connector.sync(VALID_CONFIG, VALID_CREDENTIALS, None, ctx)

        # At least one checkpoint should have been saved
        assert len(ctx._saved_checkpoints) >= 1
        assert "last_sync_at" in ctx._saved_checkpoints[0]
