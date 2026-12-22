"""The interface every provider adapter implements, and the HTTP plumbing they share.

An adapter translates between the gateway's neutral types and one provider's wire
format. It holds no state between calls and knows nothing about the database.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, ClassVar, NoReturn

import httpx

from app.core.errors import (
    AccessDenied,
    InvalidApiKey,
    InvalidProviderResponse,
    ProviderRateLimited,
    ProviderRejectedRequest,
    ProviderTimeout,
    ProviderUnavailable,
    ProviderUnreachable,
    QuotaExceeded,
    UnsupportedModel,
    UnsupportedParameter,
)
from app.core.security import redact


@dataclass(frozen=True)
class ProviderConfig:
    """Everything an adapter needs to reach its provider."""

    slug: str
    name: str
    base_url: str
    api_key: str | None
    timeout_seconds: float
    connect_timeout_seconds: float


@dataclass(frozen=True)
class ChatTurn:
    role: str
    content: str


@dataclass(frozen=True)
class ChatParams:
    """A provider-neutral chat request."""

    model: str
    messages: tuple[ChatTurn, ...]
    temperature: float | None = None
    top_p: float | None = None
    max_tokens: int | None = None

    @property
    def system_text(self) -> str:
        return "\n\n".join(turn.content for turn in self.messages if turn.role == "system")

    @property
    def dialogue(self) -> tuple[ChatTurn, ...]:
        return tuple(turn for turn in self.messages if turn.role != "system")


@dataclass(frozen=True)
class ChatReply:
    """A provider-neutral chat response."""

    content: str
    finish_reason: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class RemoteModel:
    """A model as listed by the provider itself."""

    model_id: str
    display_name: str
    context_window: int | None = None


@dataclass(frozen=True)
class UpstreamError:
    """The useful parts of a provider's error body."""

    message: str
    code: str


class ChatProvider(ABC):
    """Base class for provider adapters."""

    # True when the models a user has installed are the only ones that exist (Ollama).
    installs_models_locally: ClassVar[bool] = False
    finish_reasons: ClassVar[dict[str, str]] = {}

    def __init__(self, config: ProviderConfig, client: httpx.AsyncClient) -> None:
        self.config = config
        self._client = client

    @abstractmethod
    def auth_headers(self) -> dict[str, str]:
        """Headers that authenticate a request."""

    @abstractmethod
    async def chat(self, params: ChatParams) -> ChatReply:
        """Send a conversation and return the normalised reply."""

    @abstractmethod
    async def list_models(self) -> list[RemoteModel]:
        """Ask the provider which chat models this account can use."""

    async def check_connection(self) -> None:
        """Raise a GatewayError unless the provider is reachable and accepts the key."""
        await self.list_models()

    # --- Shared HTTP handling ----------------------------------------------------------

    async def _request(
        self, method: str, path: str, *, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Call the provider and return its JSON body, or raise a GatewayError."""
        url = f"{self.config.base_url.rstrip('/')}/{path.lstrip('/')}"
        timeout = httpx.Timeout(
            self.config.timeout_seconds, connect=self.config.connect_timeout_seconds
        )
        try:
            response = await self._client.request(
                method, url, json=payload, headers=self.auth_headers(), timeout=timeout
            )
        except httpx.TimeoutException as exc:
            raise ProviderTimeout(
                f"{self.config.name} did not answer in time.",
                provider=self.config.slug,
                hint="Try again, use a smaller prompt, or raise PROVIDER_TIMEOUT_SECONDS.",
            ) from exc
        except (httpx.TransportError, httpx.InvalidURL) as exc:
            raise ProviderUnreachable(
                f"Could not connect to {self.config.name}.",
                provider=self.config.slug,
                hint=self.unreachable_hint(),
            ) from exc

        if response.status_code == 404 and method == "GET":
            # Not about a model: the address itself is wrong.
            raise ProviderRejectedRequest(
                f"{self.config.name} answered, but not with an LLM API at {self.config.base_url}.",
                provider=self.config.slug,
                hint="Check the address. Many providers need it to end in /v1.",
            )
        if not response.is_success:
            self._raise_for_error(response.status_code, _json_or_none(response), response.headers)
        body = _json_or_none(response)
        if not isinstance(body, dict):
            raise self._malformed()
        return body

    def unreachable_hint(self) -> str:
        return "Check your internet connection, firewall and the provider's status page."

    def _malformed(self) -> InvalidProviderResponse:
        return InvalidProviderResponse(
            f"{self.config.name} returned a response the gateway could not read.",
            provider=self.config.slug,
            hint="Check the base URL, then try again.",
        )

    def _raise_for_error(self, status: int, body: Any, headers: httpx.Headers) -> NoReturn:
        """Translate a provider's error into the gateway's error types."""
        name, slug = self.config.name, self.config.slug
        upstream = self._read_error(body)
        text = f"{upstream.code} {upstream.message}".lower()
        said = f"{name} said: {upstream.message}" if upstream.message else None

        if status == 401 or "api_key_invalid" in text or "api key not valid" in text:
            raise InvalidApiKey(
                f"{name} rejected the API key."
                if self.config.api_key
                else f"{name} asks for an API key.",
                provider=slug,
                hint="Check the key on the Providers page and save it again."
                if self.config.api_key
                else "Add one on the Providers page.",
            )
        if status == 402 or "insufficient_quota" in text or "credit balance" in text:
            raise QuotaExceeded(
                f"Your {name} account is out of credit or quota.",
                provider=slug,
                hint=said or f"Check billing in your {name} account.",
            )
        if status == 403:
            raise AccessDenied(
                f"{name} refused access for this API key.",
                provider=slug,
                hint=said or "Check the key's permissions and your account's region.",
            )
        if status == 429:
            wait = _retry_after(headers)
            raise ProviderRateLimited(
                f"{name} is rate limiting this account.",
                provider=slug,
                retry_after=wait,
                hint=f"Try again in {wait} seconds." if wait else "Wait a moment and try again.",
            )
        if status == 404 or any(
            marker in text for marker in ("model_not_found", "model_decommissioned")
        ):
            raise UnsupportedModel(
                f"{name} does not offer this model to your account.",
                provider=slug,
                hint=said or "Open the provider's model list and pick another one.",
            )
        if status in (408, 504):
            raise ProviderTimeout(
                f"{name} did not answer in time.", provider=slug, hint="Try again in a moment."
            )
        if status >= 500:
            raise ProviderUnavailable(
                f"{name} is having problems (HTTP {status}).",
                provider=slug,
                hint="Try again shortly, or switch to another provider.",
            )
        error_type = (
            UnsupportedParameter
            if any(marker in text for marker in ("temperature", "top_p", "topp", "sampling"))
            else ProviderRejectedRequest
        )
        raise error_type(
            upstream.message or f"{name} rejected the request (HTTP {status}).", provider=slug
        )

    def _read_error(self, body: Any) -> UpstreamError:
        """Find the message and code in the error shapes used by the providers."""
        if isinstance(body, list) and body:
            body = body[0]
        error = body.get("error", body) if isinstance(body, dict) else None
        if isinstance(error, str):
            return UpstreamError(self._clean(error), "")
        if not isinstance(error, dict):
            return UpstreamError("", "")
        codes = [str(error.get(key) or "") for key in ("code", "type", "status")]
        details = error.get("details")
        if isinstance(details, list):
            codes += [str(item.get("reason") or "") for item in details if isinstance(item, dict)]
        return UpstreamError(self._clean(str(error.get("message") or "")), " ".join(codes))

    def _clean(self, message: str) -> str:
        return redact(message.strip(), self.config.api_key)[:500]

    def _finish_reason(self, reason: Any) -> str:
        return self.finish_reasons.get(str(reason), "stop")


def as_int(value: Any) -> int:
    """Token counts are sometimes missing or null; treat those as zero."""
    return value if isinstance(value, int) and value > 0 else 0


def _json_or_none(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _retry_after(headers: httpx.Headers) -> int | None:
    value = headers.get("retry-after", "")
    try:
        return max(1, round(float(value)))
    except ValueError:
        return None
