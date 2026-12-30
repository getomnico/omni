"""The clients for admin-entered addresses stay away from Omni itself and metadata services."""

import asyncio
import ipaddress
import socket
from collections.abc import AsyncIterator

import httpx
import openai
import pytest
import uvicorn
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse

import outbound
from embeddings import EmbeddingRequestError
from outbound import (
    RefuseOutbound,
    checked_region,
    connection_failure_detail,
    connection_failure_message,
    outbound_client,
)


@pytest.fixture(autouse=True)
def no_proxy_settings(monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)


@pytest.fixture
async def server() -> AsyncIterator[tuple[int, list[bytes]]]:
    """A local server: its port, and the first line of each request it got."""
    requests: list[bytes] = []

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        requests.append(await reader.readline())
        while (await reader.readline()).strip():
            pass
        if b"/redirect" in requests[-1]:
            port = writer.get_extra_info("sockname")[1]
            head = f"302 Found\r\nLocation: http://second.test:{port}/"
        else:
            head = "500 Error"
        body = "internal secret"
        writer.write(
            f"HTTP/1.1 {head}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n{body}".encode()
        )
        await writer.drain()
        writer.close()

    listener = await asyncio.start_server(handle, "127.0.0.1", 0)
    async with listener:
        yield listener.sockets[0].getsockname()[1], requests


@pytest.fixture
def loopback_is_private(monkeypatch):
    """The test server only has a loopback address."""
    monkeypatch.setattr(ipaddress.IPv4Address, "is_loopback", False)
    monkeypatch.setattr(
        outbound,
        "_PRIVATE_NETWORKS",
        [*outbound._PRIVATE_NETWORKS, ipaddress.ip_network("127.0.0.0/8")],
    )


def _resolve(monkeypatch, hosts: dict[str, list[str]]) -> None:
    async def lookup(host: str, port: int) -> list[str]:
        if host not in hosts:
            raise socket.gaierror("unknown host")
        return hosts[host]

    monkeypatch.setattr(outbound, "_lookup", lookup)


@pytest.mark.parametrize(
    "ip",
    [
        "0.0.0.0",
        "10.1.2.3",
        "100.100.100.200",
        "127.0.0.1",
        "168.63.129.16",
        "169.254.169.254",
        "172.17.0.2",
        "192.168.1.1",
        "198.18.0.1",
        "224.0.0.1",
        "255.255.255.255",
        "::",
        "::1",
        "::ffff:127.0.0.1",
        "64:ff9b::a00:1",
        "64:ff9b:1::a00:1",
        "fd00:ec2::254",
        "fe80::1",
        "2002:a00:1::",
        "2001:db8::1",
        "ff02::1",
    ],
)
def test_private_and_reserved_addresses_are_not_public(ip):
    assert not outbound.is_public_ip(ipaddress.ip_address(ip))


@pytest.mark.parametrize(
    "ip", ["93.184.216.34", "2606:4700::1111", "64:ff9b::5db8:d822"]
)
def test_public_addresses(ip):
    assert outbound.is_public_ip(ipaddress.ip_address(ip))


@pytest.mark.parametrize(
    "ip", ["10.0.0.5", "172.17.0.1", "192.168.1.9", "100.64.0.1", "fd12::1"]
)
def test_private_networks(ip):
    assert outbound.is_private_network_ip(ipaddress.ip_address(ip))


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "0.0.0.0",
        "169.254.169.254",
        "168.63.129.16",
        "100.100.100.200",
        "::1",
        "::ffff:127.0.0.1",
        "fe80::1",
        "fd00:ec2::254",
        "fd20:ce::254",
        "8.8.8.8",
    ],
)
def test_not_private_networks(ip):
    assert not outbound.is_private_network_ip(ipaddress.ip_address(ip))


@pytest.mark.asyncio
async def test_own_address_gets_no_request(monkeypatch, server):
    port, requests = server
    _resolve(
        monkeypatch,
        {"model.test": ["93.184.216.34", "127.0.0.1"], "127.0.0.1": ["127.0.0.1"]},
    )
    async with outbound_client() as client:
        for host in ("model.test", "127.0.0.1"):
            with pytest.raises(httpx.ConnectError) as error:
                await client.get(f"http://{host}:{port}/")
            message = connection_failure_message(error.value)
            assert f"{host} is the Omni container itself" in message
    assert requests == []


@pytest.mark.asyncio
async def test_private_server_is_reached_but_not_through_a_redirect(
    monkeypatch, server, loopback_is_private
):
    port, requests = server
    _resolve(monkeypatch, {"model.test": ["127.0.0.1"], "second.test": ["127.0.0.1"]})
    async with outbound_client(follow_redirects=True) as client:
        assert (await client.get(f"http://model.test:{port}/")).status_code == 500
        with pytest.raises(httpx.ConnectError, match="second.test"):
            await client.get(f"http://model.test:{port}/redirect")
        assert len(requests) == 2
        # Also when there is an open connection to the other host.
        assert (await client.get(f"http://second.test:{port}/")).status_code == 500
        with pytest.raises(httpx.ConnectError, match="second.test"):
            await client.get(f"http://model.test:{port}/redirect")
    assert len(requests) == 4


@pytest.mark.asyncio
async def test_operator_can_refuse_private_servers(
    monkeypatch, server, loopback_is_private
):
    port, requests = server
    monkeypatch.setenv("ALLOW_PRIVATE_ADDRESSES", "false")
    _resolve(monkeypatch, {"model.test": ["127.0.0.1"]})
    async with outbound_client() as client:
        with pytest.raises(httpx.ConnectError, match="doesn't allow"):
            await client.get(f"http://model.test:{port}/")
    assert requests == []


@pytest.mark.asyncio
async def test_requests_are_marked_and_omni_services_refuse_them(
    monkeypatch, loopback_is_private
):
    seen: list[str | None] = []

    async def service(scope, receive, send):
        await PlainTextResponse("stored credential")(scope, receive, send)

    async def record(scope, receive, send):
        if scope["type"] == "http":
            seen.append(Headers(scope=scope).get("omni-outbound"))
        await RefuseOutbound(service)(scope, receive, send)

    config = uvicorn.Config(record, port=0, lifespan="off", log_level="error")
    app = uvicorn.Server(config)
    task = asyncio.create_task(app.serve())
    while not app.started:
        await asyncio.sleep(0.01)
    port = app.servers[0].sockets[0].getsockname()[1]
    _resolve(monkeypatch, {"connector-manager": ["127.0.0.1"]})
    url = f"http://connector-manager:{port}/sdk/credentials/x"
    async with outbound_client() as client:
        assert (await client.get(url)).status_code == 403
    async with httpx.AsyncClient() as client:
        plain = await client.get(f"http://127.0.0.1:{port}/")
        assert plain.text == "stored credential"
    assert seen == ["1", None]
    app.should_exit = True
    await task


@pytest.mark.asyncio
async def test_environment_proxy_does_not_skip_the_check(monkeypatch, server):
    port, requests = server
    monkeypatch.setenv("ALLOW_PRIVATE_ADDRESSES", "false")
    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{port}")
    _resolve(
        monkeypatch, {"private.test": ["10.0.0.1"], "public.test": ["93.184.216.34"]}
    )
    async with outbound_client() as client:
        with pytest.raises(httpx.ConnectError, match="private.test"):
            await client.get("http://private.test/")
        assert requests == []
        await client.get("http://public.test/")
    assert requests == [b"GET http://public.test/ HTTP/1.1\r\n"]


@pytest.mark.asyncio
async def test_openai_sdk_errors_explain_the_refusal_and_hide_replies(
    monkeypatch, server, loopback_is_private
):
    port, requests = server
    _resolve(monkeypatch, {"lan.test": ["127.0.0.1"], "meta.test": ["169.254.169.254"]})

    async def failure(host: str) -> str:
        async with openai.AsyncOpenAI(
            api_key="x",
            base_url=f"http://{host}:{port}/v1",
            max_retries=0,
            http_client=outbound_client(openai.DefaultAsyncHttpxClient),
        ) as client:
            with pytest.raises(openai.OpenAIError) as error:
                await client.models.list()
            return connection_failure_message(error.value)

    assert "reserved address" in await failure("meta.test")
    assert requests == []
    assert await failure("lan.test") == (
        f"http://lan.test:{port}/v1/models returned an error (HTTP 500)"
    )


def test_failure_message_never_repeats_the_reply():
    error = EmbeddingRequestError("API error: internal secret", 500)
    assert (
        connection_failure_message(error) == "The server returned an error (HTTP 500)"
    )
    assert "secret" not in connection_failure_message(
        ValueError("bad JSON: internal secret")
    )


def test_region_cannot_change_the_host():
    assert checked_region("us-east-1") == "us-east-1"
    for region in ("evil.example/", "a.b", "x@y", "", "us-east-1\n"):
        with pytest.raises(ValueError):
            checked_region(region)


@pytest.mark.asyncio
async def test_failure_says_which_host_was_not_found():
    async with openai.AsyncOpenAI(
        api_key="sk-secret",
        base_url="https://nowhere.invalid/v1",
        max_retries=0,
        http_client=outbound_client(openai.DefaultAsyncHttpxClient),
    ) as client:
        with pytest.raises(openai.APIConnectionError) as error:
            await client.models.list()

    assert connection_failure_message(error.value) == (
        "Host not found: nowhere.invalid. Check the address for typos"
    )
    detail = connection_failure_detail(
        error.value, secret="sk-secret", include_reply=False
    )
    assert "gaierror" in detail
    assert "GET https://nowhere.invalid/v1/models" in detail


@pytest.mark.asyncio
async def test_failure_says_the_connection_was_refused():
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    async with httpx.AsyncClient() as client:
        with pytest.raises(httpx.ConnectError) as error:
            await client.get(f"http://user:password@127.0.0.1:{port}/v1?key=hidden")

    message = connection_failure_message(error.value)
    assert message.startswith(f"Connection refused by 127.0.0.1:{port}.")
    detail = connection_failure_detail(error.value, secret=None, include_reply=False)
    assert "password" not in detail and "hidden" not in detail


def _status_error(status: int, body: str) -> openai.APIStatusError:
    request = httpx.Request("GET", "https://example.com/v1/models")
    response = httpx.Response(status, request=request)
    return openai.APIStatusError(body, response=response, body=None)


def test_status_failure_names_the_address_and_hides_the_key():
    error = _status_error(404, "no such page")
    assert connection_failure_message(error) == (
        "Nothing was found at https://example.com/v1/models (HTTP 404). "
        "Check the path in the URL"
    )
    assert connection_failure_detail(error, secret=None, include_reply=False) == (
        "HTTP 404 Not Found\nGET https://example.com/v1/models"
    )

    error = _status_error(401, "bad key sk-secret-1234, also sk-se*****34")
    detail = connection_failure_detail(
        error, secret="sk-secret-1234", include_reply=True
    )
    assert "bad key [API key], also [API key]" in detail
