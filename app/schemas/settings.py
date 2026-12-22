"""Schemas for preferences, sign-in and gateway information."""

from __future__ import annotations

from pydantic import BaseModel, Field, SecretStr

from app.schemas.chat import ModelName, SlugName, SystemText


class Preferences(BaseModel):
    """Defaults for the playground. The default and backup models also apply to API calls."""

    default_provider: SlugName | None = None
    default_model: ModelName | None = None
    backup_model: ModelName | None = Field(default=None, description="As `provider/model`.")
    system_prompt: SystemText = ""
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=1_000_000)


class GatewayInfo(BaseModel):
    version: str
    auth_enabled: bool
    encryption_key_source: str
    storage_is_temporary: bool
    database: str
    time_zone: str
    chat_rate_limit_per_minute: int
    api_rate_limit_per_minute: int
    provider_timeout_seconds: float
    provider_max_retries: int
    chat_history_limit: int


class SettingsOut(BaseModel):
    preferences: Preferences
    gateway: GatewayInfo


class LoginRequest(BaseModel):
    access_token: SecretStr = Field(max_length=500)


class AuthStatus(BaseModel):
    auth_enabled: bool
    signed_in: bool


class DeletedCount(BaseModel):
    deleted: int
