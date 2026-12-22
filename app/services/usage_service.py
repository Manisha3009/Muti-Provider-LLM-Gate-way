"""Records gateway calls and builds the analytics report.

The 24-hour view reads individual requests in hourly buckets. Longer views read the
daily totals, so they stay fast however many requests have been logged.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
from collections import defaultdict
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Select, case, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiRequest, UsageAnalytics, utc_now
from app.db.session import Database, delete_rows, upsert
from app.schemas.analytics import (
    AnalyticsReport,
    ModelUsage,
    ProviderUsage,
    RangeName,
    RequestLogEntry,
    RequestLogPage,
    TimeBucket,
    UsageTotals,
)
from app.services.provider_service import ProviderService, load_providers

_RANGE_DAYS: dict[str, int] = {"7d": 7, "30d": 30, "90d": 90}
_COUNTERS = (
    "requests",
    "successes",
    "errors",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "latency_total",
)
_CSV_COLUMNS = (
    "created_at",
    "request_id",
    "provider_slug",
    "model_id",
    "status",
    "http_status",
    "error_code",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "latency_ms",
)


@dataclass(frozen=True)
class _Row:
    """Usage of one model in one time bucket, whichever table it came from."""

    start: str
    provider: str
    provider_name: str
    model: str
    requests: int
    successes: int
    errors: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_total: int
    latency_max: int


class UsageService:
    def __init__(self, db: Database, providers: ProviderService, zone: ZoneInfo | None) -> None:
        self._db = db
        self._providers = providers
        self._zone = zone

    async def report(self, range_name: RangeName, provider: str | None) -> AnalyticsReport:
        async with self._db.session() as session:
            registered = await load_providers(session)
            if range_name == "24h":
                buckets, rows = await _hourly_rows(session, provider, self._zone)
            else:
                buckets, rows = await _daily_rows(session, range_name, provider, self._zone)

        by_provider: dict[str, list[_Row]] = defaultdict(list)
        by_model: dict[tuple[str, str], list[_Row]] = defaultdict(list)
        by_bucket: dict[str, list[_Row]] = defaultdict(list)
        for row in rows:
            by_provider[row.provider].append(row)
            by_model[row.provider, row.model].append(row)
            by_bucket[row.start].append(row)

        return AnalyticsReport(
            range=range_name,
            bucket="hour" if range_name == "24h" else "day",
            active_providers=sum(self._providers.is_ready(item) for item in registered),
            total_providers=len(registered),
            totals=UsageTotals(**_totals(rows)),
            providers=sorted(
                (
                    ProviderUsage(
                        provider=slug, provider_name=group[-1].provider_name, **_totals(group)
                    )
                    for slug, group in by_provider.items()
                ),
                key=lambda item: -item.requests,
            ),
            models=sorted(
                (
                    ModelUsage(
                        provider=slug,
                        provider_name=group[-1].provider_name,
                        model=model,
                        **_totals(group),
                    )
                    for (slug, model), group in by_model.items()
                ),
                key=lambda item: -item.requests,
            ),
            timeline=[_bucket(start, by_bucket[start]) for start in buckets],
        )

    async def request_log(
        self, *, provider: str | None, status: str | None, page: int, page_size: int
    ) -> RequestLogPage:
        query = _filtered(select(ApiRequest), provider, status)
        count = _filtered(select(func.count(ApiRequest.id)), provider, status)
        async with self._db.session() as session:
            total = await session.scalar(count) or 0
            rows = await session.scalars(
                query.order_by(ApiRequest.id.desc()).offset((page - 1) * page_size).limit(page_size)
            )
            return RequestLogPage(
                items=[RequestLogEntry.model_validate(row) for row in rows],
                total=total,
                page=page,
                page_size=page_size,
            )

    async def export_csv(self, provider: str | None, status: str | None) -> AsyncIterator[str]:
        """Yield the log in pieces: Vercel limits the size of a response sent in one go."""
        yield _csv_lines([_CSV_COLUMNS])
        query = _filtered(select(ApiRequest), provider, status).order_by(ApiRequest.id.desc())
        async with self._db.session() as session:
            rows = await session.stream_scalars(query.execution_options(yield_per=500))
            async for batch in rows.partitions():
                yield _csv_lines(
                    [[_csv_cell(getattr(row, name)) for name in _CSV_COLUMNS] for row in batch]
                )

    async def clear(self) -> int:
        async with self._db.session() as session:
            await session.execute(delete(UsageAnalytics))
            return await delete_rows(session, delete(ApiRequest))


async def record_usage(
    session: AsyncSession, request: ApiRequest, zone: ZoneInfo | None = None
) -> None:
    """Save one request and add it to its daily total in the same transaction."""
    request.created_at = request.created_at or utc_now()
    session.add(request)
    succeeded = request.status == "success"
    latency = request.latency_ms if succeeded else 0
    values = {
        "day": request.created_at.astimezone(zone).date(),
        "provider_id": request.provider_id,
        "provider_slug": request.provider_slug,
        "provider_name": request.provider_name,
        "model_id": request.model_id,
        "request_count": 1,
        "success_count": int(succeeded),
        "error_count": int(not succeeded),
        "prompt_tokens": request.prompt_tokens or 0,
        "completion_tokens": request.completion_tokens or 0,
        "total_tokens": request.total_tokens or 0,
        "latency_total_ms": latency,
        "latency_max_ms": latency,
    }
    statement = upsert(session, UsageAnalytics).values(**values)
    added = (
        "request_count",
        "success_count",
        "error_count",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "latency_total_ms",
    )
    changes: dict[str, Any] = {
        name: getattr(UsageAnalytics, name) + getattr(statement.excluded, name) for name in added
    }
    slowest, latest = UsageAnalytics.latency_max_ms, statement.excluded.latency_max_ms
    changes["latency_max_ms"] = case((slowest > latest, slowest), else_=latest)
    # One atomic upsert, so concurrent requests cannot lose each other's counts.
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=["day", "provider_slug", "model_id"], set_=changes
        )
    )


async def _hourly_rows(
    session: AsyncSession, provider: str | None, zone: ZoneInfo | None
) -> tuple[list[str], list[_Row]]:
    this_hour = utc_now().astimezone(zone).replace(minute=0, second=0, microsecond=0)
    first = this_hour - dt.timedelta(hours=23)
    buckets = [(first + dt.timedelta(hours=offset)).isoformat() for offset in range(24)]
    query = _filtered(select(ApiRequest), provider, None).where(ApiRequest.created_at >= first)
    rows = []
    for item in await session.scalars(query):
        succeeded = item.status == "success"
        hour = item.created_at.astimezone(first.tzinfo).replace(minute=0, second=0, microsecond=0)
        latency = item.latency_ms if succeeded else 0
        rows.append(
            _Row(
                start=hour.isoformat(),
                provider=item.provider_slug,
                provider_name=item.provider_name,
                model=item.model_id,
                requests=1,
                successes=int(succeeded),
                errors=int(not succeeded),
                prompt_tokens=item.prompt_tokens,
                completion_tokens=item.completion_tokens,
                total_tokens=item.total_tokens,
                latency_total=latency,
                latency_max=latency,
            )
        )
    return buckets, rows


async def _daily_rows(
    session: AsyncSession, range_name: str, provider: str | None, zone: ZoneInfo | None
) -> tuple[list[str], list[_Row]]:
    today = utc_now().astimezone(zone).date()
    query = select(UsageAnalytics).order_by(UsageAnalytics.day)
    if provider:
        query = query.where(UsageAnalytics.provider_slug == provider)
    if range_name in _RANGE_DAYS:
        first = today - dt.timedelta(days=_RANGE_DAYS[range_name] - 1)
        query = query.where(UsageAnalytics.day >= first)
        items = (await session.scalars(query)).all()
    else:
        items = (await session.scalars(query)).all()
        # Show at least a week, so that a new installation gets a readable chart.
        first = min([today - dt.timedelta(days=6), *(item.day for item in items)])
    days = (today - first).days + 1
    buckets = [(first + dt.timedelta(days=offset)).isoformat() for offset in range(days)]
    rows = [
        _Row(
            start=item.day.isoformat(),
            provider=item.provider_slug,
            provider_name=item.provider_name,
            model=item.model_id,
            requests=item.request_count,
            successes=item.success_count,
            errors=item.error_count,
            prompt_tokens=item.prompt_tokens,
            completion_tokens=item.completion_tokens,
            total_tokens=item.total_tokens,
            latency_total=item.latency_total_ms,
            latency_max=item.latency_max_ms,
        )
        for item in items
    ]
    return buckets, rows


def _totals(rows: list[_Row]) -> dict[str, Any]:
    sums = {name: sum(getattr(row, name) for row in rows) for name in _COUNTERS}
    latency = sums.pop("latency_total")
    successes = sums["successes"]
    return {
        **sums,
        "avg_latency_ms": round(latency / successes) if successes else None,
        "max_latency_ms": max(row.latency_max for row in rows) if successes else None,
    }


def _bucket(start: str, rows: list[_Row]) -> TimeBucket:
    by_provider: dict[str, int] = defaultdict(int)
    for row in rows:
        by_provider[row.provider] += row.requests
    return TimeBucket(
        start=start,
        requests_by_provider=dict(by_provider),
        prompt_tokens=sum(row.prompt_tokens for row in rows),
        completion_tokens=sum(row.completion_tokens for row in rows),
    )


def _filtered(query: Select[Any], provider: str | None, status: str | None) -> Select[Any]:
    if provider:
        query = query.where(ApiRequest.provider_slug == provider)
    if status:
        query = query.where(ApiRequest.status == status)
    return query


def _csv_lines(rows: Iterable[Iterable[Any]]) -> str:
    buffer = io.StringIO()
    csv.writer(buffer).writerows(rows)
    return buffer.getvalue()


def _csv_cell(value: Any) -> Any:
    """Model names can come from API callers, so stop them running as formulas in Excel."""
    if isinstance(value, dt.datetime):
        return value.isoformat()
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{value}"
    return value
