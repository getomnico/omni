"""Integration tests for the Azure AI Foundry provider (Claude and GPT deployments).

The API-key path always runs. The Managed Identity path
(``DefaultAzureCredential``) runs too when
``TEST_AZURE_FOUNDRY_USE_MANAGED_IDENTITY=1``; locally that works after
``az login`` or with ``AZURE_TENANT_ID``/``AZURE_CLIENT_ID``/``AZURE_CLIENT_SECRET``.
"""

import os

import pytest

from providers.azure_foundry import AzureFoundryProvider
from tests.integration.test_providers_api import cloud_scenarios as scenarios
from tests.integration.test_providers_api.conftest import require_env

pytestmark = pytest.mark.real_llm

ENDPOINT = require_env("TEST_AZURE_FOUNDRY_ENDPOINT")
API_KEY = require_env("TEST_AZURE_FOUNDRY_API_KEY")
CLAUDE_MODEL = require_env("TEST_AZURE_FOUNDRY_CLAUDE_MODEL")
OPENAI_MODEL = require_env("TEST_AZURE_FOUNDRY_OPENAI_MODEL")

_AUTH_MODES: list[str] = ["api_key"]
if os.environ.get("TEST_AZURE_FOUNDRY_USE_MANAGED_IDENTITY") == "1":
    _AUTH_MODES.append("managed_identity")


def _build(model: str, auth: str) -> AzureFoundryProvider:
    key = API_KEY if auth == "api_key" else None
    return AzureFoundryProvider(endpoint_url=ENDPOINT, model=model, api_key=key)


@pytest.fixture(params=_AUTH_MODES)
def auth(request: pytest.FixtureRequest) -> str:
    return request.param


class TestAzureFoundryClaude:
    async def test_generate(self, auth: str) -> None:
        await scenarios.check_generate(
            _build(CLAUDE_MODEL, auth), f"Azure.claude.{auth}", max_tokens=64
        )

    async def test_stream(self, auth: str) -> None:
        await scenarios.check_stream(
            _build(CLAUDE_MODEL, auth), f"Azure.claude.{auth}", max_tokens=256
        )

    async def test_tool_use(self, auth: str) -> None:
        await scenarios.check_tool_round_trip(
            _build(CLAUDE_MODEL, auth), f"Azure.claude.{auth}", max_tokens=512
        )

    async def test_small_cap_truncates(self, auth: str) -> None:
        await scenarios.check_small_cap_truncates(
            _build(CLAUDE_MODEL, auth),
            f"Azure.claude.{auth}",
            reports_max_tokens_stop=True,
        )

    async def test_uncapped_completes(self, auth: str) -> None:
        await scenarios.check_uncapped_completes(
            _build(CLAUDE_MODEL, auth), f"Azure.claude.{auth}"
        )

    async def test_prompt_cache_across_turns(self, auth: str) -> None:
        await scenarios.check_prompt_cache_across_turns(
            _build(CLAUDE_MODEL, auth), f"Azure.claude.{auth}", max_tokens=64
        )


class TestAzureFoundryOpenAI:
    async def test_generate(self, auth: str) -> None:
        await scenarios.check_generate(
            _build(OPENAI_MODEL, auth), f"Azure.openai.{auth}", max_tokens=256
        )

    async def test_stream(self, auth: str) -> None:
        await scenarios.check_stream(
            _build(OPENAI_MODEL, auth), f"Azure.openai.{auth}", max_tokens=512
        )

    async def test_tool_use(self, auth: str) -> None:
        await scenarios.check_tool_round_trip(
            _build(OPENAI_MODEL, auth), f"Azure.openai.{auth}", max_tokens=1024
        )

    async def test_small_cap_truncates(self, auth: str) -> None:
        await scenarios.check_small_cap_truncates(
            _build(OPENAI_MODEL, auth),
            f"Azure.openai.{auth}",
            reports_max_tokens_stop=False,
        )

    async def test_uncapped_completes(self, auth: str) -> None:
        await scenarios.check_uncapped_completes(
            _build(OPENAI_MODEL, auth), f"Azure.openai.{auth}"
        )

    async def test_prompt_cache_across_turns(self, auth: str) -> None:
        await scenarios.check_prompt_cache_across_turns(
            _build(OPENAI_MODEL, auth), f"Azure.openai.{auth}", max_tokens=1024
        )
