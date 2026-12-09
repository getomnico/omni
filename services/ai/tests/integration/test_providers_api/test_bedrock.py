"""Integration tests for the AWS Bedrock provider.

Claude on Bedrock goes through the Anthropic Bedrock client; other families
(Amazon Nova) go through the Converse API. Credentials come from the standard
boto3 chain (``AWS_ACCESS_KEY_ID``/``AWS_SECRET_ACCESS_KEY`` or ``AWS_PROFILE``).
"""

import pytest

from providers.bedrock import BedrockProvider
from tests.integration.test_providers_api import cloud_scenarios as scenarios
from tests.integration.test_providers_api.conftest import require_env

pytestmark = pytest.mark.real_llm

REGION = require_env("TEST_BEDROCK_REGION")
CLAUDE_MODEL = require_env("TEST_BEDROCK_CLAUDE_MODEL")
NOVA_MODEL = require_env("TEST_BEDROCK_NOVA_MODEL")


class TestBedrockClaude:
    @pytest.fixture
    def provider(self) -> BedrockProvider:
        return BedrockProvider(model_id=CLAUDE_MODEL, region_name=REGION)

    async def test_generate(self, provider: BedrockProvider) -> None:
        await scenarios.check_generate(provider, "Bedrock.claude", max_tokens=64)

    async def test_stream(self, provider: BedrockProvider) -> None:
        await scenarios.check_stream(provider, "Bedrock.claude", max_tokens=256)

    async def test_tool_use(self, provider: BedrockProvider) -> None:
        await scenarios.check_tool_round_trip(
            provider, "Bedrock.claude", max_tokens=512
        )

    async def test_small_cap_truncates(self, provider: BedrockProvider) -> None:
        await scenarios.check_small_cap_truncates(
            provider, "Bedrock.claude", reports_max_tokens_stop=True
        )

    async def test_uncapped_completes(self, provider: BedrockProvider) -> None:
        await scenarios.check_uncapped_completes(provider, "Bedrock.claude")

    async def test_prompt_cache_across_turns(self, provider: BedrockProvider) -> None:
        await scenarios.check_prompt_cache_across_turns(
            provider, "Bedrock.claude", max_tokens=64
        )


class TestBedrockConverse:
    @pytest.fixture
    def provider(self) -> BedrockProvider:
        return BedrockProvider(model_id=NOVA_MODEL, region_name=REGION)

    async def test_generate(self, provider: BedrockProvider) -> None:
        await scenarios.check_generate(provider, "Bedrock.nova", max_tokens=64)

    async def test_stream(self, provider: BedrockProvider) -> None:
        await scenarios.check_stream(provider, "Bedrock.nova", max_tokens=256)

    async def test_tool_use(self, provider: BedrockProvider) -> None:
        await scenarios.check_tool_round_trip(provider, "Bedrock.nova", max_tokens=512)

    async def test_small_cap_truncates(self, provider: BedrockProvider) -> None:
        await scenarios.check_small_cap_truncates(
            provider, "Bedrock.nova", reports_max_tokens_stop=False
        )

    async def test_uncapped_completes(self, provider: BedrockProvider) -> None:
        await scenarios.check_uncapped_completes(provider, "Bedrock.nova")

    async def test_prompt_cache_across_turns(self, provider: BedrockProvider) -> None:
        await scenarios.check_prompt_cache_across_turns(
            provider, "Bedrock.nova", max_tokens=64
        )
