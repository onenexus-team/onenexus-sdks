from __future__ import annotations

import asyncio
import base64
import json
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest
from onenexus_sdk_core import (
    AccessToken,
    ClientContext,
    Credentials,
    NotFoundError,
    OneNexusSdk,
    RetryConfig,
    TokenGrantCredentials,
    UnauthenticatedError,
    UnavailableError,
)

from onenexus_cas_client import (
    AssumeS3RoleRequest,
    CasClient,
    CreateUserRequest,
    ListPoliciesRequest,
    ListUsersRequest,
    resolve_assume_s3_role_base_url,
)


class CountingCredentials:
    def __init__(self, *tokens: AccessToken) -> None:
        self._tokens = tokens
        self.resolve_calls = 0

    async def resolve(self, context: ClientContext) -> AccessToken:
        return self.resolve_sync(context)

    def resolve_sync(self, context: ClientContext) -> AccessToken:
        idx = min(self.resolve_calls, len(self._tokens) - 1)
        self.resolve_calls += 1
        return self._tokens[idx]


def _creds(token: str = "at-test") -> TokenGrantCredentials:
    return TokenGrantCredentials(token=AccessToken(token, datetime(2030, 1, 1, tzinfo=UTC)))


def _unsigned_jwt(payload: dict[str, object]) -> str:
    def encode(data: dict[str, object]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).rstrip(
            b"="
        ).decode()

    return f"{encode({'alg': 'ES256'})}.{encode(payload)}.signature"


@asynccontextmanager
async def _cas(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    endpoint: str = "https://auth.onenexus.test",
    credentials: Credentials | None = None,
    request_timeout: float | None = 30.0,
) -> AsyncIterator[CasClient]:
    async with OneNexusSdk(
        endpoints={"cas": endpoint},
        retry=RetryConfig(limit=2, base_delay=timedelta(0)),
        timeout=request_timeout,
        transport=httpx.MockTransport(handler),
    ) as sdk:
        async with CasClient(sdk=sdk, credentials=credentials or _creds()) as cas:
            yield cas


async def test_cas_client_raises_platform_error_and_retries_only_replayable_503() -> None:
    create_attempts = 0
    list_attempts = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal create_attempts, list_attempts
        if request.url.path == "/api/CreateUser":
            create_attempts += 1
            if create_attempts == 1:
                return httpx.Response(
                    503,
                    json={"code": "unavailable", "detail": "try again"},
                    headers={"content-type": "application/problem+json"},
                )
            return httpx.Response(
                200,
                json={
                    "user": {
                        "userId": "0193fabc-1234-7def-abcd-1234567890ab",
                        "userUri": "onenexus:user/0193fabc-1234-7def-abcd-1234567890ab",
                        "tenantId": "0193fabc-1234-7def-abcd-1234567890ac",
                        "email": "a@b.c",
                        "displayName": "A B",
                        "emailConfirmed": False,
                        "createdAt": "2026-05-13T10:00:00Z",
                    }
                },
            )
        if request.url.path == "/api/ListUsers":
            list_attempts += 1
            return httpx.Response(
                503,
                json={"code": "unavailable", "detail": "down"},
                headers={"content-type": "application/problem+json"},
            )
        return httpx.Response(
            404,
            json={"code": "not_found", "detail": "missing user", "requestId": "req-9"},
            headers={"content-type": "application/problem+json"},
        )

    async with _cas(handle) as cas:
        await cas.create_user(CreateUserRequest(email="a@b.c", display_name="A B"))
        assert create_attempts == 2

        with pytest.raises(UnavailableError):
            await cas.list_users()
        assert list_attempts == 1

        with pytest.raises(NotFoundError) as exc_info:
            await cas.list_roles()
        assert exc_info.value.status == 404
        assert exc_info.value.request_id == "req-9"


async def test_cas_client_never_mutates_caller_http_client_event_hooks() -> None:
    seen: list[int] = []

    async def caller_hook(response: httpx.Response) -> None:
        seen.append(response.status_code)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"items": []})),
        base_url="https://auth.hooks.test",
        event_hooks={"response": [caller_hook]},
    ) as http:
        async with CasClient(
            base_url="https://auth.hooks.test", credentials=_creds(), http_client=http
        ) as cas:
            await cas.list_users()

        assert http.event_hooks["response"] == [caller_hook]
        assert seen == [200]


async def test_caller_supplied_idempotency_key_and_validation() -> None:
    keys: list[str | None] = []

    def handle(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers.get("x-nx1-idempotency-key"))
        if len(keys) == 1:
            return httpx.Response(503, json={"code": "unavailable"})
        return httpx.Response(
            200,
            json={
                "user": {
                    "userId": "0193fabc-1234-7def-abcd-1234567890ab",
                    "userUri": "onenexus:user/0193fabc-1234-7def-abcd-1234567890ab",
                    "tenantId": "0193fabc-1234-7def-abcd-1234567890ac",
                    "email": "a@b.c",
                    "displayName": "A B",
                    "emailConfirmed": False,
                    "createdAt": "2026-05-13T10:00:00Z",
                }
            },
        )

    async with _cas(handle) as cas:
        req = CreateUserRequest(email="a@b.c", display_name="A B")
        with pytest.raises(ValueError, match="X-Nx1-Idempotency-Key"):
            await cas.create_user(req, idempotency_key="too-short")
        assert keys == []

        await cas.create_user(req, idempotency_key="caller-key-1234567890")
        assert keys == ["caller-key-1234567890", "caller-key-1234567890"]


async def test_assume_s3_role_reuses_pinned_token_and_never_retries_503_or_401() -> None:
    regional_token = _unsigned_jwt({"iss": "https://auth.ric1.onenexus.test"})
    other_token = _unsigned_jwt({"iss": "https://auth.onenexus.test"})
    creds = CountingCredentials(
        AccessToken(regional_token, datetime(2030, 1, 1, tzinfo=UTC)),
        AccessToken(other_token, datetime(2030, 1, 1, tzinfo=UTC)),
    )
    requests: list[tuple[str, str | None]] = []

    def handle_connect_error_then_200(request: httpx.Request) -> httpx.Response:
        requests.append((str(request.url), request.headers.get("authorization")))
        if len(requests) == 1:
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(
            200,
            json={
                "accessKeyId": "AKIA",
                "secretAccessKey": "secret",
                "sessionToken": "token",
                "expiration": "2026-05-13T11:00:00Z",
            },
        )

    async with _cas(handle_connect_error_then_200, credentials=creds) as cas:
        result = await cas.assume_s3_role(AssumeS3RoleRequest(role_name="reader"))
        assert result.access_key_id == "AKIA"

    assert creds.resolve_calls == 1
    assert requests == [
        ("https://auth.ric1.onenexus.test/api/AssumeS3Role", f"Bearer {regional_token}"),
        ("https://auth.ric1.onenexus.test/api/AssumeS3Role", f"Bearer {regional_token}"),
    ]

    for status, expected_exc in ((503, UnavailableError), (401, UnauthenticatedError)):
        per_status_creds = CountingCredentials(
            AccessToken(regional_token, datetime(2030, 1, 1, tzinfo=UTC)),
            AccessToken(other_token, datetime(2030, 1, 1, tzinfo=UTC)),
        )
        calls = 0

        def handle_error(_request: httpx.Request, code: int = status) -> httpx.Response:
            nonlocal calls
            calls += 1
            error_code = "unavailable" if code == 503 else "unauthenticated"
            return httpx.Response(code, json={"code": error_code})

        async with _cas(handle_error, credentials=per_status_creds) as cas:
            with pytest.raises(expected_exc):
                await cas.assume_s3_role(AssumeS3RoleRequest(role_name="reader"))

        assert calls == 1
        assert per_status_creds.resolve_calls == 1


async def test_assume_s3_role_timeout_bounds_credential_resolution() -> None:
    class SlowCredentials:
        async def resolve(self, context: ClientContext) -> AccessToken:
            await asyncio.sleep(0.5)
            return AccessToken("at-late", datetime(2030, 1, 1, tzinfo=UTC))

        def resolve_sync(self, context: ClientContext) -> AccessToken:
            raise NotImplementedError

    started = time.monotonic()
    async with _cas(
        lambda _r: httpx.Response(200),
        credentials=SlowCredentials(),
        request_timeout=0.05,
    ) as cas:
        with pytest.raises(TimeoutError):
            await cas.assume_s3_role(AssumeS3RoleRequest(role_name="reader"))
    assert time.monotonic() - started < 0.4


async def test_list_all_users_pages_without_mutating_request_and_detects_repeated_cursor() -> None:
    u1 = UUID("0193fabc-1234-7def-abcd-123456789001")
    u2 = UUID("0193fabc-1234-7def-abcd-123456789002")
    bodies: list[dict[str, object]] = []

    def make_user(uid: UUID, email: str) -> dict[str, object]:
        return {
            "userId": str(uid),
            "userUri": f"onenexus:user/{uid}",
            "email": email,
            "displayName": email,
            "kind": "Member",
            "emailConfirmed": True,
            "status": "Active",
            "createdAt": "2026-05-13T10:00:00Z",
        }

    pages = [
        {"items": [make_user(u1, "one@acme.test")], "after": "c-1"},
        {"items": [make_user(u2, "two@acme.test")], "after": None},
    ]

    def handle(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=pages.pop(0))

    initial = ListUsersRequest(query="acme", limit=1)
    async with _cas(handle) as cas:
        emails = [user.email async for user in cas.list_all_users(initial)]

    assert emails == ["one@acme.test", "two@acme.test"]
    assert bodies == [{"query": "acme", "limit": 1}, {"query": "acme", "limit": 1, "after": "c-1"}]
    assert initial.after is None

    def repeat_cursor(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [{"name": "p1"}], "after": "stuck"})

    async with _cas(repeat_cursor) as cas:
        with pytest.raises(ValueError, match="repeated a pagination cursor"):
            _ = [p async for p in cas.list_all_policies(ListPoliciesRequest(limit=1))]


def test_routing_edge_cases() -> None:
    global_url = "https://auth.onenexus.test"
    for opaque in (
        "opaque.~.value",
        "a.b.c",
        ".eyJpc3MiOiJodHRwczovL2F1dGgucmljMS5vbmVuZXh1cy50ZXN0In0.sig",
        "eyJhbGciOiJFUzI1NiJ9.eyJpc3MiOiJodHRwczovL2F1dGgucmljMS5vbmVuZXh1cy50ZXN0In0.",
    ):
        assert resolve_assume_s3_role_base_url(global_url, opaque) == global_url

    huge_payload = {"iss": "https://auth.ric1.onenexus.test", "pad": "x" * 20_000}
    assert resolve_assume_s3_role_base_url(global_url, _unsigned_jwt(huge_payload)) == global_url

    label_63, label_64 = "a" * 63, "a" * 64
    assert (
        resolve_assume_s3_role_base_url(
            global_url, _unsigned_jwt({"iss": f"https://auth.{label_63}.onenexus.test"})
        )
        == f"https://auth.{label_63}.onenexus.test"
    )
    with pytest.raises(ValueError, match="not trusted"):
        resolve_assume_s3_role_base_url(
            global_url, _unsigned_jwt({"iss": f"https://auth.{label_64}.onenexus.test"})
        )
