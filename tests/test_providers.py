"""Provider and model management."""

from __future__ import annotations

import httpx
import pytest

from tests.fake_providers import VALID_KEYS


def provider(client, slug):
    return {item["slug"]: item for item in client.get("/api/v1/providers").json()}[slug]


def models(client, slug):
    return client.get("/api/v1/models", params={"provider": slug}).json()["data"]


def test_a_new_installation_lists_six_providers_with_setup_steps(bare_client):
    providers = bare_client.get("/api/v1/providers").json()
    assert [item["slug"] for item in providers] == [
        "openai",
        "gemini",
        "anthropic",
        "groq",
        "openrouter",
        "ollama",
    ]
    for item in providers[:5]:
        assert item["status"] == "not_configured"
        assert item["is_ready"] is False
        assert item["env_var"] in item["setup_steps"][1]
        assert item["setup_url"].startswith("https://")
    assert providers[5]["requires_api_key"] is False


@pytest.mark.parametrize("slug", list(VALID_KEYS))
def test_a_saved_key_is_validated(bare_client, slug):
    saved = bare_client.patch(f"/api/v1/providers/{slug}", json={"api_key": VALID_KEYS[slug]})
    assert saved.json()["status"] == "untested"
    assert saved.json()["api_key_source"] == "saved"

    tested = bare_client.post(f"/api/v1/providers/{slug}/test").json()
    assert (tested["status"], tested["is_ready"]) == ("connected", True)
    assert tested["last_checked_at"]


def test_a_wrong_key_shows_an_error_until_it_is_replaced(bare_client):
    bare_client.patch("/api/v1/providers/openrouter", json={"api_key": "sk-or-v1-wrong"})
    tested = bare_client.post("/api/v1/providers/openrouter/test").json()
    assert tested["status"] == "error"
    assert "rejected the API key" in tested["status_message"]

    bare_client.patch("/api/v1/providers/openrouter", json={"api_key": VALID_KEYS["openrouter"]})
    assert provider(bare_client, "openrouter")["status"] == "untested"


def test_a_saved_key_wins_over_the_environment_and_can_be_removed(client):
    assert provider(client, "groq")["api_key_source"] == "environment"
    client.patch("/api/v1/providers/groq", json={"api_key": "gsk_anotherkey000000009876"})
    changed = provider(client, "groq")
    assert (changed["api_key_source"], changed["api_key_hint"]) == ("saved", "••••9876")

    restored = client.delete("/api/v1/providers/groq/api-key").json()
    assert (restored["api_key_source"], restored["api_key_hint"]) == ("environment", "••••4444")


@pytest.mark.parametrize("key", ["", "   ", "two words", "línea"])
def test_malformed_keys_are_rejected(bare_client, key):
    response = bare_client.patch("/api/v1/providers/openai", json={"api_key": key})
    assert response.status_code == 422


def test_turning_a_provider_off_and_on(client):
    off = client.patch("/api/v1/providers/openai", json={"is_enabled": False}).json()
    assert (off["status"], off["is_ready"]) == ("disabled", False)
    listed = client.get("/api/v1/models", params={"enabled_only": True}).json()["data"]
    assert "openai" not in {item["provider"] for item in listed}
    on = client.patch("/api/v1/providers/openai", json={"is_enabled": True}).json()
    assert on["is_ready"] is True


def test_testing_a_provider_without_a_key_explains_what_to_do(bare_client):
    response = bare_client.post("/api/v1/providers/groq/test")
    assert response.status_code == 409
    assert "GROQ_API_KEY" in response.json()["error"]["hint"]


def test_ollama_models_follow_the_local_server(client, fakes):
    client.post("/api/v1/providers/ollama/test")
    assert [item["model_id"] for item in models(client, "ollama")] == ["llama3.2:latest"]
    assert models(client, "ollama")[0]["is_default"] is True

    installed = httpx.Response(200, json={"models": [{"name": "qwen3:8b"}]})
    fakes.next("ollama", installed)
    client.post("/api/v1/providers/ollama/test")
    current = models(client, "ollama")
    assert [(item["model_id"], item["is_default"]) for item in current] == [("qwen3:8b", True)]


def test_ollama_address_can_be_changed(client):
    changed = client.patch(
        "/api/v1/providers/ollama", json={"base_url": "http://192.168.1.20:11434/"}
    ).json()
    assert changed["base_url"] == "http://192.168.1.20:11434"


def test_cloud_provider_address_is_not_editable_from_the_browser(client):
    response = client.patch("/api/v1/providers/openai", json={"base_url": "https://evil.example"})
    assert response.status_code == 422
    assert "OPENAI_BASE_URL" in response.json()["error"]["message"]


# --- Custom providers -------------------------------------------------------------------


def test_a_custom_provider_works_end_to_end_without_code(client, fakes):
    created = client.post(
        "/api/v1/providers",
        json={"name": "My LLM Host", "base_url": "https://llm.example/v1", "api_key": "abc12345"},
    )
    assert created.status_code == 201
    assert created.json()["slug"] == "my-llm-host"

    available = client.get("/api/v1/providers/my-llm-host/available-models").json()
    assert [item["model_id"] for item in available] == ["house-model"]
    client.post("/api/v1/providers/my-llm-host/models", json={"model_id": "house-model"})

    reply = client.post(
        "/api/v1/chat/completions", json={"model": "my-llm-host/house-model", "prompt": "Hi"}
    )
    assert reply.json()["choices"][0]["message"]["content"] == "Hello from a custom provider"
    assert str(fakes.last_request.url) == "https://llm.example/v1/chat/completions"
    assert fakes.last_request.headers["authorization"] == "Bearer abc12345"

    assert client.delete("/api/v1/providers/my-llm-host").status_code == 204
    # Its usage history survives.
    logged = client.get("/api/v1/analytics/requests").json()["items"][0]
    assert logged["provider_name"] == "My LLM Host"


def test_a_key_can_be_added_later_if_a_custom_provider_turns_out_to_need_one(client, fakes):
    address = {"name": "Host", "base_url": "https://one.example/v1", "requires_api_key": False}
    assert client.post("/api/v1/providers", json=address).json()["status"] == "untested"
    fakes.next("custom", httpx.Response(401, json={"error": "key required"}))
    tested = client.post("/api/v1/providers/host/test").json()
    assert (tested["status"], tested["status_code"]) == ("error", "invalid_api_key")
    assert tested["status_message"] == "Host asks for an API key. Add one on the Providers page."

    client.patch("/api/v1/providers/host", json={"api_key": "abc12345"})
    assert client.post("/api/v1/providers/host/test").json()["status"] == "connected"
    assert fakes.last_request.headers["authorization"] == "Bearer abc12345"


def test_a_wrong_address_is_not_blamed_on_the_model(client, fakes):
    fakes.next("custom", httpx.Response(404, text="Not Found"))
    client.post(
        "/api/v1/providers",
        json={"name": "Host", "base_url": "https://one.example", "requires_api_key": False},
    )
    tested = client.post("/api/v1/providers/host/test").json()
    assert "not with an LLM API at https://one.example" in tested["status_message"]
    assert "/v1" in tested["status_message"]


def test_ollama_does_not_take_a_key(client):
    response = client.patch("/api/v1/providers/ollama", json={"api_key": "abc12345"})
    assert response.status_code == 422


def test_changing_a_custom_address_forgets_the_key(client):
    client.post(
        "/api/v1/providers",
        json={"name": "Host", "base_url": "https://one.example/v1", "api_key": "abc12345"},
    )
    moved = client.patch("/api/v1/providers/host", json={"base_url": "https://two.example/v1"})
    assert moved.json()["status"] == "not_configured"


@pytest.mark.parametrize(
    "url",
    [
        "ftp://files.example",
        "not a url",
        "https://user:pass@host.example",
        "http://169.254.169.254/latest",
        "https://host.example/v1?key=1",
    ],
)
def test_unsafe_addresses_are_rejected(client, url):
    response = client.post("/api/v1/providers", json={"name": "Bad", "base_url": url})
    assert response.status_code == 422


def test_duplicate_and_built_in_providers_are_protected(client):
    body = {"name": "OpenAI", "base_url": "https://x.example/v1"}
    assert client.post("/api/v1/providers", json=body).status_code == 409
    assert client.delete("/api/v1/providers/openai").status_code == 422
    assert client.patch("/api/v1/providers/openai", json={"name": "Mine"}).status_code == 422


# --- Models -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("slug", "expected"),
    [
        ("openai", ["gpt-6-luna", "o5-mini"]),
        ("groq", ["llama-3.3-70b-versatile"]),
        ("gemini", ["gemini-3.8-flash"]),
        ("anthropic", ["claude-opus-5-5"]),
        ("openrouter", ["qwen/qwen4-max"]),
        ("ollama", ["llama3.2:latest"]),
    ],
)
def test_live_model_lists_contain_only_chat_models(client, slug, expected):
    available = client.get(f"/api/v1/providers/{slug}/available-models").json()
    assert [item["model_id"] for item in available] == expected


def test_live_list_marks_models_already_added(client):
    available = client.get("/api/v1/providers/openai/available-models").json()
    assert {item["model_id"]: item["is_added"] for item in available} == {
        "gpt-6-luna": True,
        "o5-mini": False,
    }


def test_adding_configuring_and_removing_a_model(client):
    added = client.post(
        "/api/v1/providers/openai/models", json={"model_id": "o5-mini", "display_name": "o5 mini"}
    )
    assert added.status_code == 201
    registry_id = added.json()["registry_id"]
    again = client.post("/api/v1/providers/openai/models", json={"model_id": "o5-mini"})
    assert again.status_code == 409

    changed = client.patch(
        f"/api/v1/models/{registry_id}",
        json={"display_name": "Renamed", "default_max_tokens": 500, "is_default": True},
    ).json()
    assert (changed["display_name"], changed["default_max_tokens"]) == ("Renamed", 500)
    defaults = [item["model_id"] for item in models(client, "openai") if item["is_default"]]
    assert defaults == ["o5-mini"]

    cleared = client.patch(f"/api/v1/models/{registry_id}", json={"default_max_tokens": None})
    assert cleared.json()["default_max_tokens"] is None

    assert client.delete(f"/api/v1/models/{registry_id}").status_code == 204
    remaining = models(client, "openai")
    assert sum(item["is_default"] for item in remaining) == 1
    assert client.delete(f"/api/v1/models/{registry_id}").status_code == 404


def test_a_disabled_model_cannot_be_used(client, chat):
    first = models(client, "groq")[0]
    client.patch(f"/api/v1/models/{first['registry_id']}", json={"is_enabled": False})
    response = chat(provider="groq", model=first["model_id"])
    assert response.json()["error"]["code"] == "unsupported_model"
    assert "turned off" in response.json()["error"]["message"]


def test_model_list_follows_the_openai_format(client):
    body = client.get("/api/v1/models").json()
    assert body["object"] == "list"
    assert body["data"][0]["id"] == "openai/gpt-6-luna"
    assert {"id", "object", "owned_by"} <= set(body["data"][0])
