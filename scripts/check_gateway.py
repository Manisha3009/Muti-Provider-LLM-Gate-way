"""Check a running gateway, on this computer or online, and every connected provider.

    python scripts/check_gateway.py
    python scripts/check_gateway.py https://your-project.vercel.app

It sends one very short prompt to each provider that is ready, which costs a fraction of a
cent on paid providers. Add --no-chat to skip that part. The access token is read from
GATEWAY_ACCESS_TOKEN, then from .env, and is asked for if neither is right.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

import httpx
from dotenv import dotenv_values

PROMPT = "Reply with the single word: ready"


class Checklist:
    def __init__(self) -> None:
        self.failed = 0

    def add(self, name: str, passed: bool, detail: str = "") -> bool:
        self.failed += not passed
        print(f"  {'OK  ' if passed else 'FAIL'}  {name}{f': {detail}' if detail else ''}")
        return passed


def main() -> int:
    parser = argparse.ArgumentParser(description="Check a running LLM Gateway.")
    parser.add_argument("url", nargs="?", default="http://localhost:8000")
    parser.add_argument("--no-chat", action="store_true", help="do not send any prompts")
    options = parser.parse_args()
    address = options.url.rstrip("/")
    checks = Checklist()

    print(f"\nChecking {address}\n")
    with httpx.Client(base_url=address, timeout=180) as client:
        try:
            health = client.get("/health")
        except httpx.TransportError as exc:
            checks.add("The gateway answers", False, f"{type(exc).__name__}. Is it running?")
            return 1
        body = _json(health)
        if not checks.add("Health check", health.status_code == 200, _describe(health, body)):
            return 1

        page = client.get("/")
        checks.add("Web page loads", page.status_code == 200 and "LLM Gateway" in page.text)
        script = client.get("/static/js/app.js")
        checks.add("Frontend files load", "javascript" in script.headers.get("content-type", ""))

        if _json(client.get("/api/v1/auth/status")).get("auth_enabled"):
            locked = client.get("/api/v1/providers").status_code == 401
            checks.add("The API refuses visitors without the token", locked)
            if not checks.add("Sign-in with the access token", _sign_in(client)):
                return 1
        elif not address.startswith(("http://localhost", "http://127.0.0.1")):
            checks.add("Access token is required", False, "set GATEWAY_ACCESS_TOKEN")

        providers = _json(client.get("/api/v1/providers"))
        ready = [item for item in providers if item["is_ready"]]
        checks.add("Database is readable", bool(providers), f"{len(providers)} providers")
        for item in providers:
            if not item["is_ready"]:
                print(f"  -     {item['name']}: {item['status'].replace('_', ' ')}")
        if not options.no_chat:
            for item in ready:
                _try_provider(client, checks, item)
            if not ready:
                checks.add("At least one provider is ready", False, "add an API key")
        report = client.get("/api/v1/analytics")
        checks.add("Analytics load", report.status_code == 200)

    print(f"\n{'All checks passed.' if not checks.failed else f'{checks.failed} failed.'}\n")
    return 1 if checks.failed else 0


def _sign_in(client: httpx.Client) -> bool:
    env_file = Path(__file__).resolve().parents[1] / ".env"
    name = "GATEWAY_ACCESS_TOKEN"
    for token in filter(None, (os.environ.get(name), dotenv_values(env_file).get(name))):
        if _accepts(client, token):
            return True
    return sys.stdin.isatty() and _accepts(client, getpass.getpass("        Access token: "))


def _accepts(client: httpx.Client, token: str) -> bool:
    client.headers["Authorization"] = f"Bearer {token.strip()}"
    return client.get("/api/v1/providers").status_code == 200


def _try_provider(client: httpx.Client, checks: Checklist, provider: dict) -> None:
    # An empty list of fallbacks, so that a backup cannot hide a broken provider.
    request = {"provider": provider["slug"], "prompt": PROMPT, "fallbacks": []}
    response = client.post("/api/v1/chat/completions", json=request)
    body = _json(response)
    detail = _describe(response, body)
    if response.status_code == 200:
        tokens = body["usage"]["total_tokens"]
        detail = f"{body['model']} answered in {body['latency_ms']} ms, {tokens} tokens"
    checks.add(provider["name"], response.status_code == 200, detail)


def _json(response: httpx.Response) -> dict:
    try:
        return response.json()
    except ValueError:
        return {}


def _describe(response: httpx.Response, body: dict) -> str:
    if response.status_code == 200:
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        return " ".join(filter(None, [error.get("message"), error.get("hint")]))
    return f"HTTP {response.status_code}"


if __name__ == "__main__":
    sys.exit(main())
