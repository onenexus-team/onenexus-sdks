"""Typed async client for the OneNexus Chronicle Customer Audit History API.

Hand-written facade over the Kiota-generated client, wired to
``onenexus-sdk-core``'s :class:`ClientBase` and Kiota request adapter (which
uses :class:`PlatformJsonParseNodeFactory` for verbatim JSON payload handling).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from typing import Any

import httpx
from onenexus_sdk_core import (
    DEFAULT_TIMEOUT,
    ClientBase,
    ClientContext,
    Credentials,
    OneNexusSdk,
    RetryConfig,
    create_kiota_request_adapter,
    paginate_by_cursor,
)

from .generated.chronicle_generated_client import ChronicleGeneratedClient
from .generated.models.audit_event_detail_response import (
    AuditEventDetailResponse as GeneratedAuditEventDetailResponse,
)
from .generated.models.audit_event_outcome import AuditEventOutcome
from .generated.models.audit_event_summary_response import AuditEventSummaryResponse
from .generated.models.get_audit_event_request import GetAuditEventRequest
from .generated.models.json_element import JsonElement
from .generated.models.list_audit_events_request import ListAuditEventsRequest
from .generated.models.list_audit_events_response import ListAuditEventsResponse

#: Service catalog key used to resolve the Chronicle endpoint when ``base_url`` is omitted.
CHRONICLE_SERVICE_NAME = "chronicle"

#: Default global Chronicle endpoint used when no override or catalog entry is configured.
DEFAULT_CHRONICLE_ENDPOINT = "https://chronicle.onenexus.cloud"


@dataclass(kw_only=True)
class AuditEventDetailResponse:
    """Response body for ``POST /api/GetAuditEvent`` with a plain ``dict`` payload."""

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


def _map_detail_response(
    response: GeneratedAuditEventDetailResponse,
) -> AuditEventDetailResponse:
    payload = getattr(response, "payload", None)
    if not isinstance(payload, JsonElement) or payload.additional_data is None:
        raise ValueError("Chronicle GetAuditEvent returned a response without a payload object.")
    delegated_actors = getattr(response, "delegated_actors", None)
    if not isinstance(delegated_actors, list):
        raise ValueError(
            "Chronicle GetAuditEvent returned a response without a delegatedActors list."
        )
    return AuditEventDetailResponse(
        event_id=response.event_id,
        occurred_at=response.occurred_at,
        received_at=response.received_at,
        service=response.service,
        region=response.region,
        actor_uri=response.actor_uri,
        action=response.action,
        resource_uri=response.resource_uri,
        outcome=response.outcome,
        reason_code=response.reason_code,
        schema_version=response.schema_version,
        client_id=response.client_id,
        request_id=response.request_id,
        delegated_actors=list(delegated_actors),
        payload=dict(payload.additional_data),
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
        self._adapter = create_kiota_request_adapter(
            base_url=self._base_url,
            credentials=credentials,
            context=self._context,
            http_client=self._http,
            retry=self._retry,
            timeout=self._timeout,
        )
        self._client = ChronicleGeneratedClient(self._adapter)

    async def __aenter__(self) -> ChronicleClient:
        return self

    async def list_audit_events(
        self,
        request: ListAuditEventsRequest,
    ) -> ListAuditEventsResponse:
        """List one page of audit event summaries in the caller's tenant.

        API operation: ``POST /api/ListAuditEvents``.
        """
        response = await self._client.api.list_audit_events.post(request)
        if response is None:
            raise RuntimeError("Chronicle ListAuditEvents returned no response body")
        if not isinstance(getattr(response, "items", None), list):
            raise ValueError("Chronicle ListAuditEvents returned a response without an items list.")
        return response

    def list_all_audit_events(
        self,
        request: ListAuditEventsRequest,
    ) -> AsyncIterator[AuditEventSummaryResponse]:
        """Iterate every audit event summary matching ``request`` across all pages."""
        snapshot = replace(request)
        return paginate_by_cursor(
            fetch_page=self.list_audit_events,
            get_items=lambda page: page.items,
            get_next_cursor=lambda page: page.next_cursor,
            copy_with_cursor=lambda _initial, cursor: replace(snapshot, cursor=cursor),
        )

    async def get_audit_event(
        self,
        request: GetAuditEventRequest,
    ) -> AuditEventDetailResponse:
        """Retrieve full customer-visible detail and JSON payload for one audit event.

        API operation: ``POST /api/GetAuditEvent``.
        """
        response = await self._client.api.get_audit_event.post(request)
        if response is None:
            raise RuntimeError("Chronicle GetAuditEvent returned no response body")
        return _map_detail_response(response)


__all__ = [
    "AuditEventDetailResponse",
    "AuditEventOutcome",
    "AuditEventSummaryResponse",
    "CHRONICLE_SERVICE_NAME",
    "ChronicleClient",
    "DEFAULT_CHRONICLE_ENDPOINT",
    "GetAuditEventRequest",
    "JsonElement",
    "ListAuditEventsRequest",
    "ListAuditEventsResponse",
]
