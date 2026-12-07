from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from helpers import ClockCutoffCredentials, MockOidc, StaticCredentials, far_future
from onenexus_sdk_core import (
    IDEMPOTENCY_KEY_HEADER,
    AccessToken,
    AlreadyExistsError,
    AuthenticationError,
    ClientBase,
    ClientContext,
    PlatformError,
    RetryConfig,
    StaleCredentialsError,
    SystemClock,
    TokenGrantCredentials,
    UnauthenticatedError,
)
from onenexus_sdk_core.http.transport import _retry_delay, send_authorized_request


class MockApi:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self._responses: list[httpx.Response] = []

    def queue(self, response: httpx.Response) -> None:
        self._responses.append(response)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._responses.pop(0)


def _client(api: MockApi, credentials: object, **kwargs: object) -> ClientBase:
    http = httpx.AsyncClient(transport=api.transport(), base_url="https://api.test")
    return ClientBase(
        base_url="https://api.test",
        credentials=credentials,  # type: ignore[arg-type]
        http=http,
        retry=RetryConfig(limit=2, base_delay=timedelta(0)),
        **kwargs,  # type: ignore[arg-type]
    )


async def test_sets_authorization_header() -> None:
    api = MockApi()
    api.queue(httpx.Response(200, json={"ok": True}))
    creds = StaticCredentials("at-x")

    async with _client(api, creds) as client:
        await client.request("POST", "/api/Ping", json={})

    assert api.requests[0].headers["authorization"] == "Bearer at-x"


async def test_observes_server_date_into_clock() -> None:
    api = MockApi()
    server_date = datetime.now(UTC) + timedelta(seconds=120)
    api.queue(
        httpx.Response(
            200, json={"ok": True}, headers={"date": format_datetime(server_date)}
        )
    )
    context = ClientContext(clock=SystemClock(), refresh_leeway=timedelta(seconds=30))

    async with _client(api, StaticCredentials(), context=context) as client:
        await client.request("POST", "/api/Ping", json={})

    assert context.clock.server_now() > datetime.now(UTC) + timedelta(seconds=110)


async def test_401_retry_advances_clock_then_succeeds() -> None:
    api = MockApi()
    cutoff = datetime.now(UTC) + timedelta(seconds=60)
    api.queue(
        httpx.Response(
            401,
            json={"code": "unauthenticated"},
            headers={
                "content-type": "application/problem+json",
                "date": format_datetime(cutoff + timedelta(seconds=1)),
            },
        )
    )
    api.queue(httpx.Response(200, json={"ok": True}))
    creds = ClockCutoffCredentials(cutoff)

    async with _client(api, creds) as client:
        response = await client.request("POST", "/api/Op", json={})

    assert response.json() == {"ok": True}
    auth_headers = [r.headers["authorization"] for r in api.requests]
    assert auth_headers == ["Bearer at-stale", "Bearer at-fresh"]
    assert creds.resolve_calls == 2


async def test_retry_limit_is_honored_only_for_replayable_requests() -> None:
    api = MockApi()
    for _ in range(3):
        api.queue(
            httpx.Response(
                503,
                json={"code": "unavailable"},
                headers={"content-type": "application/problem+json"},
            )
        )

    async with _client(api, StaticCredentials()) as client:
        with pytest.raises(PlatformError):
            await client.request(
                "POST",
                "/api/Op",
                json={},
                headers={IDEMPOTENCY_KEY_HEADER: "key-1234567890abcdef"},
            )

    assert len(api.requests) == 3  # original + 2 retries

    unkeyed_api = MockApi()
    unkeyed_api.queue(
        httpx.Response(
            503,
            json={"code": "unavailable"},
            headers={"content-type": "application/problem+json"},
        )
    )
    async with _client(unkeyed_api, StaticCredentials()) as client:
        with pytest.raises(PlatformError):
            await client.request("POST", "/api/Op", json={})

    assert len(unkeyed_api.requests) == 1  # unkeyed POST is not replayable


async def test_redirect_response_raises_platform_error() -> None:
    api = MockApi()
    api.queue(httpx.Response(302, headers={"location": "https://other.test/login"}))

    async with _client(api, StaticCredentials()) as client:
        with pytest.raises(PlatformError) as exc_info:
            await client.request("GET", "/api/Op")

    assert exc_info.value.status == 302
    assert len(api.requests) == 1


async def test_fail_fast_on_stale_credentials() -> None:
    api = MockApi()

    class Stale:
        async def resolve(self, context: ClientContext) -> object:
            raise StaleCredentialsError()

    async with _client(api, Stale()) as client:
        with pytest.raises(StaleCredentialsError):
            await client.request("POST", "/api/Op", json={})

    assert api.requests == []


async def test_fail_fast_on_authentication_error() -> None:
    api = MockApi()

    class Failing:
        async def resolve(self, context: ClientContext) -> object:
            raise AuthenticationError()

    async with _client(api, Failing()) as client:
        with pytest.raises(AuthenticationError):
            await client.request("POST", "/api/Op", json={})

    assert api.requests == []


async def test_problem_json_maps_to_typed_error() -> None:
    api = MockApi()
    api.queue(
        httpx.Response(
            409,
            json={"code": "already_exists", "detail": "exists", "requestId": "trace-1"},
            headers={"content-type": "application/problem+json"},
        )
    )

    async with _client(api, StaticCredentials()) as client:
        with pytest.raises(AlreadyExistsError) as excinfo:
            await client.request("POST", "/api/Op", json={})

    error = excinfo.value
    assert error.code == "already_exists"
    assert error.request_id == "trace-1"
    assert error.detail == "exists"


def test_retry_delay_is_jittered_and_clamped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("onenexus_sdk_core.http.transport.random.random", lambda: 1.0)
    retry = RetryConfig(
        limit=5, base_delay=timedelta(seconds=1), backoff_limit=timedelta(seconds=4)
    )
    assert _retry_delay(1, retry) == 1.0  # 1 * 2**0
    assert _retry_delay(2, retry) == 2.0  # 1 * 2**1
    assert _retry_delay(4, retry) == 4.0  # 1 * 2**3 == 8, clamped to 4


def _unauthenticated() -> httpx.Response:
    return httpx.Response(
        401,
        json={"code": "unauthenticated"},
        headers={"content-type": "application/problem+json"},
    )


def _refreshable(mock: MockOidc) -> TokenGrantCredentials:
    return TokenGrantCredentials(
        token=AccessToken("at-1", far_future()),
        refresh_token="rt",
        issuer=mock.issuer,
        client_id="client",
        transport=mock.transport(),
    )


async def test_401_invalidates_the_token_and_retries_with_a_new_one() -> None:
    mock = MockOidc()
    mock.queue_token(access_token="at-2", expires_in=3600)
    api = MockApi()
    api.queue(_unauthenticated())
    api.queue(httpx.Response(200, json={"ok": True}))

    async with _client(api, _refreshable(mock)) as client:
        response = await client.request("GET", "/api/Op")

    assert response.json() == {"ok": True}
    assert [r.headers["authorization"] for r in api.requests] == ["Bearer at-1", "Bearer at-2"]
    assert len(mock.token_requests) == 1


async def test_second_401_with_the_young_token_is_returned_without_another_refresh() -> None:
    mock = MockOidc()
    mock.queue_token(access_token="at-2", expires_in=3600)
    api = MockApi()
    api.queue(_unauthenticated())
    api.queue(_unauthenticated())
    context = ClientContext()
    creds = _refreshable(mock)

    async with _client(api, creds, context=context) as client:
        with pytest.raises(UnauthenticatedError):
            await client.request("GET", "/api/Op")

    assert [r.headers["authorization"] for r in api.requests] == ["Bearer at-1", "Bearer at-2"]
    assert len(mock.token_requests) == 1
    # The new token is younger than 10 seconds, so its 401 did not invalidate it.
    assert (await creds.resolve(context)).access_token == "at-2"


class _RecordingCredentials(StaticCredentials):
    def __init__(self) -> None:
        super().__init__("at-sent")
        self.invalidated: list[str] = []

    def invalidate(self, token: AccessToken) -> None:
        self.invalidated.append(token.access_token)


@pytest.mark.parametrize(
    ("retry_limit", "allow_401_retry", "pinned", "invalidated"),
    [
        (2, False, None, ["at-sent"]),
        (0, True, None, ["at-sent"]),
        (2, True, "at-pinned", ["at-pinned"]),
        # Kiota's empty sentinel means the request carried no SDK token.
        (2, True, "", []),
    ],
)
async def test_unretried_401_still_invalidates_the_sent_token(
    retry_limit: int, allow_401_retry: bool, pinned: str | None, invalidated: list[str]
) -> None:
    creds = _RecordingCredentials()
    sent: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return _unauthenticated()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        with pytest.raises(UnauthenticatedError):
            await send_authorized_request(
                http,
                creds,
                ClientContext(),
                RetryConfig(limit=retry_limit, base_delay=timedelta(0)),
                method="GET",
                build_request=lambda token: http.build_request(
                    "GET", "https://api.test/op", headers={"authorization": token.access_token}
                ),
                pinned_token=None if pinned is None else AccessToken(pinned, far_future()),
                allow_401_retry=allow_401_retry,
            )

    assert len(sent) == 1
    assert creds.invalidated == invalidated

