"""Health check for hosting platforms and uptime monitors."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app import __version__
from app.api.deps import ServicesDep

logger = logging.getLogger(__name__)

router = APIRouter(tags=["System"])


@router.get("/health")
async def health(response: Response, services: ServicesDep) -> dict[str, str]:
    """Report 200 when the gateway can serve requests, or 503 when its database fails.

    Providers are left out on purpose: restarting the gateway cannot fix an outage there.
    """
    try:
        async with services.db.session() as session:
            await session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.exception("Health check: the database is not available")
        response.status_code = 503
        return {"status": "error", "version": __version__, "database": "unavailable"}
    return {"status": "ok", "version": __version__, "database": "ok"}
