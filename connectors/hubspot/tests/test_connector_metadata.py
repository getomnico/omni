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
