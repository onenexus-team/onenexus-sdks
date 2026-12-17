from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import threading
import urllib.error
import urllib.request
from argparse import Namespace
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from nexusai import OneNexusClient, auth
from nexusai._internal import oauth
from nexusai._internal.session import (
    SavedSession,
    SessionCredentials,
    SessionEndedError,
    SessionFile,
)
from nexusai.cli import build_parser
from nexusai.cli_handlers import handle_login, handle_logout, handle_whoami
from nexusai.config import CAS_BASE_URL, PLATFORM_BASE_URL
from onenexus_sdk_core import default_client_context

ISSUER = "https://cas.example.test"
ACCESS = "access.token.1"
REFRESH = "refresh-1"


def _discovery(**overrides: Any) -> dict[str, Any]:
    document = {
        "issuer": ISSUER,
        "authorization_endpoint": f"{ISSUER}/connect/authorize",
        "token_endpoint": f"{ISSUER}/connect/token",
        "device_authorization_endpoint": f"{ISSUER}/connect/device",
        "revocation_endpoint": f"{ISSUER}/connect/revoke",
        "userinfo_endpoint": f"{ISSUER}/connect/userinfo",
        "code_challenge_methods_supported": ["plain", "S256"],
    }
    document.update(overrides)
    return {key: value for key, value in document.items() if value is not None}


def _tokens(access: str = ACCESS, refresh: str | None = REFRESH, expires_in: int = 3600) -> dict[str, Any]:
    body: dict[str, Any] = {"token_type": "Bearer", "access_token": access, "expires_in": expires_in}
    if refresh is not None:
        body["refresh_token"] = refresh
    return body


CONNECT_TIMEOUT = -1


class FakeCas:
    """Scripted CAS: discovery plus a queue of token endpoint replies."""

    def __init__(self, *, discovery: dict[str, Any] | None = None) -> None:
        self.discovery = discovery or _discovery()
        self.token_replies: list[tuple[int, dict[str, Any]]] = []
        self.device_reply: tuple[int, dict[str, Any]] = (
            200,
            {
                "device_code": "secret-device-code",
                "user_code": "123456789012",
                "verification_uri": f"{ISSUER}/connect/verify",
                "verification_uri_complete": f"{ISSUER}/connect/verify?user_code=123456789012",
                "expires_in": 300,
            },
        )
        self.requests: list[tuple[str, dict[str, list[str]]]] = []
        self.revoked: list[str] = []
        self._lock = threading.Lock()

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        form = parse_qs(request.content.decode()) if request.method == "POST" else {}
        with self._lock:
            self.requests.append((path, form))
            if path == "/.well-known/openid-configuration":
                return httpx.Response(200, json=self.discovery)
            if path == "/connect/token":
                status, body = self.token_replies.pop(0)
                if status == CONNECT_TIMEOUT:
                    raise httpx.ConnectTimeout("timed out", request=request)
                return httpx.Response(status, json=body)
            if path == "/connect/device":
                return httpx.Response(self.device_reply[0], json=self.device_reply[1])
            if path == "/connect/revoke":
                self.revoked.append(form["token"][0])
                return httpx.Response(200)
            if path == "/connect/userinfo":
                if request.headers.get("Authorization") != f"Bearer {ACCESS}" and not request.headers.get(
                    "Authorization", ""
                ).startswith("Bearer access."):
                    return httpx.Response(401)
                return httpx.Response(
                    200,
                    json={"sub": "user-1", "email": "a@example.test", "tid": "tenant-1", "tenant_name": "Acme"},
                )
        return httpx.Response(404)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))

    def token_calls(self) -> list[dict[str, list[str]]]:
        return [form for path, form in self.requests if path == "/connect/token"]


@pytest.fixture
def config_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    root = tmp_path / "config"
    monkeypatch.setattr(auth, "CONFIG_DIR", root)
    monkeypatch.setattr(auth, "TOKEN_FILE", root / "token")
    monkeypatch.setattr(auth, "API_URL_FILE", root / "api_url")
    monkeypatch.setattr(auth, "CAS_URL_FILE", root / "cas_url")
    monkeypatch.setattr(auth, "CREDENTIAL_LOGIN_FILE", root / "credential_login.json")
    monkeypatch.setattr(auth, "SESSION_FILE", root / "session.json")
    for name in ("LEGACY_TOKEN_FILE", "LEGACY_API_URL_FILE", "LEGACY_CAS_URL_FILE"):
        monkeypatch.setattr(auth, name, tmp_path / "legacy" / name)
    for name in ("NEXUSAI_TOKEN", "ONENEXUS_TOKEN", "NEXUSAI_CAS_URL", "ONENEXUS_CAS_URL", "NEXUSAI_API_URL"):
        monkeypatch.delenv(name, raising=False)
    return root


@pytest.fixture
def cas(monkeypatch: pytest.MonkeyPatch) -> FakeCas:
    fake = FakeCas()
    monkeypatch.setattr(auth, "_http_client", fake.client)
    return fake


def _saved(expires_in: timedelta = timedelta(hours=1), *, refresh: str = REFRESH) -> SavedSession:
    return SavedSession(
        issuer=ISSUER,
        method="browser",
        token_endpoint=f"{ISSUER}/connect/token",
        revocation_endpoint=f"{ISSUER}/connect/revoke",
        userinfo_endpoint=f"{ISSUER}/connect/userinfo",
        access_token=ACCESS,
        expires_at=datetime.now(UTC) + expires_in,
        lifetime_seconds=3600,
        refresh_token=refresh,
    )


# ---------------------------------------------------------------- discovery


def test_discovery_rejects_a_different_issuer() -> None:
    fake = FakeCas(discovery=_discovery(issuer="https://evil.example.test"))
    with fake.client() as http, pytest.raises(oauth.SignInError, match="different issuer"):
        oauth.discover(http, ISSUER)


def test_discovery_rejects_a_token_endpoint_on_another_origin() -> None:
    fake = FakeCas(discovery=_discovery(token_endpoint="https://evil.example.test/token"))
    with fake.client() as http, pytest.raises(oauth.SignInError, match="token_endpoint"):
        oauth.discover(http, ISSUER)


def test_discovery_drops_optional_endpoints_on_another_origin() -> None:
    fake = FakeCas(discovery=_discovery(device_authorization_endpoint="https://evil.example.test/device"))
    with fake.client() as http:
        metadata = oauth.discover(http, ISSUER + "/")
    assert metadata.device_authorization_endpoint is None
    assert metadata.revocation_endpoint == f"{ISSUER}/connect/revoke"


# ---------------------------------------------------------------- browser


def _browser(
    fake: FakeCas,
    respond: Callable[[str, dict[str, str]], list[str]],
    **kwargs: Any,
) -> oauth.TokenSet:
    """Run browser_login; `respond` gets the redirect URI and authorize query, returns callback URLs to hit."""
    seen: list[int] = []

    def show(url: str) -> None:
        query = {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}

        def browser() -> None:
            for target in respond(query["redirect_uri"], query):
                try:
                    with urllib.request.urlopen(target, timeout=5) as response:
                        seen.append(response.status)
                except urllib.error.HTTPError as error:
                    seen.append(error.code)

        threading.Thread(target=browser, daemon=True).start()

    with fake.client() as http:
        metadata = oauth.discover(http, ISSUER)
        return oauth.browser_login(metadata, http, show_sign_in_page=show, timeout_seconds=10, **kwargs)


def test_browser_login_ignores_stray_requests_and_sends_the_pkce_verifier() -> None:
    fake = FakeCas()
    fake.token_replies.append((200, _tokens()))
    captured: dict[str, str] = {}

    def respond(redirect: str, query: dict[str, str]) -> list[str]:
        captured.update(query)
        base = redirect.rsplit("/", 1)[0]
        good = {"code": "code-1", "state": query["state"], "iss": ISSUER}
        return [
            f"{base}/favicon.ico",
            f"{redirect}?{urlencode({**good, 'state': 'forged'})}",
            f"{redirect}?{urlencode({**good, 'iss': 'https://evil.example.test'})}",
            f"{redirect}?{urlencode(good)}",
        ]

    tokens = _browser(fake, respond, tenant="tenant-1")

    assert tokens.access_token == ACCESS and tokens.refresh_token == REFRESH
    assert captured["client_id"] == "nexusai-cli"
    assert captured["code_challenge_method"] == "S256"
    assert captured["scope"] == "openid offline_access"
    assert captured["tenant"] == "tenant-1"
    assert captured["redirect_uri"].startswith("http://127.0.0.1:")
    exchange = fake.token_calls()[0]
    assert exchange["grant_type"] == ["authorization_code"]
    assert exchange["code"] == ["code-1"]
    verifier = exchange["code_verifier"][0]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == captured["code_challenge"]


def test_browser_login_reports_access_denied() -> None:
    fake = FakeCas()

    def respond(redirect: str, query: dict[str, str]) -> list[str]:
        reply = {
            "error": "access_denied",
            "error_description": "You have no access to this tenant.\x1b[2J",
            "state": query["state"],
            "iss": ISSUER,
        }
        return [f"{redirect}?{urlencode(reply)}"]

    with pytest.raises(oauth.SignInError, match=r"denied: You have no access to this tenant\.\[2J$"):
        _browser(fake, respond)
    assert fake.token_calls() == []


def test_browser_login_requires_s256() -> None:
    fake = FakeCas(discovery=_discovery(code_challenge_methods_supported=["plain"]))
    with fake.client() as http, pytest.raises(oauth.SignInError, match="S256"):
        oauth.browser_login(oauth.discover(http, ISSUER), http, show_sign_in_page=lambda url: None)


def test_browser_login_requires_a_refresh_token() -> None:
    fake = FakeCas()
    fake.token_replies.append((200, _tokens(refresh=None)))

    def respond(redirect: str, query: dict[str, str]) -> list[str]:
        return [f"{redirect}?{urlencode({'code': 'c', 'state': query['state'], 'iss': ISSUER})}"]

    with pytest.raises(oauth.SignInError, match="no refresh token"):
        _browser(fake, respond)


def test_browser_login_times_out() -> None:
    fake = FakeCas()
    with fake.client() as http, pytest.raises(oauth.SignInError, match="did not finish"):
        oauth.browser_login(
            oauth.discover(http, ISSUER), http, show_sign_in_page=lambda url: None, timeout_seconds=0.6
        )


# ---------------------------------------------------------------- device


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def monotonic(self) -> float:
        return self.now


def _device(fake: FakeCas, clock: FakeTime) -> oauth.TokenSet:
    with fake.client() as http:
        metadata = oauth.discover(http, ISSUER)
        authorization = oauth.start_device_login(metadata, http)
        return oauth.poll_device_login(metadata, http, authorization, sleep=clock.sleep, monotonic=clock.monotonic)


def test_device_login_polls_through_pending_and_slow_down() -> None:
    fake = FakeCas()
    fake.token_replies += [
        (400, {"error": "authorization_pending"}),
        (400, {"error": "slow_down"}),
        (400, {"error": "authorization_pending"}),
        (200, _tokens()),
    ]
    clock = FakeTime()

    tokens = _device(fake, clock)

    assert tokens.refresh_token == REFRESH
    assert clock.sleeps == [5, 5, 10, 10]
    calls = fake.token_calls()
    assert {call["grant_type"][0] for call in calls} == {"urn:ietf:params:oauth:grant-type:device_code"}
    assert {call["device_code"][0] for call in calls} == {"secret-device-code"}


@pytest.mark.parametrize(
    ("error", "message"),
    [("access_denied", "cancelled or denied"), ("expired_token", "expired")],
)
def test_device_login_stops_on_terminal_errors(error: str, message: str) -> None:
    fake = FakeCas()
    fake.token_replies.append((400, {"error": error}))
    with pytest.raises(oauth.SignInError, match=message):
        _device(fake, FakeTime())


def test_device_login_reports_the_reason_cas_gives() -> None:
    fake = FakeCas()
    fake.token_replies.append((400, {"error": "access_denied", "error_description": "Device sign-in is off for this tenant."}))
    with pytest.raises(oauth.SignInError, match="denied: Device sign-in is off for this tenant"):
        _device(fake, FakeTime())


def test_device_login_backs_off_and_keeps_polling_after_network_and_server_errors() -> None:
    fake = FakeCas()
    fake.token_replies += [
        (CONNECT_TIMEOUT, {}),
        (503, {}),
        (429, {}),
        (400, {"error": "authorization_pending"}),
        (200, _tokens()),
    ]
    clock = FakeTime()

    tokens = _device(fake, clock)

    assert tokens.refresh_token == REFRESH
    assert clock.sleeps == [5, 10, 15, 20, 20]


def test_device_login_still_expires_while_cas_is_unreachable() -> None:
    fake = FakeCas()
    fake.device_reply[1]["expires_in"] = 30
    fake.token_replies += [(CONNECT_TIMEOUT, {})] * 10
    with pytest.raises(oauth.SignInError, match="expired"):
        _device(fake, FakeTime())


def test_device_login_gives_up_when_the_code_expires_locally() -> None:
    fake = FakeCas()
    fake.device_reply[1]["expires_in"] = 12
    fake.token_replies += [(400, {"error": "authorization_pending"})] * 5
    with pytest.raises(oauth.SignInError, match="expired"):
        _device(fake, FakeTime())
    assert len(fake.token_calls()) == 2


def test_device_login_rejects_a_verification_page_on_another_origin() -> None:
    fake = FakeCas()
    fake.device_reply[1]["verification_uri"] = "https://evil.example.test/verify"
    with fake.client() as http, pytest.raises(oauth.SignInError, match="not on its own address"):
        oauth.start_device_login(oauth.discover(http, ISSUER), http)


def test_device_login_needs_a_device_endpoint() -> None:
    fake = FakeCas(discovery=_discovery(device_authorization_endpoint=None))
    with fake.client() as http, pytest.raises(oauth.SignInError, match="does not offer device sign-in"):
        oauth.start_device_login(oauth.discover(http, ISSUER), http)


def test_device_prompt_shows_the_code_but_never_the_device_code(config_dir: Path, cas: FakeCas, monkeypatch: pytest.MonkeyPatch) -> None:
    cas.token_replies.append((200, _tokens()))
    monkeypatch.setattr(oauth.time, "sleep", lambda seconds: None)
    stream = io.StringIO()

    session = auth.login_with_device_code(cas_url=ISSUER, api_url="https://api.example.test", stream=stream)

    output = stream.getvalue()
    assert "1234-5678-9012" in output
    assert f"{ISSUER}/connect/verify" in output
    assert "user_code=" not in output
    assert "secret-device-code" not in output
    assert "secret-device-code" not in repr(oauth.DeviceAuthorization("1", "u", 1, 1, "secret-device-code"))
    assert session.method == "device_code"
    assert json.loads((config_dir / "session.json").read_text())["refresh_token"] == REFRESH


# ---------------------------------------------------------------- session


def test_session_file_is_private_and_round_trips(tmp_path: Path) -> None:
    store = SessionFile(tmp_path / "dir" / "session.json")
    store.write(_saved())
    assert (tmp_path / "dir" / "session.json").stat().st_mode & 0o777 == 0o600
    assert store.read() == _saved().__class__.from_json(store.path.read_text())
    store.path.write_text("{}")
    with pytest.raises(ValueError, match="invalid"):
        store.read()


def test_fresh_session_resolves_without_calling_cas(tmp_path: Path) -> None:
    store = SessionFile(tmp_path / "session.json")
    store.write(_saved())
    fake = FakeCas()
    credentials = SessionCredentials(store, http_factory=fake.client)

    token = credentials.resolve_sync(default_client_context())

    assert token.access_token == ACCESS
    assert fake.requests == []


def test_stale_session_refreshes_and_saves_the_rotated_refresh_token(tmp_path: Path) -> None:
    store = SessionFile(tmp_path / "session.json")
    store.write(_saved(timedelta(seconds=10)))
    fake = FakeCas()
    fake.token_replies.append((200, _tokens(access="access.token.2", refresh="refresh-2")))
    credentials = SessionCredentials(store, http_factory=fake.client)

    token = credentials.resolve_sync(default_client_context())

    assert token.access_token == "access.token.2"
    saved = store.read()
    assert saved is not None and saved.refresh_token == "refresh-2"
    assert fake.token_calls()[0]["refresh_token"] == [REFRESH]
    assert fake.token_calls()[0]["client_id"] == ["nexusai-cli"]


def test_async_resolve_refreshes_too(tmp_path: Path) -> None:
    store = SessionFile(tmp_path / "session.json")
    store.write(_saved(timedelta(seconds=-10)))
    fake = FakeCas()
    fake.token_replies.append((200, _tokens(access="access.token.2", refresh="refresh-2")))

    credentials = SessionCredentials(store, http_factory=fake.client)
    token = asyncio.run(credentials.resolve(default_client_context()))

    assert token.access_token == "access.token.2"


def test_refused_token_refreshes_on_the_next_resolve(tmp_path: Path) -> None:
    store = SessionFile(tmp_path / "session.json")
    store.write(_saved(timedelta(minutes=50)))
    fake = FakeCas()
    fake.token_replies.append((200, _tokens(access="access.token.2", refresh="refresh-2")))
    credentials = SessionCredentials(store, http_factory=fake.client)
    refused = credentials.resolve_sync(default_client_context())

    credentials.invalidate(refused)
    token = credentials.resolve_sync(default_client_context())

    assert token.access_token == "access.token.2"
    assert len(fake.token_calls()) == 1
    saved = store.read()
    assert saved is not None and saved.refresh_token == "refresh-2"


def test_invalidate_keeps_a_token_younger_than_ten_seconds(tmp_path: Path) -> None:
    store = SessionFile(tmp_path / "session.json")
    store.write(_saved())
    fake = FakeCas()
    credentials = SessionCredentials(store, http_factory=fake.client)
    token = credentials.resolve_sync(default_client_context())

    credentials.invalidate(token)

    assert credentials.resolve_sync(default_client_context()).access_token == ACCESS
    assert fake.requests == []


def test_invalidate_uses_a_token_another_process_already_refreshed(tmp_path: Path) -> None:
    store = SessionFile(tmp_path / "session.json")
    store.write(_saved(timedelta(minutes=50)))
    fake = FakeCas()
    credentials = SessionCredentials(store, http_factory=fake.client)
    refused = credentials.resolve_sync(default_client_context())
    store.write(replace(_saved(timedelta(minutes=50)), access_token="access.token.other"))

    credentials.invalidate(refused)
    token = credentials.resolve_sync(default_client_context())

    assert token.access_token == "access.token.other"
    assert fake.requests == []


def test_rejected_refresh_ends_the_session(tmp_path: Path) -> None:
    store = SessionFile(tmp_path / "session.json")
    store.write(_saved(timedelta(seconds=-1)))
    fake = FakeCas()
    fake.token_replies.append((400, {"error": "invalid_grant"}))

    with pytest.raises(SessionEndedError, match="nexusai login"):
        SessionCredentials(store, http_factory=fake.client).resolve_sync(default_client_context())
    assert not store.exists()


def test_failed_refresh_keeps_the_session(tmp_path: Path) -> None:
    store = SessionFile(tmp_path / "session.json")
    store.write(_saved(timedelta(seconds=-1)))
    fake = FakeCas()
    fake.token_replies.append((503, {"error": "temporarily_unavailable"}))

    with pytest.raises(oauth.SignInError):
        SessionCredentials(store, http_factory=fake.client).resolve_sync(default_client_context())
    assert store.exists()


def test_concurrent_holders_refresh_once(tmp_path: Path) -> None:
    store_path = tmp_path / "session.json"
    SessionFile(store_path).write(_saved(timedelta(seconds=-1)))
    fake = FakeCas()
    fake.token_replies.append((200, _tokens(access="access.token.2", refresh="refresh-2")))
    results: list[str] = []
    errors: list[BaseException] = []

    def run() -> None:
        try:
            # A separate file object per holder, as separate processes would have.
            credentials = SessionCredentials(SessionFile(store_path), http_factory=fake.client)
            results.append(credentials.resolve_sync(default_client_context()).access_token)
        except BaseException as error:  # noqa: BLE001 - collected for the assertion
            errors.append(error)

    threads = [threading.Thread(target=run) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert results == ["access.token.2"] * 5
    assert len(fake.token_calls()) == 1


# ---------------------------------------------------------------- CLI and client


def _login_args(*argv: str) -> Namespace:
    args = build_parser().parse_args(["login", *argv])
    args.base_url = None
    return args


def test_login_defaults_to_the_browser(config_dir: Path, cas: FakeCas, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    def fake_browser(**kwargs: Any) -> SavedSession:
        calls.append(kwargs)
        auth.session_file().write(_saved())
        return _saved()

    monkeypatch.setattr("nexusai.cli_handlers.login_with_browser", fake_browser)

    result = handle_login(_login_args("--cas-url", ISSUER, "--no-browser", "--port", "8765", "--tenant", "t-1"))

    assert calls[0]["open_browser"] is False and calls[0]["port"] == 8765 and calls[0]["tenant"] == "t-1"
    assert result["authentication_method"] == "browser"
    assert result["claims_verified"] is True
    assert result["tenant_name"] == "Acme"
    assert "refresh" not in json.dumps(result)


def test_login_defaults_to_current_urls_not_saved_ones(
    config_dir: Path, cas: FakeCas, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "api_url").write_text("http://165.245.166.16:30210/")
    (config_dir / "cas_url").write_text("https://cas.onenexus-do.cloud")
    calls: list[dict[str, Any]] = []

    def fake_browser(**kwargs: Any) -> SavedSession:
        calls.append(kwargs)
        return auth._save_session(_saved(), api_url=kwargs["api_url"], cas_url=ISSUER)

    monkeypatch.setattr("nexusai.cli_handlers.login_with_browser", fake_browser)
    monkeypatch.setattr("nexusai.cli_handlers.load_session_credentials", lambda cas_url: auth.load_session_credentials(ISSUER))

    result = handle_login(_login_args())

    assert calls[0]["api_url"] == PLATFORM_BASE_URL
    assert calls[0]["cas_url"] == CAS_BASE_URL
    assert result["api_url"] == PLATFORM_BASE_URL and result["cas_url"] == CAS_BASE_URL


@pytest.mark.parametrize(
    "argv",
    [
        ("--use-device-code", "--client-id", "c"),
        ("--use-device-code", "--no-browser"),
        ("--client-id", "c", "--port", "9000"),
    ],
)
def test_login_rejects_mixed_methods(argv: tuple[str, ...], config_dir: Path, cas: FakeCas) -> None:
    with pytest.raises(ValueError):
        handle_login(_login_args(*argv))


def test_new_login_revokes_the_previous_session_and_drops_an_old_token_file(
    config_dir: Path, cas: FakeCas, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth.session_file().write(_saved())
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "token").write_text("header.e30.sig")
    replacement = _saved(refresh="refresh.new")

    def fake_browser(**kwargs: Any) -> SavedSession:
        return auth._save_session(replacement, api_url=kwargs["api_url"], cas_url=kwargs["cas_url"])

    monkeypatch.setattr("nexusai.cli_handlers.login_with_browser", fake_browser)

    handle_login(_login_args("--cas-url", ISSUER))

    assert cas.revoked == [REFRESH]
    assert auth.session_file().read().refresh_token == "refresh.new"
    assert not (config_dir / "token").exists()


def test_failed_login_keeps_the_previous_session(config_dir: Path, cas: FakeCas, monkeypatch: pytest.MonkeyPatch) -> None:
    auth.session_file().write(_saved())

    def cancelled(**kwargs: Any) -> SavedSession:
        raise oauth.SignInError("CAS sign-in failed: access_denied")

    monkeypatch.setattr("nexusai.cli_handlers.login_with_browser", cancelled)

    with pytest.raises(oauth.SignInError):
        handle_login(_login_args("--cas-url", ISSUER))
    assert cas.revoked == []
    assert auth.session_file().read() is not None


def test_logout_revokes_then_deletes(config_dir: Path, cas: FakeCas) -> None:
    auth.session_file().write(_saved())
    (config_dir / "cas_url").write_text(ISSUER)

    result = handle_logout(Namespace())

    assert result == {"logged_out": True}
    assert cas.revoked == [REFRESH]
    assert not (config_dir / "session.json").exists()


def test_logout_warns_when_revocation_fails(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500)))

    monkeypatch.setattr(auth, "_http_client", broken)
    auth.session_file().write(_saved())

    result = handle_logout(Namespace())

    assert result["logged_out"] is True
    assert "stays valid" in result["warning"]
    assert not (config_dir / "session.json").exists()


def test_whoami_asks_cas_for_a_session(config_dir: Path, cas: FakeCas) -> None:
    auth.session_file().write(_saved())
    result = handle_whoami(Namespace(base_url=None, cas_url=ISSUER))
    assert result["authentication_method"] == "browser"
    assert result["subject"] == "user-1"
    assert result["claims_verified"] is True


def test_session_for_another_cas_is_refused(config_dir: Path) -> None:
    auth.session_file().write(_saved())
    with pytest.raises(ValueError, match="belongs to"):
        auth.load_session_credentials("https://other.example.test")


def test_client_from_saved_login_uses_the_session_and_ignores_static_tokens(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth.session_file().write(_saved())
    (config_dir / "cas_url").write_text(ISSUER)
    (config_dir / "token").write_text("header.e30.sig")
    monkeypatch.setenv("NEXUSAI_TOKEN", "header.e30.sig")

    client = OneNexusClient.from_saved_login()

    assert isinstance(client._credentials, SessionCredentials)
    assert client.token is None


def test_client_from_saved_login_ignores_a_static_token_alone(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "token").write_text("header.e30.sig")
    monkeypatch.setenv("NEXUSAI_TOKEN", "header.e30.sig")

    with pytest.raises(ValueError, match="nexusai login"):
        OneNexusClient.from_saved_login()


def test_client_from_saved_login_without_any_login(config_dir: Path) -> None:
    with pytest.raises(ValueError, match="nexusai login"):
        OneNexusClient.from_saved_login()
