"""Stand-ins for the real provider APIs, used only by the automated tests.

Each one answers in its provider's own wire format, including how that provider reports
a bad key or an unknown model. Everything above the network layer runs for real.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx

VALID_KEYS = {
    "openai": "sk-test-openai-000000001111",
    "gemini": "AIzaTestGeminiKey0000002222",
    "anthropic": "sk-ant-test-0000000000003333",
    "groq": "gsk_testgroqkey0000000004444",
    "openrouter": "sk-or-v1-test-0000000005555",
}
_HOSTS = {
    "api.openai.com": "openai",
    "generativelanguage.googleapis.com": "gemini",
    "api.anthropic.com": "anthropic",
    "api.groq.com": "groq",
    "openrouter.ai": "openrouter",
    "localhost": "ollama",
}

Responder = Callable[[httpx.Request], httpx.Response]


class FakeProviders:
    """Routes outgoing requests by host and keeps a copy of each for assertions."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self._overrides: dict[str, list[Responder]] = {}

    @property
    def last_request(self) -> httpx.Request:
        return self.requests[-1]

    @property
    def last_payload(self) -> dict[str, Any]:
        return json.loads(self.last_request.content)

    def next(self, provider: str, *responders: Responder | httpx.Response | Exception) -> None:
        """Queue one-off answers for a provider, used before its normal behaviour."""
        queue = self._overrides.setdefault(provider, [])
        queue += [_as_responder(item) for item in responders]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        provider = _HOSTS.get(request.url.host, "custom")
        if self._overrides.get(provider):
            return self._overrides[provider].pop(0)(request)
        return getattr(self, f"_{provider}")(request)

    # --- One method per provider --------------------------------------------------------

    def _openai(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != f"Bearer {VALID_KEYS['openai']}":
            return error(401, "Incorrect API key provided: sk-bad.", "invalid_api_key")
        if request.url.path.endswith("/models"):
            ids = ["gpt-6-luna", "text-embedding-4", "gpt-6-realtime", "o5-mini", "whisper-2"]
            return httpx.Response(200, json={"data": [{"id": item} for item in ids]})
        return openai_reply("Hello from OpenAI", 11, 7)

    def _groq(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != f"Bearer {VALID_KEYS['groq']}":
            return error(401, "Invalid API Key", "invalid_api_key")
        if request.url.path.endswith("/models"):
            models = [
                {"id": "llama-3.3-70b-versatile", "context_window": 131072},
                {"id": "whisper-large-v3", "context_window": 448},
            ]
            return httpx.Response(200, json={"data": models})
        return openai_reply("Hello from Groq", 5, 3)

    def _openrouter(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):  # public, like the real endpoint
            models = [
                {"id": "qwen/qwen4-max", "name": "Qwen4 Max", "context_length": 1000000},
                {"id": "x/painter", "architecture": {"output_modalities": ["image"]}},
            ]
            return httpx.Response(200, json={"data": models})
        if request.headers.get("authorization") != f"Bearer {VALID_KEYS['openrouter']}":
            return httpx.Response(401, json={"error": {"code": 401, "message": "User not found."}})
        if request.url.path.endswith("/key"):
            return httpx.Response(200, json={"data": {"label": "test", "is_free_tier": True}})
        return openai_reply("Hello from OpenRouter", 9, 4)

    def _custom(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "house-model"}]})
        return openai_reply("Hello from a custom provider", 2, 2)

    def _anthropic(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("x-api-key") != VALID_KEYS["anthropic"]:
            detail = {"type": "authentication_error", "message": "invalid x-api-key"}
            return httpx.Response(401, json={"type": "error", "error": detail})
        if request.url.path.endswith("/models"):
            model = {"type": "model", "id": "claude-opus-5-5", "display_name": "Claude Opus 5.5"}
            return httpx.Response(200, json={"data": [model], "has_more": False})
        return httpx.Response(
            200,
            json={
                "type": "message",
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "private reasoning"},
                    {"type": "text", "text": "Hello from Claude"},
                ],
                "stop_reason": "end_turn",
                "usage": {
                    "input_tokens": 10,
                    "cache_read_input_tokens": 2,
                    "cache_creation_input_tokens": None,
                    "output_tokens": 8,
                },
            },
        )

    def _gemini(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("x-goog-api-key") != VALID_KEYS["gemini"]:
            # Gemini reports a bad key as HTTP 400, not 401.
            detail = {
                "code": 400,
                "message": "API key not valid. Please pass a valid API key.",
                "status": "INVALID_ARGUMENT",
                "details": [{"reason": "API_KEY_INVALID"}],
            }
            return httpx.Response(400, json={"error": detail})
        if request.url.path.endswith("/models"):
            chat = {
                "name": "models/gemini-3.8-flash",
                "displayName": "Gemini 3.8 Flash",
                "inputTokenLimit": 1048576,
                "supportedGenerationMethods": ["generateContent", "countTokens"],
            }
            embedding = {
                "name": "models/gemini-embedding-2",
                "supportedGenerationMethods": ["embedContent"],
            }
            return httpx.Response(200, json={"models": [chat, embedding]})
        parts = [{"text": "private reasoning", "thought": True}, {"text": "Hello from Gemini"}]
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}
                ],
                "usageMetadata": {
                    "promptTokenCount": 6,
                    "candidatesTokenCount": 4,
                    "thoughtsTokenCount": 10,
                    "totalTokenCount": 20,
                },
            },
        )

    def _ollama(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            names = ["llama3.2:latest", "nomic-embed-text:latest"]
            return httpx.Response(200, json={"models": [{"name": name} for name in names]})
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": "Hello from Ollama"},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 12,
                "eval_count": 6,
            },
        )


def openai_reply(
    text: str | None, prompt_tokens: int = 1, completion_tokens: int = 1, finish: str = "stop"
) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-upstream",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": finish,
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        },
    )


def error(
    status: int, message: str, code: str | None = None, headers: dict[str, str] | None = None
) -> httpx.Response:
    return httpx.Response(
        status, json={"error": {"message": message, "code": code}}, headers=headers
    )


def _as_responder(item: Responder | httpx.Response | Exception) -> Responder:
    if isinstance(item, httpx.Response):
        return lambda _request: item
    if isinstance(item, Exception):

        def fail(_request: httpx.Request) -> httpx.Response:
            raise item

        return fail
    return item
