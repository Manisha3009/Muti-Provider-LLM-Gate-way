"""The providers that ship with the gateway and the models each one starts with.

To add a provider that speaks the OpenAI format, add an entry here, or add it from the
Providers page with no code at all. A provider with its own format also needs an adapter
module and a line in registry.py. Nothing else in the application changes.

Model lists are only starting points. "Browse models" on the Providers page reads the
provider's live list, so newer models can be added without touching this file.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    display_name: str
    context_window: int | None = None
    supports_temperature: bool = True


@dataclass(frozen=True)
class ProviderSpec:
    slug: str
    name: str
    adapter: str
    base_url_setting: str
    api_key_setting: str | None
    setup_url: str
    setup_steps: tuple[str, ...]
    models: tuple[ModelSpec, ...] = ()

    @property
    def requires_api_key(self) -> bool:
        return self.api_key_setting is not None

    @property
    def env_var(self) -> str:
        return (self.api_key_setting or self.base_url_setting).upper()


def _key_steps(where: str, env_var: str) -> tuple[str, ...]:
    return (
        f"Create an API key in {where}.",
        f"Paste it here, or set {env_var} in .env or your host's environment variables.",
    )


BUILTIN_PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        slug="openai",
        name="OpenAI",
        adapter="openai",
        base_url_setting="openai_base_url",
        api_key_setting="openai_api_key",
        setup_url="https://platform.openai.com/api-keys",
        setup_steps=_key_steps("the OpenAI dashboard", "OPENAI_API_KEY"),
        models=(
            ModelSpec("gpt-6-luna", "GPT-6 Luna", 1_050_000),
            ModelSpec("gpt-6.1-terra", "GPT-6.1 Terra", 1_050_000),
            ModelSpec("gpt-6.2-sol", "GPT-6.2 Sol", 1_050_000),
            ModelSpec("gpt-6.3-astra", "GPT-6.3 Astra", 1_050_000),
        ),
    ),
    ProviderSpec(
        slug="gemini",
        name="Google Gemini",
        adapter="gemini",
        base_url_setting="gemini_base_url",
        api_key_setting="gemini_api_key",
        setup_url="https://aistudio.google.com/apikey",
        setup_steps=_key_steps("Google AI Studio", "GEMINI_API_KEY"),
        models=(
            ModelSpec("gemini-3.8-flash", "Gemini 3.8 Flash"),
            ModelSpec("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite"),
            ModelSpec("gemini-4-argon", "Gemini 4 Argon"),
        ),
    ),
    ProviderSpec(
        slug="anthropic",
        name="Anthropic Claude",
        adapter="anthropic",
        base_url_setting="anthropic_base_url",
        api_key_setting="anthropic_api_key",
        setup_url="https://platform.claude.com/settings/keys",
        setup_steps=_key_steps("the Claude Console", "ANTHROPIC_API_KEY"),
        # The current Claude models reject custom temperature and top_p values.
        models=(
            ModelSpec("claude-haiku-5-5", "Claude Haiku 5.5", 1_000_000, False),
            ModelSpec("claude-sonnet-5-5", "Claude Sonnet 5.5", 1_000_000, False),
            ModelSpec("claude-opus-5-5", "Claude Opus 5.5", 1_000_000, False),
            ModelSpec("claude-fable-5-2", "Claude Fable 5.2", 1_000_000, False),
        ),
    ),
    ProviderSpec(
        slug="groq",
        name="Groq",
        adapter="groq",
        base_url_setting="groq_base_url",
        api_key_setting="groq_api_key",
        setup_url="https://console.groq.com/keys",
        setup_steps=_key_steps("the Groq console", "GROQ_API_KEY"),
        models=(
            ModelSpec("llama-3.3-70b-versatile", "Llama 3.3 70B Versatile", 131_072),
            ModelSpec("llama-3.1-8b-instant", "Llama 3.1 8B Instant", 131_072),
            ModelSpec("openai/gpt-oss-120b", "GPT-OSS 120B", 131_072),
            ModelSpec("openai/gpt-oss-20b", "GPT-OSS 20B", 131_072),
        ),
    ),
    ProviderSpec(
        slug="openrouter",
        name="OpenRouter",
        adapter="openrouter",
        base_url_setting="openrouter_base_url",
        api_key_setting="openrouter_api_key",
        setup_url="https://openrouter.ai/settings/keys",
        setup_steps=_key_steps("your OpenRouter settings", "OPENROUTER_API_KEY"),
        models=(
            ModelSpec("openai/gpt-6.2-sol", "GPT-6.2 Sol via OpenRouter", 1_050_000),
            ModelSpec("qwen/qwen4-max", "Qwen4 Max", 1_000_000),
            ModelSpec("prime-intellect/intellect-4:free", "Intellect 4 (free)", 1_048_576),
        ),
    ),
    ProviderSpec(
        slug="ollama",
        name="Ollama",
        adapter="ollama",
        base_url_setting="ollama_base_url",
        api_key_setting=None,
        setup_url="https://ollama.com/download",
        setup_steps=(
            "Install Ollama and start it. No API key is needed.",
            "Download a model, for example: ollama pull llama3.2",
            "Test the connection. Installed models are added automatically.",
        ),
    ),
)

SPECS_BY_SLUG: dict[str, ProviderSpec] = {spec.slug: spec for spec in BUILTIN_PROVIDERS}
