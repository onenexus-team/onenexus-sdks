from __future__ import annotations

import asyncio
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest

from helpers import MockOidc
from onenexus_sdk_core import (
    WORKLOAD_IDENTITY_GRANT_TYPE,
    WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE,
    AuthenticationError,
    ClientContext,
    Credentials,
    SystemClock,
    WorkloadIdentityCredentials,
    WorkloadIdentityFileCredentials,
)
from onenexus_sdk_core.credentials.workload_identity import (
    WorkloadIdentityCredentials as DirectWorkloadIdentityCredentials,
)


def _context() -> ClientContext:
    return ClientContext(clock=SystemClock(), refresh_leeway=timedelta(seconds=30))


def _creds(
    mock: MockOidc, token_path: Path, **kwargs: object
) -> WorkloadIdentityFileCredentials:
    return WorkloadIdentityFileCredentials(
        issuer=mock.issuer,
        token_path=str(token_path),
        transport=mock.transport(),
        sync_transport=mock.transport(),
        **kwargs,  # type: ignore[arg-type]
    )


def test_satisfies_credentials_protocol(tmp_path: Path) -> None:
    mock = MockOidc()
    token_file = tmp_path / "token"
    token_file.write_text("file-token")
    assert DirectWorkloadIdentityCredentials is WorkloadIdentityCredentials
    assert isinstance(_creds(mock, token_file), Credentials)


async def test_presents_file_token_under_workload_identity_grant(tmp_path: Path) -> None:
    mock = MockOidc()
    mock.queue_token(access_token="wif-at-1", expires_in=3600)
    token_file = tmp_path / "token"
    token_file.write_text("initial-file-token\n")
    creds = _creds(
        mock,
        token_file,
        client_id="notebook-runner",
        audience="datastore-api",
        scopes=("datastore:read",),
    )

    token = await creds.resolve(_context())

    assert token.access_token == "wif-at-1"
    form = mock.token_requests[0]
    assert form["grant_type"] == WORKLOAD_IDENTITY_GRANT_TYPE
    assert form["client_id"] == "notebook-runner"
    assert form["subject_token"] == "initial-file-token"
    assert form["subject_token_type"] == WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE
    assert form["audience"] == "datastore-api"
    assert form["scope"] == "datastore:read"


async def test_omits_client_id_by_default(tmp_path: Path) -> None:
    mock = MockOidc()
    mock.queue_token(access_token="wif-at-default", expires_in=3600)
    token_file = tmp_path / "token"
    token_file.write_text("file-token")
    creds = _creds(mock, token_file)

    await creds.resolve(_context())

    form = mock.token_requests[0]
    assert "client_id" not in form
    assert "audience" not in form
    assert "scope" not in form


def test_resolve_sync_presents_file_token_under_workload_identity_grant(tmp_path: Path) -> None:
    mock = MockOidc()
    mock.queue_token(access_token="wif-sync", expires_in=3600)
    token_file = tmp_path / "token"
    token_file.write_text("sync-file-token\n")
    creds = _creds(mock, token_file, client_id="notebook-runner")

    token = creds.resolve_sync(_context())

    assert token.access_token == "wif-sync"
    form = mock.token_requests[0]
    assert form["grant_type"] == WORKLOAD_IDENTITY_GRANT_TYPE
    assert form["client_id"] == "notebook-runner"
    assert form["subject_token"] == "sync-file-token"
    assert form["subject_token_type"] == WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE


async def test_caches_token_across_resolves(tmp_path: Path) -> None:
    mock = MockOidc()
    mock.queue_token(access_token="wif-cached", expires_in=3600)
    token_file = tmp_path / "token"
    token_file.write_text("file-token")
    creds = _creds(mock, token_file)
    context = _context()

    first = await creds.resolve(context)
    second = await creds.resolve(context)

    assert first is second
    assert len(mock.token_requests) == 1


async def test_rereads_token_file_on_each_mint(tmp_path: Path) -> None:
    mock = MockOidc()
    mock.queue_token(access_token="wif-at-first", expires_in=3600)
    mock.queue_token(access_token="wif-at-second", expires_in=3600)
    token_file = tmp_path / "token"
    token_file.write_text("rotated-token-1")
    creds = _creds(mock, token_file)
    context = _context()

    first = await creds.resolve(context)

    # Rotate the projected token on disk, then force a fresh mint.
    token_file.write_text("rotated-token-2")
    context.clock.observe_server_time(context.clock.server_now() + timedelta(hours=2))
    second = await creds.resolve(context)

    assert first.access_token == "wif-at-first"
    assert second.access_token == "wif-at-second"
    assert mock.token_requests[0]["subject_token"] == "rotated-token-1"
    assert mock.token_requests[1]["subject_token"] == "rotated-token-2"


async def test_pluggable_async_subject_token_provider_rotates() -> None:
    mock = MockOidc()
    mock.queue_token(access_token="svid-cas-1", expires_in=3600)
    mock.queue_token(access_token="svid-cas-2", expires_in=3600)
    counter = 0

    async def fetch_svid() -> str:
        nonlocal counter
        counter += 1
        return f"  svid-{counter}\n"

    creds = WorkloadIdentityCredentials(
        issuer=mock.issuer,
        subject_token_provider=fetch_svid,
        audience="internal-api",
        scopes=("read",),
        transport=mock.transport(),
    )
    context = _context()

    first = await creds.resolve(context)
    assert first.access_token == "svid-cas-1"

    context.clock.observe_server_time(context.clock.server_now() + timedelta(hours=2))
    second = await creds.resolve(context)
    assert second.access_token == "svid-cas-2"
    assert mock.token_requests[0]["subject_token"] == "svid-1"
    assert mock.token_requests[1]["subject_token"] == "svid-2"
    assert mock.token_requests[0]["audience"] == "internal-api"
    assert mock.token_requests[0]["scope"] == "read"


async def test_sync_subject_token_provider_runs_off_event_loop() -> None:
    mock = MockOidc()
    mock.queue_token(access_token="offloaded-at", expires_in=3600)
    entered = threading.Event()
    release = threading.Event()

    def blocking_provider() -> str:
        entered.set()
        release.wait(timeout=5.0)
        return "blocking-svid"

    creds = WorkloadIdentityCredentials(
        issuer=mock.issuer,
        subject_token_provider=blocking_provider,
        transport=mock.transport(),
    )

    resolve_task = asyncio.create_task(creds.resolve(_context()))

    # Wait for the sync provider to enter on a worker thread while the event loop stays responsive.
    loop_ticks = 0
    deadline = time.monotonic() + 5.0
    while not entered.is_set() and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
        loop_ticks += 1
    assert entered.is_set()

    # Concurrent async task must still run while the blocking provider is parked.
    concurrent_ran = False

    async def concurrent_work() -> None:
        nonlocal concurrent_ran
        await asyncio.sleep(0.01)
        concurrent_ran = True

    await concurrent_work()
    assert concurrent_ran is True

    release.set()
    token = await resolve_task
    assert token.access_token == "offloaded-at"
    assert mock.token_requests[0]["subject_token"] == "blocking-svid"


async def test_non_string_subject_token_raises_type_error() -> None:
    mock = MockOidc()

    class FakeSvid:
        token = "forgot-dot-token"

    creds = WorkloadIdentityCredentials(
        issuer=mock.issuer,
        subject_token_provider=lambda: FakeSvid(),  # type: ignore[arg-type,return-value]
        transport=mock.transport(),
        sync_transport=mock.transport(),
    )
    with pytest.raises(TypeError, match="FakeSvid"):
        await creds.resolve(_context())
    with pytest.raises(TypeError, match="FakeSvid"):
        creds.resolve_sync(_context())


def test_pluggable_sync_provider_and_error_cases() -> None:
    mock = MockOidc()
    mock.queue_token(access_token="sync-svid-at", expires_in=3600)
    creds = WorkloadIdentityCredentials(
        issuer=mock.issuer,
        subject_token_provider=lambda: "sync-svid",
        sync_transport=mock.transport(),
    )
    assert creds.resolve_sync(_context()).access_token == "sync-svid-at"
    assert mock.token_requests[0]["subject_token"] == "sync-svid"

    empty_creds = WorkloadIdentityCredentials(
        issuer=mock.issuer,
        subject_token_provider=lambda: "   ",
        sync_transport=mock.transport(),
    )
    with pytest.raises(AuthenticationError, match="empty"):
        empty_creds.resolve_sync(_context())

    called = False

    async def async_provider() -> str:
        nonlocal called
        called = True
        return "async-only"

    async_creds = WorkloadIdentityCredentials(
        issuer=mock.issuer,
        subject_token_provider=async_provider,
        sync_transport=mock.transport(),
    )
    with pytest.raises(TypeError, match="synchronous"):
        async_creds.resolve_sync(_context())
    assert called is False
