"""Registry of pluggable providers (web search, web fetch, embeddings).

Each provider lives in one self-contained module that calls ``register`` on the
registry for its kind. The settings UI reads the registry through the
provider catalog API, so adding a provider needs no migration, no factory edit
and no frontend change.
"""

from __future__ import annotations

import importlib
import pkgutil
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Generic, TypeVar


class ProviderKind(str, Enum):
    WEB_SEARCH = "web_search"
    WEB_FETCH = "web_fetch"
    EMBEDDING = "embedding"


class ProviderTier(str, Enum):
    """Who maintains a provider.

    ``core`` providers are maintained by the Omni maintainers. ``community``
    providers are contributed and maintained by a third party (often the
    vendor) and are removed if they break or go unmaintained.
    """

    CORE = "core"
    COMMUNITY = "community"


class FieldType(str, Enum):
    TEXT = "text"
    SECRET = "secret"
    URL = "url"
    NUMBER = "number"


ConfigValue = str | int | float | bool | None


@dataclass(frozen=True)
class ProviderField:
    """One configuration input shown in the settings dialog.

    ``key`` is the key stored in the provider's (encrypted) JSON config.
    """

    key: str
    label: str
    type: FieldType = FieldType.TEXT
    required: bool = False
    default: str | int | None = None
    placeholder: str | None = None
    help: str | None = None


@dataclass(frozen=True)
class ProviderMaintainer:
    name: str
    contact: str


class ProviderConfigError(ValueError):
    """Raised when a stored or submitted provider config is invalid."""


class ProviderConfig:
    """Typed, validated access to a provider's stored JSON config."""

    def __init__(self, values: Mapping[str, ConfigValue]) -> None:
        self._values = dict(values)

    def optional_str(self, key: str) -> str | None:
        value = self._values.get(key)
        if value is None:
            return None
        if not isinstance(value, str):
            raise ProviderConfigError(f"'{key}' must be a string")
        value = value.strip()
        return value or None

    def require_str(self, key: str) -> str:
        value = self.optional_str(key)
        if value is None:
            raise ProviderConfigError(f"'{key}' is required")
        return value

    def optional_int(self, key: str) -> int | None:
        value = self._values.get(key)
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            raise ProviderConfigError(f"'{key}' must be an integer")
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            return int(value.strip())
        raise ProviderConfigError(f"'{key}' must be an integer")

    def require_int(self, key: str) -> int:
        value = self.optional_int(key)
        if value is None:
            raise ProviderConfigError(f"'{key}' is required")
        return value


TProvider = TypeVar("TProvider")

_PROVIDER_TYPE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_MAX_DESCRIPTION_LENGTH = 140


@dataclass(frozen=True)
class ProviderSpec(Generic[TProvider]):
    """Everything Omni needs to know about one provider.

    Descriptions are factual, one sentence, and free of links or marketing:
    they are shown verbatim in the admin UI.
    """

    provider_type: str
    label: str
    description: str
    factory: Callable[[ProviderConfig], TProvider]
    fields: tuple[ProviderField, ...] = ()
    tier: ProviderTier = ProviderTier.CORE
    featured: bool = False
    maintainer: ProviderMaintainer | None = None
    docs_url: str | None = None
    setup_notice: str | None = None
    order: int = 100

    def validate(self) -> None:
        if not _PROVIDER_TYPE_PATTERN.match(self.provider_type):
            raise ValueError(
                f"Invalid provider_type '{self.provider_type}': use lowercase letters, digits and underscores"
            )
        if not self.label.strip():
            raise ValueError(f"Provider '{self.provider_type}' needs a label")
        if not self.description.strip() or len(self.description) > _MAX_DESCRIPTION_LENGTH:
            raise ValueError(
                f"Provider '{self.provider_type}' description must be 1-{_MAX_DESCRIPTION_LENGTH} characters"
            )
        if "http://" in self.description or "https://" in self.description:
            raise ValueError(f"Provider '{self.provider_type}' description must not contain links")
        if self.tier == ProviderTier.COMMUNITY:
            if self.maintainer is None:
                raise ValueError(
                    f"Community provider '{self.provider_type}' must name a maintainer"
                )
            if self.featured:
                raise ValueError(f"Community provider '{self.provider_type}' cannot be featured")
        keys = [f.key for f in self.fields]
        if len(keys) != len(set(keys)):
            raise ValueError(f"Provider '{self.provider_type}' has duplicate field keys")

    def normalize_config(
        self,
        submitted: Mapping[str, ConfigValue],
        existing: Mapping[str, ConfigValue] | None = None,
    ) -> dict[str, ConfigValue]:
        """Keep only declared fields, coerce types and check required ones.

        When ``existing`` is given (an edit), an empty secret keeps its stored value.
        """
        normalized: dict[str, ConfigValue] = {}
        missing: list[str] = []
        for f in self.fields:
            raw = submitted.get(f.key)
            if isinstance(raw, str):
                raw = raw.strip() or None
            if raw is None and f.type == FieldType.SECRET and existing is not None:
                raw = existing.get(f.key)
            if raw is None:
                if f.required:
                    missing.append(f.label)
                normalized[f.key] = None
                continue
            if f.type == FieldType.NUMBER:
                value = ProviderConfig({f.key: raw}).optional_int(f.key)
                if value is not None and value <= 0:
                    raise ProviderConfigError(f"{f.label} must be a positive number")
                normalized[f.key] = value
            else:
                if not isinstance(raw, str):
                    raise ProviderConfigError(f"{f.label} must be text")
                if f.type == FieldType.URL and not re.match(r"^https?://", raw):
                    raise ProviderConfigError(f"{f.label} must start with http:// or https://")
                normalized[f.key] = raw
        if missing:
            raise ProviderConfigError(f"Missing required fields: {', '.join(missing)}")
        return normalized

    def build(self, config: Mapping[str, ConfigValue]) -> TProvider:
        values: dict[str, ConfigValue] = dict(config)
        for f in self.fields:
            if values.get(f.key) in (None, "") and f.default is not None:
                values[f.key] = f.default
        return self.factory(ProviderConfig(values))


class ProviderRegistry(Generic[TProvider]):
    def __init__(self, kind: ProviderKind) -> None:
        self.kind = kind
        self._specs: dict[str, ProviderSpec[TProvider]] = {}

    def register(self, spec: ProviderSpec[TProvider]) -> ProviderSpec[TProvider]:
        spec.validate()
        if spec.provider_type in self._specs:
            raise ValueError(
                f"{self.kind.value} provider '{spec.provider_type}' is already registered"
            )
        self._specs[spec.provider_type] = spec
        return spec

    def get(self, provider_type: str) -> ProviderSpec[TProvider]:
        spec = self._specs.get(provider_type)
        if spec is None:
            raise ProviderConfigError(f"Unknown {self.kind.value} provider type: {provider_type}")
        return spec

    def specs(self) -> list[ProviderSpec[TProvider]]:
        return sorted(
            self._specs.values(),
            key=lambda s: (not s.featured, s.tier != ProviderTier.CORE, s.order, s.label.lower()),
        )

    def create(self, provider_type: str, config: Mapping[str, ConfigValue]) -> TProvider:
        return self.get(provider_type).build(config)


def import_provider_modules(package: str, package_path: Iterable[str], skip: set[str]) -> None:
    """Import every module of ``package`` so that provider modules self-register."""
    for module in pkgutil.iter_modules(package_path):
        if module.name.startswith("_") or module.name in skip:
            continue
        importlib.import_module(f"{package}.{module.name}")
