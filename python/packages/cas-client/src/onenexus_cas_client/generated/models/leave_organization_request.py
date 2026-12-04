# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union
from uuid import UUID

@dataclass(kw_only=True)
class LeaveOrganizationRequest(Parsable):
    """
    Request body for `POST /api/LeaveOrganization`: the organization theowner saw the tenant under, so the change acts only on that one.
    """
    # The organizationId property
    organization_id: UUID
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> LeaveOrganizationRequest:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: LeaveOrganizationRequest
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = LeaveOrganizationRequest.__new__(LeaveOrganizationRequest)
        for _f in fields(LeaveOrganizationRequest):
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
        fields: dict[str, Callable[[Any], None]] = {
            "organizationId": lambda n : setattr(self, 'organization_id', n.get_uuid_value()),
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
        writer.write_uuid_value("organizationId", self.organization_id)
    

