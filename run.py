"""Start the gateway: python run.py

Works the same on your own computer and on Render. Render provides PORT and RENDER, and
the gateway then listens on 0.0.0.0 so that Render can reach it.
"""

import sys

import uvicorn
from pydantic import ValidationError

from app.core.config import get_settings
from app.core.errors import ConfigurationError
from app.main import create_app
from app.setup_page import describe_invalid_settings


def main() -> None:
    try:
        settings = get_settings()
        app = create_app(settings)
    except ValidationError as exc:
        sys.exit("The gateway cannot start.\n" + "\n".join(describe_invalid_settings(exc)))
    except ConfigurationError as exc:
        sys.exit(f"The gateway cannot start.\n{exc}")

    print(f"{settings.app_name} is listening on {settings.bind_host}:{settings.port}", flush=True)
    if not settings.render:
        print(f"Open http://localhost:{settings.port}", flush=True)
    uvicorn.run(
        app,
        host=settings.bind_host,
        port=settings.port,
        # Always one process: rate limits are kept in memory and SQLite has a single writer.
        # Without this, uvicorn follows the WEB_CONCURRENCY variable that Render sets.
        workers=1,
        # Render ends HTTPS at its proxy. Trusting its headers keeps the sign-in cookie secure.
        forwarded_allow_ips="*" if settings.render else None,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
