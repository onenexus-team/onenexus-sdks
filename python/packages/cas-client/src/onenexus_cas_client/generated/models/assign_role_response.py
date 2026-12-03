# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .authorization_role_assignment import AuthorizationRoleAssignment

@dataclass(kw_only=True)
class AssignRoleResponse(Parsable):
    """
    Response body for `POST /api/AssignRole`.
    """
    # The created or existing direct assignment.
    assignment: AuthorizationRoleAssignment
    # `true` when this call created the assignment; otherwise it already existed.
    created: bool
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> AssignRoleResponse:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: AssignRoleResponse
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = AssignRoleResponse.__new__(AssignRoleResponse)
        for _f in fields(AssignRoleResponse):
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
        from .authorization_role_assignment import AuthorizationRoleAssignment

        from .authorization_role_assignment import AuthorizationRoleAssignment

        fields: dict[str, Callable[[Any], None]] = {
            "assignment": lambda n : setattr(self, 'assignment', n.get_object_value(AuthorizationRoleAssignment)),
            "created": lambda n : setattr(self, 'created', n.get_bool_value()),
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
        writer.write_object_value("assignment", self.assignment)
        writer.write_bool_value("created", self.created)
    

