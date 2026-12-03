# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .authorization_role import AuthorizationRole

@dataclass(kw_only=True)
class CreateAuthorizationRoleResponse(Parsable):
    """
    Response body for `POST /api/CreateRole`.
    """
    # `true` when this call created the role; otherwise it already existed.
    created: bool
    # The created or existing role.
    role: AuthorizationRole
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> CreateAuthorizationRoleResponse:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: CreateAuthorizationRoleResponse
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = CreateAuthorizationRoleResponse.__new__(CreateAuthorizationRoleResponse)
        for _f in fields(CreateAuthorizationRoleResponse):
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
        from .authorization_role import AuthorizationRole

        from .authorization_role import AuthorizationRole

        fields: dict[str, Callable[[Any], None]] = {
            "created": lambda n : setattr(self, 'created', n.get_bool_value()),
            "role": lambda n : setattr(self, 'role', n.get_object_value(AuthorizationRole)),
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
        writer.write_bool_value("created", self.created)
        writer.write_object_value("role", self.role)
    

