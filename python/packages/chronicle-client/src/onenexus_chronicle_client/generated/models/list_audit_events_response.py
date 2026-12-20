# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .audit_event_summary_response import AuditEventSummaryResponse

@dataclass(kw_only=True)
class ListAuditEventsResponse(Parsable):
    """
    Response body for `POST /api/ListAuditEvents`.
    """
    # Audit event summaries in reverse chronological order.
    items: list[AuditEventSummaryResponse]
    # Opaque keyset cursor for the next page, or `null` when no more items exist.
    next_cursor: Optional[str] = None
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> ListAuditEventsResponse:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: ListAuditEventsResponse
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = ListAuditEventsResponse.__new__(ListAuditEventsResponse)
        for _f in fields(ListAuditEventsResponse):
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
        from .audit_event_summary_response import AuditEventSummaryResponse

        from .audit_event_summary_response import AuditEventSummaryResponse

        fields: dict[str, Callable[[Any], None]] = {
            "items": lambda n : setattr(self, 'items', n.get_collection_of_object_values(AuditEventSummaryResponse)),
            "nextCursor": lambda n : setattr(self, 'next_cursor', n.get_str_value()),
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
        writer.write_collection_of_object_values("items", self.items)
        writer.write_str_value("nextCursor", self.next_cursor)
    

