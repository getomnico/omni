from __future__ import annotations

from provider_registry import FieldType, ProviderField, ProviderKind, ProviderRegistry

from . import EmbeddingProvider

embedding_providers: ProviderRegistry[EmbeddingProvider] = ProviderRegistry(ProviderKind.EMBEDDING)

DEFAULT_MAX_MODEL_LEN = 8192


def model_field(default: str, label: str = "Model") -> ProviderField:
    return ProviderField(
        key="model", label=label, required=True, default=default, placeholder=default
    )


def api_key_field() -> ProviderField:
    return ProviderField(key="apiKey", label="API Key", type=FieldType.SECRET, required=True)


def api_url_field(default: str, label: str = "API URL", required: bool = False) -> ProviderField:
    return ProviderField(
        key="apiUrl",
        label=label,
        type=FieldType.URL,
        required=required,
        default=default,
        placeholder=default,
    )


DIMENSIONS_FIELD = ProviderField(
    key="dimensions",
    label="Dimensions",
    type=FieldType.NUMBER,
    placeholder="Leave empty for model default",
)

MAX_MODEL_LEN_FIELD = ProviderField(
    key="maxModelLen",
    label="Max Token Length",
    type=FieldType.NUMBER,
    default=DEFAULT_MAX_MODEL_LEN,
    placeholder=f"Default: {DEFAULT_MAX_MODEL_LEN}",
    help="Maximum token length for text chunks sent to the embedding model",
)
