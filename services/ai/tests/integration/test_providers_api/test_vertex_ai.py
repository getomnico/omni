"""Integration tests for the Vertex AI provider (Claude and Gemini on Vertex).

Authenticates with Application Default Credentials: set
``GOOGLE_APPLICATION_CREDENTIALS`` to a service-account JSON file, or run
``gcloud auth application-default login``.
"""

import pytest

from providers.vertex_ai import VertexAIProvider
from tests.integration.test_providers_api import cloud_scenarios as scenarios
from tests.integration.test_providers_api.conftest import require_env

pytestmark = pytest.mark.real_llm

PROJECT = require_env("TEST_VERTEX_PROJECT")
REGION = require_env("TEST_VERTEX_REGION")
CLAUDE_MODEL = require_env("TEST_VERTEX_CLAUDE_MODEL")
GEMINI_MODEL = require_env("TEST_VERTEX_GEMINI_MODEL")
# Claude is only served from some Vertex regions, so Gemini gets its own.
GEMINI_REGION = require_env("TEST_VERTEX_GEMINI_REGION")


class TestVertexClaude:
    @pytest.fixture
    def provider(self) -> VertexAIProvider:
        return VertexAIProvider(region=REGION, project_id=PROJECT, model=CLAUDE_MODEL)

    async def test_generate(self, provider: VertexAIProvider) -> None:
        await scenarios.check_generate(provider, "Vertex.claude", max_tokens=64)

    async def test_stream(self, provider: VertexAIProvider) -> None:
        await scenarios.check_stream(provider, "Vertex.claude", max_tokens=256)

    async def test_tool_use(self, provider: VertexAIProvider) -> None:
        await scenarios.check_tool_round_trip(provider, "Vertex.claude", max_tokens=512)

    async def test_small_cap_truncates(self, provider: VertexAIProvider) -> None:
        await scenarios.check_small_cap_truncates(
            provider, "Vertex.claude", reports_max_tokens_stop=True
        )

    async def test_uncapped_completes(self, provider: VertexAIProvider) -> None:
        await scenarios.check_uncapped_completes(provider, "Vertex.claude")

    async def test_prompt_cache_across_turns(self, provider: VertexAIProvider) -> None:
        await scenarios.check_prompt_cache_across_turns(
            provider, "Vertex.claude", max_tokens=64
        )


class TestVertexGemini:
    @pytest.fixture
    def provider(self) -> VertexAIProvider:
        return VertexAIProvider(
            region=GEMINI_REGION, project_id=PROJECT, model=GEMINI_MODEL
        )

    async def test_generate(self, provider: VertexAIProvider) -> None:
        await scenarios.check_generate(provider, "Vertex.gemini", max_tokens=256)

    async def test_stream(self, provider: VertexAIProvider) -> None:
        await scenarios.check_stream(provider, "Vertex.gemini", max_tokens=512)

    async def test_tool_use(self, provider: VertexAIProvider) -> None:
        await scenarios.check_tool_round_trip(
            provider, "Vertex.gemini", max_tokens=1024
        )

    async def test_small_cap_truncates(self, provider: VertexAIProvider) -> None:
        await scenarios.check_small_cap_truncates(
            provider, "Vertex.gemini", reports_max_tokens_stop=False
        )

    async def test_uncapped_completes(self, provider: VertexAIProvider) -> None:
        await scenarios.check_uncapped_completes(provider, "Vertex.gemini")

    async def test_prompt_cache_across_turns(self, provider: VertexAIProvider) -> None:
        await scenarios.check_prompt_cache_across_turns(
            provider, "Vertex.gemini", max_tokens=512
        )
