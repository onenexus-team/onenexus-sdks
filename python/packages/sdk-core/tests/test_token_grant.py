from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import NoReturn

import pytest

from helpers import MockOidc, advance_clock, far_future, soon
from onenexus_sdk_core import (
    AccessToken,
    AuthenticationError,
    ClientContext,
    Credentials,
    StaleCredentialsError,
    SystemClock,
    TokenGrantCredentials,
)


def _context() -> ClientContext:
    return ClientContext(clock=SystemClock(), refresh_leeway=timedelta(seconds=30))


def test_token_grant_satisfies_credentials_protocol() -> None:
    creds = TokenGrantCredentials(token=AccessToken("at", far_future()))
    assert isinstance(creds, Credentials)


async def test_returns_live_token_without_network() -> None:
    token = AccessToken("at-live", far_future())
    creds = TokenGrantCredentials(token=token)
    assert await creds.resolve(_context()) is token


def test_resolve_sync_returns_live_token_without_network() -> None:
    token = AccessToken("at-live", far_future())
    creds = TokenGrantCredentials(token=token)
    assert creds.resolve_sync(_context()) is token


async def test_stale_without_refresh_raises() -> None:
    creds = TokenGrantCredentials(token=AccessToken("at-old", soon(-3600)))
    with pytest.raises(StaleCredentialsError):
        await creds.resolve(_context())


def test_resolve_sync_stale_without_refresh_raises() -> None:
    creds = TokenGrantCredentials(token=AccessToken("at-old", soon(-3600)))
    with pytest.raises(StaleCredentialsError):
        creds.resolve_sync(_context())


async def test_refreshes_with_refresh_token_and_rotates() -> None:
    mock = MockOidc()
    mock.queue_token(
        access_token="refreshed-at",
        refresh_token="rotated-rt",
        expires_in=3600,
        scope="platform:read inference:invoke",
    )
    creds = TokenGrantCredentials(
        token=AccessToken("at-soon", soon(1)),
        refresh_token="initial-rt",
        issuer=mock.issuer,
        client_id="onenexus-portal",
        transport=mock.transport(),
    )

    token = await creds.resolve(_context())

    assert token.access_token == "refreshed-at"
    assert creds.scopes == ("platform:read", "inference:invoke")
    assert len(mock.token_requests) == 1
    form = mock.token_requests[0]
    assert form["grant_type"] == "refresh_token"
    assert form["refresh_token"] == "initial-rt"
    assert form["client_id"] == "onenexus-portal"


def test_resolve_sync_refreshes_with_refresh_token_and_rotates() -> None:
    mock = MockOidc()
    mock.queue_token(
        access_token="refreshed-at",
        refresh_token="rotated-rt",
        expires_in=3600,
        scope="platform:read inference:invoke",
    )
    creds = TokenGrantCredentials(
        token=AccessToken("at-soon", soon(1)),
        refresh_token="initial-rt",
        issuer=mock.issuer,
        client_id="onenexus-portal",
        sync_transport=mock.transport(),
    )

    token = creds.resolve_sync(_context())

    assert token.access_token == "refreshed-at"
    assert creds.scopes == ("platform:read", "inference:invoke")
    assert len(mock.token_requests) == 1
    form = mock.token_requests[0]
    assert form["grant_type"] == "refresh_token"
    assert form["refresh_token"] == "initial-rt"
    assert form["client_id"] == "onenexus-portal"


async def test_single_flight_concurrent_refresh() -> None:
    mock = MockOidc()
    mock.queue_token(access_token="single-flight-at", expires_in=3600)
    creds = TokenGrantCredentials(
        token=AccessToken("at-soon", soon(1)),
        refresh_token="rt",
        issuer=mock.issuer,
        client_id="onenexus-portal",
        transport=mock.transport(),
    )

    tokens = await asyncio.gather(*(creds.resolve(_context()) for _ in range(3)))

    assert {t.access_token for t in tokens} == {"single-flight-at"}
    assert len(mock.token_requests) == 1


async def test_refreshes_again_after_clock_advances() -> None:
    mock = MockOidc()
    mock.queue_token(access_token="first-at", refresh_token="rt-2", expires_in=3600)
    mock.queue_token(access_token="second-at", refresh_token="rt-3", expires_in=3600)
    context = _context()
    creds = TokenGrantCredentials(
        token=AccessToken("at-soon", soon(1)),
        refresh_token="rt-1",
        issuer=mock.issuer,
        client_id="onenexus-portal",
        transport=mock.transport(),
    )

    first = await creds.resolve(context)
    advance_clock(context, 3700)
    second = await creds.resolve(context)

    assert first.access_token == "first-at"
    assert second.access_token == "second-at"
    assert mock.token_requests[1]["refresh_token"] == "rt-2"


async def test_refresh_rejection_maps_to_authentication_error() -> None:
    mock = MockOidc()
    mock.queue_error(401, "invalid_grant")
    creds = TokenGrantCredentials(
        token=AccessToken("at-soon", soon(1)),
        refresh_token="revoked-rt",
        issuer=mock.issuer,
        client_id="onenexus-portal",
        transport=mock.transport(),
    )

    with pytest.raises(AuthenticationError):
        await creds.resolve(_context())


def test_resolve_sync_refresh_rejection_maps_to_authentication_error() -> None:
    mock = MockOidc()
    mock.queue_error(401, "invalid_grant")
    creds = TokenGrantCredentials(
        token=AccessToken("at-soon", soon(1)),
        refresh_token="revoked-rt",
        issuer=mock.issuer,
        client_id="onenexus-portal",
        sync_transport=mock.transport(),
    )

    with pytest.raises(AuthenticationError):
        creds.resolve_sync(_context())


async def test_credential_leeway_overrides_context_leeway() -> None:
    token = AccessToken("at", soon(60))
    creds = TokenGrantCredentials(token=token, refresh_leeway=timedelta(seconds=10))
    context = ClientContext(clock=SystemClock(), refresh_leeway=timedelta(seconds=120))
    # 60s of life, credential leeway 10s -> still fresh even though context leeway is 120s.
    assert await creds.resolve(context) is token


async def test_refreshable_token_in_renewal_window_is_renewed() -> None:
    mock = MockOidc()
    mock.queue_token(access_token="renewed-at", expires_in=3600)
    current = AccessToken("at-4min", soon(240))
    creds = TokenGrantCredentials(
        token=current,
        refresh_token="rt",
        issuer=mock.issuer,
        client_id="onenexus-portal",
        transport=mock.transport(),
    )

    # The caller gets the current token while the renewal runs in the background.
    assert await creds.resolve(_context()) is current
    for _ in range(200):
        token = await creds.resolve(_context())
        if token.access_token == "renewed-at":
            break
        await asyncio.sleep(0)
    assert token.access_token == "renewed-at"
    assert len(mock.token_requests) == 1


async def test_non_refreshable_token_in_renewal_window_is_returned_without_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = AccessToken("at-4min", soon(240))
    # A refresh token without client_id cannot be used, so there is nothing to renew with.
    creds = TokenGrantCredentials(token=token, refresh_token="rt", issuer="https://cas.test.invalid")
    attempts: list[ClientContext] = []

    def record_attempt(context: ClientContext) -> NoReturn:
        # A failed renewal is swallowed, so count attempts instead of relying on an error.
        attempts.append(context)
        raise AssertionError("no refresh expected")

    monkeypatch.setattr(creds, "_refresh", record_attempt)
    monkeypatch.setattr(creds, "_refresh_sync", record_attempt)

    assert await creds.resolve(_context()) is token
    assert creds.resolve_sync(_context()) is token
    assert attempts == []


async def test_invalidate_old_token_refreshes_with_the_kept_refresh_token() -> None:
    mock = MockOidc()
    mock.queue_token(access_token="replacement-at", expires_in=3600)
    seed = AccessToken("at-seed", far_future())
    creds = TokenGrantCredentials(
        token=seed,
        refresh_token="kept-rt",
        id_token="kept-id",
        issuer=mock.issuer,
        client_id="onenexus-portal",
        transport=mock.transport(),
    )

    # A token given at construction counts as old.
    creds.invalidate(seed)

    assert creds.id_token == "kept-id"
    assert (await creds.resolve(_context())).access_token == "replacement-at"
    assert mock.token_requests[0]["refresh_token"] == "kept-rt"


async def test_invalidate_ignores_young_and_other_tokens() -> None:
    mock = MockOidc()
    mock.queue_token(access_token="at-2", expires_in=3600)
    mock.queue_token(access_token="at-3", expires_in=3600)
    now = [datetime(2026, 6, 1, 12, 0, tzinfo=UTC)]
    context = ClientContext(clock=SystemClock(now=lambda: now[0]))
    seed = AccessToken("at-seed", far_future())
    creds = TokenGrantCredentials(
        token=seed,
        refresh_token="rt",
        issuer=mock.issuer,
        client_id="onenexus-portal",
        transport=mock.transport(),
    )

    creds.invalidate(AccessToken("at-other", far_future()))
    assert await creds.resolve(context) is seed

    creds.invalidate(seed)
    second = await creds.resolve(context)
    assert second.access_token == "at-2"

    now[0] += timedelta(seconds=9)
    creds.invalidate(second)
    assert await creds.resolve(context) is second

    now[0] += timedelta(seconds=1)
    creds.invalidate(second)
    assert (await creds.resolve(context)).access_token == "at-3"
    assert len(mock.token_requests) == 2


async def test_invalidate_counts_a_token_stored_ahead_of_a_clock_set_back_as_old() -> None:
    mock = MockOidc()
    mock.queue_token(access_token="at-2", expires_in=3600)
    mock.queue_token(access_token="at-3", expires_in=3600)
    now = [datetime(2026, 6, 1, 12, 0, tzinfo=UTC)]
    context = ClientContext(clock=SystemClock(now=lambda: now[0]))
    seed = AccessToken("at-seed", far_future())
    creds = TokenGrantCredentials(
        token=seed,
        refresh_token="rt",
        issuer=mock.issuer,
        client_id="onenexus-portal",
        transport=mock.transport(),
    )
    creds.invalidate(seed)
    second = await creds.resolve(context)

    # A correction that sets the clock back a minute must not stall invalidation for that minute.
    now[0] -= timedelta(minutes=1)
    creds.invalidate(second)
    assert (await creds.resolve(context)).access_token == "at-3"


def test_invalidate_is_a_no_op_without_refresh() -> None:
    token = AccessToken("at-static", far_future())
    creds = TokenGrantCredentials(token=token)

    creds.invalidate(token)

    # Dropping a token it cannot replace would turn a 401 into StaleCredentialsError.
    assert creds.resolve_sync(_context()) is token
