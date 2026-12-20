"""``onenexus-chronicle-client`` — typed async client for OneNexus Chronicle.

The ``ChronicleClient`` facade is hand-written; the request/response models and
request builders under ``generated`` are produced by Microsoft Kiota from
``specs/chronicle/openapi.json``. Credential primitives, ``ClientBase``, and
the Kiota request adapter live in ``onenexus-sdk-core``.
"""

from __future__ import annotations

from . import generated
from .client import (
    CHRONICLE_SERVICE_NAME,
    DEFAULT_CHRONICLE_ENDPOINT,
    AuditEventDetailResponse,
    AuditEventOutcome,
    AuditEventSummaryResponse,
    ChronicleClient,
    GetAuditEventRequest,
    JsonElement,
    ListAuditEventsRequest,
    ListAuditEventsResponse,
)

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
    "generated",
]
