"""The gateway itself: choose a provider, call it, normalise and record the result."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import (
    AccessDenied,
    EmptyResponse,
    GatewayError,
    InvalidApiKey,
    ProviderDisabled,
    ProviderError,
    ProviderNotConfigured,
    ProviderUnreachable,
    UnsupportedModel,
    UnsupportedParameter,
)
from app.db.models import ApiRequest, ChatMessage, LlmModel, Provider
from app.db.session import Database
from app.providers.base import ChatParams, ChatProvider, ChatReply, ChatTurn
from app.schemas.chat import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    Choice,
    ReplyMessage,
    TokenUsage,
)
from app.services.provider_service import (
    ProviderService,
    get_provider,
    load_providers,
    record_check,
)
from app.services.session_service import get_chat_session, save_exchange
from app.services.settings_service import load_preferences
from app.services.usage_service import record_usage

logger = logging.getLogger(__name__)

RETRY_DELAY_SECONDS = 0.5
# Vercel stops a request after 300 seconds. A backup started by now still has time for the
# default provider timeout of 120 seconds.
LATEST_FALLBACK_SECONDS = 150
# Failures that mean the provider's own configuration needs attention.
_STATUS_CHANGING = (InvalidApiKey, AccessDenied, ProviderUnreachable)


@dataclass(frozen=True)
class Route:
    """Where a request goes. Plain values, so no database session stays open."""

    provider_id: int
    slug: str
    provider_name: str
    model: str
    model_row_id: int | None = None


@dataclass
class Outcome:
    """What happened when the provider was called."""

    reply: ChatReply | None = None
    error: GatewayError | None = None
    latency_ms: int = 0
    warnings: list[str] = dataclasses.field(default_factory=list)
    rejected_sampling: bool = False


@dataclass
class Attempt:
    """One provider tried for a request. The adapter is missing if it was never called."""

    route: Route
    outcome: Outcome
    adapter: ChatProvider | None = None
    params: ChatParams | None = None

    @property
    def called(self) -> bool:
        return self.adapter is not None


class GatewayService:
    def __init__(self, db: Database, settings: Settings, providers: ProviderService) -> None:
        self._db = db
        self._settings = settings
        self._providers = providers

    async def complete(
        self, request: ChatCompletionRequest, request_id: str
    ) -> ChatCompletionResponse:
        """Handle one chat request, moving to a backup model if the provider cannot answer."""
        started = time.monotonic()
        first = await self._prepare(request)
        await self._run(first)
        session_id = await self._record(request, request_id, first)
        attempt = first

        if first.called and first.outcome.error and first.outcome.error.can_fall_back:
            tried = {(first.route.slug, first.route.model)}
            for name in await self._backup_models(request):
                if time.monotonic() - started > LATEST_FALLBACK_SECONDS:
                    break
                backup = await self._prepare_backup(request, name)
                if backup is None or (backup.route.slug, backup.route.model) in tried:
                    continue
                tried.add((backup.route.slug, backup.route.model))
                await self._run(backup)
                if backup.outcome.reply:
                    backup.outcome.warnings.insert(
                        0,
                        f"{first.outcome.error.message} "
                        f"{backup.route.provider_name} answered instead.",
                    )
                session_id = await self._record(request, request_id, backup)
                attempt = backup
                if backup.outcome.reply:
                    break

        if attempt.outcome.reply is None:
            # The first failure is the one the caller asked about, so report that one.
            assert first.outcome.error is not None
            raise first.outcome.error
        return _to_response(
            request_id,
            attempt.route,
            attempt.outcome,
            attempt.outcome.reply,
            session_id,
            fallback_from=None if attempt is first else f"{first.route.slug}/{first.route.model}",
        )

    async def _prepare(self, request: ChatCompletionRequest) -> Attempt:
        """Choose a provider and model and build the call, without contacting anyone."""
        async with self._db.session() as session:
            provider, model_name = await self._choose_provider(session, request)
            route = Route(provider.id, provider.slug, provider.name, model_name or "(default)")
            try:
                model = self._choose_model(provider, model_name)
                route = dataclasses.replace(route, model=model.model_id, model_row_id=model.id)
                adapter = self._providers.build_adapter(provider)
                params, warnings = await self._build_params(session, request, model)
            except GatewayError as exc:
                return Attempt(route, Outcome(error=exc))
        return Attempt(route, Outcome(warnings=warnings), adapter, params)

    async def _backup_models(self, request: ChatCompletionRequest) -> list[str]:
        if request.fallbacks is not None:
            return list(request.fallbacks)
        async with self._db.session() as session:
            backup = (await load_preferences(session)).backup_model
        return [backup] if backup else []

    async def _prepare_backup(self, request: ChatCompletionRequest, name: str) -> Attempt | None:
        """Prepare a backup, or return None if it is not set up well enough to try."""
        try:
            attempt = await self._prepare(
                request.model_copy(update={"provider": None, "model": name})
            )
        except GatewayError as exc:
            logger.warning("Backup model %s was skipped: %s", name, exc.message)
            return None
        if attempt.outcome.error:
            logger.warning("Backup model %s was skipped: %s", name, attempt.outcome.error.message)
            return None
        return attempt

    async def _run(self, attempt: Attempt) -> None:
        # No database session is open here, so a slow provider cannot hold a lock.
        if attempt.adapter and attempt.params:
            await self._call_provider(attempt.adapter, attempt.params, attempt.outcome)

    # --- Routing ------------------------------------------------------------------------

    async def _choose_provider(
        self, session: AsyncSession, request: ChatCompletionRequest
    ) -> tuple[Provider, str | None]:
        """Work out the provider from the request, or from the saved default."""
        if request.provider:
            return await get_provider(session, request.provider), request.model

        providers = await load_providers(session)
        if request.model:
            return self._find_model_owner(providers, request.model)

        preferences = await load_preferences(session)
        if preferences.default_provider:
            for provider in providers:
                if provider.slug == preferences.default_provider:
                    return provider, preferences.default_model
        for provider in providers:
            if self._providers.is_ready(provider):
                return provider, None
        raise ProviderNotConfigured(
            "No provider is ready to use yet.",
            hint="Add an API key on the Providers page, or start Ollama.",
        )

    def _find_model_owner(self, providers: Sequence[Provider], model: str) -> tuple[Provider, str]:
        """Resolve a model name sent without a separate provider field."""
        by_slug = {provider.slug: provider for provider in providers}
        prefix, _, rest = model.partition("/")
        prefixed = by_slug.get(prefix.lower()) if rest else None
        if prefixed and any(item.model_id == rest for item in prefixed.models):
            return prefixed, rest

        owners = [
            provider
            for provider in providers
            if any(item.model_id == model and item.is_enabled for item in provider.models)
        ]
        ready = [provider for provider in owners if self._providers.is_ready(provider)]
        candidates = ready or owners
        if len(candidates) == 1:
            return candidates[0], model
        if len(candidates) > 1:
            names = ", ".join(f"{provider.slug}/{model}" for provider in candidates)
            raise UnsupportedModel(
                f"More than one provider offers '{model}'.", hint=f"Choose one of: {names}."
            )
        if prefixed:
            return prefixed, rest
        raise UnsupportedModel(
            f"No provider has a model named '{model}'.",
            hint="GET /api/v1/models lists every model you can use.",
        )

    def _choose_model(self, provider: Provider, requested: str | None) -> LlmModel:
        if not provider.is_enabled:
            raise ProviderDisabled(
                f"{provider.name} is turned off.",
                provider=provider.slug,
                hint="Turn it on from the Providers page.",
            )
        enabled = [model for model in provider.models if model.is_enabled]
        if requested is None:
            if not enabled:
                raise UnsupportedModel(
                    f"{provider.name} has no models yet.",
                    provider=provider.slug,
                    hint="Add one from the Providers page.",
                )
            return next((model for model in enabled if model.is_default), enabled[0])
        names = (requested, requested.removeprefix(f"{provider.slug}/"))
        for name in names:
            for model in enabled:
                if model.model_id == name:
                    return model
        is_off = any(model.model_id in names for model in provider.models)
        choices = ", ".join(model.model_id for model in enabled[:5])
        raise UnsupportedModel(
            f"The model '{requested}' is turned off for {provider.name}."
            if is_off
            else f"{provider.name} has no model named '{requested}' in this gateway.",
            provider=provider.slug,
            hint=f"Available models include: {choices}." if choices else "Add it first.",
        )

    async def _build_params(
        self, session: AsyncSession, request: ChatCompletionRequest, model: LlmModel
    ) -> tuple[ChatParams, list[str]]:
        """Combine the request with the model's defaults and any saved history."""
        warnings: list[str] = []
        explicit = request.temperature is not None or request.top_p is not None
        temperature = (
            request.temperature if request.temperature is not None else model.default_temperature
        )
        top_p = request.top_p
        if not model.supports_temperature:
            if explicit:
                warnings.append(_sampling_warning(model.model_id))
            temperature = top_p = None
        return (
            ChatParams(
                model=model.model_id,
                messages=await self._conversation(session, request),
                temperature=temperature,
                top_p=top_p,
                max_tokens=request.max_tokens or model.default_max_tokens,
            ),
            warnings,
        )

    async def _conversation(
        self, session: AsyncSession, request: ChatCompletionRequest
    ) -> tuple[ChatTurn, ...]:
        if request.messages is not None:
            return tuple(ChatTurn(item.role, item.content) for item in request.messages)
        turns: list[ChatTurn] = []
        if request.system_prompt:
            turns.append(ChatTurn("system", request.system_prompt))
        if request.session_id:
            chat = await get_chat_session(session, request.session_id)
            # Messages are saved in pairs, so an even limit always starts on a user turn.
            limit = self._settings.chat_history_limit // 2 * 2
            turns += [ChatTurn(item.role, item.content) for item in chat.messages[-limit:]]
        turns.append(ChatTurn("user", request.prompt or ""))
        return tuple(turns)

    # --- Calling the provider -----------------------------------------------------------

    async def _call_provider(
        self, adapter: ChatProvider, params: ChatParams, outcome: Outcome
    ) -> None:
        started = time.perf_counter()
        try:
            outcome.reply = await self._call_with_recovery(adapter, params, outcome)
        except GatewayError as exc:
            outcome.error = exc
        except Exception:
            # An adapter bug or an unexpected payload must not take the gateway down.
            logger.exception("Unexpected failure in the %s adapter", adapter.config.slug)
            outcome.error = ProviderError(
                f"{adapter.config.name} returned something the gateway could not handle.",
                provider=adapter.config.slug,
                hint="The gateway's log has the details.",
            )
        outcome.latency_ms = max(1, round((time.perf_counter() - started) * 1000))

    async def _call_with_recovery(
        self, adapter: ChatProvider, params: ChatParams, outcome: Outcome
    ) -> ChatReply:
        """Retry brief outages, and drop sampling settings the model turns out to reject."""
        attempt = 0
        while True:
            try:
                reply = await adapter.chat(params)
            except UnsupportedParameter:
                if params.temperature is None and params.top_p is None:
                    raise
                params = dataclasses.replace(params, temperature=None, top_p=None)
                outcome.rejected_sampling = True
                outcome.warnings.append(_sampling_warning(params.model))
                continue
            except GatewayError as exc:
                if not exc.retryable or attempt >= self._settings.provider_max_retries:
                    raise
                attempt += 1
                await asyncio.sleep(RETRY_DELAY_SECONDS * 2 ** (attempt - 1))
                continue
            if not reply.content:
                raise _empty_response(adapter, reply)
            return reply

    # --- Recording ----------------------------------------------------------------------

    async def _record(
        self, request: ChatCompletionRequest, request_id: str, attempt: Attempt
    ) -> str | None:
        """Save usage, provider status and the conversation.

        If saving fails after the provider has answered, the answer is still returned:
        the user has already paid for it.
        """
        route, outcome = attempt.route, attempt.outcome
        reply, error = outcome.reply, outcome.error
        logger.info(
            "Chat request: id=%s provider=%s model=%s status=%s latency_ms=%d tokens=%d",
            request_id,
            route.slug,
            route.model,
            error.code if error else "success",
            outcome.latency_ms,
            reply.total_tokens if reply else 0,
        )
        try:
            async with self._db.session() as session:
                return await self._save(session, request, request_id, route, outcome)
        except SQLAlchemyError:
            logger.exception("Could not record request %s", request_id)
            if reply is not None:
                outcome.warnings.append("The answer could not be saved to history or analytics.")
            return request.session_id

    async def _save(
        self,
        session: AsyncSession,
        request: ChatCompletionRequest,
        request_id: str,
        route: Route,
        outcome: Outcome,
    ) -> str | None:
        reply, error = outcome.reply, outcome.error
        entry = ApiRequest(
            request_id=request_id,
            provider_id=route.provider_id,
            provider_slug=route.slug,
            provider_name=route.provider_name,
            model_id=route.model,
            status="error" if error else "success",
            http_status=error.status_code if error else 200,
            error_code=error.code if error else None,
            error_message=error.message if error else None,
            prompt_tokens=reply.prompt_tokens if reply else 0,
            completion_tokens=reply.completion_tokens if reply else 0,
            total_tokens=reply.total_tokens if reply else 0,
            latency_ms=outcome.latency_ms,
        )
        provider = await session.get(Provider, route.provider_id)
        if provider is None:
            entry.provider_id = None
        elif reply is not None:
            record_check(provider, None)
        elif isinstance(error, _STATUS_CHANGING):
            record_check(provider, error)
        if outcome.rejected_sampling and route.model_row_id is not None:
            await session.execute(
                update(LlmModel)
                .where(LlmModel.id == route.model_row_id)
                .values(supports_temperature=False)
            )
        await record_usage(session, entry, self._settings.day_zone)
        await session.flush()

        if reply is None or not (request.session_id or request.save_session):
            return request.session_id
        entry.session_id = await save_exchange(
            session,
            session_id=request.session_id,
            prompt=request.prompt or "",
            system_prompt=request.system_prompt,
            reply=ChatMessage(
                api_request_id=entry.id,
                role="assistant",
                content=reply.content,
                provider_slug=route.slug,
                model_id=route.model,
                finish_reason=reply.finish_reason,
                total_tokens=reply.total_tokens,
                latency_ms=outcome.latency_ms,
            ),
        )
        return entry.session_id


def _sampling_warning(model: str) -> str:
    return f"{model} does not accept temperature or top_p, so they were not sent."


def _empty_response(adapter: ChatProvider, reply: ChatReply) -> EmptyResponse:
    ran_out = reply.finish_reason == "length"
    return EmptyResponse(
        f"{adapter.config.name} returned an empty answer.",
        provider=adapter.config.slug,
        hint=(
            "The model used up its token limit before writing anything. Raise max tokens."
            if ran_out
            else "Try again, rephrase the prompt, or choose another model."
        ),
    )


def _to_response(
    request_id: str,
    route: Route,
    outcome: Outcome,
    reply: ChatReply,
    session_id: str | None,
    fallback_from: str | None,
) -> ChatCompletionResponse:
    return ChatCompletionResponse(
        id=f"chatcmpl-{request_id}",
        created=int(time.time()),
        provider=route.slug,
        model=route.model,
        choices=[
            Choice(message=ReplyMessage(content=reply.content), finish_reason=reply.finish_reason)
        ],
        usage=TokenUsage(
            prompt_tokens=reply.prompt_tokens,
            completion_tokens=reply.completion_tokens,
            total_tokens=reply.total_tokens,
        ),
        latency_ms=outcome.latency_ms,
        session_id=session_id,
        fallback_from=fallback_from,
        warnings=outcome.warnings,
    )
