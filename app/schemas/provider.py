"""Schemas for providers and their models."""

from __future__ import annotations

import datetime as dt
import ipaddress
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, Field, SecretStr, StringConstraints, field_validator

from app.schemas.chat import ModelName

ProviderStatus = Literal["connected", "error", "untested", "not_configured", "disabled"]


def _check_base_url(value: str) -> str:
    """Accept plain http(s) addresses only, and never cloud metadata endpoints."""
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("The base URL must start with http:// or https://.")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("The base URL must not contain credentials, a query or a fragment.")
    try:
        address = ipaddress.ip_address(parts.hostname)
    except ValueError:
        return value.rstrip("/")
    if address.is_link_local:
        raise ValueError("Link-local addresses are not allowed.")
    return value.rstrip("/")


BaseUrl = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=8, max_length=300),
    AfterValidator(_check_base_url),
]
ProviderName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=60)]


class _WithApiKey(BaseModel):
    api_key: SecretStr | None = Field(default=None, max_length=500)

    @field_validator("api_key")
    @classmethod
    def _check_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        key = value.get_secret_value().strip()
        if not key:
            raise ValueError("The API key is empty.")
        if not key.isascii() or not key.isprintable() or " " in key:
            raise ValueError("The API key contains spaces or characters that keys never use.")
        return SecretStr(key)


class ProviderCreate(_WithApiKey):
    """A custom provider that speaks the OpenAI Chat Completions format."""

    name: ProviderName
    base_url: BaseUrl
    requires_api_key: bool = True


class ProviderUpdate(_WithApiKey):
    name: ProviderName | None = None
    base_url: BaseUrl | None = None
    is_enabled: bool | None = None


class ProviderOut(BaseModel):
    slug: str
    name: str
    status: ProviderStatus
    status_code: str | None
    status_message: str | None
    is_enabled: bool
    is_builtin: bool
    is_ready: bool
    requires_api_key: bool
    api_key_hint: str | None
    api_key_source: Literal["saved", "environment"] | None
    base_url: str
    base_url_editable: bool
    env_var: str | None
    setup_url: str | None
    setup_steps: list[str]
    model_count: int
    enabled_model_count: int
    last_checked_at: dt.datetime | None


DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ModelCreate(BaseModel):
    model_id: ModelName
    display_name: DisplayName | None = None
    context_window: int | None = Field(default=None, ge=1)


class ModelUpdate(BaseModel):
    """Only the fields that are sent are changed; null clears an optional default."""

    display_name: DisplayName | None = None
    default_temperature: float | None = Field(default=None, ge=0, le=2)
    default_max_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    supports_temperature: bool | None = None
    is_enabled: bool | None = None
    is_default: Literal[True] | None = None


class ModelOut(BaseModel):
    """`id` and `object` follow the OpenAI format, so SDKs can list these models."""

    id: str
    object: Literal["model"] = "model"
    owned_by: str
    registry_id: int
    model_id: str
    display_name: str
    provider: str
    provider_name: str
    provider_ready: bool
    context_window: int | None
    default_temperature: float | None
    default_max_tokens: int | None
    supports_temperature: bool
    is_enabled: bool
    is_default: bool
    source: str


class ModelList(BaseModel):
    object: Literal["list"] = "list"
    data: list[ModelOut]


class AvailableModel(BaseModel):
    model_id: str
    display_name: str
    context_window: int | None
    is_added: bool
