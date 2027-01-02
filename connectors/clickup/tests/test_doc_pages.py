"""Docs are read as ClickUp returns them: a list of pages that nest."""

import httpx
import pytest
from omni_connector import DocumentPermissions

from clickup_connector.client import ClickUpClient, ClickUpError
from clickup_connector.mappers import generate_doc_content, map_doc_to_document


def client_returning(body: object) -> ClickUpClient:
    client = ClickUpClient(token="pk_test")
    client._client = httpx.AsyncClient(
        base_url="https://clickup.test",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)),
    )
    return client


async def test_doc_content_includes_nested_pages():
    client = client_returning(
        [
            {
                "id": "a",
                "name": "Overview",
                "content": "top text",
                "pages": [
                    {
                        "id": "b",
                        "name": "Details",
                        "content": "nested text",
                        "pages": [
                            {"id": "c", "name": "Deeper", "content": "deepest text"}
                        ],
                    }
                ],
            },
            {"id": "d", "name": "Appendix", "content": "last text"},
        ]
    )

    pages = await client.get_doc_pages("team_1", "doc_1")
    content = generate_doc_content({"id": "doc_1", "name": "Plan"}, pages)

    assert [page["id"] for page in pages] == ["a", "b", "c", "d"]
    for text in ("top text", "nested text", "deepest text", "last text"):
        assert text in content


async def test_unexpected_response_fails():
    client = client_returning({"pages": []})

    with pytest.raises(ClickUpError):
        await client.get_doc_pages("team_1", "doc_1")


def test_doc_links_to_clickup():
    doc = map_doc_to_document(
        {"id": "abc-1", "name": "Plan"}, "", "content_1", "901", DocumentPermissions()
    )

    assert doc.metadata.url == "https://app.clickup.com/901/v/dc/abc-1"
