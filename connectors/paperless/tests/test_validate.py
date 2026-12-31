"""validate() against the mock paperless-ngx server, which redirects /api/ before auth."""

import pytest

from paperless_connector.client import AuthenticationError, PaperlessClient
from tests.conftest import MockPaperlessAPI


async def test_validate_accepts_valid_token(mock_paperless_server: str) -> None:
    client = PaperlessClient(base_url=mock_paperless_server, api_key="test-token")
    try:
        await client.validate()
    finally:
        await client.close()


async def test_validate_rejects_invalid_token(
    mock_paperless_server: str, mock_paperless_api: MockPaperlessAPI
) -> None:
    mock_paperless_api.should_fail_auth = True
    client = PaperlessClient(base_url=mock_paperless_server, api_key="wrong-token")
    try:
        with pytest.raises(AuthenticationError):
            await client.validate()
    finally:
        mock_paperless_api.should_fail_auth = False
        await client.close()
