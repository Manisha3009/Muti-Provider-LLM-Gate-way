"""Usage analytics."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from app.api.deps import ServicesDep
from app.schemas.analytics import AnalyticsReport, RangeName, RequestLogPage
from app.schemas.settings import DeletedCount

router = APIRouter(prefix="/analytics", tags=["Analytics"])

StatusFilter = Literal["success", "error"]


@router.get("")
async def get_report(
    services: ServicesDep,
    range: RangeName = "30d",
    provider: str | None = None,
) -> AnalyticsReport:
    """Totals, a timeline, and usage by provider and model."""
    return await services.usage.report(range, provider)


@router.get("/requests")
async def list_requests(
    services: ServicesDep,
    provider: str | None = None,
    status: StatusFilter | None = None,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> RequestLogPage:
    return await services.usage.request_log(
        provider=provider, status=status, page=page, page_size=page_size
    )


@router.get("/requests.csv")
async def export_requests(
    services: ServicesDep, provider: str | None = None, status: StatusFilter | None = None
) -> StreamingResponse:
    return StreamingResponse(
        services.usage.export_csv(provider, status),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="gateway-requests.csv"'},
    )


@router.delete("")
async def clear_analytics(services: ServicesDep) -> DeletedCount:
    return DeletedCount(deleted=await services.usage.clear())
