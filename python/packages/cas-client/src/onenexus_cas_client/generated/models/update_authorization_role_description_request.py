# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

@dataclass(kw_only=True)
class UpdateAuthorizationRoleDescriptionRequest(Parsable):
    """
    Request body for `POST /api/UpdateRoleDescription`.
    """
    # New human-readable description; omit or send `null` to clear it.
    description: Optional[str] = None
    # Canonical URI of the tenant role to update.
    role_uri: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> UpdateAuthorizationRoleDescriptionRequest:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: UpdateAuthorizationRoleDescriptionRequest
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = UpdateAuthorizationRoleDescriptionRequest.__new__(UpdateAuthorizationRoleDescriptionRequest)
        for _f in fields(UpdateAuthorizationRoleDescriptionRequest):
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
            "description": lambda n : setattr(self, 'description', n.get_str_value()),
            "roleUri": lambda n : setattr(self, 'role_uri', n.get_str_value()),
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
        writer.write_str_value("description", self.description)
        writer.write_str_value("roleUri", self.role_uri)
    

