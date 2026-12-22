"""Adapter for a local Ollama server."""

from __future__ import annotations

from typing import Any, ClassVar

from app.providers.base import ChatParams, ChatProvider, ChatReply, RemoteModel, as_int


class OllamaProvider(ChatProvider):
    installs_models_locally = True
    finish_reasons: ClassVar[dict[str, str]] = {"stop": "stop", "length": "length"}

    def auth_headers(self) -> dict[str, str]:
        return {}

    def unreachable_hint(self) -> str:
        return f"Start Ollama and check that it is listening at {self.config.base_url}."

    async def chat(self, params: ChatParams) -> ChatReply:
        payload: dict[str, Any] = {
            "model": params.model,
            "messages": [{"role": t.role, "content": t.content} for t in params.messages],
            "stream": False,
        }
        options = {
            "temperature": params.temperature,
            "top_p": params.top_p,
            "num_predict": params.max_tokens,
        }
        options = {key: value for key, value in options.items() if value is not None}
        if options:
            payload["options"] = options

        body = await self._request("POST", "api/chat", payload=payload)
        message = body.get("message")
        if not isinstance(message, dict):
            raise self._malformed()
        prompt, completion = as_int(body.get("prompt_eval_count")), as_int(body.get("eval_count"))
        return ChatReply(
            content=str(message.get("content") or "").strip(),
            finish_reason=self._finish_reason(body.get("done_reason")),
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=prompt + completion,
        )

    async def list_models(self) -> list[RemoteModel]:
        body = await self._request("GET", "api/tags")
        items = body.get("models")
        if not isinstance(items, list):
            raise self._malformed()
        names = [str(item["name"]) for item in items if isinstance(item, dict) and item.get("name")]
        return [RemoteModel(name, name) for name in names if "embed" not in name.lower()]
