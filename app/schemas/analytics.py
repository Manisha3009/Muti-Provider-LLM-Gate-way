"""Schemas for usage analytics."""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict

RangeName = Literal["24h", "7d", "30d", "90d", "all"]


class UsageTotals(BaseModel):
    requests: int = 0
    successes: int = 0
    errors: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    avg_latency_ms: int | None = None
    max_latency_ms: int | None = None


class ProviderUsage(UsageTotals):
    provider: str
    provider_name: str


class ModelUsage(ProviderUsage):
    model: str


class TimeBucket(BaseModel):
    """One hour (24h range) or one day (longer ranges)."""

    start: str
    requests_by_provider: dict[str, int]
    prompt_tokens: int
    completion_tokens: int


class AnalyticsReport(BaseModel):
    range: RangeName
    bucket: Literal["hour", "day"]
    active_providers: int
    total_providers: int
    totals: UsageTotals
    providers: list[ProviderUsage]
    models: list[ModelUsage]
    timeline: list[TimeBucket]


class RequestLogEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    request_id: str
    provider_slug: str
    provider_name: str
    model_id: str
    status: str
    http_status: int
    error_code: str | None
    error_message: str | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: int
    created_at: dt.datetime


class RequestLogPage(BaseModel):
    items: list[RequestLogEntry]
    total: int
    page: int
    page_size: int
