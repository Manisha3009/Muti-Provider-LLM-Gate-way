"""Adapters for providers that speak the OpenAI Chat Completions format."""

from __future__ import annotations

from typing import Any, ClassVar

import httpx

from app.core.errors import ContentFiltered
from app.providers.base import ChatParams, ChatProvider, ChatReply, RemoteModel, as_int


class OpenAICompatibleProvider(ChatProvider):
    """Works with any service exposing /chat/completions and /models."""

    max_tokens_field: ClassVar[str] = "max_tokens"
    finish_reasons: ClassVar[dict[str, str]] = {
        "stop": "stop",
        "length": "length",
        "content_filter": "content_filter",
        "tool_calls": "tool_calls",
    }
    # Fragments of model IDs that are not chat models.
    excluded_models: ClassVar[tuple[str, ...]] = (
        "embed", "whisper", "tts", "moderation", "transcribe", "rerank",
    )  # fmt: skip

    def auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.config.api_key}"} if self.config.api_key else {}

    async def chat(self, params: ChatParams) -> ChatReply:
        payload: dict[str, Any] = {
            "model": params.model,
            "messages": [{"role": t.role, "content": t.content} for t in params.messages],
        }
        if params.temperature is not None:
            payload["temperature"] = params.temperature
        if params.top_p is not None:
            payload["top_p"] = params.top_p
        if params.max_tokens is not None:
            payload[self.max_tokens_field] = params.max_tokens

        body = await self._request("POST", "chat/completions", payload=payload)
        self._raise_for_embedded_error(body)
        try:
            choice = body["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError):
            raise self._malformed() from None

        content = _flatten(message.get("content"))
        if not content and message.get("refusal"):
            raise ContentFiltered(
                f"{self.config.name} declined to answer this prompt.",
                provider=self.config.slug,
                hint=self._clean(str(message["refusal"])),
            )
        usage = body.get("usage") or {}
        prompt = as_int(usage.get("prompt_tokens"))
        completion = as_int(usage.get("completion_tokens"))
        return ChatReply(
            content=content,
            finish_reason=self._finish_reason(choice.get("finish_reason")),
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=as_int(usage.get("total_tokens")) or prompt + completion,
        )

    async def list_models(self) -> list[RemoteModel]:
        body = await self._request("GET", "models")
        items = body.get("data")
        if not isinstance(items, list):
            raise self._malformed()
        models = [
            RemoteModel(
                model_id=str(item["id"]),
                display_name=str(item.get("name") or item["id"]),
                context_window=as_int(item.get("context_window") or item.get("context_length"))
                or None,
            )
            for item in items
            if isinstance(item, dict) and item.get("id") and self._is_chat_model(item)
        ]
        return sorted(models, key=lambda model: model.model_id)

    def _is_chat_model(self, item: dict[str, Any]) -> bool:
        model_id = str(item["id"]).lower()
        return not any(fragment in model_id for fragment in self.excluded_models)

    def _raise_for_embedded_error(self, body: dict[str, Any]) -> None:
        """Some gateways report upstream failures inside an HTTP 200 body."""
        error = body.get("error")
        if error and not body.get("choices"):
            code = error.get("code") if isinstance(error, dict) else None
            status = code if isinstance(code, int) and 400 <= code <= 599 else 502
            self._raise_for_error(status, body, httpx.Headers())


class OpenAIProvider(OpenAICompatibleProvider):
    max_tokens_field = "max_completion_tokens"
    excluded_models = (
        *OpenAICompatibleProvider.excluded_models,
        "audio", "realtime", "image", "instruct", "sora", "search",
    )  # fmt: skip

    def _is_chat_model(self, item: dict[str, Any]) -> bool:
        model_id = str(item["id"]).lower()
        is_reasoning_series = len(model_id) > 1 and model_id[0] == "o" and model_id[1].isdigit()
        is_chat_family = model_id.startswith(("gpt-", "chatgpt-", "ft:gpt-")) or is_reasoning_series
        return is_chat_family and super()._is_chat_model(item)


class GroqProvider(OpenAICompatibleProvider):
    max_tokens_field = "max_completion_tokens"
    excluded_models = (*OpenAICompatibleProvider.excluded_models, "guard", "orpheus")


class OpenRouterProvider(OpenAICompatibleProvider):
    def auth_headers(self) -> dict[str, str]:
        return {**super().auth_headers(), "X-OpenRouter-Title": "Multi-Provider LLM Gateway"}

    async def check_connection(self) -> None:
        # The model list is public, so only this endpoint proves that the key works.
        await self._request("GET", "key")

    def _is_chat_model(self, item: dict[str, Any]) -> bool:
        outputs = (item.get("architecture") or {}).get("output_modalities")
        writes_text = not isinstance(outputs, list) or "text" in outputs
        return writes_text and super()._is_chat_model(item)


def _flatten(content: Any) -> str:
    """Message content is either a string or a list of typed parts."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [part.get("text") for part in content if isinstance(part, dict)]
        return "".join(part for part in parts if isinstance(part, str)).strip()
    return ""
