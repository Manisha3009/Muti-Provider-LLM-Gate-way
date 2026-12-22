"""Behaviour that matters when the gateway runs on a hosting platform."""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import datetime as dt
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import PROJECT_ROOT, Settings
from app.core.errors import ConfigurationError, GatewayRateLimited
from app.core.rate_limit import SharedLimiter
from app.core.security import KeyCipher
from app.db.seed import seed_builtin_providers
from app.db.session import Database
from app.setup_page import create_app_or_setup_page
from tests.fake_providers import VALID_KEYS

TOKEN = "a-long-enough-access-token"
HOSTNAME = "my-gateway.onrender.com"
RENDER = {
    "render": True,
    "render_external_hostname": HOSTNAME,
    "gateway_access_token": TOKEN,
}


def settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


# --- Health check -----------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/health", "/api/v1/health"])
def test_health_check_needs_no_token(make_client, path):
    response = make_client(gateway_access_token=TOKEN).get(path)
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "1.0.0", "database": "ok"}
    assert response.headers["cache-control"] == "no-store"


def test_health_check_reports_a_broken_database(bare_client):
    # Nothing listens on port 1, so this is what a stopped PostgreSQL server looks like.
    stopped = Database("postgresql://user:password@127.0.0.1:1/gateway")
    state = bare_client.app.state
    state.services = dataclasses.replace(state.services, db=stopped)
    response = bare_client.get("/health")
    assert response.status_code == 503
    assert response.json()["database"] == "unavailable"


def test_health_check_works_for_a_domain_that_is_not_listed_yet(make_client):
    client = make_client(**RENDER)
    headers = {"Host": "chat.example.com"}
    assert client.get("/health", headers=headers).status_code == 200
    assert client.get("/", headers=headers).status_code == 400


# --- Listening address and hosts --------------------------------------------------------


def test_listens_only_locally_by_default_and_everywhere_on_render():
    assert settings().bind_host == "127.0.0.1"
    assert settings(render=True).bind_host == "0.0.0.0"
    assert settings(render=True, host="10.0.0.5").bind_host == "10.0.0.5"


def test_render_provides_the_port_and_hostname(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("PORT", "10000")
    monkeypatch.setenv("RENDER_EXTERNAL_HOSTNAME", HOSTNAME)
    loaded = settings()
    assert (loaded.bind_host, loaded.port) == ("0.0.0.0", 10000)
    assert HOSTNAME in loaded.allowed_host_list


def test_the_render_address_is_accepted_automatically(make_client):
    client = make_client(**RENDER)
    assert client.get("/", headers={"Host": HOSTNAME}).status_code == 200


# --- Safety on the public internet ------------------------------------------------------


@pytest.mark.parametrize("token", [None, "   "])
def test_refuses_to_start_on_render_without_a_token(make_client, token):
    with pytest.raises(ConfigurationError, match="GATEWAY_ACCESS_TOKEN"):
        make_client(render=True, gateway_access_token=token)


def test_rate_limits_on_render_cannot_be_escaped_with_a_forged_address(make_client):
    client = make_client(**RENDER)

    def attempt(visitor: str, forged: str) -> int:
        headers = {"CF-Connecting-IP": visitor, "X-Forwarded-For": forged}
        body = {"access_token": "guess"}
        return client.post("/api/v1/auth/login", json=body, headers=headers).status_code

    codes = [attempt("203.0.113.7", f"10.0.0.{number}") for number in range(11)]
    assert codes == [401] * 10 + [429]
    assert attempt("203.0.113.8", "10.0.0.1") == 401  # another visitor is unaffected


def test_proxy_headers_are_ignored_outside_render(make_client):
    client = make_client(gateway_access_token=TOKEN)
    codes = [
        client.post(
            "/api/v1/auth/login",
            json={"access_token": "guess"},
            headers={"CF-Connecting-IP": f"203.0.113.{number}"},
        ).status_code
        for number in range(11)
    ]
    assert codes[-1] == 429


# --- Vercel -----------------------------------------------------------------------------

VERCEL = {
    "DATABASE_URL": "postgresql://user:hunter2@host.example/db?sslmode=require",
    "GATEWAY_ACCESS_TOKEN": TOKEN,
    "ENCRYPTION_KEY": Fernet.generate_key().decode(),
}


def test_vercel_defaults_suit_serverless():
    hosted = settings(vercel=True, database_url=VERCEL["DATABASE_URL"])
    assert hosted.log_file_dir is None  # the disk is read-only
    assert hosted.checks_providers_on_startup is False
    assert hosted.allowed_host_list == ["*"]  # Vercel only forwards the project's own domains
    assert hosted.client_ip_header == "x-real-ip"
    assert settings(vercel=True, allowed_hosts="a.example").allowed_host_list == ["a.example"]


@pytest.mark.parametrize("missing", list(VERCEL))
def test_vercel_shows_what_is_missing_instead_of_crashing(monkeypatch, missing):
    for name, value in VERCEL.items():
        if name != missing:
            monkeypatch.setenv(name, value)
    client = TestClient(create_app_or_setup_page())
    page = client.get("/")
    assert page.status_code == 503
    assert f"{missing} is not set" in page.text
    assert "hunter2" not in page.text
    assert TOKEN not in page.text
    for path in ("/health", "/api/v1/providers"):
        body = client.get(path).json()
        assert body["error"]["code"] == "setup_required"
        assert missing in body["error"]["message"]


@pytest.mark.parametrize(
    ("name", "value"), [("ENCRYPTION_KEY", "too-short"), ("TIMEZONE", "Mars/Base")]
)
def test_vercel_explains_a_setting_that_is_wrong(monkeypatch, name, value):
    for key, valid in {**VERCEL, name: value}.items():
        monkeypatch.setenv(key, valid)
    page = TestClient(create_app_or_setup_page()).get("/")
    assert page.status_code == 503
    assert name in page.text
    assert value not in page.text


def test_vercel_runs_the_real_app_when_everything_is_set(monkeypatch):
    for name, value in VERCEL.items():
        monkeypatch.setenv(name, value)
    assert create_app_or_setup_page().title == "Multi-Provider LLM Gateway"


def test_sign_in_cookie_is_https_only_on_a_host(make_client):
    client = make_client(**RENDER)
    response = client.post("/api/v1/auth/login", json={"access_token": TOKEN})
    assert "Secure" in response.headers["set-cookie"]


def test_shared_limits_hold_across_instances(database_url, query):
    now = [60_000.0]

    async def scenario():
        # Two instances with their own memory and connections, one database.
        one, two = Database(database_url), Database(database_url)
        await one.create_tables()
        first = SharedLimiter(one, "login", 3, b"secret", clock=lambda: now[0])
        second = SharedLimiter(two, "login", 3, b"secret", clock=lambda: now[0])
        assert await first.hit("203.0.113.7") == 2
        assert await second.hit("203.0.113.7") == 1
        assert await first.hit("203.0.113.7") == 0
        with pytest.raises(GatewayRateLimited) as caught:
            await second.hit("203.0.113.7")
        assert caught.value.retry_after == 60
        assert await second.hit("203.0.113.8") == 2  # another visitor is unaffected
        now[0] += 61
        assert await first.hit("203.0.113.7") == 2  # a new minute starts
        await one.close()
        await two.close()

    asyncio.run(scenario())
    rows = query("SELECT bucket FROM rate_limits")
    assert len(rows) == 1  # finished minutes are removed
    assert "203.0.113" not in str(rows)


def test_two_instances_can_start_at_the_same_moment(database_url, query):
    async def start():
        db = Database(database_url)
        await db.create_tables()
        async with db.startup_session() as session:
            await seed_builtin_providers(session)
        await db.close()

    async def both():
        if database_url.startswith("postgresql"):
            await asyncio.gather(*(start() for _ in range(5)))
        else:
            await start()

    asyncio.run(both())
    assert query("SELECT count(*) FROM providers") == [(6,)]


# --- Time zone --------------------------------------------------------------------------


def test_usage_days_follow_the_configured_time_zone(make_client, query, monkeypatch):
    # 20:00 UTC on the 1st is already 01:30 on the 2nd in India.
    moment = dt.datetime(2026, 12, 1, 20, 0, tzinfo=dt.UTC)
    monkeypatch.setattr("app.services.usage_service.utc_now", lambda: moment)
    for zone, day in (("UTC", "2026-12-01"), ("Asia/Kolkata", "2026-12-02")):
        client = make_client(timezone=zone, openai_api_key=VALID_KEYS["openai"])
        client.delete("/api/v1/analytics")
        client.post("/api/v1/chat/completions", json={"provider": "openai", "prompt": "Hi"})
        assert str(query("SELECT day FROM usage_analytics")[0][0]) == day
        report = client.get("/api/v1/analytics", params={"range": "7d"}).json()
        assert report["timeline"][-1]["start"] == day
        assert report["timeline"][-1]["requests_by_provider"] == {"openai": 1}


# --- Storage and secrets ----------------------------------------------------------------


def test_temporary_storage_is_recognised():
    assert settings().storage_is_temporary is False
    assert settings(render=True).storage_is_temporary is True
    assert settings(render=True, data_dir="/var/data").storage_is_temporary is False


def test_accepts_the_encryption_key_format_that_render_generates():
    # Standard base64 containing + and /, which Fernet's own alphabet does not have.
    generated = base64.b64encode(b"\xfb\xff\xbe" * 10 + b"ab").decode()
    assert {"+", "/"} <= set(generated)
    cipher = KeyCipher(generated)
    assert cipher.decrypt(cipher.encrypt("sk-value")) == "sk-value"


def test_another_database_is_refused_without_showing_its_password():
    with pytest.raises(ValidationError) as caught:
        settings(database_url="mysql://admin:hunter2@db.example/gateway")
    assert "PostgreSQL" in str(caught.value)
    assert "hunter2" not in str(caught.value)


@pytest.mark.parametrize("variable", ["DATABASE_URL", "POSTGRES_URL"])
def test_accepts_the_address_format_that_hosted_databases_use(monkeypatch, variable):
    address = "postgresql://user:p%40ss@host.example/db?sslmode=require&channel_binding=require"
    monkeypatch.setenv(variable, address)
    assert settings().uses_postgres is True
    # Creating the engine does not connect, but it does reject options it cannot use.
    url = Database(address).engine.url
    assert (url.drivername, url.password, dict(url.query)) == ("postgresql+asyncpg", "p@ss", {})


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".env.production",
        ".env.local",
        ".vercel/project.json",
        "data/gateway.db",
        "data/secret.key",
        "logs/gateway.log",
        "gateway.db-wal",
        "server.pem",
    ],
)
@pytest.mark.skipif(shutil.which("git") is None, reason="Git is not installed")
def test_git_ignores_secrets_and_local_data(tmp_path, path):
    _git(tmp_path, "init", "--quiet")
    (tmp_path / ".gitignore").write_text((PROJECT_ROOT / ".gitignore").read_text())
    assert _git(tmp_path, "check-ignore", "--quiet", path) == 0
    assert _git(tmp_path, "check-ignore", "--quiet", ".env.example") == 1


def test_the_example_settings_contain_no_secrets():
    text = (PROJECT_ROOT / ".env.example").read_text()
    for name, value in re.findall(r"^([A-Z_]+)=(.*)$", text, re.MULTILINE):
        assert name.lower() in Settings.model_fields, f"{name} is not a real setting"
        if name.endswith(("_API_KEY", "_TOKEN", "ENCRYPTION_KEY")):
            assert value == "", f"{name} must stay empty"


# --- The real start command -------------------------------------------------------------


def _start(tmp_path: Path, **environment: str) -> subprocess.Popen[str]:
    """Run `python run.py` from a clean copy, as Render does, without the local .env."""
    project = tmp_path / "project"
    if not project.exists():
        project.mkdir()
        shutil.copy(PROJECT_ROOT / "run.py", project)
        for folder in ("app", "frontend"):
            shutil.copytree(PROJECT_ROOT / folder, project / folder)
    keep = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "TEMP") if key in os.environ}
    values = {"CHECK_PROVIDERS_ON_STARTUP": "false", "LOG_DIR": str(tmp_path / "logs")}
    return subprocess.Popen(
        [sys.executable, "run.py"],
        cwd=project,
        env={**keep, **values, **environment},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def test_run_py_starts_on_the_platform_port(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    process = _start(
        tmp_path,
        RENDER="true",
        PORT=str(port),
        RENDER_EXTERNAL_HOSTNAME=HOSTNAME,
        WEB_CONCURRENCY="2",
        GATEWAY_ACCESS_TOKEN=TOKEN,
        DATA_DIR=str(tmp_path),
    )
    try:
        for _ in range(100):
            try:
                response = httpx.get(f"http://127.0.0.1:{port}/health", trust_env=False)
                break
            except httpx.TransportError:
                assert process.poll() is None, process.stdout.read()
                time.sleep(0.1)
        assert response.json()["status"] == "ok"
    finally:
        process.terminate()
        output, _ = process.communicate(timeout=15)
    assert f"listening on 0.0.0.0:{port}" in output


def test_run_py_explains_a_missing_token_and_a_bad_setting(tmp_path):
    missing = _start(tmp_path, RENDER="true", DATA_DIR=str(tmp_path), GATEWAY_ACCESS_TOKEN=" ")
    output, _ = missing.communicate(timeout=30)
    assert missing.returncode == 1
    assert "GATEWAY_ACCESS_TOKEN is not set" in output
    assert "Traceback" not in output

    wrong = _start(tmp_path, PORT="abc", DATABASE_URL="mysql://root:hunter2@db/x")
    output, _ = wrong.communicate(timeout=30)
    assert wrong.returncode == 1
    assert "PORT:" in output
    assert "DATABASE_URL:" in output
    assert "hunter2" not in output


def _git(folder: Path, *arguments: str) -> int:
    return subprocess.run(["git", *arguments], cwd=folder, capture_output=True).returncode
