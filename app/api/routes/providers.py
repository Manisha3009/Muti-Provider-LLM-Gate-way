"""Provider and model management."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import ServicesDep
from app.schemas.provider import (
    AvailableModel,
    ModelCreate,
    ModelList,
    ModelOut,
    ModelUpdate,
    ProviderCreate,
    ProviderOut,
    ProviderUpdate,
)

router = APIRouter()


@router.get("/providers", tags=["Providers"])
async def list_providers(services: ServicesDep) -> list[ProviderOut]:
    return await services.providers.list_providers()


@router.post("/providers", status_code=201, tags=["Providers"])
async def create_provider(body: ProviderCreate, services: ServicesDep) -> ProviderOut:
    """Add a custom provider that speaks the OpenAI Chat Completions format."""
    return await services.providers.create(body)


@router.patch("/providers/{slug}", tags=["Providers"])
async def update_provider(slug: str, body: ProviderUpdate, services: ServicesDep) -> ProviderOut:
    """Turn a provider on or off, save an API key, or change its address."""
    return await services.providers.update(slug, body)


@router.delete("/providers/{slug}", status_code=204, tags=["Providers"])
async def delete_provider(slug: str, services: ServicesDep) -> None:
    await services.providers.delete(slug)


@router.delete("/providers/{slug}/api-key", tags=["Providers"])
async def remove_api_key(slug: str, services: ServicesDep) -> ProviderOut:
    return await services.providers.remove_key(slug)


@router.post("/providers/{slug}/test", tags=["Providers"])
async def test_provider(slug: str, services: ServicesDep) -> ProviderOut:
    """Check the connection and API key. The result is in `status`."""
    return await services.providers.test_connection(slug)


@router.get("/providers/{slug}/available-models", tags=["Models"])
async def list_available_models(slug: str, services: ServicesDep) -> list[AvailableModel]:
    """Read the provider's own live model list."""
    return await services.providers.available_models(slug)


@router.post("/providers/{slug}/models", status_code=201, tags=["Models"])
async def add_model(slug: str, body: ModelCreate, services: ServicesDep) -> ModelOut:
    return await services.providers.add_model(slug, body)


@router.get("/models", tags=["Models"])
async def list_models(
    services: ServicesDep, provider: str | None = None, enabled_only: bool = False
) -> ModelList:
    return ModelList(data=await services.providers.list_models(provider, enabled_only))


@router.patch("/models/{registry_id}", tags=["Models"])
async def update_model(registry_id: int, body: ModelUpdate, services: ServicesDep) -> ModelOut:
    return await services.providers.update_model(registry_id, body)


@router.delete("/models/{registry_id}", status_code=204, tags=["Models"])
async def delete_model(registry_id: int, services: ServicesDep) -> None:
    await services.providers.delete_model(registry_id)
