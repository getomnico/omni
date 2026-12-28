import httpx
import pytest
from fastapi import FastAPI

from callers import CALLER_SECRET_HEADER, RequireCaller, Service

pytestmark = pytest.mark.unit

SECRETS = {
    service: f"{service.name.lower()}-secret-0123456789abcdef0123456789"
    for service in (
        Service.WEB,
        Service.SEARCHER,
        Service.CONNECTOR_MANAGER,
    )
}


@pytest.fixture
def client() -> httpx.AsyncClient:
    app = FastAPI()
    for path in ("/health", "/embeddings", "/extract", "/chat/1/stream"):
        app.add_api_route(path, lambda: "ok")
    app.add_middleware(RequireCaller, secrets=SECRETS)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://ai"
    )


@pytest.mark.parametrize(
    ("service", "path", "status"),
    [
        (None, "/health", 200),
        (None, "/chat/1/stream", 401),
        (Service.WEB, "/chat/1/stream", 200),
        (Service.SEARCHER, "/embeddings", 200),
        (Service.SEARCHER, "/chat/1/stream", 403),
        (Service.CONNECTOR_MANAGER, "/extract", 200),
        (Service.CONNECTOR_MANAGER, "/chat/1/stream", 403),
    ],
)
async def test_allows_each_caller_only_its_own_paths(
    client: httpx.AsyncClient, service: Service | None, path: str, status: int
) -> None:
    headers = {CALLER_SECRET_HEADER: SECRETS[service]} if service else {}
    async with client:
        response = await client.get(path, headers=headers)
    assert response.status_code == status


async def test_refuses_a_wrong_secret(client: httpx.AsyncClient) -> None:
    async with client:
        response = await client.get(
            "/embeddings", headers={CALLER_SECRET_HEADER: "x" * 40}
        )
    assert response.status_code == 401


def test_the_app_requires_a_known_caller():
    from main import app

    assert RequireCaller in [middleware.cls for middleware in app.user_middleware]
