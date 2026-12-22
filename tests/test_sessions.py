"""Saved conversations and preferences."""

from __future__ import annotations

from tests.fake_providers import error


def test_a_conversation_is_saved_and_continued(client, chat, fakes):
    first = chat(provider="openai", prompt="My name is Asha", save_session=True).json()
    session_id = first["session_id"]
    second = chat(provider="groq", prompt="What is my name?", session_id=session_id).json()
    assert second["session_id"] == session_id

    # The second provider receives the whole conversation so far.
    assert [turn["content"] for turn in fakes.last_payload["messages"]] == [
        "My name is Asha",
        "Hello from OpenAI",
        "What is my name?",
    ]
    saved = client.get(f"/api/v1/sessions/{session_id}").json()
    assert saved["title"] == "My name is Asha"
    assert saved["provider_slug"] == "groq"
    assert [(item["role"], item["provider_slug"]) for item in saved["messages"]] == [
        ("user", None),
        ("assistant", "openai"),
        ("user", None),
        ("assistant", "groq"),
    ]
    assert saved["messages"][1]["total_tokens"] == 18


def test_nothing_is_saved_unless_asked(client, chat):
    assert chat(provider="openai").json()["session_id"] is None
    assert client.get("/api/v1/sessions").json() == []


def test_a_failed_request_does_not_leave_half_a_conversation(client, chat, fakes):
    session_id = chat(provider="openai", save_session=True).json()["session_id"]
    fakes.next("openai", error(400, "Bad request"))
    chat(provider="openai", session_id=session_id)
    assert len(client.get(f"/api/v1/sessions/{session_id}").json()["messages"]) == 2

    fakes.next("openai", error(400, "Bad request"))
    chat(provider="openai", save_session=True)
    assert len(client.get("/api/v1/sessions").json()) == 1


def test_system_prompt_is_sent_and_remembered(client, chat, fakes):
    body = chat(provider="openai", system_prompt="Be brief.", save_session=True).json()
    assert fakes.last_payload["messages"][0] == {"role": "system", "content": "Be brief."}
    saved = client.get(f"/api/v1/sessions/{body['session_id']}").json()
    assert saved["system_prompt"] == "Be brief."


def test_long_conversations_send_only_recent_messages(make_client, fakes):
    client = make_client(chat_history_limit=4, groq_api_key="gsk_testgroqkey0000000004444")
    session_id = None
    for number in range(5):
        body = {"provider": "groq", "prompt": f"Question {number}", "save_session": True}
        if session_id:
            body["session_id"] = session_id
        session_id = client.post("/api/v1/chat/completions", json=body).json()["session_id"]
    turns = fakes.last_payload["messages"]
    assert [turn["role"] for turn in turns] == ["user", "assistant", "user", "assistant", "user"]
    assert turns[0]["content"] == "Question 2"


def test_rename_clear_and_delete(client, chat):
    session_id = chat(provider="openai", save_session=True).json()["session_id"]
    url = f"/api/v1/sessions/{session_id}"
    assert client.patch(url, json={"title": "Renamed"}).json()["title"] == "Renamed"
    assert client.patch(url, json={"title": " "}).status_code == 422
    assert client.delete(f"{url}/messages").json() == {"deleted": 2}
    assert client.get(url).json()["messages"] == []
    assert client.delete(url).status_code == 204
    assert client.get(url).status_code == 404


def test_delete_all(client, chat):
    for _ in range(3):
        chat(provider="openai", save_session=True)
    assert client.delete("/api/v1/sessions").json() == {"deleted": 3}
    # Analytics are separate from conversations and stay.
    assert client.get("/api/v1/analytics").json()["totals"]["requests"] == 3


def test_an_unknown_conversation_is_reported(chat, fakes):
    response = chat(provider="openai", session_id="missing")
    assert response.status_code == 404
    assert fakes.requests == []


def test_long_prompts_get_a_short_title(client, chat):
    chat(provider="openai", prompt="word " * 100, save_session=True)
    title = client.get("/api/v1/sessions").json()[0]["title"]
    assert len(title) <= 60
    assert title.endswith("…")


def test_preferences_are_saved(client):
    preferences = {
        "default_provider": "groq",
        "default_model": "llama-3.1-8b-instant",
        "backup_model": "anthropic/claude-haiku-5-5",
        "system_prompt": "Answer in one line.",
        "temperature": 0.4,
        "max_tokens": 300,
    }
    assert client.put("/api/v1/settings", json=preferences).json() == preferences
    body = client.get("/api/v1/settings").json()
    assert body["preferences"] == preferences
    assert body["gateway"]["auth_enabled"] is False
