"""Maps adapter names, as stored in the database, to adapter classes."""

from __future__ import annotations

from app.providers.anthropic import AnthropicProvider
from app.providers.base import ChatProvider
from app.providers.gemini import GeminiProvider
from app.providers.ollama import OllamaProvider
from app.providers.openai_compatible import (
    GroqProvider,
    OpenAICompatibleProvider,
    OpenAIProvider,
    OpenRouterProvider,
)

CUSTOM_ADAPTER = "openai_compatible"

_ADAPTERS: dict[str, type[ChatProvider]] = {
    "openai": OpenAIProvider,
    "gemini": GeminiProvider,
    "anthropic": AnthropicProvider,
    "groq": GroqProvider,
    "openrouter": OpenRouterProvider,
    "ollama": OllamaProvider,
    CUSTOM_ADAPTER: OpenAICompatibleProvider,
}


def adapter_class(name: str) -> type[ChatProvider]:
    """Look up an adapter. An unknown name means the database and code disagree."""
    try:
        return _ADAPTERS[name]
    except KeyError:
        raise LookupError(f"No provider adapter named '{name}'") from None
