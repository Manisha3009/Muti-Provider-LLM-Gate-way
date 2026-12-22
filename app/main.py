"""Application factory: wires services, middleware, routes and the frontend together."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import mimetypes
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import Receive, Scope, Send

from app import __version__
from app.api.deps import Services
from app.api.router import api_router
from app.api.routes import health
from app.core.config import PROJECT_ROOT, Settings, get_settings
from app.core.errors import ConfigurationError, GatewayError, InvalidRequest, NotFound
from app.core.logging import configure_logging
from app.core.rate_limit import Limiter, SharedLimiter, SlidingWindowLimiter
from app.core.security import KEY_COMMAND, AccessControl, KeyCipher
from app.db.seed import seed_builtin_providers
from app.db.session import Database
from app.services.gateway import GatewayService
from app.services.provider_service import ProviderService
from app.services.session_service import SessionService
from app.services.settings_service import SettingsService
from app.services.usage_service import UsageService

logger = logging.getLogger(__name__)

FRONTEND_DIR = PROJECT_ROOT / "frontend"
HEALTH_PATH = "/health"
MAX_BODY_BYTES = 5_000_000
LOGIN_ATTEMPTS_PER_MINUTE = 10

# Nothing loads from other sites. That also stops a model's answer from leaking a
# conversation through a remote image, a known trick in prompt-injection attacks.
_CSP = (
    "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
# The interactive API docs load Swagger UI from a CDN, so only they get a wider policy.
_DOCS_CSP = (
    "default-src 'self'; img-src 'self' data: https://fastapi.tiangolo.com; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; frame-ancestors 'none'"
)


def create_app(
    settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None
) -> FastAPI:
    """Build the application. Tests pass a mock transport in place of the network."""
    settings = settings or get_settings()
    _check_safe_to_start(settings)
    configure_logging(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if not settings.uses_postgres:
            settings.data_dir.mkdir(parents=True, exist_ok=True)
        cipher = KeyCipher.from_settings(settings)
        db = Database(settings.resolved_database_url)
        await db.create_tables()
        async with db.startup_session() as session:
            await seed_builtin_providers(session)

        async with httpx.AsyncClient(transport=transport) as client:
            app.state.services = _build_services(settings, db, cipher, client)
            _warn_if_exposed(settings)
            checks = None
            if settings.checks_providers_on_startup:
                checks = asyncio.create_task(
                    app.state.services.providers.check_configured_providers()
                )
            yield
            if checks:
                checks.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await checks
        await db.close()

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        summary="One API for OpenAI, Gemini, Claude, Groq, OpenRouter, Ollama and more.",
        lifespan=lifespan,
        redoc_url=None,
    )
    _add_middleware(app, settings)
    _add_error_handlers(app)
    app.include_router(health.router)
    app.include_router(api_router)
    _add_frontend(app)
    return app


def _build_services(
    settings: Settings, db: Database, cipher: KeyCipher, client: httpx.AsyncClient
) -> Services:
    providers = ProviderService(db, settings, cipher, client)

    def shared(name: str, limit: int) -> Limiter:
        """Limits that protect sign-in and credit must hold across all instances."""
        if settings.vercel:
            return SharedLimiter(db, name, limit, cipher.derive("rate-limits"))
        return SlidingWindowLimiter(limit)

    return Services(
        settings=settings,
        db=db,
        access=AccessControl(
            settings.secret("gateway_access_token"),
            cipher.derive("browser-sign-in"),
            settings.login_ttl_hours,
        ),
        providers=providers,
        gateway=GatewayService(db, settings, providers),
        usage=UsageService(db, providers, settings.day_zone),
        sessions=SessionService(db),
        preferences=SettingsService(db),
        chat_limiter=shared("chat", settings.chat_rate_limit_per_minute),
        api_limiter=SlidingWindowLimiter(settings.api_rate_limit_per_minute),
        login_limiter=shared("login", LOGIN_ATTEMPTS_PER_MINUTE),
    )


class HostCheck(TrustedHostMiddleware):
    """Refuses unknown Host headers, except on the health check.

    Otherwise a custom domain missing from ALLOWED_HOSTS would fail the platform's health
    checks and take the whole service down. The health check reveals nothing private.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] == HEALTH_PATH:
            await self.app(scope, receive, send)
        else:
            await super().__call__(scope, receive, send)


def _check_safe_to_start(settings: Settings) -> None:
    """Refuse to run on the public internet without the settings that keep it safe."""
    problems = []
    if settings.is_hosted and not settings.auth_enabled:
        problems.append(
            "GATEWAY_ACCESS_TOKEN is not set. Without it, anyone who finds this address could "
            "spend your provider credit. Use a long random password."
        )
    if settings.vercel and not settings.uses_postgres:
        problems.append(
            "DATABASE_URL is not set. Vercel does not keep files, so the gateway needs a "
            "PostgreSQL database there. Add one from the project's Storage tab."
        )
    if settings.vercel and not settings.secret("encryption_key"):
        problems.append(f"ENCRYPTION_KEY is not set. It protects saved API keys. {KEY_COMMAND}")
    if problems:
        raise ConfigurationError(*problems)
    if key := settings.secret("encryption_key"):
        KeyCipher(key)


def _warn_if_exposed(settings: Settings) -> None:
    if settings.storage_is_temporary:
        logger.warning(
            "Storage is temporary: conversations, usage history and keys saved in the browser "
            "are lost on restart. Set provider keys in the Environment tab on Render, or attach "
            "a disk and set DATA_DIR to its mount path."
        )
    if not settings.auth_enabled and settings.bind_host not in ("127.0.0.1", "localhost", "::1"):
        logger.warning(
            "The gateway accepts connections from other computers without an access token. "
            "Set GATEWAY_ACCESS_TOKEN so that others cannot spend your provider credit."
        )


def _add_middleware(app: FastAPI, settings: Settings) -> None:
    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-API-Key"],
        )
    # Refusing unknown Host headers blocks DNS-rebinding attacks on a local gateway.
    app.add_middleware(HostCheck, allowed_hosts=settings.allowed_host_list)

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        supplied = request.headers.get("x-request-id", "")
        valid = re.fullmatch(r"[A-Za-z0-9_\-]{8,64}", supplied)
        request.state.request_id = supplied if valid else uuid.uuid4().hex
        started = time.perf_counter()

        size = request.headers.get("content-length", "0")
        if size.isdigit() and int(size) > MAX_BODY_BYTES:
            response: Response = _error_response(
                request, InvalidRequest("The request is too large.")
            )
        else:
            try:
                response = await call_next(request)
            except Exception:
                logger.exception("Unexpected error on %s", request.url.path)
                response = _error_response(request, _internal_error())

        path = request.url.path
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = _DOCS_CSP if path == "/docs" else _CSP
        if path.startswith("/api/") or path == HEALTH_PATH:
            response.headers["Cache-Control"] = "no-store"
            logger.debug(
                "%s %s %d %.0fms",
                request.method,
                path,
                response.status_code,
                (time.perf_counter() - started) * 1000,
            )
        else:
            # Always revalidate, so an updated frontend shows without a hard refresh.
            response.headers.setdefault("Cache-Control", "no-cache")
        return response


def _add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(GatewayError)
    async def handle_gateway_error(request: Request, exc: GatewayError) -> JSONResponse:
        return _error_response(request, exc)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # FastAPI's default repeats the submitted values, which may hold keys or prompts.
        problems = [
            {
                "field": ".".join(str(part) for part in item["loc"] if part != "body"),
                "message": item["msg"].removeprefix("Value error, "),
            }
            for item in exc.errors()
        ]
        return _error_response(
            request, InvalidRequest(_describe_problem(problems[0]), details=problems)
        )

    @app.exception_handler(HTTPException)
    async def handle_http_error(request: Request, exc: HTTPException) -> JSONResponse:
        error = GatewayError(str(exc.detail))
        if exc.status_code == 404:
            error = NotFound(f"Nothing exists at {request.url.path}.")
        error.status_code = exc.status_code
        error.code = {404: "not_found", 405: "method_not_allowed"}.get(
            exc.status_code, "http_error"
        )
        return _error_response(request, error)

    @app.exception_handler(SQLAlchemyError)
    async def handle_database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.error("Database error on %s", request.url.path, exc_info=exc)
        error = GatewayError(
            "The gateway could not read or write its database.",
            hint="Check that the database is running and has free space, then try again.",
        )
        error.code = "database_error"
        return _error_response(request, error)


def _internal_error() -> GatewayError:
    error = GatewayError(
        "Something went wrong inside the gateway.", hint="The gateway's log has the details."
    )
    error.code = "internal_error"
    return error


def _describe_problem(problem: dict[str, str]) -> str:
    field, message = problem["field"], problem["message"]
    if field == "stream":
        return "Streaming is not supported yet. Leave out 'stream' or set it to false."
    if field.endswith(("prompt", "content")) and "at least 1 character" in message:
        return "The prompt is empty."
    return f"{field}: {message}" if field else message


def _error_response(request: Request, error: GatewayError) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None)
    headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
    return JSONResponse(error.to_dict(request_id), status_code=error.status_code, headers=headers)


def _add_frontend(app: FastAPI) -> None:
    # Some Windows machines register .js as plain text, and browsers then refuse to run it.
    mimetypes.add_type("text/javascript", ".js")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
