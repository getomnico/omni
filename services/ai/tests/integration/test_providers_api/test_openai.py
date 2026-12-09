"""Integration test for the OpenAI provider — one streaming call."""

import os
import pytest

from tests.integration.test_providers_api.conftest import (
    require_env,
    stream_usage,
    report_usage,
)
from providers.openai import OpenAIProvider
from tests.integration.test_providers_api import cloud_scenarios as scenarios

pytestmark = pytest.mark.real_llm

API_KEY = require_env("TEST_OPENAI_API_KEY")
MODEL = os.environ.get("TEST_OPENAI_MODEL", "gpt-4o")


class TestOpenAI:
    async def test_stream(self) -> None:
        provider = OpenAIProvider(api_key=API_KEY, model=MODEL)
        events = [
            e
            async for e in provider.stream_response(
                "Count from one to three", max_tokens=30
            )
        ]
        assert events[-1].type == "message_stop"
        u = stream_usage(events)
        if u:
            report_usage("OpenAI.stream", u[0], u[1])

    async def test_generate(self) -> None:
        await scenarios.check_generate(
            OpenAIProvider(api_key=API_KEY, model=MODEL), "OpenAI", max_tokens=256
        )

    async def test_tool_use(self) -> None:
        await scenarios.check_tool_round_trip(
            OpenAIProvider(api_key=API_KEY, model=MODEL), "OpenAI", max_tokens=1024
        )

    async def test_small_cap_truncates(self) -> None:
        await scenarios.check_small_cap_truncates(
            OpenAIProvider(api_key=API_KEY, model=MODEL),
            "OpenAI",
            reports_max_tokens_stop=True,
        )

    async def test_uncapped_completes(self) -> None:
        await scenarios.check_uncapped_completes(
            OpenAIProvider(api_key=API_KEY, model=MODEL), "OpenAI"
        )

    async def test_prompt_cache_across_turns(self) -> None:
        await scenarios.check_prompt_cache_across_turns(
            OpenAIProvider(api_key=API_KEY, model=MODEL), "OpenAI", max_tokens=1024
        )
