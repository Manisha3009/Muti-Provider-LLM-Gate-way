"""Moving to a backup model when the chosen provider cannot answer."""

from __future__ import annotations

import httpx
import pytest

from tests.fake_providers import error

DOWN = error(503, "Down")
BACKUP = ["anthropic/claude-haiku-5-5"]


def test_a_backup_answers_during_an_outage(client, chat, fakes):
    fakes.next("openai", DOWN, DOWN)  # the first call and its retry
    body = chat(provider="openai", fallbacks=BACKUP).json()
    assert (body["provider"], body["model"]) == ("anthropic", "claude-haiku-5-5")
    assert body["choices"][0]["message"]["content"] == "Hello from Claude"
    assert body["fallback_from"] == "openai/gpt-6-luna"
    assert body["warnings"][0] == (
        "OpenAI is having problems (HTTP 503). Anthropic Claude answered instead."
    )
    # Both calls are in the log, under the same request ID.
    log = client.get("/api/v1/analytics/requests").json()["items"]
    assert [(item["provider_slug"], item["status"]) for item in log] == [
        ("anthropic", "success"),
        ("openai", "error"),
    ]
    assert len({item["request_id"] for item in log}) == 1


@pytest.mark.parametrize(
    "failure",
    [
        error(401, "Bad key"),
        error(402, "No credit"),
        error(403, "Blocked region"),
        error(429, "Slow down"),
        error(404, "Model retired", "model_not_found"),
        httpx.ReadTimeout("slow"),
        httpx.Response(200, text="<html>"),
    ],
    ids=["key", "credit", "region", "rate-limit", "retired", "timeout", "garbage"],
)
def test_every_provider_side_problem_uses_the_backup(chat, fakes, failure):
    fakes.next("openai", failure)
    assert chat(provider="openai", fallbacks=BACKUP).json()["provider"] == "anthropic"


@pytest.mark.parametrize(
    "failure",
    [
        error(400, "Prompt is too long"),
        httpx.Response(200, json={"choices": [{"message": {"refusal": "No."}}]}),
    ],
    ids=["rejected", "declined"],
)
def test_a_problem_with_the_prompt_is_not_sent_to_another_provider(chat, fakes, failure):
    fakes.next("openai", failure)
    assert chat(provider="openai", fallbacks=BACKUP).status_code in (400, 422)
    assert len(fakes.requests) == 1


def test_a_working_provider_never_touches_the_backup(chat, fakes):
    body = chat(provider="openai", fallbacks=BACKUP).json()
    assert (body["provider"], body["fallback_from"], body["warnings"]) == ("openai", None, [])
    assert len(fakes.requests) == 1


def test_the_saved_backup_applies_unless_the_request_says_otherwise(client, chat, fakes):
    client.put("/api/v1/settings", json={"backup_model": "groq/llama-3.1-8b-instant"})
    fakes.next("openai", error(429, "Slow down"))
    assert chat(provider="openai").json()["provider"] == "groq"

    fakes.next("openai", error(429, "Slow down"))
    assert chat(provider="openai", fallbacks=[]).status_code == 429


def test_without_a_backup_the_error_is_reported(chat, fakes):
    fakes.next("openai", error(429, "Slow down"))
    assert chat(provider="openai").status_code == 429


def test_backups_are_tried_in_order_and_unusable_ones_are_skipped(client, chat, fakes):
    client.patch("/api/v1/providers/groq", json={"is_enabled": False})
    fakes.next("openai", error(429, "Slow down"))
    fakes.next("anthropic", error(429, "Slow down"))
    order = ["openai/gpt-6-luna", "groq/llama-3.1-8b-instant", *BACKUP, "gemini/gemini-3.8-flash"]
    assert chat(provider="openai", fallbacks=order[1:]).json()["provider"] == "gemini"
    hosts = [request.url.host for request in fakes.requests]
    assert "api.groq.com" not in hosts

    # A backup that is the same model is not called twice.
    before = len(fakes.requests)
    fakes.next("openai", error(429, "Slow down"))
    assert chat(provider="openai", fallbacks=order[:1]).status_code == 429
    assert len(fakes.requests) == before + 1


def test_when_everything_fails_the_first_error_is_reported(chat, fakes):
    fakes.next("openai", error(402, "No credit"))
    fakes.next("anthropic", error(429, "Slow down"))
    response = chat(provider="openai", fallbacks=BACKUP)
    assert response.status_code == 402
    assert response.json()["error"]["provider"] == "openai"


def test_no_backup_is_started_when_time_is_running_out(chat, fakes, monkeypatch):
    monkeypatch.setattr("app.services.gateway.LATEST_FALLBACK_SECONDS", -1)
    fakes.next("openai", error(429, "Slow down"))
    assert chat(provider="openai", fallbacks=BACKUP).status_code == 429


def test_the_conversation_continues_with_the_backup(client, chat, fakes):
    session_id = chat(provider="openai", prompt="One", save_session=True).json()["session_id"]
    fakes.next("openai", error(429, "Slow down"))
    chat(provider="openai", prompt="Two", session_id=session_id, fallbacks=BACKUP)
    # The backup received the whole conversation, and only its answer was saved.
    assert [turn["content"] for turn in fakes.last_payload["messages"]] == [
        "One",
        "Hello from OpenAI",
        "Two",
    ]
    saved = client.get(f"/api/v1/sessions/{session_id}").json()["messages"]
    assert [item["provider_slug"] for item in saved] == [None, "openai", None, "anthropic"]


def test_a_missing_key_is_still_explained_rather_than_hidden(make_client):
    client = make_client(anthropic_api_key="sk-ant-test-0000000000003333")
    body = {"provider": "openai", "prompt": "Hi", "fallbacks": BACKUP}
    response = client.post("/api/v1/chat/completions", json=body)
    assert response.json()["error"]["code"] == "provider_not_configured"
