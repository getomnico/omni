"""Secrets that Omni's services use to prove who they are when they call each other.

``shared/src/callers.rs`` and ``web/src/lib/server/service-secret.ts`` read the same ones.
"""

import hashlib
import hmac
import os
from collections.abc import Mapping
from enum import Enum
from functools import cache
from pathlib import Path

from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

CALLER_SECRET_HEADER = "Omni-Caller-Secret"
_SECRETS_DIR_ENV = "SERVICE_SECRETS_DIR"
_MIN_SECRET_LENGTH = 32


class Service(Enum):
    """The callers, with the environment variable that has each one's secret."""

    WEB = "WEB_SERVICE_SECRET"
    AI = "AI_SERVICE_SECRET"
    SEARCHER = "SEARCHER_SERVICE_SECRET"
    CONNECTOR_MANAGER = "CONNECTOR_MANAGER_SERVICE_SECRET"


# The paths each caller may use. None means all of them.
ALLOWED_PATHS: Mapping[Service, frozenset[str] | None] = {
    Service.WEB: None,
    Service.SEARCHER: frozenset({"/embeddings", "/prompt"}),
    Service.CONNECTOR_MANAGER: frozenset({"/extract"}),
}
_OPEN_PATHS = frozenset({"/health"})


def secret_from_env(service: Service) -> str:
    """The service's secret from its environment variable, or else from the file with the
    same name in ``SERVICE_SECRETS_DIR``."""
    name = service.value
    value = os.getenv(name, "").strip()
    if not value:
        directory = os.getenv(_SECRETS_DIR_ENV)
        if not directory:
            raise RuntimeError(f"{name} or {_SECRETS_DIR_ENV} must be set")
        value = (Path(directory) / name).read_text().strip()
    if len(value) < _MIN_SECRET_LENGTH:
        raise RuntimeError(f"{name} must have at least {_MIN_SECRET_LENGTH} characters")
    return value


@cache
def caller_headers() -> Mapping[str, str]:
    """The headers for this service's calls to the connector manager."""
    return {CALLER_SECRET_HEADER: secret_from_env(Service.AI)}


class RequireCaller:
    """Refuses requests that don't come from one of Omni's own services."""

    def __init__(self, app: ASGIApp, secrets: Mapping[Service, str]) -> None:
        self._app = app
        self._digests = {
            service: hashlib.sha256(secret.encode()).digest()
            for service, secret in secrets.items()
        }

    def _identify(self, headers: Headers) -> Service | None:
        presented = headers.get(CALLER_SECRET_HEADER)
        if presented is None:
            return None
        digest = hashlib.sha256(presented.encode()).digest()
        for service, expected in self._digests.items():
            if hmac.compare_digest(digest, expected):
                return service
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan" or scope["path"] in _OPEN_PATHS:
            await self._app(scope, receive, send)
            return
        service = self._identify(Headers(scope=scope))
        if service is None:
            await Response(status_code=401)(scope, receive, send)
            return
        paths = ALLOWED_PATHS[service]
        if paths is not None and scope["path"] not in paths:
            await Response(status_code=403)(scope, receive, send)
            return
        await self._app(scope, receive, send)
