import pytest

from routing import ModelTier, load_tier_list, normalize_model_id

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "model_id,normalized",
    [
        ("claude-haiku-4-5-20251001", "claude-haiku-4-5"),
        ("us.anthropic.claude-haiku-4-5-20251001-v1:0", "claude-haiku-4-5"),
        ("global.anthropic.claude-fable-5-2", "claude-fable-5-2"),
        ("eu.anthropic.claude-3-5-sonnet-20241022-v2:0", "claude-3-5-sonnet"),
        (
            "arn:aws:bedrock:us-east-1:1234:inference-profile/us.anthropic.claude-opus-5",
            "claude-opus-5",
        ),
        ("amazon.nova-2-lite-v1:0", "nova-2-lite"),
        ("openai.gpt-oss-120b-1:0", "gpt-oss-120b"),
        ("deepseek.v3-v1:0", "deepseek-v3"),
        ("claude-haiku-4-5@20251001", "claude-haiku-4-5"),
        ("gpt-5-2025-08-07", "gpt-5"),
        ("models/gemini-3.5-flash", "gemini-3.5-flash"),
        ("publishers/google/models/gemini-2.5-pro", "gemini-2.5-pro"),
        ("qwen3:8b", "qwen3-8b"),
        ("llama3.3:latest", "llama3.3"),
        ("Qwen/Qwen3-235B-A22B-Instruct", "qwen3-235b-a22b-instruct"),
    ],
)
def test_normalize_model_id(model_id: str, normalized: str):
    assert normalize_model_id(model_id) == normalized


@pytest.mark.parametrize(
    "model_id,tier",
    [
        # Anthropic
        ("claude-opus-5-5", ModelTier.FRONTIER),
        ("claude-sonnet-5-5", ModelTier.BALANCED),
        ("claude-haiku-4-5-20251001", ModelTier.FAST),
        # Bedrock
        ("us.anthropic.claude-haiku-4-5-20251001-v1:0", ModelTier.FAST),
        ("eu.anthropic.claude-sonnet-4-5-20250929-v1:0", ModelTier.BALANCED),
        ("us.meta.llama3-1-8b-instruct-v1:0", ModelTier.FAST),
        ("us.amazon.nova-pro-v1:0", ModelTier.BALANCED),
        ("deepseek.r1-v1:0", ModelTier.FRONTIER),
        # Vertex AI
        ("claude-opus-4-1@20250805", ModelTier.FRONTIER),
        ("claude-haiku-4-5@20251001", ModelTier.FAST),
        # OpenAI
        ("gpt-6.2-astra", ModelTier.FRONTIER),
        ("gpt-6.1-terra", ModelTier.BALANCED),
        ("gpt-6-luna", ModelTier.FAST),
        ("gpt-5-mini-2025-08-07", ModelTier.FAST),
        ("gpt-5.4-mini", ModelTier.FAST),
        ("gpt-5.6-terra", ModelTier.BALANCED),
        ("gpt-4o-2024-08-06", ModelTier.BALANCED),
        ("o3-mini", ModelTier.FAST),
        # Gemini
        ("gemini-4-carbon", ModelTier.FRONTIER),
        ("models/gemini-3.8-flash", ModelTier.BALANCED),
        ("gemini-2.5-flash-lite-preview-09-2025", ModelTier.FAST),
        # Open models by size
        ("qwen3:8b", ModelTier.FAST),
        ("qwen3-32b", ModelTier.BALANCED),
        ("Qwen/Qwen3-235B-A22B-Instruct-2507", ModelTier.FRONTIER),
        ("llama3.3:70b", ModelTier.BALANCED),
        ("mistral:7b", ModelTier.FAST),
        ("gpt-oss:20b", ModelTier.FAST),
        ("openai/gpt-oss-120b", ModelTier.BALANCED),
        ("deepseek-r1:8b", ModelTier.FAST),
        ("deepseek-r1-distill-llama-70b", ModelTier.BALANCED),
        ("deepseek-r1", ModelTier.FRONTIER),
        # Chinese labs and others
        ("deepseek-v4-pro", ModelTier.FRONTIER),
        ("deepseek-flash", ModelTier.FAST),
        ("deepseek-v4-flash", ModelTier.FAST),
        ("deepseek-v4.1-flash-1017", ModelTier.FAST),
        ("deepseek-chat", ModelTier.FAST),
        ("qwen3.8-max", ModelTier.FRONTIER),
        ("qwen3.7-plus", ModelTier.BALANCED),
        ("qwen3.8-flash", ModelTier.FAST),
        ("Qwen/Qwen3.8-2.4T-A95B", ModelTier.FRONTIER),
        ("kimi-k3.1-pro", ModelTier.FRONTIER),
        ("moonshotai/kimi-k2.6", ModelTier.BALANCED),
        ("z-ai/glm-5.3", ModelTier.BALANCED),
        ("glm-5.3-flash", ModelTier.FAST),
        ("MiniMaxAI/MiniMax-M3", ModelTier.BALANCED),
        ("MiniMax-M3.1-Flash", ModelTier.FAST),
        ("MiniMax-M4", ModelTier.FRONTIER),
        ("inkling-2-small", ModelTier.BALANCED),
        ("inkling-2-mini", ModelTier.FAST),
        ("amazon/ergo-1.0", ModelTier.BALANCED),
        ("mistral-large-latest", ModelTier.BALANCED),
        ("mistral-small-2603", ModelTier.FAST),
        ("gemma-4-31b", ModelTier.FAST),
        ("tencent-hy4", ModelTier.BALANCED),
        ("mimo-v2.6-flash", ModelTier.FAST),
    ],
)
def test_resolves_real_model_ids(model_id: str, tier: ModelTier):
    entry = load_tier_list().match(model_id, model_id)
    assert entry is not None
    assert entry.tier == tier


def test_provider_variants_resolve_to_the_same_entry():
    tiers = load_tier_list()
    bare = tiers.match("claude-haiku-4-5-20251001", "Haiku")
    assert bare is not None
    assert tiers.match("us.anthropic.claude-haiku-4-5-20251001-v1:0", "Haiku") is bare


@pytest.mark.parametrize(
    "catalog,picked",
    [
        # The best of each tier, balanced first, whatever order the provider lists them in.
        (
            [
                "claude-haiku-4-5",
                "claude-opus-5",
                "claude-opus-5-5",
                "claude-sonnet-5",
                "claude-haiku-5-5",
                "claude-sonnet-5-5",
            ],
            ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"],
        ),
        # A missing tier is topped up in catalog order.
        (
            ["in-house", "claude-opus-5", "other", "another"],
            ["claude-opus-5", "in-house", "other"],
        ),
        (["a", "b", "c", "d"], ["a", "b", "c"]),
        ([], []),
    ],
)
def test_pick_starter_models(catalog: list[str], picked: list[str]):
    indices = load_tier_list().pick_starter_models([(m, m) for m in catalog])
    assert [catalog[i] for i in indices] == picked


def test_display_name_is_used_when_the_id_does_not_match():
    entry = load_tier_list().match("prod-chat-deployment", "Claude Sonnet 5")
    assert entry is not None
    assert entry.tier == ModelTier.BALANCED


@pytest.mark.parametrize("model_id", ["acme-support-ft", "qwen3:latest", "llama3.2"])
def test_unknown_model_is_unrated(model_id: str):
    assert load_tier_list().match(model_id, model_id) is None


def test_user_tier_only_applies_to_models_the_list_does_not_know():
    tiers = load_tier_list()
    assert (
        tiers.tier_for("in-house", "In house", ModelTier.FRONTIER) == ModelTier.FRONTIER
    )
    assert tiers.tier_for("in-house", "In house", None) is None
    assert (
        tiers.tier_for("claude-haiku-4-5", "Haiku", ModelTier.FRONTIER)
        == ModelTier.FAST
    )


def test_patterns_are_unique_and_already_normalized():
    patterns = [p for entry in load_tier_list().models for p in entry.patterns]
    assert len(patterns) == len(set(patterns))
    assert all(p == p.lower() for p in patterns)
