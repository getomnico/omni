from __future__ import annotations

from collections.abc import Mapping

from provider_registry import ConfigValue, import_provider_modules

from . import __path__ as _package_path
from .base import WebFetchProvider, WebSearchProvider
from .registry import web_fetch_providers, web_search_providers

import_provider_modules(__package__, _package_path, skip={"base", "factory", "registry"})


def create_web_search_provider(
    provider_type: str, config: Mapping[str, ConfigValue]
) -> WebSearchProvider:
    return web_search_providers.create(provider_type, config)


def create_web_fetch_provider(
    provider_type: str, config: Mapping[str, ConfigValue]
) -> WebFetchProvider:
    return web_fetch_providers.create(provider_type, config)
