"""Typed async client for the OneNexus Chronicle Customer Audit History API.

Built directly on :class:`onenexus_sdk_core.ClientBase` for credential
resolution, clock-skew observation, single-flight 401 refresh, bounded
timeouts, and RFC 9457 :class:`PlatformError` mapping without a Kiota runtime
dependency.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

import httpx
from onenexus_sdk_core import (
    DEFAULT_TIMEOUT,
    ClientBase,
    ClientContext,
    Credentials,
    OneNexusSdk,
    RetryConfig,
    paginate_by_cursor,
)

#: Service catalog key used to resolve the Chronicle endpoint when ``base_url`` is omitted.
CHRONICLE_SERVICE_NAME = "chronicle"

#: Default global Chronicle endpoint used when no override or catalog entry is configured.
DEFAULT_CHRONICLE_ENDPOINT = "https://chronicle.onenexus.cloud"


class AuditEventOutcome(StrEnum):
    """Result classification of an audited operation."""

    Success = "success"
    Denied = "denied"
    Failed = "failed"


@dataclass(frozen=True, slots=True, kw_only=True)
class AuditEventSummary:
    """Summary item returned by ``POST /api/ListAuditEvents``."""

    event_id: str
    occurred_at: str
    service: str
    region: str
    action: str
    outcome: AuditEventOutcome
    actor_uri: str | None = None
    resource_uri: str | None = None
    reason_code: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ListAuditEventsResponse:
    """One page of audit event summaries returned by ``POST /api/ListAuditEvents``."""

    items: list[AuditEventSummary]
    next_cursor: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AuditEventDetail:
    """Full customer-visible audit event returned by ``POST /api/GetAuditEvent``."""

    event_id: str
    occurred_at: str
    received_at: str
    service: str
    region: str
    action: str
    outcome: AuditEventOutcome
    schema_version: int
    delegated_actors: list[str]
    payload: dict[str, Any]
    actor_uri: str | None = None
    resource_uri: str | None = None
    reason_code: str | None = None
    client_id: str | None = None
    request_id: str | None = None


def _format_utc_timestamp(value: str | datetime, field: str) -> str:
    if isinstance(value, str):
        return value
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} datetime must be timezone-aware.")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _req_str(obj: Mapping[str, Any], key: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str):
        raise ValueError(f"Expected string for Chronicle field {key!r}.")
    return value


def _opt_str(obj: Mapping[str, Any], key: str) -> str | None:
    value = obj.get(key)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"Expected string or null for Chronicle field {key!r}.")
    return value


def _req_json_object(response: httpx.Response, operation: str) -> dict[str, Any]:
    if not response.content:
        raise ValueError(f"Chronicle {operation} returned an empty response body.")
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(f"Chronicle {operation} returned invalid JSON.") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Chronicle {operation} returned a non-object JSON body.")
    return data


def _parse_summary(raw: Any) -> AuditEventSummary:
    if not isinstance(raw, dict):
        raise ValueError("Chronicle ListAuditEvents returned a non-object summary item.")
    return AuditEventSummary(
        event_id=_req_str(raw, "eventId"),
        occurred_at=_req_str(raw, "occurredAt"),
        service=_req_str(raw, "service"),
        region=_req_str(raw, "region"),
        action=_req_str(raw, "action"),
        outcome=AuditEventOutcome(_req_str(raw, "outcome")),
        actor_uri=_opt_str(raw, "actorUri"),
        resource_uri=_opt_str(raw, "resourceUri"),
        reason_code=_opt_str(raw, "reasonCode"),
    )


def _parse_detail(raw: dict[str, Any]) -> AuditEventDetail:
    schema_version = raw.get("schemaVersion")
    if isinstance(schema_version, bool) or not isinstance(schema_version, int):
        raise ValueError("Expected integer for Chronicle field 'schemaVersion'.")
    delegated = raw.get("delegatedActors")
    if not isinstance(delegated, list) or not all(isinstance(x, str) for x in delegated):
        raise ValueError(
            "Chronicle GetAuditEvent returned a response without a delegatedActors list."
        )
    payload = raw.get("payload")
    if not isinstance(payload, dict):
        raise ValueError("Chronicle GetAuditEvent returned a response without a payload object.")
    return AuditEventDetail(
        event_id=_req_str(raw, "eventId"),
        occurred_at=_req_str(raw, "occurredAt"),
        received_at=_req_str(raw, "receivedAt"),
        service=_req_str(raw, "service"),
        region=_req_str(raw, "region"),
        action=_req_str(raw, "action"),
        outcome=AuditEventOutcome(_req_str(raw, "outcome")),
        schema_version=schema_version,
        delegated_actors=list(delegated),
        payload=dict(payload),
        actor_uri=_opt_str(raw, "actorUri"),
        resource_uri=_opt_str(raw, "resourceUri"),
        reason_code=_opt_str(raw, "reasonCode"),
        client_id=_opt_str(raw, "clientId"),
        request_id=_opt_str(raw, "requestId"),
    )


class ChronicleClient(ClientBase):
    """Async client for the Chronicle Customer Audit History API (``/api/*``)."""

    service_name: str = CHRONICLE_SERVICE_NAME
    default_endpoint: str = DEFAULT_CHRONICLE_ENDPOINT

    def __init__(
        self,
        *,
        credentials: Credentials,
        base_url: str | None = None,
        sdk: OneNexusSdk | None = None,
        context: ClientContext | None = None,
        http_client: httpx.AsyncClient | None = None,
        retry: RetryConfig | None = None,
        timeout: float | None = DEFAULT_TIMEOUT,
        allow_insecure_http: bool | None = None,
    ) -> None:
        resolved = (
            sdk.resolve_endpoint(
                CHRONICLE_SERVICE_NAME,
                endpoint=base_url,
                default_endpoint=DEFAULT_CHRONICLE_ENDPOINT,
            )
            if sdk is not None
            else (base_url if base_url is not None else DEFAULT_CHRONICLE_ENDPOINT)
        )
        super().__init__(
            base_url=resolved,
            credentials=credentials,
            sdk=sdk,
            context=context,
            retry=retry,
            timeout=timeout,
            http=http_client,
            allow_insecure_http=allow_insecure_http,
        )

    async def __aenter__(self) -> ChronicleClient:
        return self

    async def list_audit_events(
        self,
        *,
        start: str | datetime,
        end: str | datetime,
        service: str | None = None,
        action: str | None = None,
        actor_uri: str | None = None,
        resource_uri: str | None = None,
        outcome: AuditEventOutcome | str | None = None,
        request_id: str | None = None,
        page_size: int | None = None,
        cursor: str | None = None,
    ) -> ListAuditEventsResponse:
        """List one page of audit event summaries in the UTC range ``[start, end)``.

        Maps ``start`` and ``end`` to Chronicle's wire ``from`` and ``to`` fields
        (spanning at most 90 days). Supplying ``action`` requires ``service``.

        API operation: ``POST /api/ListAuditEvents``.
        """
        body: dict[str, Any] = {
            "from": _format_utc_timestamp(start, "start"),
            "to": _format_utc_timestamp(end, "end"),
        }
        optional: dict[str, Any] = {
            "service": service,
            "action": action,
            "actorUri": actor_uri,
            "resourceUri": resource_uri,
            "outcome": outcome.value if isinstance(outcome, AuditEventOutcome) else outcome,
            "requestId": request_id,
            "pageSize": page_size,
            "cursor": cursor,
        }
        for key, value in optional.items():
            if value is not None:
                body[key] = value

        response = await self.request("POST", "/api/ListAuditEvents", json=body)
        data = _req_json_object(response, "ListAuditEvents")
        raw_items = data.get("items")
        if not isinstance(raw_items, list):
            raise ValueError("Chronicle ListAuditEvents returned a response without an items list.")
        return ListAuditEventsResponse(
            items=[_parse_summary(item) for item in raw_items],
            next_cursor=_opt_str(data, "nextCursor"),
        )

    def list_all_audit_events(
        self,
        *,
        start: str | datetime,
        end: str | datetime,
        service: str | None = None,
        action: str | None = None,
        actor_uri: str | None = None,
        resource_uri: str | None = None,
        outcome: AuditEventOutcome | str | None = None,
        request_id: str | None = None,
        page_size: int | None = None,
    ) -> AsyncIterator[AuditEventSummary]:
        """Iterate every audit event summary matching the filters across all pages."""
        start_str = _format_utc_timestamp(start, "start")
        end_str = _format_utc_timestamp(end, "end")
        outcome_val = outcome.value if isinstance(outcome, AuditEventOutcome) else outcome

        async def fetch_page(cursor: str | None) -> ListAuditEventsResponse:
            return await self.list_audit_events(
                start=start_str,
                end=end_str,
                service=service,
                action=action,
                actor_uri=actor_uri,
                resource_uri=resource_uri,
                outcome=outcome_val,
                request_id=request_id,
                page_size=page_size,
                cursor=cursor,
            )

        return paginate_by_cursor(
            fetch_page=fetch_page,
            get_items=lambda page: page.items,
            get_next_cursor=lambda page: page.next_cursor,
            copy_with_cursor=lambda _initial, cursor: cursor,
        )

    async def get_audit_event(self, event_id: str) -> AuditEventDetail:
        """Retrieve full customer-visible detail and JSON payload for one audit event.

        API operation: ``POST /api/GetAuditEvent``.
        """
        response = await self.request("POST", "/api/GetAuditEvent", json={"eventId": event_id})
        return _parse_detail(_req_json_object(response, "GetAuditEvent"))


__all__ = [
    "AuditEventDetail",
    "AuditEventOutcome",
    "AuditEventSummary",
    "CHRONICLE_SERVICE_NAME",
    "ChronicleClient",
    "DEFAULT_CHRONICLE_ENDPOINT",
    "ListAuditEventsResponse",
]
