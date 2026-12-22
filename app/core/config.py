"""Application settings, read from environment variables and the .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SQLITE = "sqlite+aiosqlite:///"
_POSTGRES = ("postgres://", "postgresql://", "postgresql+asyncpg://")


class Settings(BaseSettings):
    """Typed settings. Every field can be overridden by the matching env variable."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        # Startup errors go to the logs, so they must not repeat a secret's value.
        hide_input_in_errors=True,
    )

    # Server
    app_name: str = "Multi-Provider LLM Gateway"
    host: str | None = None
    port: int = Field(default=8000, ge=1, le=65535)
    allowed_hosts: str = "localhost,127.0.0.1"
    cors_origins: str = ""

    # Set by the hosting platform itself
    render: bool = False
    render_external_hostname: str = ""
    vercel: bool = False

    # Storage
    data_dir: Path = PROJECT_ROOT / "data"
    database_url: str | None = Field(
        default=None, validation_alias=AliasChoices("database_url", "postgres_url")
    )

    # Usage is grouped into days in this zone, for example Asia/Kolkata
    timezone: str | None = None

    # Logging
    log_level: str = "INFO"
    log_dir: Path | None = PROJECT_ROOT / "logs"

    # Security
    encryption_key: SecretStr | None = None
    gateway_access_token: SecretStr | None = None
    login_ttl_hours: int = Field(default=12, ge=1, le=720)
    chat_rate_limit_per_minute: int = Field(default=30, ge=1)
    api_rate_limit_per_minute: int = Field(default=300, ge=1)

    # Provider calls
    provider_timeout_seconds: float = Field(default=120, gt=0)
    provider_connect_timeout_seconds: float = Field(default=10, gt=0)
    provider_max_retries: int = Field(default=1, ge=0, le=5)
    ollama_timeout_seconds: float = Field(default=300, gt=0)
    chat_history_limit: int = Field(default=40, ge=2, le=500)
    check_providers_on_startup: bool | None = None

    # Provider credentials. Keys saved from the Providers page take priority.
    openai_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None

    # Provider base URLs, written the way each provider's own SDK expects them
    openai_base_url: str = "https://api.openai.com/v1"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    anthropic_base_url: str = "https://api.anthropic.com"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    ollama_base_url: str = "http://localhost:11434"

    @field_validator("log_level")
    @classmethod
    def _normalise_log_level(cls, value: str) -> str:
        level = value.strip().upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR or CRITICAL")
        return level

    @field_validator("database_url")
    @classmethod
    def _check_database(cls, value: str | None) -> str | None:
        if value and not value.startswith((_SQLITE, *_POSTGRES)):
            raise ValueError(
                "DATABASE_URL must be a PostgreSQL address (postgresql://...) or a SQLite one "
                f"({_SQLITE}...). Remove it to use a SQLite file inside DATA_DIR"
            )
        return value

    @field_validator("timezone")
    @classmethod
    def _check_timezone(cls, value: str | None) -> str | None:
        try:
            return ZoneInfo(value).key if value else None
        except (KeyError, ValueError, OSError):
            raise ValueError("TIMEZONE must be a name such as Asia/Kolkata or UTC") from None

    @property
    def is_hosted(self) -> bool:
        """True on platforms that put the gateway on the public internet, over HTTPS."""
        return self.render or self.vercel

    @property
    def uses_postgres(self) -> bool:
        return self.resolved_database_url.startswith(_POSTGRES)

    @property
    def day_zone(self) -> ZoneInfo | None:
        """The zone that decides when a day starts. None means the computer's own zone."""
        return ZoneInfo(self.timezone) if self.timezone else None

    @property
    def log_file_dir(self) -> Path | None:
        """Hosting platforms collect console output, and Vercel's disk is read-only."""
        return None if self.is_hosted and "log_dir" not in self.model_fields_set else self.log_dir

    @property
    def checks_providers_on_startup(self) -> bool:
        """On Vercel a new instance can start with any request, too often to call everyone."""
        if self.check_providers_on_startup is not None:
            return self.check_providers_on_startup
        return not self.vercel

    @property
    def bind_host(self) -> str:
        """The address to listen on: every interface on Render, only this computer elsewhere."""
        return self.host or ("0.0.0.0" if self.render else "127.0.0.1")

    @property
    def client_ip_header(self) -> str | None:
        """The header holding the visitor's address when a trusted proxy sits in front.

        Render only appends to X-Forwarded-For, so a visitor can forge its first entry and
        escape the rate limits. Cloudflare, in front of Render, always overwrites
        CF-Connecting-IP, and Vercel always overwrites X-Real-IP.
        """
        if self.vercel:
            return "x-real-ip"
        return "cf-connecting-ip" if self.render else None

    @property
    def storage_is_temporary(self) -> bool:
        """Render clears a service's files on every restart unless a disk is attached."""
        return self.render and not {"data_dir", "database_url"} & self.model_fields_set

    @property
    def resolved_database_url(self) -> str:
        """The configured database URL, or a SQLite file inside the data directory."""
        if self.database_url:
            return self.database_url
        return f"sqlite+aiosqlite:///{(self.data_dir / 'gateway.db').as_posix()}"

    @property
    def allowed_host_list(self) -> list[str]:
        if self.vercel and "allowed_hosts" not in self.model_fields_set:
            # Vercel only forwards requests for domains that belong to the project.
            return ["*"]
        return _split(f"{self.allowed_hosts},{self.render_external_hostname}")

    @property
    def cors_origin_list(self) -> list[str]:
        return _split(self.cors_origins)

    @property
    def auth_enabled(self) -> bool:
        return self.secret("gateway_access_token") is not None

    def secret(self, field: str | None) -> str | None:
        """Return the plain value of a secret setting, or None when it is unset."""
        value = getattr(self, field, None) if field else None
        if value is None:
            return None
        plain = value.get_secret_value().strip()
        return plain or None


def _split(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


@lru_cache
def get_settings() -> Settings:
    """Load settings once per process."""
    return Settings()
