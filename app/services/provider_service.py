"""Provider and model management: configuration, status and connection checks."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from typing import Literal

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.errors import (
    Conflict,
    GatewayError,
    InvalidRequest,
    NotFound,
    ProviderNotConfigured,
    ProviderNotFound,
)
from app.core.security import KeyCipher, mask_key
from app.db.models import LlmModel, Provider, utc_now
from app.db.session import Database
from app.providers.base import ChatProvider, ProviderConfig, RemoteModel
from app.providers.catalog import SPECS_BY_SLUG
from app.providers.registry import CUSTOM_ADAPTER, adapter_class
from app.schemas.provider import (
    AvailableModel,
    ModelCreate,
    ModelOut,
    ModelUpdate,
    ProviderCreate,
    ProviderOut,
    ProviderStatus,
    ProviderUpdate,
)

logger = logging.getLogger(__name__)

KeySource = Literal["saved", "environment"]


class ProviderService:
    def __init__(
        self, db: Database, settings: Settings, cipher: KeyCipher, client: httpx.AsyncClient
    ) -> None:
        self._db = db
        self._settings = settings
        self._cipher = cipher
        self._client = client

    # --- Reading configuration ----------------------------------------------------------

    def resolve_key(self, provider: Provider) -> tuple[str | None, KeySource | None]:
        """Return the API key in use and where it comes from."""
        if provider.api_key_encrypted:
            saved = self._cipher.decrypt(provider.api_key_encrypted)
            if saved:
                return saved, "saved"
        spec = SPECS_BY_SLUG.get(provider.slug)
        from_env = self._settings.secret(spec.api_key_setting) if spec else None
        return (from_env, "environment") if from_env else (None, None)

    def base_url(self, provider: Provider) -> str:
        if provider.base_url:
            return provider.base_url
        spec = SPECS_BY_SLUG[provider.slug]
        return str(getattr(self._settings, spec.base_url_setting)).rstrip("/")

    def is_configured(self, provider: Provider) -> bool:
        return not provider.requires_api_key or self.resolve_key(provider)[0] is not None

    def status(self, provider: Provider) -> ProviderStatus:
        if not provider.is_enabled:
            return "disabled"
        if not self.is_configured(provider):
            return "not_configured"
        if provider.last_check_ok is None:
            return "untested"
        return "connected" if provider.last_check_ok else "error"

    def is_ready(self, provider: Provider) -> bool:
        """Ready means a chat request sent now has a reasonable chance of working."""
        return self.status(provider) in ("connected", "untested") and any(
            model.is_enabled for model in provider.models
        )

    def build_adapter(self, provider: Provider) -> ChatProvider:
        """Create the adapter for a provider, or explain what is missing."""
        key, _ = self.resolve_key(provider)
        if provider.requires_api_key and not key:
            spec = SPECS_BY_SLUG.get(provider.slug)
            hint = "Add an API key on the Providers page."
            if spec:
                hint += f" Or set {spec.env_var} in .env or your host's environment variables."
            raise ProviderNotConfigured(
                f"{provider.name} has no API key yet.", provider=provider.slug, hint=hint
            )
        implementation = adapter_class(provider.adapter)
        timeout = (
            self._settings.ollama_timeout_seconds
            if implementation.installs_models_locally
            else self._settings.provider_timeout_seconds
        )
        config = ProviderConfig(
            slug=provider.slug,
            name=provider.name,
            base_url=self.base_url(provider),
            api_key=key,
            timeout_seconds=timeout,
            connect_timeout_seconds=self._settings.provider_connect_timeout_seconds,
        )
        return implementation(config, self._client)

    # --- Providers ----------------------------------------------------------------------

    async def list_providers(self) -> list[ProviderOut]:
        async with self._db.session() as session:
            return [self.to_out(provider) for provider in await load_providers(session)]

    async def create(self, data: ProviderCreate) -> ProviderOut:
        """Add a custom provider that speaks the OpenAI format."""
        slug = re.sub(r"[^a-z0-9]+", "-", data.name.lower()).strip("-")[:40].strip("-")
        if not slug:
            raise InvalidRequest("The provider name needs at least one letter or number.")
        async with self._db.session() as session:
            if await session.scalar(select(Provider.id).where(Provider.slug == slug)):
                raise Conflict(f"A provider named '{slug}' already exists.")
            provider = Provider(
                slug=slug,
                name=data.name,
                adapter=CUSTOM_ADAPTER,
                base_url=data.base_url,
                requires_api_key=data.requires_api_key,
                api_key_encrypted=(
                    self._cipher.encrypt(data.api_key.get_secret_value()) if data.api_key else None
                ),
                models=[],
            )
            session.add(provider)
            await session.flush()
            return self.to_out(provider)

    async def update(self, slug: str, data: ProviderUpdate) -> ProviderOut:
        async with self._db.session() as session:
            provider = await get_provider(session, slug)
            if data.name is not None:
                if provider.is_builtin:
                    raise InvalidRequest("Built-in providers cannot be renamed.")
                provider.name = data.name
            if data.base_url is not None and data.base_url != self.base_url(provider):
                if not _base_url_editable(provider):
                    raise InvalidRequest(
                        f"The base URL of {provider.name} is set by "
                        f"{SPECS_BY_SLUG[slug].base_url_setting.upper()} in the environment."
                    )
                provider.base_url = data.base_url
                # Never send a key saved for one address to a different one.
                provider.api_key_encrypted = None
                _forget_last_check(provider)
            if data.api_key is not None:
                if not provider.requires_api_key and provider.is_builtin:
                    raise InvalidRequest(f"{provider.name} does not use an API key.")
                provider.requires_api_key = True
                provider.api_key_encrypted = self._cipher.encrypt(data.api_key.get_secret_value())
                _forget_last_check(provider)
            if data.is_enabled is not None:
                provider.is_enabled = data.is_enabled
            return self.to_out(provider)

    async def remove_key(self, slug: str) -> ProviderOut:
        """Forget the saved key. A key from the environment, if any, applies again."""
        async with self._db.session() as session:
            provider = await get_provider(session, slug)
            provider.api_key_encrypted = None
            _forget_last_check(provider)
            return self.to_out(provider)

    async def delete(self, slug: str) -> None:
        async with self._db.session() as session:
            provider = await get_provider(session, slug)
            if provider.is_builtin:
                raise InvalidRequest(
                    "Built-in providers cannot be deleted.", hint="Turn the provider off instead."
                )
            await session.delete(provider)

    async def test_connection(self, slug: str) -> ProviderOut:
        """Check that the provider answers and accepts the key, and record the result."""
        async with self._db.session() as session:
            adapter = self.build_adapter(await get_provider(session, slug))
        remote: list[RemoteModel] | None = None
        failure: GatewayError | None = None
        try:
            if adapter.installs_models_locally:
                remote = await adapter.list_models()
            else:
                await adapter.check_connection()
        except GatewayError as exc:
            failure = exc
        async with self._db.session() as session:
            provider = await get_provider(session, slug)
            record_check(provider, failure)
            if remote is not None:
                await _sync_local_models(session, provider, remote)
            logger.info("Connection test: provider=%s result=%s", slug, self.status(provider))
            return self.to_out(provider)

    async def check_configured_providers(self) -> None:
        """Run at startup so that the first page load shows real statuses."""
        async with self._db.session() as session:
            slugs = [
                provider.slug
                for provider in await load_providers(session)
                if provider.is_enabled and self.is_configured(provider)
            ]
        for slug in slugs:
            try:
                await self.test_connection(slug)
            except Exception:
                logger.exception("Startup check failed for provider %s", slug)

    # --- Models -------------------------------------------------------------------------

    async def list_models(self, provider: str | None, enabled_only: bool) -> list[ModelOut]:
        async with self._db.session() as session:
            providers = (
                [await get_provider(session, provider)]
                if provider
                else await load_providers(session)
            )
            return [
                self._model_out(owner, model)
                for owner in providers
                if owner.is_enabled or not enabled_only
                for model in owner.models
                if model.is_enabled or not enabled_only
            ]

    async def available_models(self, slug: str) -> list[AvailableModel]:
        """Read the live model list from the provider."""
        async with self._db.session() as session:
            provider = await get_provider(session, slug)
            adapter = self.build_adapter(provider)
            added = {model.model_id for model in provider.models}
        return [
            AvailableModel(
                model_id=model.model_id,
                display_name=model.display_name,
                context_window=model.context_window,
                is_added=model.model_id in added,
            )
            for model in await adapter.list_models()
        ]

    async def add_model(self, slug: str, data: ModelCreate) -> ModelOut:
        async with self._db.session() as session:
            provider = await get_provider(session, slug)
            if any(model.model_id == data.model_id for model in provider.models):
                raise Conflict(f"{provider.name} already has the model '{data.model_id}'.")
            model = LlmModel(
                model_id=data.model_id,
                display_name=data.display_name or data.model_id,
                context_window=data.context_window,
                is_default=not any(item.is_default for item in provider.models),
                supports_temperature=True,
                is_enabled=True,
                source="manual",
            )
            provider.models.append(model)
            await session.flush()
            return self._model_out(provider, model)

    async def update_model(self, registry_id: int, data: ModelUpdate) -> ModelOut:
        changes = data.model_dump(exclude_unset=True)
        required = ("display_name", "supports_temperature", "is_enabled", "is_default")
        changes = {k: v for k, v in changes.items() if not (v is None and k in required)}
        async with self._db.session() as session:
            model = await _get_model(session, registry_id)
            if changes.pop("is_default", False):
                await self._make_default(session, model)
            for field, value in changes.items():
                setattr(model, field, value)
            await session.flush()
            return self._model_out(model.provider, model)

    async def delete_model(self, registry_id: int) -> None:
        async with self._db.session() as session:
            model = await _get_model(session, registry_id)
            provider = model.provider
            provider.models.remove(model)
            await session.flush()
            if model.is_default and provider.models:
                provider.models[0].is_default = True

    async def _make_default(self, session: AsyncSession, model: LlmModel) -> None:
        # Clear the old default first: a unique index allows one per provider.
        await session.execute(
            update(LlmModel)
            .where(LlmModel.provider_id == model.provider_id, LlmModel.is_default)
            .values(is_default=False)
        )
        model.is_default = True
        model.is_enabled = True

    # --- Output -------------------------------------------------------------------------

    def to_out(self, provider: Provider) -> ProviderOut:
        key, source = self.resolve_key(provider)
        spec = SPECS_BY_SLUG.get(provider.slug)
        return ProviderOut(
            slug=provider.slug,
            name=provider.name,
            status=self.status(provider),
            status_code=provider.last_check_code,
            status_message=provider.last_check_message,
            is_enabled=provider.is_enabled,
            is_builtin=provider.is_builtin,
            is_ready=self.is_ready(provider),
            requires_api_key=provider.requires_api_key,
            api_key_hint=mask_key(key) if key else None,
            api_key_source=source,
            base_url=self.base_url(provider),
            base_url_editable=_base_url_editable(provider),
            env_var=spec.env_var if spec else None,
            setup_url=spec.setup_url if spec else None,
            setup_steps=list(spec.setup_steps) if spec else [],
            model_count=len(provider.models),
            enabled_model_count=sum(model.is_enabled for model in provider.models),
            last_checked_at=provider.last_checked_at,
        )

    def _model_out(self, provider: Provider, model: LlmModel) -> ModelOut:
        return ModelOut(
            id=f"{provider.slug}/{model.model_id}",
            owned_by=provider.slug,
            registry_id=model.id,
            model_id=model.model_id,
            display_name=model.display_name,
            provider=provider.slug,
            provider_name=provider.name,
            provider_ready=self.is_ready(provider),
            context_window=model.context_window,
            default_temperature=model.default_temperature,
            default_max_tokens=model.default_max_tokens,
            supports_temperature=model.supports_temperature,
            is_enabled=model.is_enabled,
            is_default=model.is_default,
            source=model.source,
        )


# --- Helpers shared with the gateway service ----------------------------------------------


async def load_providers(session: AsyncSession) -> Sequence[Provider]:
    query = select(Provider).options(selectinload(Provider.models)).order_by(Provider.id)
    return (await session.scalars(query)).all()


async def get_provider(session: AsyncSession, slug: str) -> Provider:
    query = select(Provider).options(selectinload(Provider.models)).where(Provider.slug == slug)
    provider = await session.scalar(query)
    if provider is None:
        known = ", ".join(await session.scalars(select(Provider.slug).order_by(Provider.id)))
        raise ProviderNotFound(f"There is no provider named '{slug}'.", hint=f"Available: {known}.")
    return provider


def record_check(provider: Provider, failure: GatewayError | None) -> None:
    """Remember whether the provider last worked, for its status on every page."""
    provider.last_check_ok = failure is None
    provider.last_checked_at = utc_now()
    provider.last_check_code = failure.code if failure else None
    if failure is None:
        provider.last_check_message = None
    else:
        provider.last_check_message = " ".join(filter(None, [failure.message, failure.hint]))


async def _get_model(session: AsyncSession, registry_id: int) -> LlmModel:
    query = (
        select(LlmModel)
        .options(selectinload(LlmModel.provider).selectinload(Provider.models))
        .where(LlmModel.id == registry_id)
    )
    model = await session.scalar(query)
    if model is None:
        raise NotFound("That model no longer exists.")
    return model


def _base_url_editable(provider: Provider) -> bool:
    return not provider.is_builtin or not provider.requires_api_key


def _forget_last_check(provider: Provider) -> None:
    provider.last_check_ok = None
    provider.last_check_code = None
    provider.last_check_message = None
    provider.last_checked_at = None


async def _sync_local_models(
    session: AsyncSession, provider: Provider, remote: list[RemoteModel]
) -> None:
    """Match the registry to the models installed on a local server."""
    installed = {model.model_id: model for model in remote}
    for model in list(provider.models):
        if model.source == "provider" and model.model_id not in installed:
            provider.models.remove(model)
    known = {model.model_id for model in provider.models}
    for model_id, item in installed.items():
        if model_id not in known:
            provider.models.append(
                LlmModel(
                    model_id=model_id,
                    display_name=item.display_name,
                    context_window=item.context_window,
                    supports_temperature=True,
                    is_enabled=True,
                    is_default=False,
                    source="provider",
                )
            )
    # Write removals first: a unique index allows one default per provider at any moment.
    await session.flush()
    if provider.models and not any(model.is_default for model in provider.models):
        provider.models[0].is_default = True
