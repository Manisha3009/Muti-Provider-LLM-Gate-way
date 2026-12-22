"""Preferences and read-only gateway information."""

from __future__ import annotations

from fastapi import APIRouter

from app import __version__
from app.api.deps import ServicesDep
from app.schemas.settings import GatewayInfo, Preferences, SettingsOut

router = APIRouter(prefix="/settings", tags=["Settings"])


@router.get("")
async def get_settings(services: ServicesDep) -> SettingsOut:
    settings = services.settings
    return SettingsOut(
        preferences=await services.preferences.get(),
        gateway=GatewayInfo(
            version=__version__,
            auth_enabled=services.access.enabled,
            encryption_key_source="environment" if settings.encryption_key else "key file",
            storage_is_temporary=settings.storage_is_temporary,
            database="PostgreSQL" if settings.uses_postgres else "SQLite",
            time_zone=settings.timezone or "Same as the server",
            chat_rate_limit_per_minute=settings.chat_rate_limit_per_minute,
            api_rate_limit_per_minute=settings.api_rate_limit_per_minute,
            provider_timeout_seconds=settings.provider_timeout_seconds,
            provider_max_retries=settings.provider_max_retries,
            chat_history_limit=settings.chat_history_limit,
        ),
    )


@router.put("")
async def save_preferences(body: Preferences, services: ServicesDep) -> Preferences:
    return await services.preferences.save(body)
