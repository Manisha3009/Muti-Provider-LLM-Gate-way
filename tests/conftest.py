"""Shared fixtures. No test touches the network, a real key or the real database.

Tests use a temporary SQLite file. Set TEST_DATABASE_URL to run them all on PostgreSQL
instead; every table in that database is dropped before each test.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import Settings
from app.db.models import Base
from app.db.session import Database
from app.main import create_app
from tests.fake_providers import VALID_KEYS, FakeProviders

MakeClient = Callable[..., TestClient]
POSTGRES_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ignore keys and settings from the developer's own environment."""
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    monkeypatch.setattr("app.services.gateway.RETRY_DELAY_SECONDS", 0)


@pytest.fixture
def fakes() -> FakeProviders:
    return FakeProviders()


@pytest.fixture
def database_url(tmp_path: Path) -> str:
    """An empty database for one test."""
    if not POSTGRES_URL:
        return f"sqlite+aiosqlite:///{(tmp_path / 'gateway.db').as_posix()}"

    async def drop_everything() -> None:
        db = Database(POSTGRES_URL)
        async with db.engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
        await db.close()

    asyncio.run(drop_everything())
    return POSTGRES_URL


@pytest.fixture
def query(database_url: str) -> Callable[[str], list[tuple[Any, ...]]]:
    """Read the database directly, behind the application's back."""

    async def read(sql: str) -> list[tuple[Any, ...]]:
        db = Database(database_url)
        async with db.session() as session:
            rows = [tuple(row) for row in await session.execute(text(sql))]
        await db.close()
        return rows

    return lambda sql: asyncio.run(read(sql))


@pytest.fixture
def make_client(tmp_path: Path, fakes: FakeProviders, database_url: str) -> Iterator[MakeClient]:
    """Build a running app with any settings; every app in a test shares one database."""
    opened: list[TestClient] = []

    def build(**overrides: Any) -> TestClient:
        values: dict[str, Any] = {
            "data_dir": tmp_path,
            "database_url": database_url,
            "log_dir": tmp_path / "logs",
            "allowed_hosts": "testserver",
            "check_providers_on_startup": False,
            "chat_rate_limit_per_minute": 1000,
            "api_rate_limit_per_minute": 1000,
            **overrides,
        }
        settings = Settings(_env_file=None, **values)
        client = TestClient(create_app(settings, httpx.MockTransport(fakes)))
        client.__enter__()
        opened.append(client)
        return client

    yield build
    for client in reversed(opened):
        client.__exit__(None, None, None)


@pytest.fixture
def client(make_client: MakeClient) -> TestClient:
    """An app where the five cloud providers have valid keys in the environment."""
    return make_client(**{f"{slug}_api_key": key for slug, key in VALID_KEYS.items()})


@pytest.fixture
def bare_client(make_client: MakeClient) -> TestClient:
    """An app as it is right after installation, with no keys."""
    return make_client()


@pytest.fixture
def chat(client: TestClient) -> Callable[..., httpx.Response]:
    """Send a chat request; keyword arguments become the JSON body."""

    def send(**body: Any) -> httpx.Response:
        if "messages" not in body:
            body.setdefault("prompt", "Hi")
        return client.post("/api/v1/chat/completions", json=body)

    return send
