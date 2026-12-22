"""Schema, constraints and persistence."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db.models import ApiRequest, ChatMessage, ChatSession, LlmModel, Provider
from app.db.seed import seed_builtin_providers
from app.db.session import Database


def run(database_url, scenario):
    """Run an async scenario against a fresh, seeded database."""

    async def main():
        db = Database(database_url)
        try:
            await db.create_tables()
            async with db.session() as session:
                await seed_builtin_providers(session)
            return await scenario(db)
        finally:
            await db.close()

    return asyncio.run(main())


def test_all_required_tables_exist(bare_client, query):
    for table in (
        "providers",
        "models",
        "api_requests",
        "usage_analytics",
        "chat_sessions",
        "chat_messages",
    ):
        query(f"SELECT * FROM {table}")


def test_seeding_twice_changes_nothing_and_respects_removals(database_url):
    async def scenario(db):
        async with db.session() as session:
            await session.delete(await session.scalar(select(LlmModel).limit(1)))
        async with db.session() as session:
            before = await session.scalar(select(func.count(LlmModel.id)))
            await seed_builtin_providers(session)
        async with db.session() as session:
            assert await session.scalar(select(func.count(LlmModel.id))) == before
            assert await session.scalar(select(func.count(Provider.id))) == 6

    run(database_url, scenario)


@pytest.mark.parametrize(
    "row",
    [
        Provider(slug="openai", name="Copy", adapter="openai"),
        LlmModel(provider_id=1, model_id="gpt-6-luna", display_name="Copy", source="manual"),
        LlmModel(provider_id=1, model_id="x", display_name="x", source="manual", is_default=True),
        LlmModel(provider_id=999, model_id="x", display_name="x", source="manual"),
        LlmModel(
            provider_id=1, model_id="x", display_name="x", source="manual", default_temperature=5
        ),
        ChatMessage(session_id="missing", role="user", content="x"),
    ],
    ids=["slug", "model", "second-default", "no-provider", "temperature", "no-session"],
)
def test_constraints_reject_bad_rows(database_url, row):
    async def scenario(db):
        async with db.session() as session:
            session.add(row)
            await session.flush()

    with pytest.raises(IntegrityError):
        run(database_url, scenario)


def test_deleting_a_conversation_deletes_its_messages_but_not_usage(client, chat, query):
    session_id = chat(provider="openai", save_session=True).json()["session_id"]
    client.delete(f"/api/v1/sessions/{session_id}")
    assert query("SELECT count(*) FROM chat_messages") == [(0,)]
    assert query("SELECT session_id FROM api_requests") == [(None,)]


def test_a_failed_transaction_is_rolled_back(database_url):
    async def scenario(db):
        with pytest.raises(RuntimeError):
            async with db.session() as session:
                session.add(ChatSession(title="x", provider_slug="openai", model_id="m"))
                await session.flush()
                raise RuntimeError
        async with db.session() as session:
            assert await session.scalar(select(func.count(ChatSession.id))) == 0

    run(database_url, scenario)


def test_data_survives_a_restart(make_client):
    first = make_client(openai_api_key="sk-test-openai-000000001111")
    body = {"provider": "openai", "prompt": "Hi", "save_session": True}
    first.post("/api/v1/chat/completions", json=body)
    first.patch("/api/v1/providers/groq", json={"is_enabled": False})

    second = make_client()
    assert len(second.get("/api/v1/sessions").json()) == 1
    assert second.get("/api/v1/analytics").json()["totals"]["requests"] == 1
    providers = {item["slug"]: item for item in second.get("/api/v1/providers").json()}
    assert providers["groq"]["is_enabled"] is False


def test_parallel_requests_are_all_counted(client, chat):
    with ThreadPoolExecutor(max_workers=10) as pool:
        responses = list(pool.map(lambda _: chat(provider="openai"), range(40)))
    assert {response.status_code for response in responses} == {200}
    for range_name in ("24h", "all"):
        report = client.get("/api/v1/analytics", params={"range": range_name}).json()
        assert report["totals"]["requests"] == 40
        assert report["totals"]["total_tokens"] == 40 * 18


def test_timestamps_are_returned_in_utc(client, chat):
    chat(provider="openai")
    created = client.get("/api/v1/analytics/requests").json()["items"][0]["created_at"]
    assert created.endswith("Z")
    assert ApiRequest.__table__.c.created_at.type.cache_ok
