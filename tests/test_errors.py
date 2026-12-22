"""Every failure must produce a clear, consistent error and be recorded."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from tests.fake_providers import VALID_KEYS, error, openai_reply


def error_of(response):
    body = response.json()
    assert set(body) == {"error"}
    assert body["error"]["message"]
    assert body["error"]["request_id"] == response.headers["x-request-id"]
    return body["error"]


@pytest.mark.parametrize("provider", list(VALID_KEYS))
def test_invalid_key_is_reported_the_same_way_for_every_provider(make_client, provider):
    client = make_client(**{f"{provider}_api_key": "sk-wrong-key-9999999999"})
    response = client.post("/api/v1/chat/completions", json={"provider": provider, "prompt": "Hi"})

    assert response.status_code == 401
    details = error_of(response)
    assert (details["code"], details["provider"]) == ("invalid_api_key", provider)
    assert "sk-wrong" not in response.text

    status = {item["slug"]: item for item in client.get("/api/v1/providers").json()}[provider]
    assert status["status"] == "error"
    assert "rejected the API key" in status["status_message"]


@pytest.mark.parametrize(
    ("upstream", "status", "code"),
    [
        (error(429, "Slow down", headers={"retry-after": "7"}), 429, "provider_rate_limited"),
        (error(429, "No credit", "insufficient_quota"), 402, "quota_exceeded"),
        (error(402, "Insufficient credits"), 402, "quota_exceeded"),
        (error(400, "Your credit balance is too low"), 402, "quota_exceeded"),
        (error(403, "Country not supported"), 403, "access_denied"),
        (error(404, "The model does not exist", "model_not_found"), 400, "unsupported_model"),
        (error(400, "Retired", "model_decommissioned"), 400, "unsupported_model"),
        (error(400, "Prompt is too long"), 400, "provider_rejected_request"),
        (error(504, "Gateway timeout"), 504, "provider_timeout"),
        (httpx.ReadTimeout("slow"), 504, "provider_timeout"),
        (httpx.Response(200, text="<html>proxy page</html>"), 502, "invalid_provider_response"),
        (httpx.Response(200, json={"choices": []}), 502, "invalid_provider_response"),
        (httpx.Response(200, json={"error": {"code": 429, "message": "x"}}), 429,
         "provider_rate_limited"),
        (openai_reply(""), 502, "empty_response"),
        (openai_reply(None), 502, "empty_response"),
        (httpx.Response(200, json={"choices": [{"message": {"refusal": "No."}}]}), 422,
         "content_filtered"),
    ],
)  # fmt: skip
def test_provider_failures_are_translated(client, chat, fakes, upstream, status, code):
    fakes.next("openai", upstream)
    response = chat(provider="openai")
    assert response.status_code == status
    assert error_of(response)["code"] == code

    logged = client.get("/api/v1/analytics/requests").json()["items"][0]
    assert (logged["status"], logged["error_code"], logged["http_status"]) == (
        "error",
        code,
        status,
    )


def test_rate_limit_error_says_when_to_retry(chat, fakes):
    fakes.next("openai", error(429, "Slow down", headers={"retry-after": "7"}))
    response = chat(provider="openai")
    assert response.headers["retry-after"] == "7"
    assert error_of(response)["hint"] == "Try again in 7 seconds."


@pytest.mark.parametrize("outage", [error(503, "Down"), httpx.ConnectError("refused")])
def test_a_brief_outage_is_retried(chat, fakes, outage):
    fakes.next("openai", outage)
    assert chat(provider="openai").status_code == 200
    assert len(fakes.requests) == 2


@pytest.mark.parametrize(
    ("outage", "status", "code"),
    [
        (error(503, "Down"), 503, "provider_unavailable"),
        (httpx.ConnectError("refused"), 502, "provider_unreachable"),
    ],
)
def test_a_lasting_outage_is_reported(chat, fakes, outage, status, code):
    fakes.next("openai", outage, outage)
    response = chat(provider="openai")
    assert (response.status_code, error_of(response)["code"]) == (status, code)
    assert len(fakes.requests) == 2


def test_errors_that_will_not_fix_themselves_are_not_retried(chat, fakes):
    fakes.next("openai", error(400, "Bad request"))
    chat(provider="openai")
    assert len(fakes.requests) == 1


def test_an_empty_answer_caused_by_the_token_limit_says_so(chat, fakes):
    fakes.next("openai", openai_reply("", finish="length"))
    assert "Raise max tokens" in error_of(chat(provider="openai"))["hint"]


def test_gemini_safety_block_is_explained(chat, fakes):
    fakes.next("gemini", httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}}))
    details = error_of(chat(provider="gemini"))
    assert details["code"] == "content_filtered"
    assert "SAFETY" in details["hint"]


def test_claude_refusal_is_explained(chat, fakes):
    fakes.next("anthropic", httpx.Response(200, json={"content": [], "stop_reason": "refusal"}))
    assert error_of(chat(provider="anthropic"))["code"] == "content_filtered"


def test_ollama_not_running(client, chat, fakes):
    client.post("/api/v1/providers/ollama/models", json={"model_id": "llama3.2"})
    fakes.next("ollama", httpx.ConnectError("refused"), httpx.ConnectError("refused"))
    details = error_of(chat(provider="ollama"))
    assert details["code"] == "provider_unreachable"
    assert "Start Ollama" in details["hint"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"prompt": ""}, "The prompt is empty."),
        ({"prompt": "   \n "}, "The prompt is empty."),
        ({"messages": [{"role": "user", "content": " "}]}, "The prompt is empty."),
        ({}, "Send either 'messages' or 'prompt', and not both."),
        ({"prompt": "Hi", "messages": [{"role": "user", "content": "Hi"}]},
         "Send either 'messages' or 'prompt', and not both."),
        ({"messages": [{"role": "assistant", "content": "Hi"}]},
         "The last message must come from the user."),
        ({"prompt": "Hi", "stream": True},
         "Streaming is not supported yet. Leave out 'stream' or set it to false."),
    ],
)  # fmt: skip
def test_invalid_prompts_are_rejected_before_any_provider_is_called(client, fakes, body, message):
    response = client.post("/api/v1/chat/completions", json=body)
    assert response.status_code == 422
    assert error_of(response)["message"] == message
    assert fakes.requests == []


@pytest.mark.parametrize("extra", [{"temperature": 3}, {"max_tokens": 0}, {"top_p": 0}])
def test_out_of_range_settings_are_rejected(chat, extra):
    assert chat(provider="openai", **extra).status_code == 422


def test_validation_errors_do_not_repeat_what_was_sent(client):
    response = client.patch("/api/v1/providers/openai", json={"api_key": "sk-secret with spaces"})
    assert response.status_code == 422
    assert "sk-secret" not in response.text


def test_unknown_provider(chat):
    response = chat(provider="nope")
    assert response.status_code == 404
    assert error_of(response)["code"] == "provider_not_found"


def test_unknown_model_lists_alternatives(chat, fakes):
    response = chat(provider="groq", model="made-up")
    assert response.status_code == 400
    details = error_of(response)
    assert details["code"] == "unsupported_model"
    assert "llama-3.3-70b-versatile" in details["hint"]
    assert fakes.requests == []


def test_missing_key_explains_how_to_add_one(bare_client):
    response = bare_client.post(
        "/api/v1/chat/completions", json={"provider": "gemini", "prompt": "Hi"}
    )
    assert response.status_code == 409
    details = error_of(response)
    assert details["code"] == "provider_not_configured"
    assert "GEMINI_API_KEY" in details["hint"]


def test_nothing_configured_at_all(bare_client):
    response = bare_client.post("/api/v1/chat/completions", json={"prompt": "Hi"})
    assert response.status_code == 409
    assert "Providers page" in error_of(response)["hint"]


def test_disabled_provider(client, chat):
    client.patch("/api/v1/providers/openai", json={"is_enabled": False})
    assert error_of(chat(provider="openai"))["code"] == "provider_disabled"


def test_an_answer_is_returned_even_if_it_cannot_be_saved(chat, monkeypatch):
    async def broken(*_args):
        raise OperationalError("INSERT", {}, Exception("disk full"))

    monkeypatch.setattr("app.services.gateway.record_usage", broken)
    response = chat(provider="openai")
    assert response.status_code == 200
    assert response.json()["warnings"] == ["The answer could not be saved to history or analytics."]


def test_database_failure_is_reported_without_internals(client, monkeypatch):
    async def broken(*_args):
        raise OperationalError("SELECT secret FROM providers", {}, Exception("locked"))

    monkeypatch.setattr("app.services.provider_service.load_providers", broken)
    response = client.get("/api/v1/providers")
    assert response.status_code == 500
    assert error_of(response)["code"] == "database_error"
    assert "SELECT" not in response.text


def test_unexpected_crash_returns_json(client, monkeypatch):
    async def broken(*_args):
        raise RuntimeError("bug with private data")

    monkeypatch.setattr("app.services.provider_service.load_providers", broken)
    response = client.get("/api/v1/providers")
    assert response.status_code == 500
    assert error_of(response)["code"] == "internal_error"
    assert "private data" not in response.text


def test_unknown_address_and_method(client):
    assert error_of(client.get("/api/v1/nope"))["code"] == "not_found"
    assert error_of(client.put("/api/v1/providers"))["code"] == "method_not_allowed"
