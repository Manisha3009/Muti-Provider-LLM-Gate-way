"""API key encryption, masking and optional access control for the gateway."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings
from app.core.errors import ConfigurationError

logger = logging.getLogger(__name__)

LOGIN_COOKIE = "gateway_session"
KEY_COMMAND = (
    "Generate one with: python -c "
    '"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
)

# Shapes of the credentials used by the supported providers, plus bearer headers.
_KEY_PATTERNS = re.compile(
    r"(sk-[A-Za-z0-9_\-*]{6,}|gsk_[A-Za-z0-9]{6,}|AIza[A-Za-z0-9_\-]{10,}"
    r"|(?<=Bearer )[A-Za-z0-9._\-]{6,})"
)
_REDACTED = "[redacted]"


def redact(text: str, *secrets: str | None) -> str:
    """Remove known secrets, and anything shaped like an API key, from text."""
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, _REDACTED)
    return _KEY_PATTERNS.sub(_REDACTED, text)


def mask_key(key: str) -> str:
    """Show just enough of a key to recognise it."""
    return f"••••{key[-4:]}" if len(key) >= 12 else "••••"


class KeyCipher:
    """Encrypts provider API keys before they are written to the database."""

    def __init__(self, key: bytes | str) -> None:
        if isinstance(key, str):
            # Hosting platforms generate standard base64; Fernet uses the URL-safe alphabet.
            key = key.replace("+", "-").replace("/", "_")
        try:
            self._fernet = Fernet(key)
        except ValueError as exc:
            raise ConfigurationError(f"ENCRYPTION_KEY is not valid. {KEY_COMMAND}") from exc
        self._raw = key.encode() if isinstance(key, str) else key

    @classmethod
    def from_settings(cls, settings: Settings) -> KeyCipher:
        """Use ENCRYPTION_KEY when set, otherwise a key file created on first run."""
        configured = settings.secret("encryption_key")
        if configured:
            return cls(configured)
        return cls(_load_or_create_key(settings.data_dir / "secret.key"))

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, token: str) -> str | None:
        """Return the original key, or None if it was encrypted with another secret."""
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken:
            logger.error("A stored API key could not be decrypted; it must be entered again")
            return None

    def derive(self, purpose: str) -> bytes:
        """Derive an independent signing key from the encryption secret."""
        return hmac.new(self._raw, purpose.encode(), hashlib.sha256).digest()


def _load_or_create_key(path: Path) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        # O_EXCL means two processes starting together cannot both create a key.
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_bytes().strip()
    key = Fernet.generate_key()
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(key)
    logger.info("Created a new encryption key at %s", path)
    return key


class AccessControl:
    """Optional single-token protection for the whole gateway.

    With no GATEWAY_ACCESS_TOKEN the gateway is open, which suits local use. With one,
    API clients send it as a bearer token and browsers exchange it for a signed cookie.
    """

    def __init__(self, token: str | None, signing_key: bytes, ttl_hours: int) -> None:
        self._token = token
        self.ttl_seconds = ttl_hours * 3600
        # Mixing in the token signs everyone out when the token is changed.
        self._signing_key = hmac.new(signing_key, (token or "").encode(), hashlib.sha256).digest()

    @property
    def enabled(self) -> bool:
        return self._token is not None

    def token_matches(self, candidate: str | None) -> bool:
        if self._token is None or not candidate:
            return False
        return hmac.compare_digest(self._token.encode(), candidate.encode())

    def issue_cookie(self) -> str:
        expires = str(int(time.time()) + self.ttl_seconds)
        return f"{expires}.{self._sign(expires)}"

    def cookie_is_valid(self, cookie: str | None) -> bool:
        if not cookie or "." not in cookie:
            return False
        expires, signature = cookie.split(".", 1)
        if not hmac.compare_digest(self._sign(expires).encode(), signature.encode()):
            return False
        return expires.isdigit() and int(expires) > time.time()

    def _sign(self, value: str) -> str:
        return hmac.new(self._signing_key, value.encode(), hashlib.sha256).hexdigest()
