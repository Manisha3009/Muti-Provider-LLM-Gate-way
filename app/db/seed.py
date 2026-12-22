"""Creates the built-in providers and their starter models on first run."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import LlmModel, Provider
from app.providers.catalog import BUILTIN_PROVIDERS


async def seed_builtin_providers(session: AsyncSession) -> None:
    """Add any built-in provider that is missing.

    Models are only seeded together with their provider, so models the user has removed
    or reconfigured stay that way after a restart.
    """
    existing = set(await session.scalars(select(Provider.slug)))
    for spec in BUILTIN_PROVIDERS:
        if spec.slug in existing:
            continue
        session.add(
            Provider(
                slug=spec.slug,
                name=spec.name,
                adapter=spec.adapter,
                requires_api_key=spec.requires_api_key,
                is_builtin=True,
                models=[
                    LlmModel(
                        model_id=model.model_id,
                        display_name=model.display_name,
                        context_window=model.context_window,
                        supports_temperature=model.supports_temperature,
                        is_default=index == 0,
                        source="catalog",
                    )
                    for index, model in enumerate(spec.models)
                ],
            )
        )
