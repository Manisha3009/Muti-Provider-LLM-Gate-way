"""Preferences saved from the Settings page."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AppSetting
from app.db.session import Database
from app.schemas.settings import Preferences

_KEY = "preferences"


class SettingsService:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def get(self) -> Preferences:
        async with self._db.session() as session:
            return await load_preferences(session)

    async def save(self, preferences: Preferences) -> Preferences:
        async with self._db.session() as session:
            await session.merge(AppSetting(key=_KEY, value=preferences.model_dump()))
        return preferences


async def load_preferences(session: AsyncSession) -> Preferences:
    stored = await session.get(AppSetting, _KEY)
    return Preferences.model_validate(stored.value) if stored else Preferences()
