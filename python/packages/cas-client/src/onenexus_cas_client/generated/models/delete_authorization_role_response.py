# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

@dataclass(kw_only=True)
class DeleteAuthorizationRoleResponse(Parsable):
    """
    Response body for a successful `POST /api/DeleteRole`.
    """
    # Whether CAS removed the role.
    removed: bool
    # Canonical URI of the role that was deleted.
    role_uri: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> DeleteAuthorizationRoleResponse:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: DeleteAuthorizationRoleResponse
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = DeleteAuthorizationRoleResponse.__new__(DeleteAuthorizationRoleResponse)
        for _f in fields(DeleteAuthorizationRoleResponse):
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
            "removed": lambda n : setattr(self, 'removed', n.get_bool_value()),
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
        writer.write_bool_value("removed", self.removed)
        writer.write_str_value("roleUri", self.role_uri)
    

