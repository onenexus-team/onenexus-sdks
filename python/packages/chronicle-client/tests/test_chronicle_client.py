from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from onenexus_sdk_core import (
    AccessToken,
    ClientContext,
    Credentials,
    ForbiddenError,
    InvalidArgumentError,
    NotFoundError,
    OneNexusSdk,
    RetryConfig,
    TokenGrantCredentials,
    UnauthenticatedError,
    UnavailableError,
)

from onenexus_chronicle_client import (
    CHRONICLE_SERVICE_NAME,
    DEFAULT_CHRONICLE_ENDPOINT,
    AuditEventDetailResponse,
    AuditEventOutcome,
    ChronicleClient,
    GetAuditEventRequest,
    ListAuditEventsRequest,
)

EVENT_ID_1 = "01a29220-1a64-7018-bda1-956cff45d659"
EVENT_ID_2 = "01a29220-192f-766b-b50f-1a209e472468"
START = "2026-12-20T00:00:00Z"
END = "2026-12-21T00:00:00Z"


def _creds(token: str = "at-test") -> TokenGrantCredentials:
    return TokenGrantCredentials(token=AccessToken(token, datetime(2030, 1, 1, tzinfo=UTC)))


def _summary(event_id: str = EVENT_ID_1, **overrides: object) -> dict[str, object]:
    return {
        "eventId": event_id,
        "occurredAt": "2026-12-20T06:25:07.172421Z",
        "service": "CAS",
        "region": "global",
        "actorUri": "onenexus:user/u-1",
        "action": "RemoveRoleAssignment",
        "resourceUri": "onenexus:cas:global:tenant/t-1:role/AIOperator",
        "outcome": "success",
        "reasonCode": None,
        **overrides,
    }


def _detail(event_id: str = EVENT_ID_1, **overrides: object) -> dict[str, object]:
    return {
        **_summary(event_id),
        "receivedAt": "2026-12-20T07:03:11.004120Z",
        "schemaVersion": 1,
        "clientId": "console-web",
        "requestId": "req-1",
        "delegatedActors": ["onenexus:workload/tenant/t-1/agent-1"],
        "payload": {},
        **overrides,
    }


@asynccontextmanager
async def _chronicle(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    credentials: Credentials | None = None,
    retry_limit: int = 0,
) -> AsyncIterator[ChronicleClient]:
    async with OneNexusSdk(
        endpoints={CHRONICLE_SERVICE_NAME: "https://chronicle.onenexus.test"},
        retry=RetryConfig(limit=retry_limit, base_delay=timedelta(0)),
        transport=httpx.MockTransport(handler),
    ) as sdk:
        async with ChronicleClient(sdk=sdk, credentials=credentials or _creds()) as client:
            yield client


def test_strict_models_require_openapi_required_fields() -> None:
    with pytest.raises(TypeError, match="missing 2 required keyword-only arguments"):
        ListAuditEventsRequest()  # type: ignore[call-arg]
    with pytest.raises(TypeError, match="missing 1 required keyword-only argument"):
        GetAuditEventRequest()  # type: ignore[call-arg]


async def test_list_audit_events_filters_timestamps_and_nulls() -> None:
    captured: dict[str, object] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "items": [
                    _summary(),
                    _summary(
                        EVENT_ID_2,
                        actorUri=None,
                        resourceUri=None,
                        outcome="denied",
                        reasonCode="permission_denied",
                    ),
                ],
                "nextCursor": "opaque-1",
            },
        )

    async with _chronicle(handle) as client:
        page = await client.list_audit_events(
            ListAuditEventsRequest(
                from_="2026-12-19T00:00:00Z",
                to=END,
                service="CAS",
                action="RemoveRoleAssignment",
                outcome=AuditEventOutcome.Success,
                request_id="req-123",
                page_size=25,
                cursor="prev",
            )
        )

    assert captured["path"] == "/api/ListAuditEvents"
    assert captured["auth"] == "Bearer at-test"
    assert captured["body"] == {
        "from": "2026-12-19T00:00:00Z",
        "to": END,
        "service": "CAS",
        "action": "RemoveRoleAssignment",
        "outcome": "success",
        "requestId": "req-123",
        "pageSize": 25,
        "cursor": "prev",
    }
    assert page.next_cursor == "opaque-1"
    assert page.items[0].occurred_at == "2026-12-20T06:25:07.172421Z"
    assert page.items[1].actor_uri is None
    assert page.items[1].outcome is AuditEventOutcome.Denied
    assert page.items[1].reason_code == "permission_denied"


async def test_list_all_audit_events_snapshots_filters_and_detects_repeated_cursor() -> None:
    bodies: list[dict[str, object]] = []
    pages = [
        {"items": [], "nextCursor": "c-2"},
        {"items": [_summary(EVENT_ID_1)], "nextCursor": "c-3"},
        {"items": [_summary(EVENT_ID_2)], "nextCursor": None},
    ]

    def handle(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=pages.pop(0))

    req = ListAuditEventsRequest(from_=START, to=END, service="CAS", page_size=1, cursor="stale")
    async with _chronicle(handle) as client:
        iterator = client.list_all_audit_events(req)
        req.service = "MUTATED"
        ids = [item.event_id async for item in iterator]

    assert ids == [EVENT_ID_1, EVENT_ID_2]
    assert req.cursor == "stale"
    assert [b.get("service") for b in bodies] == ["CAS", "CAS", "CAS"]
    assert [b.get("cursor") for b in bodies] == [None, "c-2", "c-3"]

    async with _chronicle(
        lambda _r: httpx.Response(200, json={"items": [_summary()], "nextCursor": "stuck"})
    ) as client:
        with pytest.raises(ValueError, match="repeated a pagination cursor"):
            _ = [
                item
                async for item in client.list_all_audit_events(
                    ListAuditEventsRequest(from_=START, to=END)
                )
            ]


async def test_get_audit_event_preserves_raw_json_payload_and_default_endpoint() -> None:
    seen_urls: list[str] = []
    payload = {
        "roleName": "AIOperator",
        "targetUserId": "0193fabc-1234-7def-abcd-1234567890ef",
        "effectiveDate": "2026-12-20",
        "expiresAt": "2026-12-31T23:59:59.123456Z",
        "removedCount": 1,
        "metadata": {"tags": ["a", 2, True, None]},
    }

    def handle(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        assert json.loads(request.content) == {"eventId": EVENT_ID_1}
        return httpx.Response(200, json=_detail(payload=payload))

    async with OneNexusSdk(transport=httpx.MockTransport(handle)) as sdk:
        async with ChronicleClient(sdk=sdk, credentials=_creds()) as client:
            detail = await client.get_audit_event(GetAuditEventRequest(event_id=EVENT_ID_1))

    assert isinstance(detail, AuditEventDetailResponse)
    assert seen_urls == [f"{DEFAULT_CHRONICLE_ENDPOINT}/api/GetAuditEvent"]
    assert detail.payload == payload
    assert json.loads(json.dumps(detail.payload)) == payload


@pytest.mark.parametrize(
    ("status", "expected_cls"),
    [
        (400, InvalidArgumentError),
        (401, UnauthenticatedError),
        (403, ForbiddenError),
        (404, NotFoundError),
        (503, UnavailableError),
    ],
)
async def test_problem_details_map_to_platform_errors(
    status: int, expected_cls: type[Exception]
) -> None:
    problem_type = f"https://onenexus.dev/problems/chronicle/err-{status}"

    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            json={"type": problem_type, "title": "Problem title", "status": status},
            headers={"content-type": "application/problem+json"},
        )

    async with _chronicle(handle) as client:
        with pytest.raises(expected_cls) as exc_info:
            await client.list_audit_events(ListAuditEventsRequest(from_=START, to=END))

    assert getattr(exc_info.value, "status", None) == status
    assert getattr(exc_info.value, "problem_type", None) == problem_type


async def test_401_invalidates_token_and_retries_once() -> None:
    seen_auth: list[str | None] = []
    invalidated: list[str] = []

    class RefreshingCredentials:
        def __init__(self) -> None:
            self._token = "stale-token"

        async def resolve(self, context: ClientContext) -> AccessToken:
            return AccessToken(self._token, datetime(2030, 1, 1, tzinfo=UTC))

        def resolve_sync(self, context: ClientContext) -> AccessToken:
            return AccessToken(self._token, datetime(2030, 1, 1, tzinfo=UTC))

        def invalidate(self, refused: AccessToken) -> None:
            invalidated.append(refused.access_token)
            self._token = "fresh-token"

    def handle(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization")
        seen_auth.append(auth)
        if auth == "Bearer stale-token":
            return httpx.Response(
                401,
                json={"type": "https://onenexus.dev/problems/chronicle/unauthenticated"},
                headers={"content-type": "application/problem+json"},
            )
        return httpx.Response(200, json={"items": [], "nextCursor": None})

    async with _chronicle(handle, credentials=RefreshingCredentials(), retry_limit=1) as client:
        page = await client.list_audit_events(ListAuditEventsRequest(from_=START, to=END))

    assert page.items == []
    assert invalidated == ["stale-token"]
    assert seen_auth == ["Bearer stale-token", "Bearer fresh-token"]


@pytest.mark.parametrize("body", [{}, {"items": None}, {"items": "bad"}])
async def test_rejects_malformed_list_responses(body: dict[str, object]) -> None:
    async with _chronicle(lambda _r: httpx.Response(200, json=body)) as client:
        with pytest.raises(ValueError, match="items|Expected JSON array"):
            await client.list_audit_events(ListAuditEventsRequest(from_=START, to=END))


@pytest.mark.parametrize("bad_payload", [None, [], "unexpected"])
async def test_rejects_malformed_detail_payloads(bad_payload: object) -> None:
    async with _chronicle(
        lambda _r: httpx.Response(200, json=_detail(payload=bad_payload))
    ) as client:
        with pytest.raises(ValueError, match="payload|Expected JSON object"):
            await client.get_audit_event(GetAuditEventRequest(event_id=EVENT_ID_1))
