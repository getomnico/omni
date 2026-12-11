import pytest

from routing import (
    AttachmentSummary,
    FallbackReason,
    ModelTier,
    RoutingFlags,
    RoutingInput,
)
from routing.classifier import ClassifierResponseError, parse_flags, tier_for_flags
from routing.rules import rule_tier
from routing.selection import (
    LARGE_INPUT_TOKENS,
    RoutableModel,
    apply_hard_rules,
    auto_available,
    pick_model,
    tier_search_order,
)


def _input(message: str, *, attachments=(), mentions: int = 0) -> RoutingInput:
    return RoutingInput(
        message=message,
        message_tokens=len(message) // 4,
        attachments=tuple(attachments),
        mentioned_documents=mentions,
        in_project=False,
    )


def _flags(**overrides: bool) -> RoutingFlags:
    values = {
        "simple_lookup": False,
        "multi_step_reasoning": False,
        "code_or_analysis": False,
        "combines_sources": False,
        "ambiguous": False,
    }
    values.update(overrides)
    return RoutingFlags(**values)


def _model(
    record_id: str,
    tier: ModelTier,
    *,
    score: int = 50,
    vision: bool = True,
    context: int | None = 200_000,
    default: bool = False,
) -> RoutableModel:
    return RoutableModel(
        record_id=record_id,
        display_name=record_id,
        tier=tier,
        score=score,
        supports_vision=vision,
        context_tokens=context,
        is_default=default,
    )


LOOKUP = "What is the link to the holiday calendar?"


class TestClassifierFlags:
    def test_parses_json_inside_prose_and_fences(self):
        flags = parse_flags(
            'Sure:\n```json\n{"simple_lookup": true, "multi_step_reasoning": false, '
            '"code_or_analysis": false, "combines_sources": false, "ambiguous": false}\n```'
        )
        assert flags.simple_lookup

    @pytest.mark.parametrize(
        "reply",
        ["no idea", '{"simple_lookup": true}', '{"simple_lookup": "maybe"}'],
    )
    def test_rejects_bad_replies(self, reply):
        with pytest.raises(ClassifierResponseError):
            parse_flags(reply)

    def test_clear_lookup_is_fast(self):
        assert (
            tier_for_flags(_flags(simple_lookup=True), _input(LOOKUP)) == ModelTier.FAST
        )

    def test_short_opener_is_never_fast(self):
        assert (
            tier_for_flags(_flags(simple_lookup=True), _input("hi"))
            == ModelTier.BALANCED
        )

    def test_ambiguous_is_balanced(self):
        flags = _flags(multi_step_reasoning=True, code_or_analysis=True, ambiguous=True)
        assert tier_for_flags(flags, _input(LOOKUP)) == ModelTier.BALANCED

    def test_two_heavy_flags_are_frontier(self):
        flags = _flags(multi_step_reasoning=True, combines_sources=True)
        assert tier_for_flags(flags, _input(LOOKUP)) == ModelTier.FRONTIER

    def test_one_heavy_flag_is_balanced(self):
        flags = _flags(simple_lookup=True, code_or_analysis=True)
        assert tier_for_flags(flags, _input(LOOKUP)) == ModelTier.BALANCED


class TestRules:
    @pytest.mark.parametrize(
        ("message", "tier"),
        [
            ("hello", ModelTier.BALANCED),
            (LOOKUP, ModelTier.FAST),
            (
                "Draft a friendly reply to the vendor about the late invoice",
                ModelTier.BALANCED,
            ),
            (
                "Debug this SQL and compare the trade-offs of both index designs",
                ModelTier.FRONTIER,
            ),
        ],
    )
    def test_tiers(self, message, tier):
        assert rule_tier(_input(message)) == tier

    def test_lookup_with_attachments_is_not_fast(self):
        attachment = AttachmentSummary("text/csv", 500, is_image=False)
        assert rule_tier(_input(LOOKUP, attachments=[attachment])) == ModelTier.BALANCED


class TestSelection:
    def test_search_order_goes_up_then_down(self):
        assert tier_search_order(ModelTier.BALANCED) == [
            ModelTier.BALANCED,
            ModelTier.FRONTIER,
            ModelTier.FAST,
        ]
        assert tier_search_order(ModelTier.FRONTIER) == [
            ModelTier.FRONTIER,
            ModelTier.BALANCED,
            ModelTier.FAST,
        ]

    def test_auto_needs_two_tiers(self):
        assert not auto_available(
            [_model("a", ModelTier.FAST), _model("b", ModelTier.FAST)]
        )
        assert auto_available(
            [_model("a", ModelTier.FAST), _model("b", ModelTier.FRONTIER)]
        )

    def test_prefers_default_then_score(self):
        models = [
            _model("low", ModelTier.BALANCED, score=60),
            _model("high", ModelTier.BALANCED, score=90),
        ]
        pick = pick_model(models, ModelTier.BALANCED)
        assert pick is not None and pick.model.record_id == "high"
        models.append(_model("default", ModelTier.BALANCED, score=10, default=True))
        pick = pick_model(models, ModelTier.BALANCED)
        assert pick is not None and pick.model.record_id == "default"
        assert pick.fallbacks == []

    def test_empty_tier_goes_up_before_down(self):
        models = [
            _model("fast", ModelTier.FAST),
            _model("frontier", ModelTier.FRONTIER),
        ]
        pick = pick_model(models, ModelTier.BALANCED)
        assert pick is not None and pick.model.record_id == "frontier"
        assert pick.fallbacks == [FallbackReason.TIER_EMPTY]

    def test_image_keeps_only_vision_models(self):
        image = AttachmentSummary("image/png", 1_600, is_image=True)
        models = [
            _model("fast", ModelTier.FAST, vision=False),
            _model("balanced", ModelTier.BALANCED, vision=True),
        ]
        candidates, _, fallbacks = apply_hard_rules(
            models, ModelTier.FAST, _input(LOOKUP, attachments=[image])
        )
        assert [m.record_id for m in candidates] == ["balanced"]
        assert fallbacks == []

    def test_large_input_skips_small_contexts_and_moves_up_when_unknown(self):
        big = AttachmentSummary("text/plain", LARGE_INPUT_TOKENS * 3, is_image=False)
        models = [
            _model("small", ModelTier.FAST, context=128_000),
            _model("unknown", ModelTier.BALANCED, context=None),
            _model("huge", ModelTier.FRONTIER, context=1_000_000),
        ]
        candidates, tier, _ = apply_hard_rules(
            models, ModelTier.BALANCED, _input(LOOKUP, attachments=[big])
        )
        assert [m.record_id for m in candidates] == ["unknown", "huge"]
        assert tier == ModelTier.FRONTIER
