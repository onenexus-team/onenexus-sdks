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


def _creds(token: str = "at-test") -> TokenGrantCredentials:
    return TokenGrantCredentials(token=AccessToken(token, datetime(2030, 1, 1, tzinfo=UTC)))


def _summary_json(event_id: str = EVENT_ID_1, **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "eventId": event_id,
        "occurredAt": "2026-12-20T06:25:07.172421Z",
        "service": "CAS",
        "region": "global",
        "actorUri": "onenexus:user/0193fabc-1234-7def-abcd-1234567890ab",
        "action": "RemoveRoleAssignment",
        "resourceUri": "onenexus:cas:global:tenant/t-1:role/AIOperator",
        "outcome": "success",
        "reasonCode": None,
    }
    base.update(overrides)
    return base


@asynccontextmanager
async def _chronicle(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    endpoint: str = "https://chronicle.onenexus.test",
    credentials: Credentials | None = None,
    retry_limit: int = 0,
) -> AsyncIterator[ChronicleClient]:
    async with OneNexusSdk(
        endpoints={CHRONICLE_SERVICE_NAME: endpoint},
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


async def test_list_audit_events_sends_filters_and_preserves_timestamps_and_nulls() -> None:
    captured: dict[str, object] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "items": [
                    _summary_json(),
                    _summary_json(
                        EVENT_ID_2,
                        actorUri=None,
                        resourceUri=None,
                        outcome="denied",
                        reasonCode="permission_denied",
                    ),
                ],
                "nextCursor": "opaque-cursor-1",
            },
        )

    async with _chronicle(handle) as client:
        page = await client.list_audit_events(
            ListAuditEventsRequest(
                from_="2026-12-19T00:00:00Z",
                to="2026-12-20T23:59:59Z",
                service="CAS",
                action="RemoveRoleAssignment",
                actor_uri="onenexus:user/0193fabc-1234-7def-abcd-1234567890ab",
                resource_uri="onenexus:cas:global:tenant/t-1:role/AIOperator",
                outcome=AuditEventOutcome.Success,
                request_id="req-123",
                page_size=25,
                cursor="prev-cursor",
            )
        )

    assert captured["path"] == "/api/ListAuditEvents"
    assert captured["auth"] == "Bearer at-test"
    assert captured["body"] == {
        "from": "2026-12-19T00:00:00Z",
        "to": "2026-12-20T23:59:59Z",
        "service": "CAS",
        "action": "RemoveRoleAssignment",
        "actorUri": "onenexus:user/0193fabc-1234-7def-abcd-1234567890ab",
        "resourceUri": "onenexus:cas:global:tenant/t-1:role/AIOperator",
        "outcome": "success",
        "requestId": "req-123",
        "pageSize": 25,
        "cursor": "prev-cursor",
    }
    assert page.next_cursor == "opaque-cursor-1"
    assert len(page.items) == 2
    assert page.items[0].occurred_at == "2026-12-20T06:25:07.172421Z"
    assert page.items[0].outcome is AuditEventOutcome.Success
    assert page.items[0].reason_code is None
    assert page.items[1].actor_uri is None
    assert page.items[1].resource_uri is None
    assert page.items[1].outcome is AuditEventOutcome.Denied
    assert page.items[1].reason_code == "permission_denied"


async def test_list_all_audit_events_pages_and_detects_repeated_cursor() -> None:
    observed_bodies: list[dict[str, object]] = []
    pages = [
        {"items": [_summary_json(EVENT_ID_1)], "nextCursor": "cursor-2"},
        {"items": [_summary_json(EVENT_ID_2)], "nextCursor": None},
    ]

    def handle(request: httpx.Request) -> httpx.Response:
        observed_bodies.append(json.loads(request.content))
        return httpx.Response(200, json=pages.pop(0))

    initial = ListAuditEventsRequest(
        from_="2026-12-20T00:00:00Z",
        to="2026-12-21T00:00:00Z",
        service="CAS",
        page_size=1,
        cursor="ignored-stale-cursor",
    )
    async with _chronicle(handle) as client:
        ids = [item.event_id async for item in client.list_all_audit_events(initial)]

    assert ids == [EVENT_ID_1, EVENT_ID_2]
    assert observed_bodies == [
        {
            "from": "2026-12-20T00:00:00Z",
            "to": "2026-12-21T00:00:00Z",
            "service": "CAS",
            "pageSize": 1,
        },
        {
            "from": "2026-12-20T00:00:00Z",
            "to": "2026-12-21T00:00:00Z",
            "service": "CAS",
            "pageSize": 1,
            "cursor": "cursor-2",
        },
    ]
    assert initial.cursor == "ignored-stale-cursor"

    def repeat_cursor(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [_summary_json()], "nextCursor": "stuck"})

    async with _chronicle(repeat_cursor) as client:
        with pytest.raises(ValueError, match="repeated a pagination cursor"):
            _ = [
                item
                async for item in client.list_all_audit_events(
                    ListAuditEventsRequest(
                        from_="2026-12-20T00:00:00Z",
                        to="2026-12-21T00:00:00Z",
                    )
                )
            ]


async def test_get_audit_event_returns_plain_nested_payload_dict() -> None:
    captured_body: dict[str, object] = {}
    nested_payload = {
        "roleName": "AIOperator",
        "targetUserId": "0193fabc-1234-7def-abcd-1234567890ef",
        "expiresAt": "2026-12-31T23:59:59.123456Z",
        "offsetTimestamp": "2026-12-31T23:59:59+00:00",
        "effectiveDate": "2026-12-20",
        "assigneeUri": "onenexus:user/0193fabc-1234-7def-abcd-1234567890ef",
        "removedCount": 1,
        "force": False,
        "previousDescription": None,
        "metadata": {
            "tags": ["a", 2, True, None],
            "nestedObj": {"flag": True},
        },
    }

    def handle(request: httpx.Request) -> httpx.Response:
        captured_body.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "eventId": EVENT_ID_1,
                "occurredAt": "2026-12-20T06:25:07.172421Z",
                "receivedAt": "2026-12-20T07:03:11.004120Z",
                "service": "CAS",
                "region": "global",
                "actorUri": "onenexus:user/0193fabc-1234-7def-abcd-1234567890ab",
                "action": "RemoveRoleAssignment",
                "resourceUri": "onenexus:cas:global:tenant/t-1:role/AIOperator",
                "outcome": "success",
                "reasonCode": None,
                "schemaVersion": 1,
                "clientId": "console-web",
                "requestId": "0HNQUCSLS6KEB:00000001",
                "delegatedActors": ["onenexus:workload/tenant/t-1/agent-1"],
                "payload": nested_payload,
            },
        )

    async with _chronicle(handle) as client:
        detail = await client.get_audit_event(GetAuditEventRequest(event_id=EVENT_ID_1))

    assert isinstance(detail, AuditEventDetailResponse)
    assert captured_body == {"eventId": EVENT_ID_1}
    assert detail.event_id == EVENT_ID_1
    assert detail.received_at == "2026-12-20T07:03:11.004120Z"
    assert detail.schema_version == 1
    assert detail.client_id == "console-web"
    assert detail.request_id == "0HNQUCSLS6KEB:00000001"
    assert detail.delegated_actors == ["onenexus:workload/tenant/t-1/agent-1"]
    assert detail.payload == nested_payload
    assert json.loads(json.dumps(detail.payload)) == nested_payload


async def test_get_audit_event_handles_empty_payload_and_default_endpoint() -> None:
    seen_urls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "eventId": EVENT_ID_2,
                "occurredAt": "2026-12-20T06:25:06Z",
                "receivedAt": "2026-12-20T06:25:07Z",
                "service": "CAS",
                "region": "ric1",
                "actorUri": None,
                "action": "SignIn",
                "resourceUri": None,
                "outcome": "success",
                "reasonCode": None,
                "schemaVersion": 1,
                "clientId": None,
                "requestId": None,
                "delegatedActors": [],
                "payload": {},
            },
        )

    async with OneNexusSdk(transport=httpx.MockTransport(handle)) as sdk:
        async with ChronicleClient(sdk=sdk, credentials=_creds()) as client:
            detail = await client.get_audit_event(GetAuditEventRequest(event_id=EVENT_ID_2))

    assert seen_urls == [f"{DEFAULT_CHRONICLE_ENDPOINT}/api/GetAuditEvent"]
    assert detail.payload == {}
    assert detail.delegated_actors == []
    assert detail.client_id is None


@pytest.mark.parametrize(
    ("status", "problem_type", "title", "expected_cls"),
    [
        (
            400,
            "https://onenexus.dev/problems/chronicle/invalid-filter",
            "Both from and to must be valid UTC ISO-8601 timestamps.",
            InvalidArgumentError,
        ),
        (
            401,
            "https://onenexus.dev/problems/chronicle/unauthenticated",
            "Authentication is required.",
            UnauthenticatedError,
        ),
        (
            403,
            "https://onenexus.dev/problems/chronicle/forbidden",
            "Caller is not authorized to read audit events.",
            ForbiddenError,
        ),
        (
            404,
            "https://onenexus.dev/problems/chronicle/not-found",
            "Audit event was not found.",
            NotFoundError,
        ),
        (
            503,
            "https://onenexus.dev/problems/chronicle/unavailable",
            "Chronicle is temporarily unavailable.",
            UnavailableError,
        ),
    ],
)
async def test_chronicle_problem_details_map_to_platform_errors(
    status: int,
    problem_type: str,
    title: str,
    expected_cls: type[Exception],
) -> None:
    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            json={
                "type": problem_type,
                "title": title,
                "status": status,
                "correlationId": "0HNQUCSLS6KEB:00000001",
                "traceId": "00-3840eb09390f7465e47b075b9c25f7b2-df0d7a2178ee4405-00",
            },
            headers={"content-type": "application/problem+json"},
        )

    async with _chronicle(handle) as client:
        with pytest.raises(expected_cls) as exc_info:
            await client.list_audit_events(
                ListAuditEventsRequest(
                    from_="2026-12-20T00:00:00Z",
                    to="2026-12-21T00:00:00Z",
                )
            )
    err = exc_info.value
    assert getattr(err, "status", None) == status
    assert getattr(err, "problem_type", None) == problem_type
    assert getattr(err, "title", None) == title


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
        page = await client.list_audit_events(
            ListAuditEventsRequest(
                from_="2026-12-20T00:00:00Z",
                to="2026-12-21T00:00:00Z",
            )
        )

    assert page.items == []
    assert invalidated == ["stale-token"]
    assert seen_auth == ["Bearer stale-token", "Bearer fresh-token"]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"items": None, "nextCursor": None},
        {"items": "not-a-list", "nextCursor": None},
    ],
)
async def test_list_audit_events_rejects_missing_or_malformed_items(
    body: dict[str, object],
) -> None:
    async with _chronicle(lambda _req: httpx.Response(200, json=body)) as client:
        req = ListAuditEventsRequest(
            from_="2026-12-20T00:00:00Z",
            to="2026-12-21T00:00:00Z",
        )
        with pytest.raises(ValueError, match="items|Expected JSON array"):
            await client.list_audit_events(req)

        with pytest.raises(ValueError, match="items|Expected JSON array"):
            _ = [item async for item in client.list_all_audit_events(req)]


async def test_list_all_audit_events_snapshots_filters_and_allows_empty_page_with_cursor() -> None:
    observed_bodies: list[dict[str, object]] = []
    pages = [
        {"items": [], "nextCursor": "cursor-2"},
        {"items": [_summary_json(EVENT_ID_2)], "nextCursor": None},
    ]

    def handle(request: httpx.Request) -> httpx.Response:
        observed_bodies.append(json.loads(request.content))
        return httpx.Response(200, json=pages.pop(0))

    req = ListAuditEventsRequest(
        from_="2026-12-20T00:00:00Z",
        to="2026-12-21T00:00:00Z",
        service="CAS",
    )
    async with _chronicle(handle) as client:
        iterator = client.list_all_audit_events(req)
        req.service = "MUTATED_AFTER_START"
        ids = [item.event_id async for item in iterator]

    assert ids == [EVENT_ID_2]
    assert [body["service"] for body in observed_bodies] == ["CAS", "CAS"]


@pytest.mark.parametrize(
    "bad_payload_present",
    [
        (False, None),
        (True, None),
        (True, []),
        (True, "unexpected"),
    ],
)
async def test_get_audit_event_rejects_malformed_payload(
    bad_payload_present: tuple[bool, object],
) -> None:
    include_key, value = bad_payload_present
    body: dict[str, object] = {
        "eventId": EVENT_ID_1,
        "occurredAt": "2026-12-20T06:25:07Z",
        "receivedAt": "2026-12-20T06:25:08Z",
        "service": "CAS",
        "region": "global",
        "action": "SignIn",
        "outcome": "success",
        "schemaVersion": 1,
        "delegatedActors": [],
    }
    if include_key:
        body["payload"] = value

    async with _chronicle(lambda _req: httpx.Response(200, json=body)) as client:
        with pytest.raises(ValueError, match="payload|Expected JSON object"):
            await client.get_audit_event(GetAuditEventRequest(event_id=EVENT_ID_1))


def test_raw_json_parse_node_propagates_lifecycle_callbacks() -> None:
    from onenexus_chronicle_client.client import _RawJsonParseNode

    before_cb = lambda _val: None  # noqa: E731
    after_cb = lambda _val: None  # noqa: E731
    root = _RawJsonParseNode({"child": {"k": "v"}})
    root.on_before_assign_field_values = before_cb
    root.on_after_assign_field_values = after_cb

    child = root.get_child_node("child")
    assert isinstance(child, _RawJsonParseNode)
    assert child.on_before_assign_field_values is before_cb
    assert child.on_after_assign_field_values is after_cb
