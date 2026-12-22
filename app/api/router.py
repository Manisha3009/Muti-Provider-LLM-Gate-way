"""Assembles the versioned API."""

from fastapi import APIRouter, Depends

from app.api.deps import require_access
from app.api.routes import analytics, auth, chat, health, providers, settings

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)

for module in (chat, providers, analytics, settings):
    api_router.include_router(module.router, dependencies=[Depends(require_access)])
