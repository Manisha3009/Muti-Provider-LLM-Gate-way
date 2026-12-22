"""Key storage, redaction, access control, rate limits and response headers."""

from __future__ import annotations

import logging
import sys

import pytest
from cryptography.fernet import Fernet

from app.core.errors import GatewayRateLimited
from app.core.logging import RedactingFormatter
from app.core.rate_limit import SlidingWindowLimiter
from app.core.security import KeyCipher, mask_key, redact
from tests.fake_providers import VALID_KEYS

TOKEN = "correct-horse-battery-staple"


def test_keys_are_encrypted_in_the_database(bare_client, tmp_path, query):
    key = VALID_KEYS["openai"]
    bare_client.patch("/api/v1/providers/openai", json={"api_key": key})
    [(stored,)] = query("SELECT api_key_encrypted FROM providers WHERE slug = 'openai'")
    assert key not in stored
    assert KeyCipher((tmp_path / "secret.key").read_bytes()).decrypt(stored) == key


def test_no_endpoint_returns_a_key(client):
    client.patch("/api/v1/providers/openai", json={"api_key": VALID_KEYS["openai"]})
    for path in ("providers", "models", "settings", "analytics", "sessions"):
        text = client.get(f"/api/v1/{path}").text
        assert not any(key in text for key in VALID_KEYS.values())


def test_logs_contain_neither_prompts_nor_keys(client, tmp_path):
    client.patch("/api/v1/providers/openai", json={"api_key": VALID_KEYS["openai"]})
    client.post(
        "/api/v1/chat/completions", json={"provider": "openai", "prompt": "my private question"}
    )
    log = (tmp_path / "logs" / "gateway.log").read_text()
    assert "provider=openai" in log
    assert "private question" not in log
    assert "Hello from OpenAI" not in log
    assert VALID_KEYS["openai"] not in log


def test_request_history_does_not_store_prompts(client, query):
    client.post(
        "/api/v1/chat/completions", json={"provider": "openai", "prompt": "my private question"}
    )
    assert len(query("SELECT * FROM api_requests")) == 1
    for table in ("api_requests", "usage_analytics", "chat_sessions", "chat_messages"):
        assert "private question" not in str(query(f"SELECT * FROM {table}"))


def test_redaction_catches_known_and_unknown_keys():
    text = redact("custom-secret-1 sk-abc123456789 Bearer tok.en-123456 fine", "custom-secret-1")
    assert text == "[redacted] [redacted] Bearer [redacted] fine"


def test_mask_shows_only_the_last_characters_of_long_keys():
    assert mask_key("sk-1234567890abcd") == "••••abcd"
    assert mask_key("short") == "••••"


def test_a_key_saved_with_another_encryption_key_is_treated_as_missing(make_client):
    first = make_client(encryption_key=Fernet.generate_key().decode())
    first.patch("/api/v1/providers/openai", json={"api_key": VALID_KEYS["openai"]})
    second = make_client(encryption_key=Fernet.generate_key().decode())
    providers = {item["slug"]: item for item in second.get("/api/v1/providers").json()}
    assert providers["openai"]["status"] == "not_configured"


def test_an_invalid_encryption_key_stops_startup_with_instructions(make_client):
    with pytest.raises(ValueError, match="Generate one with"):
        make_client(encryption_key="too-short")


# --- Access control ---------------------------------------------------------------------


def test_everything_is_open_without_a_token(bare_client):
    status = bare_client.get("/api/v1/auth/status").json()
    assert status == {"auth_enabled": False, "signed_in": True}
    assert bare_client.get("/api/v1/providers").status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "providers"),
        ("PATCH", "providers/openai"),
        ("GET", "models"),
        ("POST", "chat/completions"),
        ("GET", "sessions"),
        ("DELETE", "sessions"),
        ("GET", "analytics"),
        ("GET", "analytics/requests.csv"),
        ("DELETE", "analytics"),
        ("GET", "settings"),
        ("PUT", "settings"),
    ],
)
def test_a_configured_token_protects_every_endpoint(make_client, method, path):
    client = make_client(gateway_access_token=TOKEN)
    response = client.request(method, f"/api/v1/{path}", json={} if method != "GET" else None)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "gateway_auth_required"


def test_api_clients_can_use_either_header(make_client):
    client = make_client(gateway_access_token=TOKEN)
    for headers in ({"Authorization": f"Bearer {TOKEN}"}, {"X-API-Key": TOKEN}):
        assert client.get("/api/v1/providers", headers=headers).status_code == 200
    wrong = client.get("/api/v1/providers", headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401


def test_browser_sign_in_and_out(make_client):
    client = make_client(gateway_access_token=TOKEN)
    assert client.post("/api/v1/auth/login", json={"access_token": "nope"}).status_code == 401

    response = client.post("/api/v1/auth/login", json={"access_token": TOKEN})
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "samesite=strict" in cookie.lower()
    assert TOKEN not in cookie
    assert client.get("/api/v1/providers").status_code == 200

    client.post("/api/v1/auth/logout")
    assert client.get("/api/v1/providers").status_code == 401


def test_forged_and_outdated_cookies_are_refused(make_client):
    client = make_client(gateway_access_token=TOKEN)
    client.post("/api/v1/auth/login", json={"access_token": TOKEN})
    cookie = client.cookies["gateway_session"]
    expires, signature = cookie.split(".")
    for forged in (f"{int(expires) + 999}.{signature}", f"1.{signature}", "x", f"é.{signature}"):
        headers = {"Cookie": f"gateway_session={forged}".encode()}
        client.cookies.clear()
        assert client.get("/api/v1/providers", headers=headers).status_code == 401

    # Changing the token signs everyone out.
    changed = make_client(gateway_access_token="a-different-token")
    changed.cookies.set("gateway_session", cookie)
    assert changed.get("/api/v1/providers").status_code == 401


def test_sign_in_attempts_are_limited(make_client):
    client = make_client(gateway_access_token=TOKEN)
    codes = [
        client.post("/api/v1/auth/login", json={"access_token": "guess"}).status_code
        for _ in range(11)
    ]
    assert codes == [401] * 10 + [429]


# --- Rate limiting and headers ----------------------------------------------------------


def test_chat_rate_limit(make_client, fakes):
    client = make_client(chat_rate_limit_per_minute=2, openai_api_key=VALID_KEYS["openai"])
    body = {"provider": "openai", "prompt": "Hi"}
    first, second, third = (client.post("/api/v1/chat/completions", json=body) for _ in range(3))
    assert first.headers["x-ratelimit-remaining"] == "1"
    assert second.status_code == 200
    assert third.status_code == 429
    assert third.json()["error"]["code"] == "gateway_rate_limited"
    assert int(third.headers["retry-after"]) >= 1
    assert len(fakes.requests) == 2


def test_the_window_slides():
    now = [0.0]
    limiter = SlidingWindowLimiter(2, 60, clock=lambda: now[0])
    limiter.check("a")
    now[0] = 30
    limiter.check("a")
    with pytest.raises(GatewayRateLimited) as caught:
        limiter.check("a")
    assert caught.value.retry_after == 30
    assert limiter.check("b") == 1  # other clients are unaffected
    now[0] = 61
    limiter.check("a")


def test_security_headers(bare_client):
    page = bare_client.get("/")
    assert page.status_code == 200
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert "unsafe-inline" not in page.headers["content-security-policy"]
    assert page.headers["x-content-type-options"] == "nosniff"
    assert bare_client.get("/api/v1/health").headers["cache-control"] == "no-store"


def test_unknown_hosts_are_refused(bare_client):
    response = bare_client.get("/api/v1/providers", headers={"Host": "attacker.example"})
    assert response.status_code == 400


def test_oversized_requests_are_refused(bare_client):
    response = bare_client.post("/api/v1/chat/completions", content=b"x" * 5_000_001)
    assert response.status_code == 422
    assert response.json()["error"]["message"] == "The request is too large."


def test_log_lines_and_tracebacks_are_redacted():
    formatter = RedactingFormatter("%(message)s")
    try:
        raise RuntimeError("upstream said key sk-leaked-1234567890 is bad")
    except RuntimeError:
        info = sys.exc_info()
    record = logging.LogRecord("app", 40, "f", 1, "failed for %s", ("gsk_leaked123456",), info)
    line = formatter.format(record)
    assert "leaked" not in line
    assert line.count("[redacted]") >= 2
