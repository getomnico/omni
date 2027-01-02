import pytest

from hubspot_connector import HubSpotConnector


def test_display_name_uses_brand_capitalization() -> None:
    assert HubSpotConnector().display_name == "HubSpot"


def test_mcp_takes_a_persons_token_and_never_the_service_key() -> None:
    connector = HubSpotConnector()
    headers = connector.prepare_mcp_headers({"access_token": "user-token"})
    assert headers == {"Authorization": "Bearer user-token"}
    with pytest.raises(ValueError):
        connector.prepare_mcp_headers({"access_token": "pat-na1-service-key"})


def test_only_a_refused_token_signs_the_user_out() -> None:
    connector = HubSpotConnector()
    refused = "Client error '401 Unauthorized' for url 'https://mcp.hubspot.com/'"

    assert connector.mcp_authentication_error(refused)
    assert not connector.mcp_authentication_error("Object 95401223 not found")
    assert not connector.mcp_authentication_error("You are unauthorized to view this")
