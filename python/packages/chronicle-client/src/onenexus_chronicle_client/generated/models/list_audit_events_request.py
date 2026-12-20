# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .audit_event_outcome import AuditEventOutcome

@dataclass(kw_only=True)
class ListAuditEventsRequest(Parsable):
    """
    Request body for `POST /api/ListAuditEvents`.
    """
    # Optional action identifier filter (e.g. `AssignRole`). Requires `service`.
    action: Optional[str] = None
    # Optional canonical principal URI filter.
    actor_uri: Optional[str] = None
    # Opaque keyset pagination cursor returned by the previous `ListAuditEvents` response.
    cursor: Optional[str] = None
    # Inclusive UTC ISO-8601 start timestamp (e.g. `2026-12-20T00:00:00Z`).
    from_: str
    # Optional outcome filter (`success`, `denied`, or `failed`).
    outcome: Optional[AuditEventOutcome] = None
    # Maximum number of summaries to return (1–100; server default is 50).
    page_size: Optional[int] = None
    # Optional request correlation ID filter.
    request_id: Optional[str] = None
    # Optional canonical tenant-scoped resource URI filter.
    resource_uri: Optional[str] = None
    # Optional service identifier filter (e.g. `CAS`). Required when `action` is supplied.
    service: Optional[str] = None
    # Exclusive UTC ISO-8601 end timestamp; must satisfy `from < to` and span at most 90 days.
    to: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> ListAuditEventsRequest:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: ListAuditEventsRequest
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = ListAuditEventsRequest.__new__(ListAuditEventsRequest)
        for _f in fields(ListAuditEventsRequest):
            if _f.default is not MISSING:
                setattr(instance, _f.name, _f.default)
            elif _f.default_factory is not MISSING:
                setattr(instance, _f.name, _f.default_factory())
        return instance
    
    def get_field_deserializers(self,) -> dict[str, Callable[[ParseNode], None]]:
        """
        The deserialization information for the current model
        Returns: dict[str, Callable[[ParseNode], None]]
        """
        from .audit_event_outcome import AuditEventOutcome

        from .audit_event_outcome import AuditEventOutcome

        fields: dict[str, Callable[[Any], None]] = {
            "action": lambda n : setattr(self, 'action', n.get_str_value()),
            "actorUri": lambda n : setattr(self, 'actor_uri', n.get_str_value()),
            "cursor": lambda n : setattr(self, 'cursor', n.get_str_value()),
            "from": lambda n : setattr(self, 'from_', n.get_str_value()),
            "outcome": lambda n : setattr(self, 'outcome', n.get_enum_value(AuditEventOutcome)),
            "pageSize": lambda n : setattr(self, 'page_size', n.get_int_value()),
            "requestId": lambda n : setattr(self, 'request_id', n.get_str_value()),
            "resourceUri": lambda n : setattr(self, 'resource_uri', n.get_str_value()),
            "service": lambda n : setattr(self, 'service', n.get_str_value()),
            "to": lambda n : setattr(self, 'to', n.get_str_value()),
        }
        return fields
    
    def serialize(self,writer: SerializationWriter) -> None:
        """
        Serializes information the current object
        param writer: Serialization writer to use to serialize this model
        Returns: None
        """
        if writer is None:
            raise TypeError("writer cannot be null.")
        writer.write_str_value("action", self.action)
        writer.write_str_value("actorUri", self.actor_uri)
        writer.write_str_value("cursor", self.cursor)
        writer.write_str_value("from", self.from_)
        writer.write_enum_value("outcome", self.outcome)
        writer.write_int_value("pageSize", self.page_size)
        writer.write_str_value("requestId", self.request_id)
        writer.write_str_value("resourceUri", self.resource_uri)
        writer.write_str_value("service", self.service)
        writer.write_str_value("to", self.to)
    

