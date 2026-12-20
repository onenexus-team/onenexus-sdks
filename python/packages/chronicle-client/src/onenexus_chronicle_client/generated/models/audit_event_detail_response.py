# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .audit_event_outcome import AuditEventOutcome
    from .json_element import JsonElement

@dataclass(kw_only=True)
class AuditEventDetailResponse(Parsable):
    """
    Response body for `POST /api/GetAuditEvent`.
    """
    # Audited action identifier.
    action: str
    # Canonical principal URI of the actor, or `null` when redacted or unauthenticated.
    actor_uri: Optional[str] = None
    # OAuth client identifier used for the operation, or `null` when unavailable.
    client_id: Optional[str] = None
    # Customer-visible delegated workload actor URIs involved in the call.
    delegated_actors: list[str]
    # Canonical lowercase UUIDv7 identifier of the audit event.
    event_id: str
    # UTC ISO-8601 timestamp when the audited operation occurred.
    occurred_at: str
    # Result classification of an audited operation.
    outcome: AuditEventOutcome
    # Structured event-specific JSON payload object.
    payload: JsonElement
    # Bounded machine-readable reason code for `denied` or `failed` outcomes, or `null` on success.
    reason_code: Optional[str] = None
    # UTC ISO-8601 timestamp when Chronicle persisted the event.
    received_at: str
    # Chronicle location (`global` or region slug such as `ric1`).
    region: str
    # Producer request correlation identifier, or `null` when unavailable.
    request_id: Optional[str] = None
    # Canonical tenant-scoped resource URI affected by the operation, or `null` when absent or redacted.
    resource_uri: Optional[str] = None
    # Positive integer schema version of `payload`.
    schema_version: int
    # Platform service identifier that produced the event.
    service: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> AuditEventDetailResponse:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: AuditEventDetailResponse
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = AuditEventDetailResponse.__new__(AuditEventDetailResponse)
        for _f in fields(AuditEventDetailResponse):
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
        from .json_element import JsonElement

        from .audit_event_outcome import AuditEventOutcome
        from .json_element import JsonElement

        fields: dict[str, Callable[[Any], None]] = {
            "action": lambda n : setattr(self, 'action', n.get_str_value()),
            "actorUri": lambda n : setattr(self, 'actor_uri', n.get_str_value()),
            "clientId": lambda n : setattr(self, 'client_id', n.get_str_value()),
            "delegatedActors": lambda n : setattr(self, 'delegated_actors', n.get_collection_of_primitive_values(str)),
            "eventId": lambda n : setattr(self, 'event_id', n.get_str_value()),
            "occurredAt": lambda n : setattr(self, 'occurred_at', n.get_str_value()),
            "outcome": lambda n : setattr(self, 'outcome', n.get_enum_value(AuditEventOutcome)),
            "payload": lambda n : setattr(self, 'payload', n.get_object_value(JsonElement)),
            "reasonCode": lambda n : setattr(self, 'reason_code', n.get_str_value()),
            "receivedAt": lambda n : setattr(self, 'received_at', n.get_str_value()),
            "region": lambda n : setattr(self, 'region', n.get_str_value()),
            "requestId": lambda n : setattr(self, 'request_id', n.get_str_value()),
            "resourceUri": lambda n : setattr(self, 'resource_uri', n.get_str_value()),
            "schemaVersion": lambda n : setattr(self, 'schema_version', n.get_int_value()),
            "service": lambda n : setattr(self, 'service', n.get_str_value()),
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
        writer.write_str_value("clientId", self.client_id)
        writer.write_collection_of_primitive_values("delegatedActors", self.delegated_actors)
        writer.write_str_value("eventId", self.event_id)
        writer.write_str_value("occurredAt", self.occurred_at)
        writer.write_enum_value("outcome", self.outcome)
        writer.write_object_value("payload", self.payload)
        writer.write_str_value("reasonCode", self.reason_code)
        writer.write_str_value("receivedAt", self.received_at)
        writer.write_str_value("region", self.region)
        writer.write_str_value("requestId", self.request_id)
        writer.write_str_value("resourceUri", self.resource_uri)
        writer.write_int_value("schemaVersion", self.schema_version)
        writer.write_str_value("service", self.service)
    

