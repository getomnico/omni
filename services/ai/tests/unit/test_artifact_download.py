"""The artifact download route against a stand-in for the sandbox."""

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import HTTPException

from routers.chat import download_artifact

pytestmark = pytest.mark.unit


class Body(httpx.AsyncByteStream):
    def __init__(self) -> None:
        self.sent = 0
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for _ in range(3):
            self.sent += 1
            yield b"part"

    async def aclose(self) -> None:
        self.closed = True


def use_sandbox(monkeypatch: pytest.MonkeyPatch, status: int) -> Body:
    body = Body()
    client = httpx.AsyncClient

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status, headers={"content-type": "video/mp4"}, stream=body
        )

    monkeypatch.setattr("routers.chat.SANDBOX_URL", "http://sandbox.test")
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda timeout: client(timeout=timeout, transport=httpx.MockTransport(respond)),
    )
    return body


async def test_download_is_passed_on_in_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    body = use_sandbox(monkeypatch, 200)
    response = await download_artifact(
        request=None, chat_id="chat", path="film.mp4", v=None, preview=None
    )
    assert response.media_type == "video/mp4"

    parts = response.body_iterator
    assert await anext(parts) == b"part"
    assert body.sent == 1
    assert [part async for part in parts] == [b"part", b"part"]
    assert body.closed


@pytest.mark.parametrize(("status", "expected"), [(404, 404), (400, 502)])
async def test_sandbox_errors_close_the_connection(
    monkeypatch: pytest.MonkeyPatch, status: int, expected: int
) -> None:
    body = use_sandbox(monkeypatch, status)
    with pytest.raises(HTTPException) as raised:
        await download_artifact(
            request=None, chat_id="chat", path="film.mp4", v=None, preview=None
        )
    assert raised.value.status_code == expected
    assert body.closed
