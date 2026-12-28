"""HTTP clients for addresses that an admin enters, such as model provider URLs.

They connect to public addresses and to private networks, where people run their own model
servers. They never connect to this server itself or to cloud metadata services. An operator
can turn private networks off with ``ALLOW_PRIVATE_ADDRESSES=false``.

The check runs when the connection is made, on the address that is connected to, so redirects
and DNS changes can't get around it. With an HTTP proxy the proxy picks the address, so it has
to refuse private ones itself: this only checks what the host resolves to here.

Every request also has ``Omni-Outbound``, which Omni's own services refuse.
"""

import asyncio
import ipaddress
import os
import re
import socket
from collections.abc import Iterable
from contextvars import ContextVar
from typing import Any

import httpcore
import httpx
from httpx._utils import get_environment_proxies
from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

ALLOW_PRIVATE_ENV = "ALLOW_PRIVATE_ADDRESSES"
# The same header as in shared/src/net.rs.
OUTBOUND_HEADER = "Omni-Outbound"

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

# The same ranges as `is_public_ip` in shared/src/net.rs.
_NOT_PUBLIC_V4 = [
    ipaddress.IPv4Network(network)
    for network in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "168.63.129.16/32",  # Azure's host service
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.88.99.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/3",
    )
]
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")
_PUBLIC_V6 = ipaddress.IPv6Network("2000::/3")
_NOT_PUBLIC_V6 = [
    ipaddress.IPv6Network(network)
    for network in ("2001::/23", "2001:db8::/32", "2002::/16", "3fff::/20")
]


def is_public_ip(ip: IPAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public_ip(ip.ipv4_mapped)
        if ip in _NAT64:
            return is_public_ip(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        return ip in _PUBLIC_V6 and not any(ip in net for net in _NOT_PUBLIC_V6)
    return not any(ip in net for net in _NOT_PUBLIC_V4)


# The same ranges as `is_private_network_ip` in shared/src/net.rs.
_PRIVATE_NETWORKS = [
    ipaddress.ip_network(network)
    for network in (
        "10.0.0.0/8",
        "100.64.0.0/10",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "fc00::/7",
    )
]
# Cloud metadata services inside those ranges: AWS, Google Cloud and Alibaba Cloud.
_METADATA = [
    ipaddress.ip_address(address)
    for address in ("fd00:ec2::254", "fd20:ce::254", "100.100.100.200")
]


def is_private_network_ip(ip: IPAddress) -> bool:
    """Whether an address can belong to another machine on a private network."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return is_private_network_ip(ip.ipv4_mapped)
    return ip not in _METADATA and any(ip in net for net in _PRIVATE_NETWORKS)


class AddressNotAllowed(httpcore.ConnectError):
    """A connection to an address that Omni doesn't use for providers."""


# Whether the request being sent was redirected here from another host.
_redirected: ContextVar[bool] = ContextVar("redirected", default=False)


def _check(host: str, addresses: Iterable[str]) -> None:
    for address in addresses:
        # A zone id ("fe80::1%eth0") only occurs on link-local addresses.
        ip = ipaddress.ip_address(address.split("%")[0])
        if is_public_ip(ip):
            continue
        if ip.is_loopback:
            raise AddressNotAllowed(
                f"{host} is the Omni container itself. For a server on the same machine, "
                "use the machine's own address"
            )
        if not is_private_network_ip(ip):
            raise AddressNotAllowed(f"{host} has a reserved address")
        if os.getenv(ALLOW_PRIVATE_ENV, "").strip().lower() in (
            "false",
            "0",
            "no",
            "off",
        ):
            raise AddressNotAllowed(
                f"{host} has a private address, which this Omni server doesn't allow"
            )
        if _redirected.get():
            raise AddressNotAllowed(
                f"The server redirected to {host}, which has a private address"
            )


async def _lookup(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(
        host, port, type=socket.SOCK_STREAM
    )
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


class _CheckedBackend(httpcore.AsyncNetworkBackend):
    """Looks up the host, checks the addresses, and connects to one of those."""

    def __init__(self) -> None:
        self._backend = httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            addresses = await asyncio.wait_for(_lookup(host, port), timeout)
        except TimeoutError as e:
            raise httpcore.ConnectTimeout(f"Looking up {host} timed out") from e
        except OSError as e:
            raise httpcore.ConnectError(f"Could not find the address of {host}") from e
        _check(host, addresses)

        error: Exception | None = None
        for address in addresses:
            try:
                return await self._backend.connect_tcp(
                    address, port, timeout, local_address, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as e:
                error = e
        raise error or httpcore.ConnectError(f"Could not find the address of {host}")

    async def sleep(self, seconds: float) -> None:
        await self._backend.sleep(seconds)


class _CheckedTransport(httpx.AsyncHTTPTransport):
    """Marks each request, and notes whether it was redirected from another host."""

    _proxied = False

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        request.headers[OUTBOUND_HEADER] = "1"
        # httpx copies a request's extensions to the ones it is redirected to.
        first_host = request.extensions.setdefault("omni_first_host", request.url.host)
        redirected = first_host != request.url.host
        token = _redirected.set(redirected)
        try:
            # A connection that is already open isn't checked again.
            if redirected or self._proxied:
                await self._check_host(request)
            return await super().handle_async_request(request)
        finally:
            _redirected.reset(token)

    async def _check_host(self, request: httpx.Request) -> None:
        host = request.url.host
        try:
            addresses = await _lookup(host, request.url.port or 443)
        except OSError:
            return  # The connection fails too, or the proxy knows the host.
        try:
            _check(host, addresses)
        except AddressNotAllowed as e:
            raise httpx.ConnectError(str(e), request=request) from e


class _CheckedProxyTransport(_CheckedTransport):
    """Goes through the operator's HTTP proxy, which does its own host lookup.

    Hosts that resolve here are still checked. The ones that don't are left to the proxy.
    """

    _proxied = True


_DEFAULT_LIMITS = httpx.Limits(max_connections=1000, max_keepalive_connections=100)


def outbound_client(
    client_type: type[httpx.AsyncClient] = httpx.AsyncClient,
    *,
    limits: httpx.Limits = _DEFAULT_LIMITS,
    **kwargs: Any,
) -> httpx.AsyncClient:
    """An HTTP client for an address that an admin entered.

    ``client_type`` is the SDK's own default client class, to keep its timeouts.
    """
    transport = _CheckedTransport(limits=limits)
    # httpx has no public option for the network backend.
    if not hasattr(transport._pool, "_network_backend"):
        raise RuntimeError("This httpcore version needs another way to check addresses")
    transport._pool._network_backend = _CheckedBackend()
    # Setting a transport turns off httpx's own handling of HTTP_PROXY and NO_PROXY.
    mounts = {
        pattern: _CheckedProxyTransport(proxy=proxy, limits=limits) if proxy else None
        for pattern, proxy in get_environment_proxies().items()
    }
    return client_type(transport=transport, mounts=mounts, **kwargs)


def checked_region(region: str) -> str:
    """A cloud region, which the SDKs put into the host name they connect to."""
    if not re.fullmatch(r"[A-Za-z0-9-]+", region):
        raise ValueError("The region may only contain letters, digits and hyphens")
    return region


def connection_failure_message(error: BaseException) -> str:
    """Says why a connection failed, without repeating what the other server sent."""
    chain: list[BaseException] = []
    current: BaseException | None = error
    while current is not None and current not in chain:
        chain.append(current)
        current = current.__cause__ or current.__context__

    for e in chain:
        if isinstance(e, AddressNotAllowed):
            return str(e)
    for e in chain:
        status = getattr(e, "status_code", None)
        if isinstance(status, int):
            if status in (401, 403):
                return f"The server refused the API key (HTTP {status})"
            if status == 404:
                return "The server has nothing at this address (HTTP 404). Check the URL and model"
            if status == 429:
                return "The server's rate limit or quota was reached (HTTP 429)"
            return f"The server returned an error (HTTP {status})"
    if any(isinstance(e, (TimeoutError, httpx.TimeoutException)) for e in chain):
        return "The server didn't answer in time"
    if any(isinstance(e, httpx.TransportError) for e in chain):
        return "Could not connect to the server"
    return "The server didn't answer the way a model provider does"


class RefuseOutbound:
    """Refuses requests that Omni sent to an address an admin entered."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and OUTBOUND_HEADER in Headers(scope=scope):
            await Response(status_code=403)(scope, receive, send)
            return
        await self._app(scope, receive, send)
