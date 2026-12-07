from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from helpers import MockOidc
from onenexus_sdk_core import (
    WORKLOAD_IDENTITY_GRANT_TYPE,
    WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE,
    AuthenticationError,
    ClientContext,
    Credentials,
    OneNexusSdk,
    SubjectTokenRequest,
    SystemClock,
    WorkloadIdentityCredentials,
    WorkloadIdentityFileCredentials,
)
from onenexus_sdk_core.credentials import workload_identity as workload_identity_module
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
    seen_requests: list[SubjectTokenRequest] = []

    async def fetch_svid(request: SubjectTokenRequest) -> str:
        nonlocal counter
        seen_requests.append(request)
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
    assert len(seen_requests) == 2
    assert all(req.timeout is not None and req.timeout > 0 for req in seen_requests)
    assert all(req.deadline is not None for req in seen_requests)


async def test_sync_subject_token_provider_runs_off_event_loop() -> None:
    mock = MockOidc()
    mock.queue_token(access_token="offloaded-at", expires_in=3600)
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    release = threading.Event()
    seen_requests: list[SubjectTokenRequest] = []

    def blocking_provider(request: SubjectTokenRequest) -> str:
        seen_requests.append(request)
        loop.call_soon_threadsafe(entered.set)
        release.wait(timeout=5.0)
        return "blocking-svid"

    async with OneNexusSdk(
        endpoints={"cas": mock.issuer},
        timeout=12.5,
        transport=mock.transport(),
    ) as sdk:
        creds = sdk.create_workload_identity_credentials(
            subject_token_provider=blocking_provider,
        )

        resolve_task = asyncio.create_task(creds.resolve(_context()))

        # Wait for the sync provider to enter on a worker thread.
        await asyncio.wait_for(entered.wait(), timeout=5.0)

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
        assert len(seen_requests) == 1
        assert seen_requests[0].timeout is not None
        assert 0 < seen_requests[0].timeout <= 12.5
        assert seen_requests[0].deadline is not None


async def test_subject_token_request_deducts_discovery_elapsed_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock = MockOidc()
    mock.queue_token(access_token="budgeted-at", expires_in=3600)
    now = 100.0

    def fake_monotonic() -> float:
        return now

    def slow_discovery_handler(request: httpx.Request) -> httpx.Response:
        nonlocal now
        if request.url.path == "/.well-known/openid-configuration":
            now += 3.5
        return mock._handle(request)

    monkeypatch.setattr(workload_identity_module.time, "monotonic", fake_monotonic)
    seen: list[SubjectTokenRequest] = []

    async with OneNexusSdk(
        endpoints={"cas": mock.issuer},
        timeout=10.0,
        transport=httpx.MockTransport(slow_discovery_handler),
    ) as sdk:
        creds = sdk.create_workload_identity_credentials(
            subject_token_provider=lambda req: (seen.append(req), "svid-1")[1],
        )
        token = await creds.resolve(_context())
        assert token.access_token == "budgeted-at"

    assert seen == [SubjectTokenRequest(timeout=6.5, deadline=110.0)]

    # If discovery exhausts the entire refresh budget in sync mode, fail before calling provider.
    now = 200.0

    def expired_discovery_handler(request: httpx.Request) -> httpx.Response:
        nonlocal now
        if request.url.path == "/.well-known/openid-configuration":
            now += 15.0
        return mock._handle(request)

    provider_called = False

    def should_not_run(_req: SubjectTokenRequest) -> str:
        nonlocal provider_called
        provider_called = True
        return "never"

    with OneNexusSdk(
        endpoints={"cas": mock.issuer},
        timeout=10.0,
        sync_transport=httpx.MockTransport(expired_discovery_handler),
    ) as sync_sdk:
        sync_creds = sync_sdk.create_workload_identity_credentials(
            subject_token_provider=should_not_run,
        )
        with pytest.raises(TimeoutError):
            sync_creds.resolve_sync(_context())
    assert provider_called is False


async def test_discovery_runs_before_subject_token_provider() -> None:
    provider_calls = 0

    def failing_discovery(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "issuer": "https://wrong.issuer.test",
                "token_endpoint": "https://wrong.issuer.test/token",
            },
        )

    def counted_provider(_request: SubjectTokenRequest) -> str:
        nonlocal provider_calls
        provider_calls += 1
        return "should-not-be-minted"

    creds = WorkloadIdentityCredentials(
        issuer="https://expected.issuer.test",
        subject_token_provider=counted_provider,
        transport=httpx.MockTransport(failing_discovery),
        sync_transport=httpx.MockTransport(failing_discovery),
    )

    with pytest.raises(AuthenticationError, match="issuer mismatch"):
        await creds.resolve(_context())
    with pytest.raises(AuthenticationError, match="issuer mismatch"):
        creds.resolve_sync(_context())
    assert provider_calls == 0


async def test_async_callable_instance_runs_on_event_loop_and_rejected_in_sync() -> None:
    mock = MockOidc()
    mock.queue_token(access_token="callable-obj-at", expires_in=3600)

    class AsyncCallableProvider:
        def __init__(self) -> None:
            self.calls = 0
            self.saw_running_loop = False

        async def __call__(self, request: SubjectTokenRequest) -> str:
            self.calls += 1
            # Raises RuntimeError if invoked inside asyncio.to_thread without a loop.
            asyncio.get_running_loop()
            self.saw_running_loop = True
            return f"callable-svid-{request.timeout}"

    provider = AsyncCallableProvider()
    creds = WorkloadIdentityCredentials(
        issuer=mock.issuer,
        subject_token_provider=provider,
        transport=mock.transport(),
        sync_transport=mock.transport(),
    )

    with pytest.raises(TypeError, match="synchronous"):
        creds.resolve_sync(_context())
    assert provider.calls == 0

    token = await creds.resolve(_context())
    assert token.access_token == "callable-obj-at"
    assert provider.calls == 1
    assert provider.saw_running_loop is True


async def test_non_string_subject_token_raises_type_error() -> None:
    mock = MockOidc()

    class FakeSvid:
        token = "forgot-dot-token"

    creds = WorkloadIdentityCredentials(
        issuer=mock.issuer,
        subject_token_provider=lambda _req: FakeSvid(),  # type: ignore[arg-type,return-value]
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
        subject_token_provider=lambda _req: "sync-svid",
        sync_transport=mock.transport(),
    )
    assert creds.resolve_sync(_context()).access_token == "sync-svid-at"
    assert mock.token_requests[0]["subject_token"] == "sync-svid"

    empty_creds = WorkloadIdentityCredentials(
        issuer=mock.issuer,
        subject_token_provider=lambda _req: "   ",
        sync_transport=mock.transport(),
    )
    with pytest.raises(AuthenticationError, match="empty"):
        empty_creds.resolve_sync(_context())

    called = False

    async def async_provider(_req: SubjectTokenRequest) -> str:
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


def test_invalidate_remints_on_next_resolve(tmp_path: Path) -> None:
    mock = MockOidc()
    mock.queue_token(access_token="wif-first", expires_in=3600)
    mock.queue_token(access_token="wif-second", expires_in=3600)
    token_file = tmp_path / "token"
    token_file.write_text("file-token")
    now = [datetime(2026, 6, 1, 12, 0, tzinfo=UTC)]
    context = ClientContext(clock=SystemClock(now=lambda: now[0]))
    creds = _creds(mock, token_file)

    first = creds.resolve_sync(context)
    now[0] += timedelta(seconds=10)
    creds.invalidate(first)

    assert creds.resolve_sync(context).access_token == "wif-second"
    assert len(mock.token_requests) == 2
