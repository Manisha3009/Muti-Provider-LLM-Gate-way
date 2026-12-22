"""Adapter for the Anthropic Messages API."""

from __future__ import annotations

from typing import Any, ClassVar

from app.core.errors import ContentFiltered
from app.providers.base import ChatParams, ChatProvider, ChatReply, RemoteModel, as_int

API_VERSION = "2023-06-01"
FALLBACK_MAX_TOKENS = 8192


class AnthropicProvider(ChatProvider):
    finish_reasons: ClassVar[dict[str, str]] = {
        "end_turn": "stop",
        "stop_sequence": "stop",
        "max_tokens": "length",
        "model_context_window_exceeded": "length",
        "refusal": "content_filter",
        "tool_use": "tool_calls",
    }

    def auth_headers(self) -> dict[str, str]:
        return {"x-api-key": self.config.api_key or "", "anthropic-version": API_VERSION}

    async def chat(self, params: ChatParams) -> ChatReply:
        payload: dict[str, Any] = {
            "model": params.model,
            # Unlike the other providers, Anthropic requires an explicit limit.
            "max_tokens": params.max_tokens or FALLBACK_MAX_TOKENS,
            "messages": [{"role": t.role, "content": t.content} for t in params.dialogue],
        }
        if params.system_text:
            payload["system"] = params.system_text
        if params.temperature is not None:
            # Anthropic's scale ends at 1; the gateway accepts the wider 0 to 2 range.
            payload["temperature"] = min(params.temperature, 1.0)
        if params.top_p is not None:
            payload["top_p"] = params.top_p

        body = await self._request("POST", "v1/messages", payload=payload)
        blocks = body.get("content")
        if not isinstance(blocks, list):
            raise self._malformed()
        content = "".join(
            str(block.get("text") or "")
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        ).strip()
        finish_reason = self._finish_reason(body.get("stop_reason"))
        if not content and finish_reason == "content_filter":
            raise ContentFiltered(
                f"{self.config.name} declined to answer this prompt.",
                provider=self.config.slug,
                hint="Rephrase the prompt and try again.",
            )
        usage = body.get("usage") or {}
        prompt = sum(
            as_int(usage.get(key))
            for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        )
        completion = as_int(usage.get("output_tokens"))
        return ChatReply(content, finish_reason, prompt, completion, prompt + completion)

    async def list_models(self) -> list[RemoteModel]:
        body = await self._request("GET", "v1/models?limit=100")
        items = body.get("data")
        if not isinstance(items, list):
            raise self._malformed()
        return [
            RemoteModel(
                model_id=str(item["id"]),
                display_name=str(item.get("display_name") or item["id"]),
                context_window=as_int(item.get("max_input_tokens")) or None,
            )
            for item in items
            if isinstance(item, dict) and item.get("id")
        ]
