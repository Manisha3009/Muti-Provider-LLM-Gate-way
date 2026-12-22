"""Provider selection, routing and response normalisation."""

from __future__ import annotations

import json

import pytest

from tests.fake_providers import VALID_KEYS, error, openai_reply

CASES = [
    # provider, model, reply, prompt tokens, completion tokens, host, path
    ("openai", "gpt-6-luna", "Hello from OpenAI", 11, 7, "api.openai.com", "/v1/chat/completions"),
    ("groq", "llama-3.1-8b-instant", "Hello from Groq", 5, 3, "api.groq.com",
     "/openai/v1/chat/completions"),
    ("openrouter", "qwen/qwen4-max", "Hello from OpenRouter", 9, 4, "openrouter.ai",
     "/api/v1/chat/completions"),
    ("anthropic", "claude-opus-5-5", "Hello from Claude", 12, 8, "api.anthropic.com",
     "/v1/messages"),
    ("gemini", "gemini-3.8-flash", "Hello from Gemini", 6, 14,
     "generativelanguage.googleapis.com", "/v1beta/models/gemini-3.8-flash:generateContent"),
]  # fmt: skip


@pytest.mark.parametrize(
    ("provider", "model", "text", "prompt", "completion", "host", "path"), CASES
)
def test_routes_to_provider_and_normalises_reply(
    chat, fakes, provider, model, text, prompt, completion, host, path
):
    response = chat(provider=provider, model=model)

    assert response.status_code == 200
    body = response.json()
    assert (fakes.last_request.url.host, fakes.last_request.url.path) == (host, path)
    assert body["object"] == "chat.completion"
    assert (body["provider"], body["model"]) == (provider, model)
    assert body["choices"] == [
        {
            "index": 0,
            "message": {"role": "assistant", "content": text},
            "finish_reason": "stop",
        }
    ]
    assert body["usage"] == {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
    }
    assert body["latency_ms"] >= 1
    assert body["warnings"] == []


def test_every_provider_returns_the_same_fields(chat):
    shapes = {tuple(chat(provider=case[0], model=case[1]).json()) for case in CASES}
    assert len(shapes) == 1


def test_ollama_uses_models_found_on_the_local_server(client, chat, fakes):
    assert client.post("/api/v1/providers/ollama/test").json()["status"] == "connected"
    body = chat(provider="ollama", temperature=0.3, max_tokens=50).json()

    assert body["model"] == "llama3.2:latest"
    assert body["choices"][0]["message"]["content"] == "Hello from Ollama"
    assert body["usage"]["total_tokens"] == 18
    assert fakes.last_payload["options"] == {"temperature": 0.3, "num_predict": 50}
    assert fakes.last_payload["stream"] is False


@pytest.mark.parametrize(
    ("model", "provider", "resolved"),
    [
        ("groq/llama-3.1-8b-instant", "groq", "llama-3.1-8b-instant"),
        ("claude-opus-5-5", "anthropic", "claude-opus-5-5"),
        # "openai/" is a provider prefix here ...
        ("openai/gpt-6-luna", "openai", "gpt-6-luna"),
        # ... but part of the model's own name here.
        ("openai/gpt-oss-20b", "groq", "openai/gpt-oss-20b"),
        ("openrouter/openai/gpt-6.2-sol", "openrouter", "openai/gpt-6.2-sol"),
    ],
)
def test_provider_is_inferred_from_the_model_name(chat, model, provider, resolved):
    body = chat(model=model).json()
    assert (body["provider"], body["model"]) == (provider, resolved)


def test_provider_alone_uses_its_default_model(chat):
    assert chat(provider="groq").json()["model"] == "llama-3.3-70b-versatile"


def test_saved_default_is_used_when_nothing_is_chosen(client, chat):
    client.put(
        "/api/v1/settings",
        json={"default_provider": "anthropic", "default_model": "claude-sonnet-5-5"},
    )
    body = chat().json()
    assert (body["provider"], body["model"]) == ("anthropic", "claude-sonnet-5-5")


def test_first_ready_provider_is_used_without_a_saved_default(chat):
    assert chat().json()["provider"] == "openai"


def test_a_model_offered_twice_needs_an_explicit_provider(client, chat):
    for slug in ("openai", "groq"):
        client.post(f"/api/v1/providers/{slug}/models", json={"model_id": "twin"})
    response = chat(model="twin")
    assert response.status_code == 400
    assert response.json()["error"]["hint"] == "Choose one of: openai/twin, groq/twin."


def test_system_messages_reach_each_provider_in_its_own_format(chat, fakes):
    messages = [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "One"},
        {"role": "assistant", "content": "Two"},
        {"role": "user", "content": "Three"},
    ]
    chat(provider="openai", messages=messages)
    assert fakes.last_payload["messages"] == messages

    chat(provider="anthropic", messages=messages)
    assert fakes.last_payload["system"] == "Be brief."
    assert fakes.last_payload["messages"] == messages[1:]
    assert fakes.last_payload["max_tokens"] == 8192

    chat(provider="gemini", messages=messages)
    assert fakes.last_payload["systemInstruction"] == {"parts": [{"text": "Be brief."}]}
    assert [turn["role"] for turn in fakes.last_payload["contents"]] == ["user", "model", "user"]


def test_generation_settings_are_translated(chat, fakes):
    chat(provider="openai", temperature=0.2, max_tokens=99)
    assert fakes.last_payload["temperature"] == 0.2
    assert fakes.last_payload["max_completion_tokens"] == 99

    chat(provider="gemini", temperature=0.2, top_p=0.5, max_tokens=99)
    assert fakes.last_payload["generationConfig"] == {
        "temperature": 0.2,
        "topP": 0.5,
        "maxOutputTokens": 99,
    }


def test_optional_settings_are_left_out_unless_chosen(chat, fakes):
    chat(provider="openai")
    assert set(fakes.last_payload) == {"model", "messages"}


def test_model_defaults_apply_and_the_request_can_override_them(client, chat, fakes):
    model = client.get("/api/v1/models", params={"provider": "groq"}).json()["data"][0]
    client.patch(
        f"/api/v1/models/{model['registry_id']}",
        json={"default_temperature": 0.1, "default_max_tokens": 64},
    )
    chat(provider="groq")
    assert (fakes.last_payload["temperature"], fakes.last_payload["max_completion_tokens"]) == (
        0.1,
        64,
    )
    chat(provider="groq", temperature=0, max_tokens=5)
    assert (fakes.last_payload["temperature"], fakes.last_payload["max_completion_tokens"]) == (
        0,
        5,
    )


def test_temperature_is_withheld_from_models_known_to_reject_it(chat, fakes):
    body = chat(provider="anthropic", model="claude-opus-5-5", temperature=0.5).json()
    assert "temperature" not in fakes.last_payload
    assert body["warnings"] == [
        "claude-opus-5-5 does not accept temperature or top_p, so they were not sent."
    ]


def test_gateway_learns_when_a_model_rejects_temperature(client, chat, fakes):
    def picky(request):
        if "temperature" in json.loads(request.content):
            return error(400, "Unsupported value: 'temperature' does not support 0.5.")
        return openai_reply("Recovered")

    fakes.next("openai", picky, picky)
    body = chat(provider="openai", temperature=0.5).json()
    assert body["choices"][0]["message"]["content"] == "Recovered"
    assert len(body["warnings"]) == 1

    # The next request does not repeat the mistake.
    before = len(fakes.requests)
    chat(provider="openai", temperature=0.5)
    assert len(fakes.requests) == before + 1
    models = client.get("/api/v1/models", params={"provider": "openai"}).json()["data"]
    assert models[0]["supports_temperature"] is False


def test_content_sent_as_parts_is_joined(chat, fakes):
    parts = [{"type": "text", "text": "Hel"}, {"type": "text", "text": "lo"}]
    fakes.next("openai", openai_reply(parts))
    assert chat(provider="openai").json()["choices"][0]["message"]["content"] == "Hello"


def test_keys_are_sent_in_headers_and_never_in_the_url(chat, fakes):
    for provider in VALID_KEYS:
        chat(provider=provider)
        assert VALID_KEYS[provider] not in str(fakes.last_request.url)
        assert VALID_KEYS[provider] in str(dict(fakes.last_request.headers))
