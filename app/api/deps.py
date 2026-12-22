"""Dependencies shared by the API routes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request, Response

from app.core.config import Settings
from app.core.errors import AuthenticationRequired
from app.core.rate_limit import Limiter
from app.core.security import LOGIN_COOKIE, AccessControl
from app.db.session import Database
from app.services.gateway import GatewayService
from app.services.provider_service import ProviderService
from app.services.session_service import SessionService
from app.services.settings_service import SettingsService
from app.services.usage_service import UsageService


@dataclass(frozen=True)
class Services:
    """Everything the routes need, built once at startup and kept on app.state."""

    settings: Settings
    db: Database
    access: AccessControl
    providers: ProviderService
    gateway: GatewayService
    usage: UsageService
    sessions: SessionService
    preferences: SettingsService
    chat_limiter: Limiter
    api_limiter: Limiter
    login_limiter: Limiter


def get_services(request: Request) -> Services:
    return request.app.state.services


ServicesDep = Annotated[Services, Depends(get_services)]


def client_address(request: Request, settings: Settings) -> str:
    """The visitor's address, used to apply rate limits per client."""
    header = settings.client_ip_header
    forwarded = request.headers.get(header) if header else None
    return forwarded or (request.client.host if request.client else "unknown")


def is_signed_in(request: Request, access: AccessControl) -> bool:
    """Accept a bearer token, an X-API-Key header, or the browser's sign-in cookie."""
    if not access.enabled:
        return True
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and access.token_matches(token.strip()):
        return True
    if access.token_matches(request.headers.get("x-api-key")):
        return True
    return access.cookie_is_valid(request.cookies.get(LOGIN_COOKIE))


async def require_access(request: Request, services: ServicesDep) -> None:
    await services.api_limiter.hit(client_address(request, services.settings))
    if not is_signed_in(request, services.access):
        raise AuthenticationRequired(
            "This gateway needs an access token.",
            hint="Sign in, or send the token as 'Authorization: Bearer <token>'.",
        )


async def limit_chat(request: Request, response: Response, services: ServicesDep) -> None:
    remaining = await services.chat_limiter.hit(client_address(request, services.settings))
    response.headers["X-RateLimit-Limit"] = str(services.chat_limiter.limit)
    response.headers["X-RateLimit-Remaining"] = str(remaining)
