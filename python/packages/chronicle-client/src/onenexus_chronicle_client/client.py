"""Typed async client for the OneNexus Chronicle Customer Audit History API.

Hand-written facade over the Kiota-generated client. The generated code owns the
OpenAPI surface; this facade gives applications a flat, ergonomic API and wires
Kiota's request adapter to OneNexus credentials, ServiceCatalog endpoint
resolution, cursor pagination, and resilient HTTP transport.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from typing import Any, TypeVar

import httpx
from kiota_abstractions.serialization import Parsable, ParsableFactory, ParseNode, ParseNodeFactory
from kiota_serialization_json.json_parse_node import JsonParseNode
from kiota_serialization_json.json_parse_node import T as _TPrimitive
from onenexus_sdk_core import (
    DEFAULT_TIMEOUT,
    ClientContext,
    Credentials,
    OneNexusSdk,
    RetryConfig,
    create_kiota_request_adapter,
    default_client_context,
    default_httpx_timeout,
    paginate_by_cursor,
    validate_endpoint,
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

_UNSET_TIMEOUT: object = object()
_TParsable = TypeVar("_TParsable", bound=Parsable)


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


class _RawJsonParseNode(JsonParseNode):
    """JsonParseNode preserving JSON strings verbatim inside ``additional_data``.

    ``kiota_serialization_json.JsonParseNode.try_get_anything`` heuristically
    coerces strings matching UUID or ISO-8601 date/time patterns into ``UUID``
    or ``datetime`` objects (including turning ``"2026-12-20"`` into a midnight
    ``datetime``). Preserving raw JSON primitives keeps ``payload`` faithful to
    the wire JSON and directly JSON-serializable across SDK languages.
    """

    def _create_new_node(self, node: Any) -> JsonParseNode:
        new_node: JsonParseNode = _RawJsonParseNode(node)
        if self.on_before_assign_field_values:
            new_node.on_before_assign_field_values = self.on_before_assign_field_values
        if self.on_after_assign_field_values:
            new_node.on_after_assign_field_values = self.on_after_assign_field_values
        return new_node

    def get_object_value(self, factory: ParsableFactory[_TParsable]) -> _TParsable:
        if not isinstance(self._json_node, dict):
            target = getattr(factory, "__name__", type(factory).__name__)
            actual = type(self._json_node).__name__
            raise ValueError(f"Expected JSON object for {target}, got {actual}.")
        return super().get_object_value(factory)

    def get_collection_of_object_values(
        self, factory: ParsableFactory[_TParsable]
    ) -> list[_TParsable] | None:
        if not isinstance(self._json_node, list):
            actual = type(self._json_node).__name__
            raise ValueError(f"Expected JSON array for collection, got {actual}.")
        return super().get_collection_of_object_values(factory)

    def get_collection_of_primitive_values(
        self, primitive_type: type[_TPrimitive]
    ) -> list[_TPrimitive] | None:
        if not isinstance(self._json_node, list):
            actual = type(self._json_node).__name__
            raise ValueError(f"Expected JSON array for collection, got {actual}.")
        return super().get_collection_of_primitive_values(primitive_type)

    def try_get_anything(self, value: Any) -> Any:
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        if isinstance(value, list):
            return [self.try_get_anything(item) for item in value]
        if isinstance(value, dict):
            return {str(key): self.try_get_anything(val) for key, val in value.items()}
        raise ValueError(
            f"Unexpected additional value type {type(value)} during deserialization."
        )


class _RawJsonParseNodeFactory(ParseNodeFactory):
    """Per-client JSON parse-node factory using :class:`_RawJsonParseNode`."""

    def get_valid_content_type(self) -> str:
        return "application/json"

    def get_root_parse_node(self, content_type: str, content: bytes) -> ParseNode:
        if not content_type:
            raise TypeError("Content Type cannot be null")
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type != "application/json" and not media_type.endswith("+json"):
            raise TypeError(f"Expected application/json content type, got {content_type!r}")
        if not content:
            raise TypeError("Content cannot be null")
        return _RawJsonParseNode(json.loads(content.decode("utf-8")))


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
    raw_payload: dict[str, Any] = dict(payload.additional_data)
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
        payload=raw_payload,
    )


class ChronicleClient:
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
        timeout: float | None = _UNSET_TIMEOUT,  # type: ignore[assignment]
    ) -> None:
        if sdk is not None:
            resolved_base_url = sdk.resolve_endpoint(
                CHRONICLE_SERVICE_NAME,
                endpoint=base_url,
                default_endpoint=DEFAULT_CHRONICLE_ENDPOINT,
            )
        elif base_url is not None:
            resolved_base_url = validate_endpoint(base_url, "base_url", allow_query=False)
        else:
            resolved_base_url = DEFAULT_CHRONICLE_ENDPOINT

        self._base_url = resolved_base_url
        self._credentials = credentials
        if context is not None:
            self._context = context
        elif sdk is not None:
            self._context = sdk.create_client_context()
        else:
            self._context = default_client_context()

        self._retry = (
            retry if retry is not None else (sdk.retry if sdk is not None else RetryConfig())
        )
        if timeout is _UNSET_TIMEOUT:
            resolved_timeout: float | None = sdk.timeout if sdk is not None else DEFAULT_TIMEOUT
        else:
            resolved_timeout = timeout
        self._timeout = resolved_timeout

        if http_client is not None:
            self._owns_http = False
            self._http_client = http_client
        elif sdk is not None:
            self._owns_http = False
            self._http_client = sdk.http_client
        else:
            self._owns_http = True
            self._http_client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=default_httpx_timeout(self._timeout),
                follow_redirects=False,
            )

        self._adapter = create_kiota_request_adapter(
            base_url=self._base_url,
            credentials=credentials,
            context=self._context,
            http_client=self._http_client,
            retry=self._retry,
            timeout=self._timeout,
            parse_node_factory=_RawJsonParseNodeFactory(),
        )
        self._client = ChronicleGeneratedClient(self._adapter)

    async def list_audit_events(
        self,
        request: ListAuditEventsRequest,
    ) -> ListAuditEventsResponse:
        """List one page of audit event summaries in the caller's tenant.

        Both ``from_`` and ``to`` must be UTC ISO-8601 timestamps with
        ``from_ < to`` spanning at most 90 days. Supplying ``action`` requires
        ``service``.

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
        """Iterate every audit event summary matching ``request`` across all pages.

        Snapshots ``request`` on invocation so later mutations to the caller's
        object do not affect subsequent pages. Starts from page 1 (ignoring any
        initial ``cursor``) and stops when ``next_cursor`` is empty or ``None``.
        """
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

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http_client.aclose()

    async def __aenter__(self) -> ChronicleClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()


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
