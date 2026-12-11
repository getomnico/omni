"""Which quality tier a configured model belongs to, from the shipped tier list."""

import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from fnmatch import fnmatchcase
from functools import cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

TIER_LIST_PATH = Path(__file__).parent / "model_tiers.yaml"
STARTER_MODEL_COUNT = 3

_REGION_PREFIX = re.compile(r"^(us-gov|us|eu|apac|global|jp|au|ca)\.")
_VENDOR_PREFIX = re.compile(r"^(anthropic|amazon|meta|mistral|qwen|openai|google)\.")
# Bedrock revision tags such as `-v1:0`, or `-1:0` on gpt-oss. `-v3` alone is part of a name.
_VERSION_TAG = re.compile(r"(-v\d+:\d+|-\d+:\d+|:latest)$")
_DATE_SUFFIX = re.compile(r"(@[\w-]+|-\d{8}|-\d{4}-\d{2}-\d{2})$")


class ModelTier(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TierSource(StrEnum):
    LIST = "list"
    OVERRIDE = "override"
    UNRATED = "unrated"


class TierEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    patterns: list[str] = Field(min_length=1)
    tier: ModelTier
    score: int = Field(ge=0, le=100)
    vision: bool | Literal["unknown"]
    context_tokens: int | Literal["unknown"]


@dataclass(frozen=True)
class ResolvedTier:
    tier: ModelTier | None
    source: TierSource
    # The matching list entry, also set when an override replaces its tier.
    entry: TierEntry | None


class TierList(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int
    updated: date
    models: list[TierEntry]

    def match(self, model_id: str, display_name: str) -> TierEntry | None:
        # The display name covers Azure, where the id is whatever the deployment was named.
        for name in (model_id, display_name):
            normalized = normalize_model_id(name)
            matches = [
                (len(pattern), entry)
                for entry in self.models
                for pattern in entry.patterns
                if fnmatchcase(normalized, pattern)
            ]
            if matches:
                return max(matches, key=lambda m: m[0])[1]
        return None

    def resolve(
        self, model_id: str, display_name: str, override: ModelTier | None = None
    ) -> ResolvedTier:
        entry = self.match(model_id, display_name)
        if override:
            return ResolvedTier(override, TierSource.OVERRIDE, entry)
        if entry:
            return ResolvedTier(entry.tier, TierSource.LIST, entry)
        return ResolvedTier(None, TierSource.UNRATED, None)

    def pick_starter_models(self, catalog: list[tuple[str, str]]) -> list[int]:
        """Which entries of a provider's catalog of (id, display name) to set up first.

        Returns up to three indices: the best model of each tier, topped up in catalog
        order. The first one becomes the workspace default, so medium leads.
        """
        entries = [self.match(model_id, name) for model_id, name in catalog]
        picked: list[int] = []
        for tier in (ModelTier.MEDIUM, ModelTier.HIGH, ModelTier.LOW):
            scored = [
                (e.score, i) for i, e in enumerate(entries) if e and e.tier == tier
            ]
            if scored:
                picked.append(max(scored, key=lambda s: s[0])[1])
        rest = [i for i in range(len(catalog)) if i not in picked]
        return (picked + rest)[:STARTER_MODEL_COUNT]


def normalize_model_id(model_id: str) -> str:
    """Reduce the names a model goes by on different providers to one form."""
    name = model_id.strip().lower()
    # `models/…`, `publishers/google/models/…`, Bedrock ARNs and `org/model` ids.
    name = name.rsplit("/", 1)[-1]
    name = _REGION_PREFIX.sub("", name)
    # Bedrock names DeepSeek models `deepseek.r1`, so the vendor is part of the name.
    if name.startswith("deepseek."):
        name = "deepseek-" + name.removeprefix("deepseek.")
    name = _VENDOR_PREFIX.sub("", name)
    name = _VERSION_TAG.sub("", name)
    name = _DATE_SUFFIX.sub("", name)
    # Ollama tags (`qwen3:8b`) and display names ("Claude Sonnet 5").
    return re.sub(r"[\s:]+", "-", name)


@cache
def load_tier_list() -> TierList:
    return TierList.model_validate(yaml.safe_load(TIER_LIST_PATH.read_text()))
