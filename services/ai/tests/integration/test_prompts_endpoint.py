"""Integration tests for the /prompt endpoint."""

import pytest


@pytest.mark.integration
async def test_prompt_passes_parameters_to_provider(async_client, mock_llm_provider):
    """Verify max_tokens is passed to the provider; sampling params are not."""
    await async_client.post(
        "/prompt",
        json={
            "prompt": "Test",
            "stream": False,
            "max_tokens": 100,
        },
    )

    # Verify mock was called with correct params
    mock_llm_provider.generate_response.assert_called_once()
    call_kwargs = mock_llm_provider.generate_response.call_args.kwargs
    assert call_kwargs["max_tokens"] == 100
    assert "temperature" not in call_kwargs
    assert "top_p" not in call_kwargs


@pytest.mark.integration
async def test_prompt_missing_prompt_field_returns_422(async_client):
    """Missing required 'prompt' field should return validation error."""
    response = await async_client.post("/prompt", json={"stream": False})
    assert response.status_code == 422
