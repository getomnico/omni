"""What remove_unseen() asks of the connector manager."""

import json

import pytest
from httpx import Response

from omni_connector import (
    Document,
    SdkClientError,
    SyncContext,
    SyncMode,
    UnseenRemoval,
)

PAGE = 1_000


class Manager:
    def __init__(self, respx_mock, documents: int, decision: str):
        self.documents = names(0, documents)
        self.decision = decision
        self.waiting = False
        self.calls: list[str] = []
        self.unseen: list[str] = []
        self.largest_request = 0
        self.decided: dict[str, int] | None = None
        self.on_remove = lambda: None
        respx_mock.get("/sdk/sync/run-1/documents").mock(side_effect=self._list)
        respx_mock.post("/sdk/sync/run-1/unseen").mock(side_effect=self._add)
        respx_mock.post("/sdk/sync/run-1/unseen/decide").mock(side_effect=self._decide)
        respx_mock.post("/sdk/sync/run-1/unseen/remove").mock(side_effect=self._remove)

    def _page(self, ids: list[str]) -> Response:
        page = ids[:PAGE]
        return Response(200, json={"document_ids": page, "done": len(page) < PAGE})

    def _list(self, request):
        self.calls.append("list")
        after = request.url.params.get("after")
        return self._page([id for id in self.documents if after is None or id > after])

    def _add(self, request):
        self.calls.append("unseen")
        ids = json.loads(request.content)["document_ids"]
        self.largest_request = max(self.largest_request, len(ids))
        self.unseen += ids
        return Response(200, json={"status": "ok"})

    def _decide(self, request):
        self.calls.append("decide")
        self.decided = json.loads(request.content)
        return Response(200, json={"decision": self.decision, "waiting": self.waiting})

    def _remove(self, request):
        self.calls.append("remove")
        self.on_remove()
        response = self._page(self.unseen)
        self.unseen = self.unseen[PAGE:]
        return response


def names(first: int, end: int) -> list[str]:
    return [f"doc/{n:05}&x" for n in range(first, end)]


def context(sdk_client, mode=SyncMode.FULL, is_resume=False) -> SyncContext:
    return SyncContext(
        sdk_client, "run-1", "source-1", sync_mode=mode, is_resume=is_resume
    )


def document(external_id: str) -> Document:
    return Document(external_id=external_id, title="Title", content_id="content")


async def test_removes_only_what_was_neither_seen_nor_deleted(
    sdk_client, mock_connector_manager
):
    manager = Manager(mock_connector_manager, 4_000, "remove")
    ctx = context(sdk_client, SyncMode.INCREMENTAL)
    ids = names(0, 4_000)
    await ctx.emit(document(ids[0]))
    await ctx.emit_updated(document(ids[1]))
    await ctx.emit_deleted(ids[2])
    ctx.mark_seen(ids[3:1_500])

    assert await ctx.remove_unseen() == UnseenRemoval(ids[1_500:], True)
    assert manager.largest_request == 1_000
    assert manager.decided == {"seen": 1_499, "unseen": 2_500}


async def test_removes_nothing_unless_the_manager_says_so(
    sdk_client, mock_connector_manager
):
    manager = Manager(mock_connector_manager, 10, "wait")
    assert await context(sdk_client).remove_unseen() == UnseenRemoval()
    assert manager.calls == ["list", "unseen", "decide"]


@pytest.mark.parametrize(
    "mode,is_resume,cancelled",
    [
        (SyncMode.FULL, True, False),
        (SyncMode.FULL, False, True),
        (SyncMode.REALTIME, False, False),
    ],
)
async def test_resumed_cancelled_and_realtime_syncs_ask_for_nothing(
    sdk_client, mock_connector_manager, mode, is_resume, cancelled
):
    manager = Manager(mock_connector_manager, 10, "remove")
    ctx = context(sdk_client, mode, is_resume)
    ctx.mark_seen(names(0, 1))
    if cancelled:
        ctx._set_cancelled()
    assert await ctx.remove_unseen() == UnseenRemoval()
    assert manager.calls == []


async def test_cancelling_stops_the_removal_and_returns_what_was_removed(
    sdk_client, mock_connector_manager
):
    manager = Manager(mock_connector_manager, 3_000, "remove")
    ctx = context(sdk_client)
    ctx.mark_seen(["another"])
    manager.on_remove = ctx._set_cancelled
    assert await ctx.remove_unseen() == UnseenRemoval(names(0, 1_000), False)


async def test_is_not_complete_while_documents_wait(sdk_client, mock_connector_manager):
    manager = Manager(mock_connector_manager, 10, "remove")
    manager.waiting = True
    removal = await context(sdk_client).remove_unseen()
    assert removal == UnseenRemoval(names(0, 10), False)


async def test_removes_nothing_when_the_manager_is_too_old(
    sdk_client, mock_connector_manager
):
    mock_connector_manager.get("/sdk/sync/run-1/documents").respond(404)
    assert await context(sdk_client).remove_unseen() == UnseenRemoval()


@pytest.mark.parametrize("status", [404, 500])
async def test_fails_when_the_manager_answers_with_an_error(
    sdk_client, mock_connector_manager, status
):
    mock_connector_manager.get("/sdk/sync/run-1/documents").respond(
        status, json={"error": "Sync run not found: run-1"}
    )
    with pytest.raises(SdkClientError):
        await context(sdk_client).remove_unseen()
