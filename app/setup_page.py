"""What visitors see on Vercel until the required settings have been added.

A project's first deployment usually happens before its database and secrets exist. The
gateway must not run without them, and a crash would only show a generic error page, so
this small app lists what is missing. It shows the names of settings, never their values.
"""

from __future__ import annotations

import logging
from html import escape

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import ConfigurationError
from app.main import create_app

logger = logging.getLogger(__name__)

_PAGE = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Setup needed: LLM Gateway</title>
<style>
  body {{ margin: 12vh auto; max-width: 40rem; padding: 0 1.25rem; color: #10282d;
         background: #edf2f2; font: 1rem/1.6 system-ui, sans-serif; }}
  h1 {{ font-size: 1.6rem; line-height: 1.2; }}
  li {{ margin: .75rem 0; }}
</style>
<h1>The gateway is deployed, but some settings are missing</h1>
<ul>{problems}</ul>
<p>In your Vercel project, open the environment variables, add what is missing, then redeploy.
The README explains each one.</p>
</html>
"""


def create_app_or_setup_page() -> FastAPI:
    """Build the gateway for Vercel, or the setup page when it cannot run safely yet."""
    try:
        return create_app(Settings(vercel=True))
    except ConfigurationError as exc:
        return _setup_app(list(exc.problems))
    except ValidationError as exc:
        return _setup_app(describe_invalid_settings(exc))


def describe_invalid_settings(error: ValidationError) -> list[str]:
    """One line per setting, without the value that was entered."""
    return [
        f"{str(item['loc'][0]).upper()}: {item['msg'].removeprefix('Value error, ')}"
        for item in error.errors()
    ]


def _setup_app(problems: list[str]) -> FastAPI:
    for problem in problems:
        logger.error("Setup needed: %s", problem)
    app = FastAPI(openapi_url=None)

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def explain(request: Request, path: str) -> Response:
        if path.startswith("api/") or path == "health":
            detail = {"code": "setup_required", "message": " ".join(problems)}
            return JSONResponse({"error": detail}, status_code=503)
        items = "".join(f"<li>{escape(problem)}</li>" for problem in problems)
        return HTMLResponse(_PAGE.format(problems=items), status_code=503)

    return app
