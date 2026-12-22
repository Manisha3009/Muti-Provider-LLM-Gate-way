"""Sign-in for browsers, used only when GATEWAY_ACCESS_TOKEN is set."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.api.deps import ServicesDep, client_address, is_signed_in
from app.core.errors import AuthenticationRequired
from app.core.security import LOGIN_COOKIE
from app.schemas.settings import AuthStatus, LoginRequest

router = APIRouter()


@router.get("/auth/status", tags=["System"])
async def auth_status(request: Request, services: ServicesDep) -> AuthStatus:
    return AuthStatus(
        auth_enabled=services.access.enabled, signed_in=is_signed_in(request, services.access)
    )


@router.post("/auth/login", tags=["System"])
async def login(
    body: LoginRequest, request: Request, response: Response, services: ServicesDep
) -> AuthStatus:
    """Exchange the access token for an HttpOnly cookie that scripts cannot read."""
    await services.login_limiter.hit(client_address(request, services.settings))
    access = services.access
    if access.enabled:
        if not access.token_matches(body.access_token.get_secret_value().strip()):
            raise AuthenticationRequired("That access token is not correct.")
        response.set_cookie(
            LOGIN_COOKIE,
            access.issue_cookie(),
            max_age=access.ttl_seconds,
            httponly=True,
            samesite="strict",
            secure=services.settings.is_hosted or request.url.scheme == "https",
        )
    return AuthStatus(auth_enabled=access.enabled, signed_in=True)


@router.post("/auth/logout", tags=["System"])
async def logout(response: Response, services: ServicesDep) -> AuthStatus:
    response.delete_cookie(LOGIN_COOKIE, httponly=True, samesite="strict")
    return AuthStatus(auth_enabled=services.access.enabled, signed_in=not services.access.enabled)
