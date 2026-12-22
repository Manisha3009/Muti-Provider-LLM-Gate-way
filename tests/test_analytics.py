"""Usage tracking and reports."""

from __future__ import annotations

import csv
import datetime as dt
import io

import pytest
from sqlalchemy import select

from app.db.models import ApiRequest, UsageAnalytics
from app.db.session import Database
from app.services.usage_service import record_usage
from tests.fake_providers import error


@pytest.fixture
def traffic(chat, fakes):
    """Two OpenAI successes, one OpenAI failure and one Claude success."""
    chat(provider="openai")
    chat(provider="openai")
    fakes.next("openai", error(400, "Bad request"))
    chat(provider="openai")
    chat(provider="anthropic")


@pytest.mark.parametrize("range_name", ["24h", "7d", "30d", "90d", "all"])
def test_every_range_agrees_on_the_totals(client, traffic, range_name):
    report = client.get("/api/v1/analytics", params={"range": range_name}).json()
    totals = report["totals"]
    assert (totals["requests"], totals["successes"], totals["errors"]) == (4, 3, 1)
    assert totals["prompt_tokens"] == 11 * 2 + 12
    assert totals["completion_tokens"] == 7 * 2 + 8
    assert totals["total_tokens"] == 56
    assert totals["avg_latency_ms"] >= 1
    assert report["active_providers"] == 5
    assert report["total_providers"] == 6

    assert [(p["provider"], p["requests"]) for p in report["providers"]] == [
        ("openai", 3),
        ("anthropic", 1),
    ]
    assert sum(
        count for bucket in report["timeline"] for count in bucket["requests_by_provider"].values()
    ) == 4  # fmt: skip


@pytest.mark.parametrize(
    ("range_name", "bucket", "length"),
    [("24h", "hour", 24), ("7d", "day", 7), ("30d", "day", 30), ("90d", "day", 90)],
)
def test_the_timeline_has_no_gaps(client, range_name, bucket, length):
    report = client.get("/api/v1/analytics", params={"range": range_name}).json()
    assert report["bucket"] == bucket
    assert len(report["timeline"]) == length
    assert report["totals"]["avg_latency_ms"] is None


def test_filter_by_provider(client, traffic):
    report = client.get("/api/v1/analytics", params={"provider": "anthropic"}).json()
    assert report["totals"]["requests"] == 1
    assert [item["model"] for item in report["models"]] == ["claude-haiku-5-5"]


def test_request_log_filters_and_pages(client, traffic):
    log = client.get("/api/v1/analytics/requests", params={"page_size": 3}).json()
    assert (log["total"], len(log["items"])) == (4, 3)
    assert log["items"][0]["provider_slug"] == "anthropic"  # newest first
    last = client.get("/api/v1/analytics/requests", params={"page_size": 3, "page": 2}).json()
    assert len(last["items"]) == 1

    failed = client.get("/api/v1/analytics/requests", params={"status": "error"}).json()
    assert [item["error_code"] for item in failed["items"]] == ["provider_rejected_request"]


def test_csv_export(client, traffic):
    response = client.get("/api/v1/analytics/requests.csv", params={"provider": "openai"})
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert [row["status"] for row in rows] == ["error", "success", "success"]


def test_csv_export_cannot_carry_spreadsheet_formulas(client, chat):
    chat(provider="openai", model="=HYPERLINK(1)")
    rows = list(csv.DictReader(io.StringIO(client.get("/api/v1/analytics/requests.csv").text)))
    assert rows[0]["model_id"] == "'=HYPERLINK(1)"


def test_clearing_analytics(client, traffic):
    assert client.delete("/api/v1/analytics").json() == {"deleted": 4}
    assert client.get("/api/v1/analytics").json()["totals"]["requests"] == 0


async def _record(url: str, *ages_in_days: int) -> None:
    db = Database(url)
    now = dt.datetime.now(dt.UTC)
    async with db.session() as session:
        for age in ages_in_days:
            await record_usage(
                session,
                ApiRequest(
                    request_id="r",
                    provider_slug="openai",
                    provider_name="OpenAI",
                    model_id="m",
                    status="success",
                    http_status=200,
                    prompt_tokens=1,
                    completion_tokens=1,
                    total_tokens=2,
                    latency_ms=100 * (age + 1),
                    created_at=now - dt.timedelta(days=age),
                ),
            )
    async with db.session() as session:
        rows = (await session.scalars(select(UsageAnalytics))).all()
        assert len(rows) == len(set(ages_in_days))
    await db.close()


def test_ranges_exclude_older_days(client, database_url):
    client.portal.call(_record, database_url, 0, 0, 10, 60)
    counts = {
        name: client.get("/api/v1/analytics", params={"range": name}).json()["totals"]
        for name in ("24h", "7d", "30d", "90d", "all")
    }
    assert {name: totals["requests"] for name, totals in counts.items()} == {
        "24h": 2,
        "7d": 2,
        "30d": 3,
        "90d": 4,
        "all": 4,
    }
    # (100 + 100 + 1100) / 3
    assert counts["30d"]["avg_latency_ms"] == 433
    assert counts["30d"]["max_latency_ms"] == 1100
