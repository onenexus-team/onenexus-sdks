from __future__ import annotations

import asyncio
import gc
import threading
import time
import urllib.parse
import warnings
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest

from helpers import MockOidc, StaticCredentials, rsa_private_key_pem
from onenexus_sdk_core import (
    IDEMPOTENCY_KEY_HEADER,
    AccessToken,
    AuthenticationError,
    ClientContext,
    PrivateKeyJwtCredentials,
    RetryConfig,
    SystemClock,
    TokenGrantCredentials,
    UnauthenticatedError,
    UnavailableError,
    WorkloadIdentityFileCredentials,
    parse_platform_error,
    validate_idempotency_key,
)
from onenexus_sdk_core.credentials import _oidc
from onenexus_sdk_core.http.transport import _retry_delay, parse_retry_after, send_authorized

_STALE = AccessToken("stale", datetime(2020, 1, 1, tzinfo=UTC))


def _discovery_response(issuer: str, token_endpoint: str | None = None) -> httpx.Response:
    return httpx.Response(
        200,
        json={"issuer": issuer, "token_endpoint": token_endpoint or f"{issuer}/token"},
    )


def _oidc_transport(
    issuer: str,
    on_token: Callable[[httpx.Request], httpx.Response],
) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/.well-known/openid-configuration"):
            return _discovery_response(issuer)
        return on_token(request)

    return httpx.MockTransport(handle)


async def _no_sleep(_: float) -> None:
    return None


async def _send(
    handler: Callable[[httpx.Request], httpx.Response] | httpx.AsyncBaseTransport,
    *,
    method: str = "GET",
    url: str = "https://api.test/op",
    headers: dict[str, str] | None = None,
    creds: StaticCredentials | None = None,
    context: ClientContext | None = None,
    retry: RetryConfig | None = None,
    request_timeout: float | None = 30.0,
    sleep: Any = _no_sleep,
) -> httpx.Response:
    transport = (
        handler if isinstance(handler, httpx.AsyncBaseTransport) else httpx.MockTransport(handler)
    )
    async with httpx.AsyncClient(transport=transport, base_url="https://api.test") as http:
        return await send_authorized(
            http,
            creds or StaticCredentials(),
            context or ClientContext(),
            retry or RetryConfig(limit=2, base_delay=timedelta(0)),
            method=method,
            url=url,
            headers=headers,
            timeout=request_timeout,
            sleep=sleep,
        )


class SlowSingleFlightTransport(httpx.AsyncBaseTransport):
    def __init__(self, *, fail: bool = False) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.token_calls = 0
        self._fail = fail

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/.well-known/openid-configuration"):
            return _discovery_response("https://auth.singleflight.test")
        self.token_calls += 1
        self.started.set()
        await self.release.wait()
        if self._fail:
            return httpx.Response(401, json={"error": "invalid_grant"})
        return httpx.Response(
            200, json={"access_token": "shared-at", "token_type": "Bearer", "expires_in": 3600}
        )


async def test_single_flight_caller_cancellation_preserves_shared_refresh() -> None:
    transport = SlowSingleFlightTransport()
    creds = TokenGrantCredentials(
        token=_STALE,
        refresh_token="rt-1",
        issuer="https://auth.singleflight.test",
        client_id="client-1",
        transport=transport,
    )
    ctx = ClientContext()
    caller_a = asyncio.create_task(creds.resolve(ctx))
    caller_b = asyncio.create_task(creds.resolve(ctx))
    await transport.started.wait()

    caller_a.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller_a

    transport.release.set()
    assert (await caller_b).access_token == "shared-at"
    assert transport.token_calls == 1


async def test_abandoned_failed_refresh_emits_no_unhandled_task_exception() -> None:
    loop = asyncio.get_running_loop()
    unhandled: list[dict[str, object]] = []
    previous_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, ctx: unhandled.append(ctx))
    try:
        transport = SlowSingleFlightTransport(fail=True)
        creds = TokenGrantCredentials(
            token=_STALE,
            refresh_token="rt-1",
            issuer="https://auth.singleflight.test",
            client_id="client-1",
            transport=transport,
        )
        caller = asyncio.create_task(creds.resolve(ClientContext()))
        await transport.started.wait()
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller

        transport.release.set()
        await asyncio.sleep(0.02)
        gc.collect()
        await asyncio.sleep(0)
    finally:
        loop.set_exception_handler(previous_handler)
    assert unhandled == []


async def test_discovery_recovers_after_transient_failure() -> None:
    discovery_calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal discovery_calls
        if request.url.path.endswith("/.well-known/openid-configuration"):
            discovery_calls += 1
            return (
                httpx.Response(503, text="down")
                if discovery_calls == 1
                else _discovery_response("https://auth.recover.test")
            )
        return httpx.Response(
            200, json={"access_token": "recovered-at", "token_type": "Bearer", "expires_in": 3600}
        )

    creds = PrivateKeyJwtCredentials(
        issuer="https://auth.recover.test",
        client_id="svc",
        signing_key=rsa_private_key_pem(),
        signing_key_id="kid-1",
        transport=httpx.MockTransport(handle),
    )
    with pytest.raises(httpx.HTTPStatusError):
        await creds.resolve(ClientContext())

    assert (await creds.resolve(ClientContext())).access_token == "recovered-at"
    assert discovery_calls == 2


def test_credentials_reusable_across_multiple_asyncio_run_loops() -> None:
    mock = MockOidc(issuer="https://auth.multiloop.test")
    mock.queue_token(access_token="loop-1-at", expires_in=3600)
    mock.queue_token(access_token="loop-2-at", expires_in=3600)

    clock_now = [datetime(2026, 6, 1, 12, 0, tzinfo=UTC)]
    context = ClientContext(clock=SystemClock(now=lambda: clock_now[0]))
    creds = PrivateKeyJwtCredentials(
        issuer=mock.issuer,
        client_id="svc",
        signing_key=rsa_private_key_pem(),
        signing_key_id="kid-1",
        transport=mock.transport(),
    )

    assert asyncio.run(creds.resolve(context)).access_token == "loop-1-at"
    clock_now[0] += timedelta(hours=2)
    assert asyncio.run(creds.resolve(context)).access_token == "loop-2-at"
    assert len(mock.token_requests) == 2


async def test_sync_and_async_refresh_are_mutually_exclusive() -> None:
    sync_entered = threading.Event()
    release_sync = threading.Event()
    token_calls = 0

    def on_sync_token(_req: httpx.Request) -> httpx.Response:
        nonlocal token_calls
        token_calls += 1
        sync_entered.set()
        release_sync.wait(timeout=5.0)
        return httpx.Response(
            200, json={"access_token": "from-sync", "token_type": "Bearer", "expires_in": 3600}
        )

    def fail_async(_req: httpx.Request) -> httpx.Response:
        raise AssertionError("async refresh should observe the token cached by sync refresh")

    creds = TokenGrantCredentials(
        token=_STALE,
        refresh_token="rt-1",
        issuer="https://auth.mutex.test",
        client_id="client-1",
        transport=httpx.MockTransport(fail_async),
        sync_transport=_oidc_transport("https://auth.mutex.test", on_sync_token),
    )
    context = ClientContext()
    sync_result: list[AccessToken] = []
    worker = threading.Thread(target=lambda: sync_result.append(creds.resolve_sync(context)))
    worker.start()
    assert sync_entered.wait(timeout=2.0)

    async_task = asyncio.create_task(creds.resolve(context))
    await asyncio.sleep(0.02)
    release_sync.set()
    async_token = await async_task
    worker.join(timeout=2.0)

    assert token_calls == 1
    assert sync_result[0].access_token == "from-sync"
    assert async_token.access_token == "from-sync"


@pytest.mark.parametrize(
    ("status", "body", "is_json"),
    [
        (400, {"error": "INVALID_GRANT", "error_description": "expired"}, True),
        (400, {"error": "invalid_client"}, True),
        (400, "Bad Request HTML", False),
        (403, "Forbidden HTML", False),
    ],
)
async def test_oauth_400_and_non_json_403_map_to_authentication_error(
    status: int, body: object, is_json: bool
) -> None:
    def on_token(_req: httpx.Request) -> httpx.Response:
        if is_json:
            return httpx.Response(status, json=body)
        return httpx.Response(status, text=str(body), headers={"content-type": "text/html"})

    creds = TokenGrantCredentials(
        token=_STALE,
        refresh_token="rt",
        issuer="https://auth.err.test",
        client_id="cid",
        transport=_oidc_transport("https://auth.err.test", on_token),
    )
    with pytest.raises(AuthenticationError):
        await creds.resolve(ClientContext())


@pytest.mark.parametrize(
    "bad",
    [
        {"access_token": "at", "expires_in": True},
        {"access_token": "at", "expires_in": 0},
        {"access_token": "at", "expires_in": -10},
        {"access_token": "at", "token_type": "MAC"},
        {"access_token": "at", "token_type": None},
        {"access_token": "", "expires_in": 3600},
    ],
)
async def test_token_grant_strict_validation_and_atomic_state_preservation(
    bad: dict[str, object],
) -> None:
    payload = {
        "refresh_token": "rotated-must-not-commit",
        "id_token": "id-must-not-commit",
        "scope": "mutated",
        **bad,
    }
    creds = TokenGrantCredentials(
        token=AccessToken("seed-at", datetime(2020, 1, 1, tzinfo=UTC)),
        refresh_token="original-rt",
        id_token="original-id",
        scopes=("read",),
        issuer="https://auth.val.test",
        client_id="cid",
        transport=_oidc_transport(
            "https://auth.val.test", lambda _r: httpx.Response(200, json=payload)
        ),
    )
    with pytest.raises(AuthenticationError):
        await creds.resolve(ClientContext())
    assert creds.id_token == "original-id"
    assert creds.scopes == ("read",)
    assert creds._cached.access_token == "seed-at"


async def test_token_grant_null_clears_fields_and_omitted_carries_forward() -> None:
    responses = [
        {"access_token": "at-1", "token_type": "Bearer", "expires_in": 60},
        {
            "access_token": "at-2",
            "token_type": "Bearer",
            "expires_in": 60,
            "refresh_token": None,
            "id_token": None,
            "scope": None,
        },
    ]
    now = [datetime(2026, 6, 1, 12, 0, tzinfo=UTC)]
    context = ClientContext(clock=SystemClock(now=lambda: now[0]))
    creds = TokenGrantCredentials(
        token=AccessToken("seed", now[0] - timedelta(seconds=10)),
        refresh_token="rt-initial",
        id_token="id-initial",
        scopes=("s1", "s2"),
        issuer="https://auth.null.test",
        client_id="cid",
        transport=_oidc_transport(
            "https://auth.null.test", lambda _r: httpx.Response(200, json=responses.pop(0))
        ),
    )

    assert (await creds.resolve(context)).access_token == "at-1"
    assert creds.id_token == "id-initial"
    assert creds.scopes == ("s1", "s2")

    now[0] += timedelta(seconds=61)
    assert (await creds.resolve(context)).access_token == "at-2"
    assert creds.id_token is None
    assert creds.scopes == ()


async def test_short_lived_token_clamps_leeway_to_half_lifetime() -> None:
    mock = MockOidc(issuer="https://auth.short.test")
    mock.queue_token(access_token="short-at", expires_in=10)

    now = [datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)]
    context = ClientContext(
        clock=SystemClock(now=lambda: now[0]),
        refresh_leeway=timedelta(seconds=30),
    )
    creds = PrivateKeyJwtCredentials(
        issuer=mock.issuer,
        client_id="svc",
        signing_key=rsa_private_key_pem(),
        signing_key_id="kid-1",
        transport=mock.transport(),
    )

    first = await creds.resolve(context)
    now[0] += timedelta(seconds=3)
    assert (await creds.resolve(context)) is first
    assert len(mock.token_requests) == 1


async def test_date_header_on_rejected_oidc_exchange_corrects_next_assertion_clock() -> None:
    server_time = datetime(2026, 6, 1, 12, 10, 0, tzinfo=UTC)
    local_time = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)
    assertions: list[dict[str, object]] = []

    def on_token(request: httpx.Request) -> httpx.Response:
        form = dict(urllib.parse.parse_qsl(request.content.decode()))
        assertions.append(jwt.decode(form["client_assertion"], options={"verify_signature": False}))
        if len(assertions) == 1:
            return httpx.Response(
                401,
                json={"error": "invalid_client"},
                headers={"Date": format_datetime(server_time, usegmt=True)},
            )
        return httpx.Response(
            200, json={"access_token": "after-skew", "token_type": "Bearer", "expires_in": 3600}
        )

    context = ClientContext(clock=SystemClock(now=lambda: local_time))
    creds = PrivateKeyJwtCredentials(
        issuer="https://auth.skew.test",
        client_id="svc",
        signing_key=rsa_private_key_pem(),
        signing_key_id="kid-1",
        transport=_oidc_transport("https://auth.skew.test", on_token),
    )

    with pytest.raises(AuthenticationError):
        await creds.resolve(context)

    assert (await creds.resolve(context)).access_token == "after-skew"
    assert assertions[0]["iat"] == int(local_time.timestamp())
    assert assertions[1]["iat"] == int(server_time.timestamp())
    assert assertions[1]["nbf"] == int(server_time.timestamp())
    assert assertions[1]["exp"] == int((server_time + timedelta(minutes=5)).timestamp())


async def test_workload_identity_rejects_empty_file_and_mismatched_discovery_issuer(
    tmp_path: Path,
) -> None:
    empty_file = tmp_path / "empty-token"
    empty_file.write_text("   \n", encoding="utf-8")
    creds = WorkloadIdentityFileCredentials(
        issuer="https://auth.wif.test",
        token_path=str(empty_file),
        transport=httpx.MockTransport(lambda _r: _discovery_response("https://auth.wif.test")),
    )
    with pytest.raises(AuthenticationError, match="empty"):
        await creds.resolve(ClientContext())

    token_file = tmp_path / "valid-token"
    token_file.write_text("jwt-subject-token", encoding="utf-8")
    mismatch_creds = WorkloadIdentityFileCredentials(
        issuer="https://auth.wif.test",
        token_path=str(token_file),
        transport=httpx.MockTransport(lambda _r: _discovery_response("https://auth.evil.test")),
    )
    with pytest.raises(AuthenticationError, match="issuer mismatch"):
        await mismatch_creds.resolve(ClientContext())


def test_retry_delay_clamps_before_full_jitter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("onenexus_sdk_core.http.transport.random.random", lambda: 0.5)
    retry = RetryConfig(
        limit=5, base_delay=timedelta(seconds=1), backoff_limit=timedelta(seconds=4)
    )
    assert _retry_delay(4, retry) == 2.0


async def test_retry_after_delta_date_and_exceeding_backoff_limit() -> None:
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)
    assert parse_retry_after("3", now) == 3.0
    assert parse_retry_after(format_datetime(now + timedelta(seconds=4), usegmt=True), now) == 4.0
    assert parse_retry_after("-5", now) is None

    slept: list[float] = []

    async def record_sleep(seconds: float) -> None:
        slept.append(seconds)

    responses = [
        httpx.Response(429, headers={"Retry-After": "2"}, json={"code": "resource_exhausted"}),
        httpx.Response(200, json={"ok": True}),
    ]
    ctx = ClientContext(clock=SystemClock(now=lambda: now))
    retry = RetryConfig(limit=2, backoff_limit=timedelta(seconds=5))
    resp = await _send(lambda _r: responses.pop(0), context=ctx, retry=retry, sleep=record_sleep)
    assert resp.status_code == 200
    assert slept == [2.0]

    calls = 0

    def too_long(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            429,
            headers={"Retry-After": "60"},
            json={"code": "resource_exhausted", "detail": "slow down"},
        )

    slept.clear()
    with pytest.raises(Exception, match="slow down"):
        await _send(too_long, context=ctx, retry=retry, sleep=record_sleep)
    assert calls == 1
    assert slept == []


async def test_401_does_not_retry_when_resolved_token_is_unchanged() -> None:
    calls = 0

    def handle(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            401,
            json={"code": "unauthenticated", "detail": "revoked"},
            headers={"content-type": "application/problem+json"},
        )

    creds = StaticCredentials("same-token")
    with pytest.raises(UnauthenticatedError, match="revoked"):
        await _send(handle, method="POST", creds=creds)
    assert calls == 1
    assert creds.resolve_calls == 2


async def test_transport_error_retry_matrix() -> None:
    connect_calls = 0

    def fail_connect_once(request: httpx.Request) -> httpx.Response:
        nonlocal connect_calls
        connect_calls += 1
        if connect_calls == 1:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(200, json={"ok": True})

    assert (await _send(fail_connect_once, method="POST")).status_code == 200
    assert connect_calls == 2

    unkeyed_calls = 0

    def fail_read_timeout(request: httpx.Request) -> httpx.Response:
        nonlocal unkeyed_calls
        unkeyed_calls += 1
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(httpx.ReadTimeout):
        await _send(fail_read_timeout, method="POST")
    assert unkeyed_calls == 1

    for method, headers in (
        ("GET", None),
        ("POST", {IDEMPOTENCY_KEY_HEADER: "key-1234567890abcdef"}),
    ):
        attempts = 0

        def fail_once(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise httpx.ReadTimeout("timed out", request=request)
            return httpx.Response(200, json={"ok": True})

        assert (await _send(fail_once, method=method, headers=headers)).status_code == 200
        assert attempts == 2


async def test_logical_timeout_bounds_entire_request() -> None:
    class SlowTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(0.5)
            return httpx.Response(200)

    started = time.monotonic()
    with pytest.raises(TimeoutError):
        await _send(SlowTransport(), request_timeout=0.05)
    assert time.monotonic() - started < 0.4


async def test_invalid_idempotency_key_fails_before_credentials_or_network() -> None:
    creds = StaticCredentials()
    called = False

    def handle(_req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200)

    with pytest.raises(ValueError, match=IDEMPOTENCY_KEY_HEADER):
        validate_idempotency_key("short")
    with pytest.raises(ValueError, match=IDEMPOTENCY_KEY_HEADER):
        await _send(
            handle,
            method="POST",
            creds=creds,
            headers={IDEMPOTENCY_KEY_HEADER: "bad key with spaces"},
        )
    assert creds.resolve_calls == 0
    assert called is False


def test_parse_platform_error_handles_502_504_case_insensitive_code_and_html() -> None:
    for status in (502, 503, 504):
        err = parse_platform_error(
            httpx.Response(
                status,
                text="<html>gateway</html>",
                headers={"content-type": "text/html"},
            )
        )
        assert isinstance(err, UnavailableError)
        assert err.status == status

    problem = parse_platform_error(
        httpx.Response(
            400,
            json={
                "type": "https://errors.onenexus.cloud/invalid",
                "title": "Bad Input",
                "code": "INVALID_ARGUMENT",
                "detail": "email is invalid",
                "instance": "/api/CreateUser",
                "requestId": "req-42",
                "errors": {"email": ["invalid", 123], "name": "required"},
            },
            headers={"content-type": "application/problem+json; charset=utf-8"},
        )
    )
    assert problem.problem_type == "https://errors.onenexus.cloud/invalid"
    assert problem.title == "Bad Input"
    assert problem.instance == "/api/CreateUser"
    assert problem.request_id == "req-42"
    assert problem.field_errors == {"email": ["invalid"], "name": ["required"]}


async def test_kiota_adapter_pinned_token_overrides_defaults_and_keeps_extensions() -> None:
    from kiota_abstractions.method import Method
    from kiota_abstractions.request_information import RequestInformation
    from kiota_abstractions.request_option import RequestOption
    from opentelemetry import trace

    from onenexus_sdk_core import PinnedTokenOption, create_kiota_request_adapter

    class MarkerOption(RequestOption):
        @staticmethod
        def get_key() -> str:
            return "test.marker"

    observed: list[tuple[str | None, dict[str, object]]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        observed.append((request.headers.get("authorization"), dict(request.extensions)))
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(
        base_url="https://api.test",
        auth=httpx.BasicAuth("basic-user", "basic-pass"),
        headers={"authorization": "Bearer default-shared"},
        transport=httpx.MockTransport(handle),
    ) as shared_http:
        adapter = create_kiota_request_adapter(
            base_url="https://api.test",
            credentials=StaticCredentials("at-resolved"),
            http_client=shared_http,
            retry=RetryConfig(limit=0),
        )
        tracer = trace.get_tracer(__name__)

        # 1. Normal call overrides shared client default Authorization and client auth=.
        req1 = RequestInformation(Method.GET, "https://api.test/ping")
        marker = MarkerOption()
        req1.add_request_options([marker])
        with tracer.start_as_current_span("t1") as span:
            await adapter.get_http_response_message(req1, span)

        # 2. PinnedTokenOption always wins over client defaults, auth=, and explicit headers.
        req2 = RequestInformation(Method.POST, "https://api.test/routed")
        req2.headers.try_add("Authorization", "Bearer stale-explicit")
        pinned = PinnedTokenOption(AccessToken("at-pinned", datetime(2030, 1, 1, tzinfo=UTC)))
        req2.add_request_options([pinned])
        with tracer.start_as_current_span("t2") as span:
            await adapter.get_http_response_message(req2, span)

        # 3. Explicit RequestInformation Authorization is preserved over client auth=.
        req3 = RequestInformation(Method.GET, "https://api.test/explicit")
        req3.headers.try_add("Authorization", "Bearer caller-explicit")
        with tracer.start_as_current_span("t3") as span:
            await adapter.get_http_response_message(req3, span)

        # 4. Direct send_authorized also disables inherited client auth=.
        await send_authorized(
            shared_http,
            StaticCredentials("at-direct"),
            ClientContext(),
            RetryConfig(limit=0),
            method="GET",
            url="https://api.test/direct",
        )

    assert [auth for auth, _ in observed] == [
        "Bearer at-resolved",
        "Bearer at-pinned",
        "Bearer caller-explicit",
        "Bearer at-direct",
    ]
    assert "kiota_request_options" in observed[0][1]
    assert observed[0][1]["kiota_request_options"]["test.marker"] is marker  # type: ignore[index]


async def test_kiota_adapter_enforces_allowed_hosts_for_pinned_and_unpinned_tokens() -> None:
    from kiota_abstractions.method import Method
    from kiota_abstractions.request_information import RequestInformation
    from opentelemetry import trace

    from onenexus_sdk_core import PinnedTokenOption, create_kiota_request_adapter

    observed: list[tuple[str, str | None]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        observed.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(
        base_url="https://api.allowed.test",
        auth=httpx.BasicAuth("basic-user", "basic-pass"),
        headers={"Authorization": "Bearer default-shared"},
        transport=httpx.MockTransport(handle),
    ) as http_client:
        adapter = create_kiota_request_adapter(
            base_url="https://api.allowed.test",
            credentials=StaticCredentials("at-secret"),
            http_client=http_client,
            allowed_hosts=["api.allowed.test"],
            retry=RetryConfig(limit=0),
        )
        tracer = trace.get_tracer(__name__)

        # Routed/pinned call targeting an excluded host fails before sending any request.
        routed = RequestInformation(Method.POST, "https://other.blocked.test/api/AssumeS3Role")
        routed.add_request_options(
            [PinnedTokenOption(AccessToken("at-pinned", datetime(2030, 1, 1, tzinfo=UTC)))]
        )
        with tracer.start_as_current_span("blocked-pinned") as span:
            with pytest.raises(ValueError, match="allowed_hosts"):
                await adapter.get_http_response_message(routed, span)
        assert observed == []

        # Non-pinned call targeting an excluded host leaks neither SDK token nor shared client auth.
        unpinned = RequestInformation(Method.GET, "https://other.blocked.test/public")
        with tracer.start_as_current_span("blocked-unpinned") as span:
            await adapter.get_http_response_message(unpinned, span)

        # Allowed host receives the SDK bearer token.
        allowed = RequestInformation(Method.GET, "https://api.allowed.test/private")
        with tracer.start_as_current_span("allowed-unpinned") as span:
            await adapter.get_http_response_message(allowed, span)

        assert observed == [
            ("https://other.blocked.test/public", None),
            ("https://api.allowed.test/private", "Bearer at-secret"),
        ]


async def test_discovered_token_endpoint_preserves_trailing_slash_and_query() -> None:
    from onenexus_sdk_core.credentials._oidc import ServerMetadata

    for token_endpoint in (
        "https://auth.example/oauth/token/",
        "https://auth.example/oauth/token?tenant=acme/",
    ):
        meta = ServerMetadata.from_document(
            {"issuer": "https://auth.example/", "token_endpoint": token_endpoint},
            expected_issuer="https://auth.example",
        )
        assert meta.token_endpoint == token_endpoint


async def test_token_cache_works_with_eager_task_factory() -> None:
    from onenexus_sdk_core.credentials._oidc import TokenCache

    eager_task_factory = getattr(asyncio, "eager_task_factory", None)
    if eager_task_factory is None:
        pytest.skip("asyncio.eager_task_factory requires Python 3.12+")

    loop = asyncio.get_running_loop()
    previous = loop.get_task_factory()
    loop.set_task_factory(eager_task_factory)
    try:
        cache = TokenCache()
        clock = SystemClock()
        calls = 0

        async def refresh() -> tuple[AccessToken, timedelta]:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.01)
            token = AccessToken("at-eager", clock.server_now() + timedelta(hours=1))
            return token, timedelta(hours=1)

        first, second = await asyncio.gather(
            cache.get_or_refresh(clock, timedelta(seconds=30), refresh),
            cache.get_or_refresh(clock, timedelta(seconds=30), refresh),
        )
        assert first.access_token == "at-eager"
        assert second.access_token == "at-eager"
        assert calls == 1
    finally:
        loop.set_task_factory(previous)


async def test_resolve_sync_on_active_refresh_loop_raises_without_deadlock() -> None:
    from onenexus_sdk_core.credentials._oidc import TokenCache

    cache = TokenCache()
    clock = SystemClock()
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_async_refresh() -> tuple[AccessToken, timedelta]:
        started.set()
        await release.wait()
        return AccessToken("at-async", clock.server_now() + timedelta(hours=1)), timedelta(hours=1)

    task = asyncio.create_task(
        cache.get_or_refresh(clock, timedelta(seconds=30), slow_async_refresh)
    )
    await started.wait()

    with pytest.raises(RuntimeError, match="resolve_sync"):
        cache.get_or_refresh_sync(
            clock,
            timedelta(seconds=30),
            lambda: (
                AccessToken("at-sync", clock.server_now() + timedelta(hours=1)),
                timedelta(hours=1),
            ),
        )

    release.set()
    token = await task
    assert token.access_token == "at-async"


async def test_shared_oidc_refresh_is_bounded_by_sdk_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from onenexus_sdk_core import OneNexusSdk
    from onenexus_sdk_core.credentials._oidc import ServerMetadata

    class HangingTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(0.5)
            return httpx.Response(200, json={"access_token": "late", "expires_in": 3600})

    async with httpx.AsyncClient(transport=HangingTransport(), timeout=None) as custom_http:
        async with OneNexusSdk(
            endpoints={"cas": "https://auth.slow.test"},
            http_client=custom_http,
            timeout=0.05,
        ) as sdk:
            creds = sdk.create_token_grant_credentials(
                token=_STALE,
                refresh_token="rt-1",
                client_id="client-1",
            )
            started = time.monotonic()
            with pytest.raises(TimeoutError):
                await creds.resolve(sdk.create_client_context())
            assert time.monotonic() - started < 0.4

    # Workload identity file read is also inside the shared refresh timeout.
    token_file = tmp_path / "token"
    token_file.write_text("projected-jwt", encoding="utf-8")
    read_calls = 0

    async with OneNexusSdk(
        endpoints={"cas": "https://auth.wif-slow.test"},
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(200, json={"access_token": "wif-ok", "expires_in": 3600})
            )
        ),
        timeout=0.02,
    ) as sdk:
        wi = sdk.create_workload_identity_credentials(
            token_path=str(token_file),
            server_metadata=ServerMetadata(
                issuer="https://auth.wif-slow.test",
                token_endpoint="https://auth.wif-slow.test/oauth/token",
            ),
        )

        def slow_then_fast_read() -> str:
            nonlocal read_calls
            read_calls += 1
            if read_calls == 1:
                time.sleep(0.25)
            return "projected-jwt"

        monkeypatch.setattr(wi, "_read_identity_token", slow_then_fast_read)
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            await wi.resolve(sdk.create_client_context())
        assert time.monotonic() - started < 0.18
        # A subsequent call is not stuck behind the timed-out refresh and succeeds.
        assert (await wi.resolve(sdk.create_client_context())).access_token == "wif-ok"


def test_refresh_lock_timeout_exits_asyncio_run_without_blocking_executor() -> None:
    from onenexus_sdk_core.credentials._oidc import TokenCache

    cache = TokenCache()
    clock = SystemClock()
    sync_started = threading.Event()
    release_sync = threading.Event()
    sync_error: list[BaseException] = []

    def slow_sync_refresh() -> tuple[AccessToken, timedelta]:
        sync_started.set()
        release_sync.wait(timeout=2.0)
        raise RuntimeError("sync refresh aborted")

    def run_sync() -> None:
        try:
            cache.get_or_refresh_sync(clock, timedelta(seconds=30), slow_sync_refresh)
        except RuntimeError as exc:
            sync_error.append(exc)

    blocker = threading.Thread(target=run_sync)
    blocker.start()
    assert sync_started.wait(timeout=1.0)
    try:
        # Repeated asyncio.run() calls must time out AND exit immediately without
        # waiting for the sync thread (proving no default executor worker is blocked).
        for _ in range(3):
            started = time.monotonic()
            with pytest.raises(TimeoutError):
                asyncio.run(
                    cache.get_or_refresh(
                        clock,
                        timedelta(seconds=30),
                        lambda: asyncio.sleep(0, result=(_STALE, timedelta(hours=1))),
                        timeout=0.02,
                    )
                )
            assert time.monotonic() - started < 0.15
            assert blocker.is_alive()
    finally:
        release_sync.set()
        blocker.join(timeout=2.0)

    assert len(sync_error) == 1

    async def fresh_after_release() -> tuple[AccessToken, timedelta]:
        return AccessToken("after-lock", clock.server_now() + timedelta(hours=1)), timedelta(
            hours=1
        )

    assert (
        asyncio.run(
            cache.get_or_refresh(clock, timedelta(seconds=30), fresh_after_release, timeout=1.0)
        ).access_token
        == "after-lock"
    )


# Renewal window: a 1-hour token is renewed early once 5 minutes or less are left.

_T0 = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
_LEEWAY = timedelta(seconds=30)
_HOUR = timedelta(hours=1)


def _fake_clock() -> tuple[SystemClock, list[datetime]]:
    now = [_T0]
    return SystemClock(now=lambda: now[0]), now


def _hour_token_with(left: timedelta) -> tuple[_oidc.TokenCache, AccessToken]:
    current = AccessToken("at-current", _T0 + left)
    return _oidc.TokenCache(initial=current, initial_lifetime=_HOUR), current


class _BlockingRefresh:
    """Async refresher that blocks until released, then returns a new 1-hour token."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0

    async def __call__(self) -> tuple[AccessToken, timedelta]:
        self.calls += 1
        self.started.set()
        await self.release.wait()
        return AccessToken("at-renewed", _T0 + _HOUR), _HOUR


def _no_sync_refresh() -> tuple[AccessToken, timedelta]:
    raise AssertionError("no refresh expected")


async def _renewal_settled(cache: _oidc.TokenCache) -> None:
    """Let a background renewal finish and its callbacks run; no real-time wait."""
    for _ in range(200):
        if not cache._in_flight and not cache._refresh_tasks and not cache._refresh_busy:
            return
        await asyncio.sleep(0)
    raise AssertionError("the renewal did not settle")


async def test_async_renewal_runs_in_the_background_while_callers_use_current_token() -> None:
    clock, _ = _fake_clock()
    cache, current = _hour_token_with(timedelta(minutes=4))
    refresh = _BlockingRefresh()

    # The caller that starts the renewal does not wait for it either.
    started = cache.get_or_refresh(clock, _LEEWAY, refresh)
    assert await asyncio.wait_for(started, timeout=5) is current
    await asyncio.wait_for(refresh.started.wait(), timeout=5)

    # Same loop, another loop, and a sync caller in the window do not wait for the renewal.
    assert await cache.get_or_refresh(clock, _LEEWAY, refresh) is current
    other_loop = await asyncio.to_thread(
        lambda: asyncio.run(cache.get_or_refresh(clock, _LEEWAY, refresh))
    )
    assert other_loop is current
    sync = await asyncio.to_thread(cache.get_or_refresh_sync, clock, _LEEWAY, _no_sync_refresh)
    assert sync is current

    refresh.release.set()
    await _renewal_settled(cache)
    assert (await cache.get_or_refresh(clock, _LEEWAY, refresh)).access_token == "at-renewed"
    assert refresh.calls == 1


async def test_failed_renewal_keeps_current_token_and_retries_after_ten_seconds() -> None:
    loop = asyncio.get_running_loop()
    unhandled: list[dict[str, object]] = []
    previous_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, ctx: unhandled.append(ctx))
    clock, now = _fake_clock()
    cache, current = _hour_token_with(timedelta(minutes=4))
    calls = 0

    async def refresh() -> tuple[AccessToken, timedelta]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("token source down")
        return AccessToken("at-renewed", now[0] + _HOUR), _HOUR

    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            assert await cache.get_or_refresh(clock, _LEEWAY, refresh) is current
            await _renewal_settled(cache)
            now[0] += timedelta(seconds=9)
            assert await cache.get_or_refresh(clock, _LEEWAY, refresh) is current
            await _renewal_settled(cache)
            assert calls == 1
            now[0] += timedelta(seconds=1)
            assert await cache.get_or_refresh(clock, _LEEWAY, refresh) is current
            await _renewal_settled(cache)
            assert calls == 2
            assert (await cache.get_or_refresh(clock, _LEEWAY, refresh)).access_token == (
                "at-renewed"
            )
            gc.collect()
            await asyncio.sleep(0)
    finally:
        loop.set_exception_handler(previous_handler)
    assert unhandled == []
    assert caught == []


def test_failed_sync_renewal_keeps_current_token_and_retries_after_ten_seconds() -> None:
    clock, now = _fake_clock()
    cache, current = _hour_token_with(timedelta(minutes=4))
    calls = 0

    def refresh() -> tuple[AccessToken, timedelta]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("token source down")
        return AccessToken("at-renewed", now[0] + _HOUR), _HOUR

    assert cache.get_or_refresh_sync(clock, _LEEWAY, refresh) is current
    now[0] += timedelta(seconds=9)
    assert cache.get_or_refresh_sync(clock, _LEEWAY, refresh) is current
    assert calls == 1
    now[0] += timedelta(seconds=1)
    assert cache.get_or_refresh_sync(clock, _LEEWAY, refresh).access_token == "at-renewed"
    assert calls == 2


async def test_inside_leeway_callers_wait_and_get_the_refresh_error() -> None:
    clock, _ = _fake_clock()
    cache, _current = _hour_token_with(_LEEWAY)
    calls = 0

    def fail() -> tuple[AccessToken, timedelta]:
        nonlocal calls
        calls += 1
        raise AuthenticationError("rejected")

    async def fail_async() -> tuple[AccessToken, timedelta]:
        return fail()

    with pytest.raises(AuthenticationError):
        await cache.get_or_refresh(clock, _LEEWAY, fail_async)
    # A recent failure does not stop callers that have no usable token from refreshing.
    with pytest.raises(AuthenticationError):
        cache.get_or_refresh_sync(clock, _LEEWAY, fail)
    assert calls == 2


@pytest.mark.parametrize(
    ("lifetime", "left", "leeway"),
    [
        # 60 s token: both windows clamp to 30 s, so nothing happens before the leeway.
        (timedelta(seconds=60), timedelta(seconds=31), _LEEWAY),
        # A leeway of 5 minutes or more leaves no renewal window.
        (_HOUR, timedelta(minutes=5, seconds=1), timedelta(minutes=5)),
        (_HOUR, timedelta(minutes=10, seconds=1), timedelta(minutes=10)),
    ],
)
async def test_no_early_renewal_when_leeway_covers_the_window(
    lifetime: timedelta, left: timedelta, leeway: timedelta
) -> None:
    clock, _ = _fake_clock()
    current = AccessToken("at-current", _T0 + left)
    cache = _oidc.TokenCache(initial=current, initial_lifetime=lifetime)

    async def no_refresh() -> tuple[AccessToken, timedelta]:
        raise AssertionError("no refresh expected")

    assert await cache.get_or_refresh(clock, leeway, no_refresh) is current
    assert cache.get_or_refresh_sync(clock, leeway, _no_sync_refresh) is current


async def test_stalled_async_renewal_never_delays_or_fails_a_caller() -> None:
    clock, _ = _fake_clock()
    cache, current = _hour_token_with(timedelta(minutes=4))
    refresh = _BlockingRefresh()

    # A caller with a short deadline gets the current token while the token source hangs.
    async with asyncio.timeout(1):
        assert await cache.get_or_refresh(clock, _LEEWAY, refresh) is current
    await asyncio.wait_for(refresh.started.wait(), timeout=5)
    # Nobody awaits the renewal, so the cache keeps it alive.
    assert len(cache._refresh_tasks) == 1

    refresh.release.set()
    await _renewal_settled(cache)
    assert (await cache.get_or_refresh(clock, _LEEWAY, refresh)).access_token == "at-renewed"
    assert refresh.calls == 1


def test_renewal_still_running_when_its_loop_ends_leaves_the_cache_consistent() -> None:
    clock, _ = _fake_clock()
    cache, current = _hour_token_with(timedelta(minutes=4))

    async def start_renewal() -> AccessToken:
        refresh = _BlockingRefresh()  # never released
        token = await asyncio.wait_for(cache.get_or_refresh(clock, _LEEWAY, refresh), timeout=5)
        await asyncio.wait_for(refresh.started.wait(), timeout=5)
        return token

    # asyncio.run cancels the pending renewal on exit; a cancellation is not a failure.
    assert asyncio.run(start_renewal()) is current
    assert not cache._in_flight and not cache._refresh_busy and not cache._refresh_tasks

    def renew_sync() -> tuple[AccessToken, timedelta]:
        return AccessToken("at-sync", _T0 + _HOUR), _HOUR

    assert cache.get_or_refresh_sync(clock, _LEEWAY, renew_sync).access_token == "at-sync"

