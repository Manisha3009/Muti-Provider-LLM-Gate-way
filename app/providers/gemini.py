"""Adapter for the Google Gemini API."""

from __future__ import annotations

from typing import Any, ClassVar
from urllib.parse import quote

from app.core.errors import ContentFiltered
from app.providers.base import ChatParams, ChatProvider, ChatReply, RemoteModel, as_int

_NOT_CHAT = ("embedding", "image", "imagen", "tts", "audio", "live", "veo", "aqa", "robotics")


class GeminiProvider(ChatProvider):
    finish_reasons: ClassVar[dict[str, str]] = {
        "STOP": "stop",
        "MAX_TOKENS": "length",
        "SAFETY": "content_filter",
        "RECITATION": "content_filter",
        "BLOCKLIST": "content_filter",
        "PROHIBITED_CONTENT": "content_filter",
        "SPII": "content_filter",
    }

    def auth_headers(self) -> dict[str, str]:
        # A header, unlike the ?key= form, keeps the key out of URLs and access logs.
        return {"x-goog-api-key": self.config.api_key or ""}

    async def chat(self, params: ChatParams) -> ChatReply:
        payload: dict[str, Any] = {
            "contents": [
                {
                    "role": "model" if turn.role == "assistant" else "user",
                    "parts": [{"text": turn.content}],
                }
                for turn in params.dialogue
            ]
        }
        if params.system_text:
            payload["systemInstruction"] = {"parts": [{"text": params.system_text}]}
        options = {
            "temperature": params.temperature,
            "topP": params.top_p,
            "maxOutputTokens": params.max_tokens,
        }
        options = {key: value for key, value in options.items() if value is not None}
        if options:
            payload["generationConfig"] = options

        model = quote(params.model.removeprefix("models/"), safe="")
        body = await self._request("POST", f"models/{model}:generateContent", payload=payload)
        self._raise_if_prompt_blocked(body)

        candidates = body.get("candidates")
        if (
            not isinstance(candidates, list)
            or not candidates
            or not isinstance(candidates[0], dict)
        ):
            raise self._malformed()
        parts = (candidates[0].get("content") or {}).get("parts") or []
        content = "".join(
            str(part.get("text") or "")
            for part in parts
            if isinstance(part, dict) and not part.get("thought")
        ).strip()
        finish_reason = self._finish_reason(candidates[0].get("finishReason"))
        if not content and finish_reason == "content_filter":
            raise self._blocked(str(candidates[0].get("finishReason")))

        usage = body.get("usageMetadata") or {}
        prompt = as_int(usage.get("promptTokenCount"))
        # Thinking tokens are billed as output, so they count as completion tokens.
        completion = as_int(usage.get("candidatesTokenCount")) + as_int(
            usage.get("thoughtsTokenCount")
        )
        total = as_int(usage.get("totalTokenCount")) or prompt + completion
        return ChatReply(content, finish_reason, prompt, completion, total)

    async def list_models(self) -> list[RemoteModel]:
        body = await self._request("GET", "models?pageSize=1000")
        items = body.get("models")
        if not isinstance(items, list):
            raise self._malformed()
        models = []
        for item in items:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            model_id = str(item["name"]).removeprefix("models/")
            can_chat = "generateContent" in (item.get("supportedGenerationMethods") or [])
            if can_chat and not any(fragment in model_id for fragment in _NOT_CHAT):
                models.append(
                    RemoteModel(
                        model_id=model_id,
                        display_name=str(item.get("displayName") or model_id),
                        context_window=as_int(item.get("inputTokenLimit")) or None,
                    )
                )
        return models

    def _raise_if_prompt_blocked(self, body: dict[str, Any]) -> None:
        reason = (body.get("promptFeedback") or {}).get("blockReason")
        if reason:
            raise self._blocked(str(reason))

    def _blocked(self, reason: str) -> ContentFiltered:
        return ContentFiltered(
            f"{self.config.name} blocked this prompt or its answer.",
            provider=self.config.slug,
            hint=f"Reason given: {reason}. Rephrase the prompt and try again.",
        )
